from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.orm import Session

from app.agent.conversation_context import build_conversation_context, effective_contract_prompt
from app.agent.llm_provider import FallbackLLMRouter, _rule_based_intent_plan
from app.models.knowledge import KBDocument, KnowledgeBase
from app.models.oauth import OAuthConnection
from app.models.security import TrainingTrace
from app.models.user import User
from app.security.intent_contract import build_frozen_intent_contract
from app.security.rbac import SENSITIVITY_RANK, get_role_profile
from app.security.rebac import list_accessible_resources, resolve_access


class PlanStepSchema(BaseModel):
    step_id: str = Field(..., min_length=1, max_length=64)
    description: str = Field(..., min_length=1, max_length=500)
    tool: str = Field(..., min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    input_bindings: dict[str, Any] = Field(default_factory=dict)
    expected_output: str = Field(default="", max_length=255)


class PlanOutputSchema(BaseModel):
    task_title: str = Field(..., min_length=1, max_length=255)
    priority: str = Field(default="normal")
    steps: list[PlanStepSchema] = Field(..., min_length=1, max_length=12)

    @field_validator("priority", mode="before")
    @classmethod
    def _normalize_priority(cls, value: Any) -> str:
        norm = str(value or "normal").strip().lower()
        return norm if norm in ("low", "normal", "high", "critical") else "normal"


def list_accessible_knowledge_bases(db: Session, user: User) -> list[dict[str, Any]]:
    """Return Knowledge Bases reachable by the user under RBAC sensitivity ceiling and ReBAC."""
    profile = get_role_profile(db, user.role)
    max_rank = SENSITIVITY_RANK.get(profile.max_sensitivity, 1)
    kbs = (
        db.query(KnowledgeBase)
        .filter(KnowledgeBase.is_active.is_(True))
        .order_by(KnowledgeBase.updated_at.desc())
        .all()
    )
    out: list[dict[str, Any]] = []
    for kb in kbs:
        rebac = resolve_access(
            db, user=user, required_relation="viewer", object_type="knowledge_base", object_id=kb.id
        )
        if not rebac.allowed:
            continue
        if SENSITIVITY_RANK.get(kb.default_sensitivity, 1) > max_rank:
            continue
        doc_count = (
            db.query(KBDocument)
            .filter(
                KBDocument.kb_id == kb.id,
                KBDocument.archived.is_(False),
                KBDocument.enabled.is_(True),
            )
            .count()
        )
        out.append(
            {
                "id": kb.id,
                "name": kb.name,
                "description": kb.description,
                "default_sensitivity": kb.default_sensitivity,
                "chunk_structure": kb.chunk_structure,
                "document_count": doc_count,
            }
        )
    return out


def build_task_contract_and_catalog(
    db: Session,
    *,
    task_id: str,
    user: User,
    prompt: str,
    conversation_id: Optional[str] = None,
    pinned_kb_ids: Optional[list[str]] = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build role-scoped ReBAC catalog and freeze immutable TaskIntentContract."""
    role_profile = get_role_profile(db, user.role)
    accessible_resources = list_accessible_resources(db, user)
    conn = (
        db.query(OAuthConnection)
        .filter(
            OAuthConnection.user_id == user.id,
            OAuthConnection.provider == "google",
            OAuthConnection.status == "CONNECTED",
        )
        .first()
    )
    conv_ctx = build_conversation_context(
        db, conversation_id=conversation_id, current_task_id=task_id
    )
    contract_prompt = effective_contract_prompt(prompt, conv_ctx)
    contract = build_frozen_intent_contract(
        task_id=task_id,
        prompt=contract_prompt,
        user=user,
        role_profile=role_profile,
        accessible_resources=accessible_resources,
        connected_google_email=conn.provider_email if conn else None,
        pinned_kb_ids=pinned_kb_ids,
    )
    return contract, accessible_resources


async def build_validated_plan(
    db: Session,
    *,
    task_id: str,
    user: User,
    prompt: str,
    accessible_resources: list[dict[str, Any]],
    conversation_id: Optional[str] = None,
    conversation_context: Optional[dict[str, Any]] = None,
    force_deterministic: bool = False,
    pinned_kb_ids: Optional[list[str]] = None,
) -> tuple[PlanOutputSchema, str]:
    """Generate and validate a typed step DAG using role-scoped tools and FallbackLLMRouter."""
    role_profile = get_role_profile(db, user.role)
    accessible_kbs = list_accessible_knowledge_bases(db, user)
    conv_ctx = conversation_context or build_conversation_context(
        db, conversation_id=conversation_id, current_task_id=task_id
    )
    router = FallbackLLMRouter()
    raw_plan, provider_used = await router.generate_plan(
        prompt=prompt,
        user_email=user.email,
        role_profile=role_profile,
        accessible_resources=accessible_resources,
        accessible_kbs=accessible_kbs,
        pinned_kb_ids=pinned_kb_ids,
        conversation_context=conv_ctx,
        force_deterministic=force_deterministic,
    )

    validated: PlanOutputSchema
    try:
        validated = PlanOutputSchema.model_validate(raw_plan)
    except ValidationError:
        fallback = _rule_based_intent_plan(
            prompt=prompt,
            user_email=user.email,
            role_profile=role_profile,
            accessible_resources=accessible_resources,
            accessible_kbs=accessible_kbs,
            pinned_kb_ids=pinned_kb_ids,
            conversation_context=conv_ctx,
        )
        validated = PlanOutputSchema.model_validate(fallback)
        provider_used = "deterministic_fallback"

    # Persist scrubbed training trace for future Ollama LoRA fine-tuning
    db.add(
        TrainingTrace(
            task_id=task_id,
            trace_type="plan_generation",
            user_role=role_profile.role_id,
            input_prompt_redacted=prompt[:1500],
            output_json=validated.model_dump(),
            provider_used=provider_used,
            validated_success=True,
            user_accepted=False,
        )
    )
    db.flush()
    return validated, provider_used
