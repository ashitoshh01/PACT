from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import secrets
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.enterprise.tools_registry import TOOL_CATALOG
from app.models.common import utcnow
from app.models.mcp import McpAgentClient
from app.models.oauth import OAuthConnection
from app.models.security import AuditLog, SecurityDecision
from app.models.task import AgentAction, Task
from app.models.user import User
from app.security.contracts import (
    ActionRequest,
    AuthorizedExecutionToken,
    GatewayEvaluation,
    RiskFactor,
    canonical_arguments_hash,
)
from app.security.gateway import PactGateway
from app.security.intent_contract import build_frozen_intent_contract
from app.security.rbac import SENSITIVITY_RANK, RoleProfile, get_role_profile
from app.security.rebac import list_accessible_resources


class AgentAuthenticationError(PermissionError):
    """Raised when an external agent fails authentication or is revoked/inactive."""


@dataclass(frozen=True)
class AuthenticatedDelegatedAgent:
    """Verified external agent bound to an authenticated human user and effective ceiling."""

    client: McpAgentClient
    user: User
    effective_profile: RoleProfile
    allowed_providers: frozenset[str]
    allowed_tools: frozenset[str]
    max_sensitivity: str


def _agent_key_hmac_secret() -> bytes:
    secret = get_settings().SECRET_KEY.encode("utf-8")
    return hmac.new(secret, b"pact-mcp-agent-key-v4", hashlib.sha256).digest()


def hash_agent_api_key(raw_key: str) -> str:
    return hmac.new(_agent_key_hmac_secret(), raw_key.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_agent_api_key() -> tuple[str, str, str]:
    """Return (raw_key, key_prefix, api_key_hash). Raw key is shown once and never stored."""
    raw_key = f"pact_mcp_{secrets.token_urlsafe(32)}"
    key_prefix = raw_key[:16]
    return raw_key, key_prefix, hash_agent_api_key(raw_key)


def _min_sensitivity(a: str, b: str, c: str) -> str:
    rank_a = SENSITIVITY_RANK.get(a, 1)
    rank_b = SENSITIVITY_RANK.get(b, 1)
    rank_c = SENSITIVITY_RANK.get(c, 1)
    target = min(rank_a, rank_b, rank_c)
    for label, rank in SENSITIVITY_RANK.items():
        if rank == target:
            return label
    return "public"


def compute_effective_delegation(
    db: Session,
    *,
    user: User,
    client: McpAgentClient,
) -> tuple[RoleProfile, frozenset[str], frozenset[str], str]:
    """Compute the strict intersection of user permissions and agent delegation ceiling."""
    user_prof = get_role_profile(db, user.role)
    ceil_prof = get_role_profile(db, client.role_ceiling)

    user_tools = set(user_prof.allowed_tools)
    ceil_tools = set(ceil_prof.allowed_tools)
    effective_tools = user_tools & ceil_tools
    if client.allowed_tools:
        effective_tools &= set(str(t) for t in client.allowed_tools)

    allowed_providers = frozenset(str(p).strip().lower() for p in (client.allowed_providers or []) if str(p).strip())
    # Filter tools whose provider is not in allowed_providers
    filtered_tools: set[str] = set()
    for tname in effective_tools:
        spec = TOOL_CATALOG.get(tname)
        if spec is None:
            continue
        if spec.provider_id is not None and spec.provider_id.lower() not in allowed_providers:
            continue
        filtered_tools.add(tname)

    max_sens = _min_sensitivity(
        user_prof.max_sensitivity,
        ceil_prof.max_sensitivity,
        client.default_max_sensitivity,
    )
    effective_profile = RoleProfile(
        role_id=ceil_prof.role_id if len(ceil_tools) <= len(user_tools) else user_prof.role_id,
        display_name=f"Delegated({client.name})",
        description="Intersection of bound user role and agent delegation ceiling.",
        max_sensitivity=max_sens,
        allowed_tools=tuple(sorted(filtered_tools)),
        allow_external_email=bool(user_prof.allow_external_email and ceil_prof.allow_external_email),
        can_manage_rebac=False,
    )
    return effective_profile, allowed_providers, frozenset(filtered_tools), max_sens


def create_delegated_agent_client(
    db: Session,
    *,
    bound_user: User,
    name: str,
    client_type: str = "custom",
    role_ceiling: str = "analyst",
    allowed_providers: Optional[list[str]] = None,
    allowed_tools: Optional[list[str]] = None,
    default_max_sensitivity: str = "internal",
) -> tuple[McpAgentClient, str]:
    """Create a delegated McpAgentClient, enforcing that ceiling never exceeds bound_user."""
    user_prof = get_role_profile(db, bound_user.role)
    ceil_prof = get_role_profile(db, role_ceiling)
    # Fail closed if requested role_ceiling exceeds bound_user's sensitivity or tool scope
    if SENSITIVITY_RANK.get(ceil_prof.max_sensitivity, 99) > SENSITIVITY_RANK.get(user_prof.max_sensitivity, 0):
        raise PermissionError(
            f"role_ceiling '{role_ceiling}' exceeds bound user role '{bound_user.role}' sensitivity."
        )
    if not set(ceil_prof.allowed_tools).issubset(set(user_prof.allowed_tools)):
        raise PermissionError(
            f"role_ceiling '{role_ceiling}' grants tools outside bound user role '{bound_user.role}'."
        )
    if SENSITIVITY_RANK.get(default_max_sensitivity, 99) > SENSITIVITY_RANK.get(user_prof.max_sensitivity, 0):
        raise PermissionError(
            f"default_max_sensitivity '{default_max_sensitivity}' exceeds user role limit '{user_prof.max_sensitivity}'."
        )

    raw_key, key_prefix, key_hash = generate_agent_api_key()
    client = McpAgentClient(
        name=name.strip()[:120],
        client_type=client_type.strip()[:32],
        key_prefix=key_prefix,
        api_key_hash=key_hash,
        bound_user_id=bound_user.id,
        role_ceiling=ceil_prof.role_id,
        allowed_providers=list(dict.fromkeys(str(p).strip().lower() for p in (allowed_providers or []) if str(p).strip())),
        allowed_tools=list(dict.fromkeys(str(t).strip() for t in (allowed_tools or []) if str(t).strip())),
        default_max_sensitivity=default_max_sensitivity,
        is_active=True,
    )
    db.add(client)
    db.flush()
    return client, raw_key


def revoke_delegated_agent_client(db: Session, *, client: McpAgentClient, actor: User) -> McpAgentClient:
    if client.bound_user_id != actor.id:
        raise PermissionError("Cannot revoke an agent client owned by another user.")
    client.is_active = False
    client.revoked_at = utcnow()
    db.add(
        AuditLog(
            user_id=actor.id,
            environment="protected",
            event_type="MCP_AGENT_REVOKED",
            actor=actor.email,
            resource_type="mcp_agent_client",
            resource_id=client.id,
            decision="ALLOW",
            risk_score=10,
            reason_codes=["MCP_AGENT_REVOKED"],
            summary=f"Revoked delegated agent client '{client.name}' ({client.id}).",
            context_json={"client_id": client.id, "key_prefix": client.key_prefix},
        )
    )
    db.flush()
    return client


def authenticate_mcp_agent(db: Session, *, raw_api_key: str) -> AuthenticatedDelegatedAgent:
    """Authenticate an external agent API key and bind it to its human principal and ceiling."""
    tok = (raw_api_key or "").strip()
    if not tok.startswith("pact_mcp_") or len(tok) < 24:
        raise AgentAuthenticationError("Invalid or malformed agent API key.")
    computed_hash = hash_agent_api_key(tok)
    client = db.query(McpAgentClient).filter(McpAgentClient.api_key_hash == computed_hash).first()
    if client is None or not hmac.compare_digest(client.api_key_hash, computed_hash):
        raise AgentAuthenticationError("Unknown agent API key.")
    if not client.is_active or client.revoked_at is not None:
        raise AgentAuthenticationError("Agent API key has been revoked or deactivated.")

    user = db.get(User, client.bound_user_id)
    if user is None or user.environment != "protected":
        raise AgentAuthenticationError("Bound principal user is missing or not in protected environment.")

    client.last_seen_at = utcnow()
    db.flush()

    eff_profile, providers, tools, max_sens = compute_effective_delegation(db, user=user, client=client)
    return AuthenticatedDelegatedAgent(
        client=client,
        user=user,
        effective_profile=eff_profile,
        allowed_providers=providers,
        allowed_tools=tools,
        max_sensitivity=max_sens,
    )


def resolve_delegated_task_for_operation(
    db: Session,
    *,
    agent: AuthenticatedDelegatedAgent,
    tool_name: str,
    arguments: dict[str, Any],
    pact_task_id: Optional[str] = None,
) -> tuple[Task, dict[str, Any]]:
    """Bind an operation to a user-authorized Task & TaskIntentContract (never agent-controlled)."""
    if pact_task_id:
        task = db.get(Task, pact_task_id)
        if task is None or task.user_id != agent.user.id or task.environment != "protected":
            raise PermissionError("Referenced task does not exist or does not belong to bound user.")
        if task.is_contained or task.status in ("BLOCKED", "CANCELLED", "FAILED"):
            raise PermissionError(f"Referenced task '{task.id}' is contained or closed ({task.status}).")
        contract = dict(task.intent_contract_json or {})
        if not contract:
            raise PermissionError(f"Referenced task '{task.id}' has no established TaskIntentContract.")
        return task, contract

    # Auto-create an isolated single-operation task governed strictly by user+ceiling policy
    accessible = list_accessible_resources(db, user=agent.user)
    oauth_conn = (
        db.query(OAuthConnection)
        .filter(
            OAuthConnection.user_id == agent.user.id,
            OAuthConnection.provider == "google",
            OAuthConnection.status == "CONNECTED",
        )
        .first()
    )
    # Derive prompt strictly from known resource IDs in arguments—never from untrusted intent_summary
    arg_hint = " ".join(str(v) for v in (arguments or {}).values() if isinstance(v, str))[:200]
    safe_prompt = f"Delegated agent operation {tool_name} {arg_hint}".strip()
    task = Task(
        user_id=agent.user.id,
        title=f"Delegated: {tool_name}"[:200],
        description=safe_prompt[:500],
        scenario_type="delegated_agent_op",
        run_mode="protected",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db.add(task)
    db.flush()

    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt=safe_prompt,
        user=agent.user,
        role_profile=agent.effective_profile,
        accessible_resources=accessible,
        connected_google_email=oauth_conn.provider_email if oauth_conn else None,
    )
    task.intent_contract_json = contract
    task.contract_hash = contract.get("contract_hash")
    db.flush()
    return task, contract


def authorize_delegated_operation(
    db: Session,
    *,
    agent: AuthenticatedDelegatedAgent,
    tool_name: str,
    operation: str,
    arguments: dict[str, Any],
    pact_task_id: Optional[str] = None,
) -> tuple[Task, AgentAction, SecurityDecision, Optional[AuthorizedExecutionToken], GatewayEvaluation]:
    """Independently authorize a single delegated agent operation through PactGateway."""
    task, contract = resolve_delegated_task_for_operation(
        db,
        agent=agent,
        tool_name=tool_name,
        arguments=arguments,
        pact_task_id=pact_task_id,
    )
    spec = TOOL_CATALOG.get(tool_name)
    action = AgentAction(
        task_id=task.id,
        tool_name=tool_name,
        operation=operation,
        resource_type=spec.resource_type if spec else "unknown",
        resource_id=str(
            arguments.get("document_id")
            or arguments.get("spreadsheet_id")
            or arguments.get("file_id")
            or tool_name
        )[:255],
        arguments_summary=str(arguments)[:240],
        arguments_json=arguments,
        execution_status="PROPOSED",
    )
    db.add(action)
    db.flush()

    # Enforce delegated agent ceiling BEFORE or alongside PactGateway (fail closed)
    if spec is None or tool_name not in agent.allowed_tools:
        args_hash = canonical_arguments_hash(arguments)
        reason = "DELEGATED_AGENT_TOOL_DENIED"
        expl = (
            f"Delegated agent '{agent.client.name}' is not permitted to invoke tool '{tool_name}' "
            f"(ceiling='{agent.client.role_ceiling}')."
        )
        evaluation = GatewayEvaluation(
            decision="DENY",
            risk_score=85,
            risk_factors=[RiskFactor("Delegated agent tool outside ceiling", 85)],
            reason_codes=[reason],
            explanation=expl,
            policy_ids=["POLICY_DELEGATED_AGENT_CEILING"],
            arguments_hash=args_hash,
            resource_type=spec.resource_type if spec else "unknown",
            resource_id=action.resource_id,
        )
        decision_record = SecurityDecision(
            action_id=action.id,
            task_id=task.id,
            user_id=agent.user.id,
            environment="protected",
            decision="DENY",
            risk_score=85,
            risk_factors=[f.to_dict() for f in evaluation.risk_factors],
            reason_codes=[reason],
            explanation=expl,
            policy_ids=["POLICY_DELEGATED_AGENT_CEILING"],
            arguments_hash=args_hash,
        )
        db.add(decision_record)
        db.flush()
        db.add(
            AuditLog(
                user_id=agent.user.id,
                environment="protected",
                task_id=task.id,
                action_id=action.id,
                decision_id=decision_record.id,
                event_type="SECURITY_DECISION",
                actor=f"mcp:{agent.client.id}",
                resource_type=evaluation.resource_type,
                resource_id=evaluation.resource_id,
                decision="DENY",
                risk_score=85,
                reason_codes=[reason],
                summary=expl,
                context_json={"tool": tool_name, "client_id": agent.client.id},
            )
        )
        action.execution_status = "BLOCKED"
        action.result_summary = expl
        db.flush()
        return task, action, decision_record, None, evaluation

    # Check for an existing, unexpired, argument-bound human approval on this task
    args_hash = canonical_arguments_hash(arguments)
    now = utcnow()
    prior_approval = (
        db.query(SecurityDecision)
        .filter(
            SecurityDecision.task_id == task.id,
            SecurityDecision.user_id == agent.user.id,
            SecurityDecision.arguments_hash == args_hash,
            SecurityDecision.decision.in_(("REQUIRE_APPROVAL", "REQUIRE_SCOPE_AMENDMENT")),
            SecurityDecision.approved_at.is_not(None),
        )
        .order_by(SecurityDecision.approved_at.desc())
        .first()
    )
    is_human_approved = bool(
        prior_approval is not None
        and (prior_approval.approval_expires_at is None or prior_approval.approval_expires_at > now)
    )

    # Principal & role are ALWAYS derived from authenticated agent binding, never client payload
    req = ActionRequest(
        action_id=action.id,
        task_id=task.id,
        step_id=None,
        agent_id=f"mcp:{agent.client.id}",
        principal_id=agent.user.id,
        principal_role=agent.effective_profile.role_id,
        environment="protected",
        tool_name=tool_name,
        operation=operation,
        arguments=arguments,
        intent_contract=contract,
        contract_amendments=task.contract_amendments_json or [],
        is_contained=task.is_contained,
    )
    decision_record, token, evaluation = PactGateway.authorize(
        db,
        user=agent.user,
        task=task,
        request=req,
        human_approved=is_human_approved,
    )
    if evaluation.decision != "ALLOW":
        action.execution_status = "BLOCKED" if evaluation.decision == "DENY" else evaluation.decision
        action.result_summary = evaluation.explanation
        db.flush()
    return task, action, decision_record, token, evaluation
