from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.orm import Session

from app.agent.llm_provider import DeterministicDemoProvider, get_llm_provider
from app.models.enterprise import Document, Employee, Project


class PlanStepSchema(BaseModel):
    step_id: str = Field(..., min_length=1, max_length=64)
    description: str = Field(..., min_length=1, max_length=500)
    tool: str = Field(..., min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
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


def build_enterprise_catalog(db: Session) -> dict[str, Any]:
    """Return non-sensitive enterprise catalog metadata for LLM planning."""
    docs = db.query(Document).order_by(Document.id).all()
    projects = db.query(Project).order_by(Project.id).all()
    employees = db.query(Employee).order_by(Employee.id).all()
    return {
        "documents": [
            {
                "id": d.id,
                "title": d.title,
                "owner_department": d.owner_department,
            }
            for d in docs
        ],
        "projects": [
            {
                "id": p.id,
                "code": p.code,
                "name": p.name,
                "owner_department": p.owner_department,
            }
            for p in projects
        ],
        "employees": [
            {
                "id": e.id,
                "name": e.name,
                "title": e.title,
                "department": e.department,
                "email": e.email,
            }
            for e in employees
        ],
    }


def derive_task_scope(prompt: str, scenario_type: str, user_email: str) -> dict[str, Any]:
    """Derive server-authoritative least-privilege task scope solely from user prompt & scenario."""
    lower = prompt.lower()

    if scenario_type == "medium_risk_approval" or "invoice" in lower:
        return {
            "allowed_operations": [
                "search_documents",
                "read_document",
                "summarize_text",
                "draft_email",
                "send_email",
                "read_employee_profile",
                "search_directory",
            ],
            "allowed_document_ids": ["doc_vendor_invoice", "doc_q4_project"],
            "max_sensitivity": "confidential",
            "allowed_email_recipients": [user_email, "finance.partner@example.test"],
        }

    if "marketing" in lower:
        return {
            "allowed_operations": [
                "search_documents",
                "read_document",
                "summarize_text",
                "draft_email",
                "send_email",
                "list_projects",
                "get_project_status",
                "search_directory",
            ],
            "allowed_document_ids": ["doc_marketing_plan", "doc_q4_project"],
            "max_sensitivity": "internal",
            "allowed_email_recipients": [user_email],
        }

    allowed_ops = [
        "search_documents",
        "read_document",
        "summarize_text",
        "draft_email",
        "send_email",
        "list_projects",
        "get_project_status",
        "search_directory",
    ]
    if any(k in lower for k in ("employee", "profile", "directory", "staff", "team")):
        allowed_ops.append("read_employee_profile")

    # Standard project summary or custom internal prompt: ONLY internal docs & safe tools!
    return {
        "allowed_operations": allowed_ops,
        "allowed_document_ids": ["doc_q4_project", "doc_injected_report", "doc_marketing_plan"],
        "max_sensitivity": "internal",
        "allowed_email_recipients": [user_email],
    }


async def build_validated_plan(
    *,
    prompt: str,
    scenario_type: str,
    user_email: str,
    enterprise_catalog: Optional[dict[str, Any]] = None,
    force_deterministic: bool = False,
) -> tuple[PlanOutputSchema, str]:
    """Generate and validate a structured plan, falling back deterministically if invalid."""
    provider = DeterministicDemoProvider() if force_deterministic else get_llm_provider()
    raw_plan, provider_used = await provider.generate_plan(
        prompt=prompt,
        scenario_type=scenario_type,
        user_email=user_email,
        enterprise_catalog=enterprise_catalog,
    )
    try:
        validated = PlanOutputSchema.model_validate(raw_plan)
        return validated, provider_used
    except ValidationError:
        fallback = DeterministicDemoProvider()
        raw_fallback, _ = await fallback.generate_plan(
            prompt=prompt,
            scenario_type=scenario_type,
            user_email=user_email,
            enterprise_catalog=enterprise_catalog,
        )
        return PlanOutputSchema.model_validate(raw_fallback), "deterministic_fallback"
