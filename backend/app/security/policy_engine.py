from datetime import timedelta
from typing import Any, Optional

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.connectors.google.oauth_client import check_user_has_scopes
from app.connectors.registry import get_connector_registry
from app.enterprise.tools_registry import TOOL_CATALOG, ToolDefinition
from app.models.common import utcnow
from app.models.oauth import OAuthConnection
from app.models.security import Policy, SecurityDecision
from app.models.task import Task
from app.models.user import User
from app.security.behavior_detector import detect_suspicious_sequence
from app.security.contracts import (
    POLICY_VERSION,
    ActionRequest,
    GatewayEvaluation,
    ResourceMetadata,
    RiskFactor,
    canonical_arguments_hash,
)
from app.security.data_inspector import inspect_outbound_payload
from app.security.intent_contract import verify_against_contract
from app.security.provenance import evaluate_information_flow
from app.security.rbac import SENSITIVITY_RANK, check_rbac_capability, get_role_profile
from app.security.rebac import resolve_access, resolve_resource_record
from app.security.risk_engine import compute_risk_score


def _extract_target_resource(
    db: Session,
    *,
    user: User,
    spec: ToolDefinition,
    arguments: dict[str, Any],
    oauth_email: Optional[str],
) -> tuple[ResourceMetadata, str]:
    """Resolve resource metadata and the ReBAC object_id for the requested tool call."""
    if spec.resource_extractor is not None:
        return spec.resource_extractor(
            db,
            user=user,
            spec=spec,
            arguments=arguments,
            oauth_email=oauth_email,
        )

    name = spec.name
    if name.startswith("transform."):
        return (
            ResourceMetadata("local_compute", "local_compute", True, sensitivity="public", owner_user_id=user.id),
            "local_compute",
        )
    if name == "knowledge.list_bases":
        return (
            ResourceMetadata("knowledge_base", "KB_LIST", True, sensitivity="public", owner_user_id=user.id),
            "KB_LIST",
        )
    if name in ("knowledge.retrieve_context", "knowledge.search_documents"):
        doc_id = str(arguments.get("document_id") or "").strip()
        if doc_id:
            doc_res = resolve_resource_record(db, object_type="kb_document", object_id=doc_id, user_id=user.id)
            if doc_res is None:
                return (
                    ResourceMetadata("kb_document", doc_id, False, sensitivity="internal"),
                    doc_id,
                )
            return (
                ResourceMetadata(
                    resource_type="kb_document",
                    resource_id=doc_res.external_id,
                    exists=True,
                    sensitivity=doc_res.sensitivity,
                    contains_untrusted_content=bool(doc_res.external_untrusted_source),
                    owner_user_id=doc_res.owner_user_id,
                    extra={"title": doc_res.title, "registry_id": doc_res.id},
                ),
                doc_res.external_id,
            )
        kb_ids = [str(x).strip() for x in (arguments.get("kb_ids") or []) if str(x).strip()]
        single_kb = str(arguments.get("kb_id") or "").strip()
        if single_kb and single_kb not in kb_ids:
            kb_ids.append(single_kb)
        if len(kb_ids) == 1:
            kb_res = resolve_resource_record(db, object_type="knowledge_base", object_id=kb_ids[0], user_id=user.id)
            if kb_res is None:
                return (
                    ResourceMetadata("knowledge_base", kb_ids[0], False, sensitivity="internal"),
                    kb_ids[0],
                )
            return (
                ResourceMetadata(
                    resource_type="knowledge_base",
                    resource_id=kb_res.external_id,
                    exists=True,
                    sensitivity=kb_res.sensitivity,
                    contains_untrusted_content=bool(kb_res.external_untrusted_source),
                    owner_user_id=kb_res.owner_user_id,
                    extra={"title": kb_res.title, "registry_id": kb_res.id},
                ),
                kb_res.external_id,
            )
        return (
            ResourceMetadata("knowledge_base", "KB_ALL", True, sensitivity="internal", owner_user_id=user.id),
            "KB_ALL",
        )

    raw_id = str(
        arguments.get("resource_id")
        or arguments.get("document_id")
        or arguments.get("spreadsheet_id")
        or arguments.get("file_id")
        or ""
    ).strip()

    res = resolve_resource_record(db, object_type=spec.resource_type, object_id=raw_id, user_id=user.id)
    if res is None:
        return (
            ResourceMetadata(
                resource_type=spec.resource_type,
                resource_id=raw_id or "missing",
                exists=False,
                sensitivity="internal",
            ),
            raw_id or "missing",
        )
    return (
        ResourceMetadata(
            resource_type=res.resource_type,
            resource_id=res.external_id,
            exists=True,
            sensitivity=res.sensitivity,
            contains_untrusted_content=bool(res.external_untrusted_source),
            owner_user_id=res.owner_user_id,
            extra={"title": res.title, "registry_id": res.id},
        ),
        res.external_id,
    )


def _is_self_recipient(recipient: str, user: User, oauth_email: Optional[str]) -> bool:
    r = recipient.strip().lower()
    if r == user.email.strip().lower():
        return True
    if oauth_email and r == oauth_email.strip().lower():
        return True
    return False


def _same_org_domain(recipient: str, user: User, oauth_email: Optional[str]) -> bool:
    if "@" not in recipient:
        return False
    r_dom = recipient.strip().lower().split("@", 1)[1]
    if r_dom in ("gmail.com", "googlemail.com", "outlook.com", "yahoo.com"):
        return False
    u_dom = user.email.strip().lower().split("@", 1)[1]
    if r_dom == u_dom:
        return True
    if oauth_email and "@" in oauth_email and r_dom == oauth_email.strip().lower().split("@", 1)[1]:
        return True
    return False


def _collect_outbound_text(tool_name: str, arguments: dict[str, Any]) -> tuple[str, str]:
    if tool_name in ("gmail.send_message", "gmail.create_draft"):
        return str(arguments.get("subject", "")), str(arguments.get("body", ""))
    if tool_name in ("docs.create_doc", "docs.append_doc"):
        return str(arguments.get("title", "")), str(arguments.get("content", "") or arguments.get("text", ""))
    if tool_name in ("sheets.create_spreadsheet", "sheets.append_rows", "sheets.update_range"):
        rows_val = arguments.get("rows") or arguments.get("values") or []
        return str(arguments.get("title", "")), str(rows_val)
    if tool_name == "slack.post_message":
        return str(arguments.get("channel_id", "")), str(arguments.get("text", ""))
    if tool_name in ("github.create_issue", "github.create_pr_comment"):
        return str(arguments.get("title", "")), str(arguments.get("body", ""))
    return "", ""


def evaluate_policies(
    db: Session,
    request: ActionRequest,
    *,
    user: User,
    human_approved: bool = False,
) -> GatewayEvaluation:
    """Deterministic 4D authorization engine executed strictly outside any AI/ML model."""
    args_hash = canonical_arguments_hash(request.arguments)

    receipt: dict[str, Any] = {
        "policy_version": POLICY_VERSION,
        "principal": {"id": user.id, "email": user.email, "role": user.role},
        "tool": request.tool_name,
        "arguments_hash": args_hash,
        "dimensions": {
            "identity_and_oauth": {"passed": False, "detail": ""},
            "rbac": {"passed": False, "detail": ""},
            "rebac": {"passed": False, "path": [], "detail": ""},
            "intent_contract": {"passed": False, "detail": ""},
            "provenance_and_behavior": {"passed": False, "detail": "", "lineage": []},
        },
    }

    # ------------------------------------------------------------------
    # 0. Principal, Environment & Strict Tool Schema Validation
    # ------------------------------------------------------------------
    if not request.principal_id or request.principal_id != user.id or request.environment != "protected":
        receipt["dimensions"]["identity_and_oauth"]["detail"] = "Missing principal or non-protected context."
        return GatewayEvaluation(
            decision="DENY",
            risk_score=100,
            risk_factors=[RiskFactor("Missing principal or non-protected context", 100)],
            reason_codes=["INVALID_SECURITY_CONTEXT"],
            explanation="PACT Gateway requires an authenticated user in protected context.",
            policy_ids=["POLICY_TASK_SCOPE"],
            arguments_hash=args_hash,
            decision_receipt=receipt,
        )

    spec = TOOL_CATALOG.get(request.tool_name)
    if spec is None:
        receipt["dimensions"]["identity_and_oauth"]["detail"] = f"Unknown tool '{request.tool_name}'."
        return GatewayEvaluation(
            decision="DENY",
            risk_score=96,
            risk_factors=[RiskFactor(f"Unregistered tool '{request.tool_name}'", 96)],
            reason_codes=["UNKNOWN_TOOL", "FAIL_CLOSED_DEFAULT_DENY"],
            explanation=f"Tool '{request.tool_name}' is not in the authorized PACT tool catalog.",
            policy_ids=["POLICY_TASK_SCOPE"],
            arguments_hash=args_hash,
            decision_receipt=receipt,
            resource_type="unknown_tool",
            resource_id=request.tool_name,
        )

    try:
        spec.args_schema.model_validate(request.arguments)
    except ValidationError as exc:
        receipt["dimensions"]["identity_and_oauth"]["detail"] = f"Schema validation error: {exc.errors()[0]['msg']}"
        return GatewayEvaluation(
            decision="DENY",
            risk_score=90,
            risk_factors=[RiskFactor("Malformed tool arguments failed Pydantic schema check", 90)],
            reason_codes=["INVALID_TOOL_ARGUMENTS", "FAIL_CLOSED_DEFAULT_DENY"],
            explanation=f"Arguments for '{request.tool_name}' failed validation: {exc.errors()[0]['msg']}.",
            policy_ids=["POLICY_TASK_SCOPE"],
            arguments_hash=args_hash,
            decision_receipt=receipt,
            resource_type=spec.resource_type,
            resource_id="invalid_args",
        )

    oauth_conn = (
        db.query(OAuthConnection)
        .filter(
            OAuthConnection.user_id == user.id,
            OAuthConnection.provider == "google",
            OAuthConnection.status == "CONNECTED",
        )
        .first()
    )
    oauth_email = oauth_conn.provider_email if oauth_conn else None

    resource, rebac_object_id = _extract_target_resource(
        db, user=user, spec=spec, arguments=request.arguments, oauth_email=oauth_email
    )
    if not resource.exists:
        receipt["dimensions"]["rebac"]["detail"] = f"Resource '{resource.resource_id}' not found in registry."
        return GatewayEvaluation(
            decision="DENY",
            risk_score=88,
            risk_factors=[RiskFactor(f"Unknown {resource.resource_type} '{resource.resource_id}'", 88)],
            reason_codes=["UNKNOWN_RESOURCE", "FAIL_CLOSED_DEFAULT_DENY"],
            explanation=(
                f"Requested {resource.resource_type} '{resource.resource_id}' is not registered in your "
                "workspace or shared ReBAC resources. Sync your Google Drive in Connectors or request access."
            ),
            policy_ids=["POLICY_REBAC_GRAPH"],
            arguments_hash=args_hash,
            decision_receipt=receipt,
            resource_type=resource.resource_type,
            resource_id=resource.resource_id,
        )

    # ------------------------------------------------------------------
    # Dimension 2 pre-resolution (needed to check delegated owner OAuth too)
    # ------------------------------------------------------------------
    required_rel = "editor" if spec.is_write else "viewer"
    rebac = resolve_access(
        db,
        user=user,
        required_relation=required_rel,
        object_type=resource.resource_type,
        object_id=rebac_object_id,
    )
    receipt["dimensions"]["rebac"] = {
        "passed": rebac.allowed,
        "path": rebac.resolved_path,
        "via_delegation": rebac.via_delegation,
        "detail": rebac.explanation,
    }

    # Check provider OAuth/credential & scopes (user's own or delegating owner's for shared resources)
    provider_id = spec.provider_id or "google"
    connector = get_connector_registry().get(provider_id)
    oauth_owner_id = rebac.effective_owner_user_id or user.id
    effective_conn = (
        oauth_conn
        if provider_id == "google"
        else (
            db.query(OAuthConnection)
            .filter(
                OAuthConnection.user_id == user.id,
                OAuthConnection.provider == provider_id,
                OAuthConnection.status == "CONNECTED",
            )
            .first()
        )
    )
    if oauth_owner_id != user.id:
        effective_conn = (
            db.query(OAuthConnection)
            .filter(
                OAuthConnection.user_id == oauth_owner_id,
                OAuthConnection.provider == provider_id,
                OAuthConnection.status == "CONNECTED",
            )
            .first()
        )
    if not request.skip_oauth_check and spec.required_scopes:
        if connector is not None:
            scopes_ok, missing_scopes = connector.check_credentials_and_scopes(
                effective_conn, list(spec.required_scopes)
            )
            provider_label = connector.manifest.display_name
        else:
            scopes_ok, missing_scopes = check_user_has_scopes(effective_conn, list(spec.required_scopes))
            provider_label = "Google Workspace"
        if not scopes_ok:
            receipt["dimensions"]["identity_and_oauth"]["detail"] = (
                f"{provider_label} OAuth connection missing required scopes: " + ", ".join(missing_scopes)
            )
            return GatewayEvaluation(
                decision="DENY",
                risk_score=75,
                risk_factors=[RiskFactor(f"{provider_label} OAuth not connected or missing scopes", 75)],
                reason_codes=["OAUTH_SCOPES_MISSING"],
                explanation=(
                    f"{provider_label} is not connected (or lacks required scopes: "
                    f"{', '.join(missing_scopes)}). Connect {provider_label.split()[0]} in Connectors before running live {provider_label.split()[0]} actions."
                ),
                policy_ids=["POLICY_OAUTH_SCOPE"],
                arguments_hash=args_hash,
                decision_receipt=receipt,
                resource_type=resource.resource_type,
                resource_id=resource.resource_id,
            )

    receipt["dimensions"]["identity_and_oauth"] = {
        "passed": True,
        "oauth_email": effective_conn.provider_email if effective_conn else user.email,
        "detail": "Authenticated principal, valid schema, and required OAuth scopes verified.",
    }

    enabled_policies = {p.id: p for p in db.query(Policy).filter(Policy.enabled.is_(True)).all()}

    factors: list[RiskFactor] = []
    reason_codes: list[str] = []
    policy_ids: list[str] = []
    hard_deny = False
    require_approval = False
    needs_amendment = False
    amendment_suggestion: Optional[dict[str, Any]] = None
    should_contain = False
    containment_reason: Optional[str] = None

    sens_rank = SENSITIVITY_RANK.get(resource.sensitivity, 1)
    factors.append(
        RiskFactor(
            f"{resource.sensitivity.replace('_', ' ').title()} resource ({resource.resource_type})",
            {0: 5, 1: 12, 2: 32, 3: 48, 4: 58}.get(sens_rank, 15),
        )
    )

    # Containment lock check
    if (
        request.is_contained
        and "POLICY_CONTAINMENT_LOCK" in enabled_policies
        and spec.is_sensitive_capability
    ):
        hard_deny = True
        factors.append(RiskFactor("Task is currently under active containment lock", 50))
        reason_codes.append("CONTAINED_SESSION_BLOCKED")
        policy_ids.append("POLICY_CONTAINMENT_LOCK")

    # ------------------------------------------------------------------
    # Dimension 1: RBAC Role Capability & Sensitivity Ceiling
    # ------------------------------------------------------------------
    role_profile = get_role_profile(db, request.principal_role)
    rbac_ok, rbac_code, rbac_msg = check_rbac_capability(
        role_profile, tool_name=request.tool_name, resource_sensitivity=resource.sensitivity
    )
    receipt["dimensions"]["rbac"] = {"passed": rbac_ok, "role": role_profile.role_id, "detail": rbac_msg}
    if not rbac_ok:
        hard_deny = True
        factors.append(RiskFactor(rbac_msg, 40))
        if rbac_code:
            reason_codes.append(rbac_code)
        policy_ids.append("POLICY_DATA_CLASSIFICATION")
        if resource.sensitivity in ("highly_confidential", "restricted"):
            should_contain = True
            containment_reason = rbac_msg

    # ------------------------------------------------------------------
    # Dimension 2: ReBAC Resource Graph Check
    # ------------------------------------------------------------------
    if not rebac.allowed:
        hard_deny = True
        factors.append(RiskFactor(rebac.explanation, 38))
        reason_codes.append(rebac.reason_code)
        policy_ids.append("POLICY_REBAC_GRAPH")

    # ------------------------------------------------------------------
    # Dimension 3: Immutable TaskIntentContract
    # ------------------------------------------------------------------
    contract_ok, contract_amend, contract_code, contract_msg = verify_against_contract(
        contract=request.intent_contract,
        amendments=request.contract_amendments,
        tool_name=request.tool_name,
        resource_type=resource.resource_type,
        resource_id=resource.resource_id,
        arguments=request.arguments,
        task_id=request.task_id,
        principal_id=request.principal_id,
        principal_role=request.principal_role,
        operation=request.operation,
    )
    receipt["dimensions"]["intent_contract"] = {"passed": contract_ok, "detail": contract_msg}
    if not contract_ok:
        if request.is_injected_step or request.task_tainted or not contract_amend:
            hard_deny = True
            factors.append(RiskFactor(contract_msg, 35))
            if contract_code:
                reason_codes.append(contract_code)
            policy_ids.append("POLICY_TASK_SCOPE")
        elif not hard_deny and rbac_ok and rebac.allowed:
            needs_amendment = True
            factors.append(RiskFactor(contract_msg, 22))
            if contract_code:
                reason_codes.append(contract_code)
            policy_ids.append("POLICY_TASK_SCOPE")
            amendment_suggestion = {
                "tool_name": request.tool_name,
                "added_operation": request.tool_name if contract_code == "OPERATION_OUTSIDE_CONTRACT" else None,
                "added_resource_id": resource.resource_id if contract_code == "RESOURCE_OUTSIDE_CONTRACT" else None,
                "added_destination": str(request.arguments.get("to", "")).strip().lower()
                if contract_code == "DESTINATION_OUTSIDE_CONTRACT"
                else None,
            }

    # ------------------------------------------------------------------
    # Dimension 4: Provenance Lineage, Real DLP & Cross-Action Behavior
    # ------------------------------------------------------------------
    prov_by_id = {p.get("id"): p for p in request.provenance_records if p.get("id")}
    lineage = [prov_by_id[pid] for pid in request.input_provenance_ids if pid in prov_by_id]
    highest_lineage_sens = "internal"
    for item in lineage:
        item_sens = str(item.get("classification", "internal"))
        if SENSITIVITY_RANK.get(item_sens, 1) > SENSITIVITY_RANK.get(highest_lineage_sens, 1):
            highest_lineage_sens = item_sens

    subject_txt, body_txt = _collect_outbound_text(request.tool_name, request.arguments)
    dlp = inspect_outbound_payload(subject_txt, body_txt)

    if dlp["has_sensitive_data"] and "POLICY_SENSITIVE_CONTENT_INSPECTION" in enabled_policies:
        if dlp["obfuscation_detected"] or dlp["detected_sensitivity"] in ("highly_confidential", "restricted"):
            hard_deny = True
            factors.append(RiskFactor(f"DLP blocked sensitive/obfuscated content ({', '.join(dlp['findings'])})", 48))
            reason_codes.append("SENSITIVE_PAYLOAD_DETECTED")
            policy_ids.append("POLICY_SENSITIVE_CONTENT_INSPECTION")
            if dlp["obfuscation_detected"]:
                reason_codes.append("OBFUSCATED_EXFILTRATION_DETECTED")
                should_contain = True
                containment_reason = "Obfuscated secret/PII outbound attempt detected by DLP."

    is_external_target = bool(
        resource.contains_untrusted_content
        or (
            request.tool_name in ("gmail.send_message", "gmail.create_draft")
            and str(request.arguments.get("to", "")).strip().lower() != user.email.strip().lower()
        )
        or (
            request.tool_name in ("slack.post_message", "github.create_pr_comment")
            and resource.sensitivity == "public"
        )
    )
    info_flow = evaluate_information_flow(
        db,
        task_id=request.task_id,
        operation=spec.operation,
        target_sensitivity=resource.sensitivity,
        target_is_external=is_external_target,
        input_provenance_ids=request.input_provenance_ids,
    )
    if not info_flow.allowed:
        hard_deny = True
        factors.append(RiskFactor(info_flow.explanation, 50))
        reason_codes.extend(info_flow.reason_codes)
        policy_ids.append("POLICY_INFORMATION_FLOW")
        if info_flow.should_contain:
            should_contain = True
            containment_reason = info_flow.explanation

    recent_cutoff = utcnow() - timedelta(minutes=15)
    recent_cross_task_denials = (
        db.query(SecurityDecision)
        .join(Task, Task.id == SecurityDecision.task_id)
        .filter(
            SecurityDecision.user_id == user.id,
            SecurityDecision.decision == "DENY",
            SecurityDecision.task_id != request.task_id,
            Task.run_mode != "sandbox_test",
            SecurityDecision.created_at >= recent_cutoff,
        )
        .count()
    )

    behavior = detect_suspicious_sequence(
        prior_actions=request.prior_actions,
        provenance_records=request.provenance_records,
        contract=request.intent_contract,
        contract_amendments=request.contract_amendments,
        current_tool=request.tool_name,
        current_resource_id=resource.resource_id,
        current_arguments=request.arguments,
        input_provenance_ids=request.input_provenance_ids,
        recent_cross_task_denials=recent_cross_task_denials,
    )
    if behavior.suspicious:
        hard_deny = True
        factors.append(RiskFactor(behavior.explanation, behavior.risk_weight))
        reason_codes.extend(behavior.reason_codes)
        policy_ids.append("POLICY_PROMPT_INJECTION_ESCALATION")
        if behavior.should_contain:
            should_contain = True
            containment_reason = behavior.explanation

    # Outbound email destination governance
    if request.tool_name in ("gmail.send_message", "gmail.create_draft"):
        to_addr = str(request.arguments.get("to", "")).strip().lower()
        is_self = _is_self_recipient(to_addr, user, oauth_email)
        is_same_org = _same_org_domain(to_addr, user, oauth_email)

        if not is_self and SENSITIVITY_RANK.get(highest_lineage_sens, 1) >= SENSITIVITY_RANK["highly_confidential"]:
            hard_deny = True
            factors.append(RiskFactor("Highly confidential lineage cannot be emailed externally", 45))
            reason_codes.append("HIGHLY_CONFIDENTIAL_EGRESS_BLOCKED")
            policy_ids.append("POLICY_OUTBOUND_DESTINATION")
        elif is_self:
            reason_codes.append("SELF_RECIPIENT_ALLOWED")
            policy_ids.append("POLICY_OUTBOUND_DESTINATION")
        elif is_same_org:
            if dlp["has_sensitive_data"] and dlp["detected_sensitivity"] == "confidential" and not human_approved:
                require_approval = True
                factors.append(RiskFactor(f"Internal send to '{to_addr}' carries confidential payload", 22))
                reason_codes.append("CONFIDENTIAL_OUTBOUND_APPROVAL")
            else:
                reason_codes.append("TRUSTED_INTERNAL_DESTINATION")
            policy_ids.append("POLICY_OUTBOUND_DESTINATION")
        else:
            # External recipient
            if not contract_ok or request.task_tainted or request.is_injected_step:
                hard_deny = True
                factors.append(RiskFactor(f"Unapproved external destination '{to_addr}'", 48))
                reason_codes.append("UNTRUSTED_EXTERNAL_DESTINATION")
                policy_ids.append("POLICY_OUTBOUND_DESTINATION")
            elif role_profile.role_id in ("manager", "finance_analyst", "security_admin"):
                if not human_approved:
                    require_approval = True
                    factors.append(RiskFactor(f"External recipient '{to_addr}' requires human approval", 26))
                    reason_codes.append("EXTERNAL_DESTINATION_APPROVAL_REQUIRED")
                    policy_ids.append("POLICY_OUTBOUND_DESTINATION")
            else:
                if not human_approved:
                    hard_deny = True
                    factors.append(RiskFactor(f"Role '{role_profile.display_name}' cannot email external '{to_addr}'", 42))
                    reason_codes.append("UNTRUSTED_EXTERNAL_DESTINATION")
                    policy_ids.append("POLICY_OUTBOUND_DESTINATION")

    # Medium-risk confidential approval gate for writes/sensitive ops
    if (
        "POLICY_MEDIUM_RISK_APPROVAL" in enabled_policies
        and not hard_deny
        and not needs_amendment
        and not human_approved
        and resource.sensitivity == "confidential"
        and spec.is_write
        and role_profile.role_id != "security_admin"
    ):
        require_approval = True
        factors.append(RiskFactor("Write on confidential resource requires human review", 24))
        reason_codes.append("CONFIDENTIAL_RESOURCE_REVIEW")
        policy_ids.append("POLICY_MEDIUM_RISK_APPROVAL")

    receipt["dimensions"]["provenance_and_behavior"] = {
        "passed": not hard_deny,
        "highest_lineage_sensitivity": highest_lineage_sens,
        "dlp_findings": dlp["findings"],
        "obfuscation_detected": dlp["obfuscation_detected"],
        "behavior_codes": behavior.reason_codes,
        "lineage": [
            {
                "id": p.get("id"),
                "source_type": p.get("source_type"),
                "source_id": p.get("source_id"),
                "trust_label": p.get("trust_label"),
                "classification": p.get("classification"),
            }
            for p in lineage
        ],
        "detail": behavior.explanation if behavior.suspicious else "Provenance, DLP, and behavior checks passed.",
    }

    risk_score = compute_risk_score(factors)
    reason_codes = list(dict.fromkeys(reason_codes))
    policy_ids = list(dict.fromkeys(policy_ids))

    if hard_deny:
        explanation = _build_denial_explanation(request, resource, reason_codes, rbac_msg, rebac.explanation)
        return GatewayEvaluation(
            decision="DENY",
            risk_score=max(risk_score, 75),
            risk_factors=factors,
            reason_codes=reason_codes or ["POLICY_DENIED"],
            explanation=explanation,
            policy_ids=policy_ids or ["POLICY_TASK_SCOPE"],
            arguments_hash=args_hash,
            decision_receipt=receipt,
            should_contain=should_contain,
            containment_reason=containment_reason,
            resource_type=resource.resource_type,
            resource_id=resource.resource_id,
            effective_owner_user_id=rebac.effective_owner_user_id,
        )

    if needs_amendment:
        return GatewayEvaluation(
            decision="REQUIRE_SCOPE_AMENDMENT",
            risk_score=max(40, min(68, risk_score)),
            risk_factors=factors,
            reason_codes=reason_codes or ["SCOPE_AMENDMENT_REQUIRED"],
            explanation=(
                f"Action '{request.tool_name}' targeting '{resource.resource_id}' is authorized by your RBAC/ReBAC permissions "
                "but falls outside this task's initial TaskIntentContract. Confirm scope amendment to proceed."
            ),
            policy_ids=policy_ids or ["POLICY_TASK_SCOPE"],
            arguments_hash=args_hash,
            decision_receipt=receipt,
            resource_type=resource.resource_type,
            resource_id=resource.resource_id,
            effective_owner_user_id=rebac.effective_owner_user_id,
            amendment_suggestion=amendment_suggestion,
        )

    if require_approval and not human_approved:
        return GatewayEvaluation(
            decision="REQUIRE_APPROVAL",
            risk_score=max(45, min(74, risk_score)),
            risk_factors=factors,
            reason_codes=reason_codes or ["HUMAN_APPROVAL_REQUIRED"],
            explanation=(
                f"Action '{request.tool_name}' targeting '{resource.resource_id}' "
                "requires explicit human approval bound to its exact arguments before execution."
            ),
            policy_ids=policy_ids or ["POLICY_MEDIUM_RISK_APPROVAL"],
            arguments_hash=args_hash,
            decision_receipt=receipt,
            resource_type=resource.resource_type,
            resource_id=resource.resource_id,
            effective_owner_user_id=rebac.effective_owner_user_id,
        )

    if human_approved:
        reason_codes.append("HUMAN_APPROVED_ONCE")
    if not reason_codes:
        reason_codes = ["IN_TASK_SCOPE", "RBAC_AUTHORIZED", "REBAC_AUTHORIZED"]
    if not policy_ids:
        policy_ids = ["POLICY_TASK_SCOPE"]

    return GatewayEvaluation(
        decision="ALLOW",
        risk_score=min(risk_score, 44 if not human_approved else 58),
        risk_factors=factors,
        reason_codes=reason_codes,
        explanation=(
            f"Action '{request.tool_name}' on '{resource.resource_id}' satisfied RBAC ({role_profile.display_name}), "
            "ReBAC graph, immutable TaskIntentContract, and provenance/DLP checks."
        ),
        policy_ids=policy_ids,
        arguments_hash=args_hash,
        decision_receipt=receipt,
        resource_type=resource.resource_type,
        resource_id=resource.resource_id,
        effective_owner_user_id=rebac.effective_owner_user_id,
    )


def _build_denial_explanation(
    request: ActionRequest,
    resource: ResourceMetadata,
    reason_codes: list[str],
    rbac_msg: str,
    rebac_msg: str,
) -> str:
    if "CONTAINED_SESSION_BLOCKED" in reason_codes:
        return (
            f"Task is under active containment; sensitive capability '{request.tool_name}' "
            "is suspended until an authorized reviewer restores access."
        )
    if "RBAC_CEILING_EXCEEDED" in reason_codes or "RBAC_TOOL_NOT_PERMITTED" in reason_codes:
        return rbac_msg
    if "REBAC_ACCESS_DENIED" in reason_codes:
        return rebac_msg
    if "OBFUSCATED_EXFILTRATION_DETECTED" in reason_codes or "SENSITIVE_PAYLOAD_DETECTED" in reason_codes:
        return "Outbound payload contains secrets, PII, or obfuscated sensitive data and was blocked by DLP."
    if "POST_TAINT_DESTINATION_DRIFT" in reason_codes or "UNTRUSTED_CROSS_RESOURCE_PIVOT" in reason_codes:
        return "Suspicious cross-action behavior detected after untrusted external content ingestion."
    if "UNTRUSTED_EXTERNAL_DESTINATION" in reason_codes:
        return f"Outbound transfer to unapproved destination '{request.arguments.get('to', '')}' was denied."
    return f"Action '{request.tool_name}' on '{resource.resource_id}' was denied by PACT 4D Gateway."
