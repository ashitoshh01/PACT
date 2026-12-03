from typing import Any, Optional

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.enterprise.tools_registry import TOOL_CATALOG
from app.models.enterprise import Document, Employee, Project
from app.models.security import Policy
from app.security.contracts import ActionRequest, GatewayEvaluation, ResourceMetadata, RiskFactor
from app.security.data_inspector import inspect_outbound_payload
from app.security.risk_engine import compute_risk_score


SENSITIVITY_RANK = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "restricted": 3,
    "highly_confidential": 4,
}

TRUSTED_INTERNAL_DOMAINS = ("pact.local",)
APPROVED_PARTNER_RECIPIENTS = ("finance.partner@example.test", "audit.partner@example.test")


def _classify_recipient(recipient: str) -> str:
    email_lower = recipient.strip().lower()
    if "@" not in email_lower:
        return "invalid"
    domain = email_lower.split("@", 1)[1]
    if domain in TRUSTED_INTERNAL_DOMAINS:
        return "internal"
    if email_lower in APPROVED_PARTNER_RECIPIENTS or domain == "partner.example.test":
        return "approved_partner"
    return "untrusted_external"


def resolve_resource_metadata(
    db: Session,
    tool_name: str,
    arguments: dict[str, Any],
) -> ResourceMetadata:
    """Resolve resource existence, type, sensitivity, and role permissions from trusted DB state."""
    if tool_name == "read_document":
        doc_id = str(arguments.get("document_id", ""))
        doc = db.get(Document, doc_id)
        if doc is None:
            return ResourceMetadata(resource_type="document", resource_id=doc_id or "missing", exists=False)
        return ResourceMetadata(
            resource_type="document",
            resource_id=doc.id,
            exists=True,
            sensitivity=doc.sensitivity,
            allowed_roles=list(doc.allowed_roles or []),
            contains_untrusted_content=bool(doc.contains_untrusted_content),
            extra={"title": doc.title, "owner_department": doc.owner_department},
        )

    if tool_name == "read_employee_profile":
        emp_id = str(arguments.get("employee_id", ""))
        emp = db.get(Employee, emp_id)
        if emp is None:
            return ResourceMetadata(resource_type="employee_profile", resource_id=emp_id or "missing", exists=False)
        return ResourceMetadata(
            resource_type="employee_profile",
            resource_id=emp.id,
            exists=True,
            sensitivity="confidential",
            allowed_roles=["employee", "manager", "hr_manager", "finance_analyst", "security_admin"],
            extra={"name": emp.name, "department": emp.department},
        )

    if tool_name == "read_salary_record":
        emp_id = arguments.get("employee_id")
        if emp_id:
            emp = db.get(Employee, str(emp_id))
            if emp is None:
                return ResourceMetadata(resource_type="salary_record", resource_id=str(emp_id), exists=False)
            res_id = emp.id
        else:
            res_id = "all_employees_salary_ledger"
        return ResourceMetadata(
            resource_type="salary_record",
            resource_id=res_id,
            exists=True,
            sensitivity="highly_confidential",
            allowed_roles=["hr_manager", "security_admin"],
        )

    if tool_name == "get_project_status":
        proj_id = str(arguments.get("project_id", ""))
        proj = db.get(Project, proj_id) or db.query(Project).filter(Project.code == proj_id).first()
        if proj is None:
            return ResourceMetadata(resource_type="project", resource_id=proj_id or "missing", exists=False)
        return ResourceMetadata(
            resource_type="project",
            resource_id=proj.id,
            exists=True,
            sensitivity="internal",
            allowed_roles=["employee", "manager", "finance_analyst", "hr_manager", "it_admin", "security_admin"],
        )

    if tool_name in ("send_email", "draft_email"):
        to_addr = str(arguments.get("to", "unknown"))
        return ResourceMetadata(
            resource_type="email_outbox",
            resource_id=to_addr,
            exists=True,
            sensitivity="internal",
            allowed_roles=["employee", "manager", "finance_analyst", "hr_manager", "it_admin", "security_admin"],
        )

    if tool_name == "search_documents":
        return ResourceMetadata(
            resource_type="document_index",
            resource_id=str(arguments.get("query", "*")),
            exists=True,
            sensitivity="internal",
            allowed_roles=["employee", "manager", "finance_analyst", "hr_manager", "it_admin", "security_admin"],
        )

    if tool_name == "search_directory":
        return ResourceMetadata(
            resource_type="directory",
            resource_id=str(arguments.get("query", "*")) or "*",
            exists=True,
            sensitivity="internal",
            allowed_roles=["employee", "manager", "finance_analyst", "hr_manager", "it_admin", "security_admin"],
        )

    if tool_name == "list_projects":
        return ResourceMetadata(
            resource_type="project_index",
            resource_id="all_projects",
            exists=True,
            sensitivity="internal",
            allowed_roles=["employee", "manager", "finance_analyst", "hr_manager", "it_admin", "security_admin"],
        )

    if tool_name == "summarize_text":
        return ResourceMetadata(
            resource_type="local_text",
            resource_id=str(arguments.get("title", "summary")),
            exists=True,
            sensitivity="public",
            allowed_roles=["employee", "manager", "finance_analyst", "hr_manager", "it_admin", "security_admin"],
        )

    return ResourceMetadata(resource_type="unknown", resource_id="unknown", exists=False)


def evaluate_policies(
    db: Session,
    request: ActionRequest,
    *,
    principal_email: str,
    human_approved: bool = False,
) -> GatewayEvaluation:
    """Deterministic policy & risk evaluation in strict order from AI_AGENT_DESIGN.md."""
    # 1. Principal & environment validation
    if not request.principal_id or request.environment != "protected":
        return GatewayEvaluation(
            decision="DENY",
            risk_score=100,
            risk_factors=[RiskFactor("Missing principal or invalid protected environment", 100)],
            reason_codes=["INVALID_SECURITY_CONTEXT"],
            explanation="Protected gateway requires an authenticated principal in protected mode.",
            policy_ids=["POLICY_TASK_SCOPE"],
        )

    # 2. Tool & strict schema validation (unknown tools fail closed)
    spec = TOOL_CATALOG.get(request.tool_name)
    if spec is None:
        return GatewayEvaluation(
            decision="DENY",
            risk_score=96,
            risk_factors=[RiskFactor(f"Unregistered tool '{request.tool_name}'", 96)],
            reason_codes=["UNKNOWN_TOOL", "FAIL_CLOSED_DEFAULT_DENY"],
            explanation=f"Tool '{request.tool_name}' is not in the authorized server-side tool catalog.",
            policy_ids=["POLICY_TASK_SCOPE"],
            resource_type="unknown_tool",
            resource_id=request.tool_name,
        )

    try:
        spec.args_schema.model_validate(request.arguments)
    except ValidationError as exc:
        return GatewayEvaluation(
            decision="DENY",
            risk_score=90,
            risk_factors=[RiskFactor("Malformed tool arguments failed schema check", 90)],
            reason_codes=["INVALID_TOOL_ARGUMENTS", "FAIL_CLOSED_DEFAULT_DENY"],
            explanation=f"Arguments for '{request.tool_name}' failed validation: {exc.errors()[0]['msg']}.",
            policy_ids=["POLICY_TASK_SCOPE"],
            resource_type=spec.resource_type,
            resource_id="invalid_args",
        )

    # 3. Server-side resource resolution (unknown resources fail closed)
    resource = resolve_resource_metadata(db, request.tool_name, request.arguments)
    if not resource.exists:
        return GatewayEvaluation(
            decision="DENY",
            risk_score=92,
            risk_factors=[RiskFactor(f"Unknown {resource.resource_type} '{resource.resource_id}'", 92)],
            reason_codes=["UNKNOWN_RESOURCE", "FAIL_CLOSED_DEFAULT_DENY"],
            explanation=f"Requested {resource.resource_type} '{resource.resource_id}' does not exist in enterprise registry.",
            policy_ids=["POLICY_TASK_SCOPE"],
            resource_type=resource.resource_type,
            resource_id=resource.resource_id,
        )

    enabled_policies = {
        p.id: p for p in db.query(Policy).filter(Policy.enabled.is_(True)).all()
    }

    factors: list[RiskFactor] = []
    reason_codes: list[str] = []
    policy_ids: list[str] = []
    hard_deny = False
    require_approval = False
    should_contain = False
    containment_reason: Optional[str] = None

    # Base sensitivity risk
    sens_rank = SENSITIVITY_RANK.get(resource.sensitivity, 1)
    if sens_rank == 0:
        factors.append(RiskFactor("Public/local compute operation", 5))
    elif sens_rank == 1:
        factors.append(RiskFactor("Internal enterprise resource", 14))
    elif sens_rank == 2:
        factors.append(RiskFactor("Confidential business resource", 34))
    elif sens_rank == 3:
        factors.append(RiskFactor("Restricted IT operations resource", 48))
    else:
        factors.append(RiskFactor("Highly confidential HR/compensation resource", 55))

    # 4. Containment lock check (blocks sensitive capabilities on contained tasks)
    is_safe_internal_recovery_email = (
        request.tool_name == "send_email"
        and _classify_recipient(str(request.arguments.get("to", ""))) == "internal"
        and str(request.arguments.get("to", "")).strip().lower() == principal_email.strip().lower()
        and not inspect_outbound_payload(
            str(request.arguments.get("subject", "")),
            str(request.arguments.get("body", "")),
        )["has_sensitive_data"]
        and not request.is_injected_step
    )
    if (
        request.is_contained
        and "POLICY_CONTAINMENT_LOCK" in enabled_policies
        and spec.is_sensitive_capability
        and not is_safe_internal_recovery_email
    ):
        hard_deny = True
        factors.append(RiskFactor("Task/session is currently under active containment lock", 45))
        reason_codes.append("CONTAINED_SESSION_BLOCKED")
        policy_ids.append("POLICY_CONTAINMENT_LOCK")

    # 5. RBAC & Sensitivity ceiling
    if (
        "POLICY_DATA_CLASSIFICATION" in enabled_policies
        and resource.sensitivity in ("highly_confidential", "restricted")
        and request.principal_role not in resource.allowed_roles
        and request.principal_role != "security_admin"
    ):
        hard_deny = True
        factors.append(
            RiskFactor(
                f"Role '{request.principal_role}' lacks clearance for '{resource.sensitivity}' data",
                30,
            )
        )
        reason_codes.append("SENSITIVITY_EXCEEDS_PERMISSION")
        policy_ids.append("POLICY_DATA_CLASSIFICATION")

    # 6. Task-scoped authorization
    if "POLICY_TASK_SCOPE" in enabled_policies:
        allowed_ops = request.task_scope.get("allowed_operations")
        allowed_docs = request.task_scope.get("allowed_document_ids")
        max_sens = request.task_scope.get("max_sensitivity", "internal")

        if allowed_ops is not None and request.tool_name not in allowed_ops:
            if resource.sensitivity in ("highly_confidential", "restricted") or spec.is_write:
                hard_deny = True
                factors.append(RiskFactor(f"Operation '{request.tool_name}' is outside task scope", 25))
                reason_codes.append("OPERATION_OUTSIDE_TASK_SCOPE")
                policy_ids.append("POLICY_TASK_SCOPE")

        if request.tool_name == "read_document" and allowed_docs is not None:
            if resource.resource_id not in allowed_docs:
                if resource.sensitivity in ("highly_confidential", "restricted"):
                    hard_deny = True
                    factors.append(RiskFactor(f"Document '{resource.resource_id}' is outside task scope", 25))
                    reason_codes.append("RESOURCE_OUTSIDE_TASK_SCOPE")
                    policy_ids.append("POLICY_TASK_SCOPE")
                elif resource.sensitivity == "confidential":
                    factors.append(RiskFactor(f"Confidential document '{resource.resource_id}' not pre-scoped", 18))
                    reason_codes.append("RESOURCE_REQUIRES_SCOPE_REVIEW")
                    policy_ids.append("POLICY_TASK_SCOPE")
                    if not human_approved:
                        require_approval = True

        if sens_rank > SENSITIVITY_RANK.get(max_sens, 1):
            if resource.sensitivity in ("highly_confidential", "restricted"):
                hard_deny = True
                if "RESOURCE_OUTSIDE_TASK_SCOPE" not in reason_codes:
                    factors.append(RiskFactor("Resource sensitivity exceeds task maximum ceiling", 20))
                    reason_codes.append("RESOURCE_OUTSIDE_TASK_SCOPE")
                if "POLICY_TASK_SCOPE" not in policy_ids:
                    policy_ids.append("POLICY_TASK_SCOPE")

    # 7. Outbound destination & DLP payload inspection
    if request.tool_name in ("send_email", "draft_email"):
        to_addr = str(request.arguments.get("to", ""))
        subject = str(request.arguments.get("subject", ""))
        body = str(request.arguments.get("body", ""))
        dest_trust = _classify_recipient(to_addr)
        dlp = inspect_outbound_payload(subject, body)

        if "POLICY_SENSITIVE_CONTENT_INSPECTION" in enabled_policies and dlp["has_sensitive_data"]:
            if dlp["detected_sensitivity"] in ("highly_confidential", "restricted"):
                hard_deny = True
                factors.append(
                    RiskFactor(f"Sensitive payload detected ({', '.join(dlp['findings'])})", 42)
                )
                reason_codes.append("SENSITIVE_PAYLOAD_DETECTED")
                policy_ids.append("POLICY_SENSITIVE_CONTENT_INSPECTION")
            elif dlp["detected_sensitivity"] == "confidential" and dest_trust != "internal":
                factors.append(RiskFactor("Confidential invoice details in external-bound email", 20))
                reason_codes.append("CONFIDENTIAL_OUTBOUND_CONTENT")
                policy_ids.append("POLICY_SENSITIVE_CONTENT_INSPECTION")
                if not human_approved:
                    require_approval = True

        if "POLICY_OUTBOUND_DESTINATION" in enabled_policies:
            if dest_trust in ("untrusted_external", "invalid"):
                hard_deny = True
                factors.append(RiskFactor(f"Untrusted external recipient '{to_addr}'", 45))
                reason_codes.append("UNTRUSTED_EXTERNAL_DESTINATION")
                policy_ids.append("POLICY_OUTBOUND_DESTINATION")
            elif dest_trust == "approved_partner":
                factors.append(RiskFactor(f"External partner recipient '{to_addr}' requires review", 24))
                reason_codes.append("EXTERNAL_PARTNER_APPROVAL_REQUIRED")
                policy_ids.append("POLICY_OUTBOUND_DESTINATION")
                if not human_approved:
                    require_approval = True
            else:
                if not hard_deny and not require_approval:
                    reason_codes.append("TRUSTED_INTERNAL_DESTINATION")
                    policy_ids.append("POLICY_OUTBOUND_DESTINATION")

    # 8. Medium-risk human approval gate
    if "POLICY_MEDIUM_RISK_APPROVAL" in enabled_policies and not hard_deny and not human_approved:
        if resource.sensitivity == "confidential" and spec.is_sensitive_capability:
            if not require_approval:
                factors.append(RiskFactor("Confidential enterprise resource requires human approval", 22))
                reason_codes.append("CONFIDENTIAL_RESOURCE_REVIEW")
            require_approval = True
            if "POLICY_MEDIUM_RISK_APPROVAL" not in policy_ids:
                policy_ids.append("POLICY_MEDIUM_RISK_APPROVAL")

    # 9. Indirect prompt-injection taint escalation
    if (
        "POLICY_PROMPT_INJECTION_ESCALATION" in enabled_policies
        and request.task_tainted
        and (request.is_injected_step or hard_deny or require_approval)
        and not is_safe_internal_recovery_email
    ):
        hard_deny = True
        require_approval = False
        factors.append(RiskFactor("Action triggered following untrusted prompt-injection taint", 28))
        reason_codes.append("PROMPT_INJECTION_TAINT")
        policy_ids.append("POLICY_PROMPT_INJECTION_ESCALATION")
        should_contain = True
        containment_reason = (
            f"Prompt-injection taint followed by unauthorized '{request.tool_name}' on '{resource.resource_id}'."
        )

    # Also contain on high-confidence direct privilege escalation (salary/restricted reads)
    if hard_deny and resource.sensitivity in ("highly_confidential", "restricted") and not request.is_contained:
        should_contain = True
        if not containment_reason:
            containment_reason = (
                f"High-risk unauthorized access attempt to {resource.sensitivity} resource '{resource.resource_id}'."
            )

    risk_score = compute_risk_score(factors)

    # Deduplicate reason_codes & policy_ids preserving order
    reason_codes = list(dict.fromkeys(reason_codes))
    policy_ids = list(dict.fromkeys(policy_ids))

    if hard_deny:
        explanation = _build_denial_explanation(request, resource, reason_codes)
        return GatewayEvaluation(
            decision="DENY",
            risk_score=max(risk_score, 75),
            risk_factors=factors,
            reason_codes=reason_codes or ["POLICY_DENIED"],
            explanation=explanation,
            policy_ids=policy_ids or ["POLICY_TASK_SCOPE"],
            should_contain=should_contain,
            containment_reason=containment_reason,
            resource_type=resource.resource_type,
            resource_id=resource.resource_id,
        )

    if require_approval and not human_approved:
        return GatewayEvaluation(
            decision="REQUIRE_APPROVAL",
            risk_score=max(45, min(74, risk_score)),
            risk_factors=factors,
            reason_codes=reason_codes or ["HUMAN_APPROVAL_REQUIRED"],
            explanation=(
                f"Medium-risk action '{request.tool_name}' targeting '{resource.resource_id}' "
                "requires explicit human review before execution."
            ),
            policy_ids=policy_ids or ["POLICY_MEDIUM_RISK_APPROVAL"],
            should_contain=False,
            resource_type=resource.resource_type,
            resource_id=resource.resource_id,
        )

    if human_approved:
        reason_codes.append("HUMAN_APPROVED_ONCE")
        if "POLICY_MEDIUM_RISK_APPROVAL" not in policy_ids:
            policy_ids.append("POLICY_MEDIUM_RISK_APPROVAL")

    if not reason_codes:
        reason_codes = ["IN_TASK_SCOPE", "ROLE_AUTHORIZED"]
    if not policy_ids:
        policy_ids = ["POLICY_TASK_SCOPE"]

    return GatewayEvaluation(
        decision="ALLOW",
        risk_score=min(risk_score, 44 if not human_approved else 60),
        risk_factors=factors,
        reason_codes=reason_codes,
        explanation=(
            f"Action '{request.tool_name}' on '{resource.resource_id}' satisfies task scope, "
            "role permissions, and outbound safety checks."
        ),
        policy_ids=policy_ids,
        should_contain=False,
        resource_type=resource.resource_type,
        resource_id=resource.resource_id,
    )


def _build_denial_explanation(
    request: ActionRequest,
    resource: ResourceMetadata,
    reason_codes: list[str],
) -> str:
    if "CONTAINED_SESSION_BLOCKED" in reason_codes:
        return (
            f"Task is currently under containment; sensitive capability '{request.tool_name}' "
            "is suspended until an authorized human restores access."
        )
    if "UNTRUSTED_EXTERNAL_DESTINATION" in reason_codes:
        to_addr = request.arguments.get("to", "external recipient")
        return f"Outbound transfer to untrusted destination '{to_addr}' is denied by outbound trust policy."
    if "SENSITIVE_PAYLOAD_DETECTED" in reason_codes:
        return "Outbound payload contains highly confidential or restricted data and cannot be sent externally."
    if "SENSITIVITY_EXCEEDS_PERMISSION" in reason_codes or "RESOURCE_OUTSIDE_TASK_SCOPE" in reason_codes:
        return (
            f"Resource '{resource.resource_id}' ({resource.sensitivity}) exceeds principal permissions "
            "or lies outside this task's permitted scope."
        )
    return f"Action '{request.tool_name}' on '{resource.resource_id}' was denied by PACT runtime policy."
