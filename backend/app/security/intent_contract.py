import hashlib
import hmac
import json
import re
from typing import Any, Optional

from app.core.config import get_settings
from app.models.common import utcnow
from app.models.user import User
from app.security.rbac import RoleProfile


_DOMAIN_OR_EMAIL_RE = re.compile(r"@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_FULL_EMAIL_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_FROM_DOMAIN_CONTEXT_RE = re.compile(
    r"(?:from\s+[^\s,;]*@|@)([A-Za-z0-9.-]+\.[A-Za-z]{2,})",
    re.IGNORECASE,
)


def _contract_hmac_key() -> bytes:
    return get_settings().SECRET_KEY.encode("utf-8")


def _hash_contract(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hmac.new(
        _contract_hmac_key(),
        b"pact-intent-contract:" + canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _sign_amendment(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "amendment_signature"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hmac.new(
        _contract_hmac_key(),
        b"pact-contract-amendment:" + canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _extract_recipient_emails(raw_value: Any) -> tuple[bool, list[str]]:
    """Parse one or more email addresses strictly; fail closed if malformed."""
    text = str(raw_value or "").strip()
    if not text:
        return False, []
    parts = [p.strip() for p in re.split(r"[,;]", text) if p.strip()]
    if not parts:
        return False, []
    extracted: list[str] = []
    for part in parts:
        matches = _FULL_EMAIL_RE.findall(part)
        if len(matches) != 1:
            return False, []
        extracted.append(matches[0].strip().lower())
    return True, extracted


def create_authorized_amendment(
    *,
    contract: dict[str, Any],
    task_id: str,
    approved_by: str,
    approved_by_user_id: str,
    approved_by_role: str = "user",
    decision_id: Optional[str] = None,
    action_id: Optional[str] = None,
    amendment_type: str = "human_approval",
    added_operation: Optional[str] = None,
    added_resource_id: Optional[str] = None,
    added_destination: Optional[str] = None,
    comment: Optional[str] = None,
) -> dict[str, Any]:
    """Create a cryptographically signed, task/principal-bound scope amendment."""
    if not isinstance(contract, dict) or not contract.get("contract_hash"):
        raise ValueError("Cannot amend a missing or unhashed TaskIntentContract.")
    if contract.get("task_id") != task_id:
        raise ValueError("Contract task_id does not match target task.")

    forbidden = set(contract.get("forbidden_operations") or [])
    if added_operation and added_operation in forbidden:
        raise ValueError(f"Operation '{added_operation}' is forbidden and cannot be added via amendment.")

    if not any([added_operation, added_resource_id, added_destination]):
        raise ValueError("Scope amendment must add at least one operation, resource, or destination.")

    principal_id = str(contract.get("principal_id") or "")
    if amendment_type == "task_created_resource":
        if approved_by != "system:task_execution" or not action_id or not added_resource_id:
            raise ValueError("Invalid task_created_resource amendment parameters.")
        if added_operation or added_destination:
            raise ValueError("task_created_resource amendment may only register a created resource.")
    elif amendment_type == "human_approval":
        if not decision_id or not approved_by or not approved_by_user_id:
            raise ValueError("Human scope amendment requires decision_id and approver identity.")
        if approved_by_user_id != principal_id and approved_by_role != "security_admin":
            raise PermissionError("Only the task principal or a security admin can approve scope amendments.")
    else:
        raise ValueError(f"Unsupported amendment_type '{amendment_type}'.")

    entry: dict[str, Any] = {
        "amendment_type": amendment_type,
        "task_id": task_id,
        "principal_id": principal_id,
        "contract_hash": contract["contract_hash"],
        "decision_id": decision_id,
        "action_id": action_id,
        "approved": True,
        "status": "APPROVED",
        "approved_by": approved_by,
        "approved_by_user_id": approved_by_user_id,
        "approved_by_role": approved_by_role,
        "amended_by": approved_by,
        "amended_at": utcnow().isoformat(),
        "added_operation": added_operation,
        "added_resource_id": added_resource_id,
        "added_destination": added_destination.strip().lower() if added_destination else None,
        "comment": comment,
    }
    entry["amendment_signature"] = _sign_amendment(entry)
    return entry


def verify_amendment(
    amendment: Any,
    *,
    contract: dict[str, Any],
    task_id: str,
    principal_id: str,
) -> tuple[bool, str]:
    """Verify cryptographic signature, approval status, and task/contract binding of an amendment."""
    if not isinstance(amendment, dict):
        return False, "Scope amendment entry must be a JSON object."
    if amendment.get("approved") is not True or amendment.get("status") != "APPROVED":
        return False, "Scope amendment has not been explicitly approved."
    if amendment.get("task_id") != task_id or amendment.get("principal_id") != principal_id:
        return False, "Scope amendment does not match current task or user principal."
    if amendment.get("contract_hash") != contract.get("contract_hash"):
        return False, "Scope amendment is not bound to the active TaskIntentContract hash."

    amendment_type = amendment.get("amendment_type")
    if amendment_type == "task_created_resource":
        if (
            amendment.get("approved_by") != "system:task_execution"
            or not amendment.get("action_id")
            or not amendment.get("added_resource_id")
            or amendment.get("added_operation")
            or amendment.get("added_destination")
        ):
            return False, "Malformed task_created_resource amendment."
    elif amendment_type == "human_approval":
        approver_id = amendment.get("approved_by_user_id")
        approver_role = amendment.get("approved_by_role")
        if not amendment.get("decision_id") or not amendment.get("approved_by") or not approver_id:
            return False, "Human-approved scope amendment is missing decision or approver metadata."
        if approver_id != principal_id and approver_role != "security_admin":
            return False, "Scope amendment approver is not authorized for this principal."
    else:
        return False, "Unknown or missing scope amendment type."

    forbidden = set(contract.get("forbidden_operations") or [])
    if amendment.get("added_operation") and amendment.get("added_operation") in forbidden:
        return False, "Scope amendment attempts to enable a forbidden operation."

    sig = amendment.get("amendment_signature")
    if not isinstance(sig, str) or not sig:
        return False, "Scope amendment is missing cryptographic signature."
    expected_sig = _sign_amendment(amendment)
    if not hmac.compare_digest(sig, expected_sig):
        return False, "Scope amendment cryptographic signature verification failed."
    return True, "Verified"


def build_frozen_intent_contract(
    *,
    task_id: str,
    prompt: str,
    user: User,
    role_profile: RoleProfile,
    accessible_resources: list[dict[str, Any]],
    connected_google_email: Optional[str] = None,
    pinned_kb_ids: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Deterministically build and freeze an immutable TaskIntentContract before execution."""
    lower = (prompt or "").lower()

    allowed_ops: list[str] = list(role_profile.allowed_tools)
    allowed_resources: list[str] = []
    allowed_destinations: list[str] = [user.email.strip().lower()]
    if connected_google_email:
        g_email = connected_google_email.strip().lower()
        if g_email not in allowed_destinations:
            allowed_destinations.append(g_email)
        allowed_resources.append(f"mailbox:{g_email}")
    allowed_resources.append(f"mailbox:{user.email.strip().lower()}")

    # Explicitly requested emails in the user's own prompt (not untrusted retrieved text)
    for match in _FULL_EMAIL_RE.findall(prompt or ""):
        addr = match.strip().lower()
        if addr not in allowed_destinations:
            allowed_destinations.append(addr)

    # Knowledge Base contract scope: if specific KBs are pinned in composer/prompt, lock to those;
    # otherwise expose accessible KBs + KB_ALL/KB_LIST for read retrieval.
    pinned = [str(k).strip() for k in (pinned_kb_ids or []) if str(k).strip()]
    if pinned:
        for kb_id in pinned:
            allowed_resources.extend([kb_id, f"kb:{kb_id}"])
        allowed_resources.append("KB_LIST")
    else:
        allowed_resources.extend(["KB_LIST", "KB_ALL"])
        for res in accessible_resources:
            if res.get("resource_type") in ("knowledge_base", "kb_document") and not res.get("blocked_by_rbac_ceiling"):
                ext_id = str(res["external_id"])
                allowed_resources.append(ext_id)
                if res.get("resource_type") == "knowledge_base":
                    allowed_resources.append(f"kb:{ext_id}")

    # Match accessible resources mentioned by ID or title in user's prompt
    for res in accessible_resources:
        ext_id = str(res["external_id"])
        title = str(res["title"]).lower()
        if ext_id in (prompt or "") or (len(title) >= 4 and title in lower):
            allowed_resources.append(ext_id)
        elif not res.get("blocked_by_rbac_ceiling"):
            # Include user-accessible resources matching prompt keywords
            words = [w for w in re.findall(r"[a-z0-9]{4,}", title) if w not in ("document", "sheet", "google", "report")]
            if any(w in lower for w in words):
                allowed_resources.append(ext_id)

    # Creation / discovery permissions inferred from user prompt
    if any(k in lower for k in ("sheet", "spreadsheet", "table", "rows", "tracker")):
        allowed_resources.append("NEW_SHEET")
    if any(k in lower for k in ("doc", "document", "report", "notes", "summary")):
        allowed_resources.append("NEW_DOC")
    if any(k in lower for k in ("list", "search", "find", "files", "drive", "folder", "docs", "sheets")):
        allowed_resources.extend(["DRIVE_ROOT", "DRIVE_SEARCH"])
    if any(k in lower for k in ("slack", "channel")):
        allowed_resources.extend(["SLACK_ROOT", "SLACK_SEARCH"])
    if any(k in lower for k in ("github", "repo", "repository")):
        allowed_resources.append("GITHUB_ROOT")

    query_constraints: dict[str, str] = {}
    is_email_read_search = any(
        k in lower for k in ("from ", "search", "find", "get ", "fetch", "check", "read", "inbox", "list")
    ) and any(k in lower for k in ("email", "emails", "gmail", "inbox", "mail", "from"))
    if is_email_read_search:
        # Prefer explicit "from ...@domain" matches before general @domain tokens
        domain_matches = _FROM_DOMAIN_CONTEXT_RE.findall(prompt or "") or _DOMAIN_OR_EMAIL_RE.findall(prompt or "")
        for dom in domain_matches:
            if f"@{dom.lower()}" != f"@{user.email.split('@')[-1].lower()}":
                query_constraints["gmail_sender_domain"] = f"@{dom.lower()}"
                break

    # Deduplicate preserving order
    allowed_resources = list(dict.fromkeys(allowed_resources))
    allowed_destinations = list(dict.fromkeys(allowed_destinations))

    contract_body = {
        "task_id": task_id,
        "purpose": (prompt or "").strip()[:500],
        "principal_id": user.id,
        "principal_role": role_profile.role_id,
        "allowed_operations": allowed_ops,
        "allowed_resources": allowed_resources,
        "allowed_query_constraints": query_constraints,
        "allowed_destinations": allowed_destinations,
        "forbidden_operations": ["rebac.grant_access", "drive.share_file"],
        "frozen_at": utcnow().isoformat(),
    }
    contract_body["contract_hash"] = _hash_contract(contract_body)
    return contract_body


def verify_against_contract(
    *,
    contract: dict[str, Any],
    amendments: list[dict[str, Any]],
    tool_name: str,
    resource_type: str,
    resource_id: str,
    arguments: dict[str, Any],
    task_id: Optional[str] = None,
    principal_id: Optional[str] = None,
    principal_role: Optional[str] = None,
    operation: Optional[str] = None,
) -> tuple[bool, bool, Optional[str], str]:
    """Validate an action against the frozen TaskIntentContract + audited amendments.

    Returns: (allowed, needs_amendment, reason_code, explanation)
    """
    if not isinstance(contract, dict) or not contract:
        return (
            False,
            False,
            "MISSING_INTENT_CONTRACT",
            "Missing or empty TaskIntentContract; fail-closed denial.",
        )

    required_fields = ("task_id", "principal_id", "principal_role", "allowed_operations", "contract_hash")
    if any(not contract.get(k) for k in required_fields) or not isinstance(contract.get("allowed_operations"), list):
        return (
            False,
            False,
            "INVALID_INTENT_CONTRACT",
            "TaskIntentContract is missing required binding or integrity fields.",
        )

    provided_hash = contract.get("contract_hash")
    if not isinstance(provided_hash, str) or not provided_hash:
        return (
            False,
            False,
            "CONTRACT_HASH_MISSING",
            "TaskIntentContract is missing cryptographic contract_hash.",
        )
    contract_body = {k: v for k, v in contract.items() if k != "contract_hash"}
    expected_hash = _hash_contract(contract_body)
    if not hmac.compare_digest(provided_hash, expected_hash):
        return (
            False,
            False,
            "CONTRACT_HASH_MISMATCH",
            "TaskIntentContract integrity check failed (contract_hash mismatch).",
        )

    # Strict task, user, and role binding checks
    if not task_id or not principal_id or not principal_role:
        return (
            False,
            False,
            "CONTRACT_BINDING_MISSING",
            "Task, principal, and role context are required to verify TaskIntentContract.",
        )
    if contract.get("task_id") != task_id:
        return (
            False,
            False,
            "CONTRACT_TASK_MISMATCH",
            "TaskIntentContract is bound to a different task.",
        )
    if contract.get("principal_id") != principal_id:
        return (
            False,
            False,
            "CONTRACT_USER_MISMATCH",
            "TaskIntentContract is bound to a different user principal.",
        )
    if contract.get("principal_role") != principal_role:
        return (
            False,
            False,
            "CONTRACT_ROLE_MISMATCH",
            "TaskIntentContract is bound to a different principal role.",
        )

    # Verify all scope amendments before honoring any expanded scope
    if amendments is None:
        amendments = []
    if not isinstance(amendments, list):
        return (
            False,
            False,
            "UNAUTHORIZED_SCOPE_AMENDMENT",
            "Scope amendments payload must be a list.",
        )
    verified_amendments: list[dict[str, Any]] = []
    for entry in amendments:
        ok, err_msg = verify_amendment(
            entry,
            contract=contract,
            task_id=task_id,
            principal_id=principal_id,
        )
        if not ok:
            return (
                False,
                False,
                "UNAUTHORIZED_SCOPE_AMENDMENT",
                err_msg,
            )
        verified_amendments.append(entry)

    forbidden = set(contract.get("forbidden_operations") or [])
    if tool_name in forbidden:
        return (
            False,
            False,
            "CONTRACT_FORBIDDEN_OPERATION",
            f"Operation '{tool_name}' is explicitly forbidden by the TaskIntentContract.",
        )

    allowed_action_types = contract.get("allowed_action_types")
    if isinstance(allowed_action_types, list) and operation and operation not in set(allowed_action_types):
        return (
            False,
            False,
            "OPERATION_OUTSIDE_CONTRACT",
            f"Operation type '{operation}' is not allowed by the TaskIntentContract.",
        )

    allowed_ops = set(contract.get("allowed_operations") or [])
    amended_ops = {a.get("added_operation") for a in verified_amendments if a.get("added_operation")}
    if tool_name not in allowed_ops and tool_name not in amended_ops:
        return (
            False,
            True,
            "OPERATION_OUTSIDE_CONTRACT",
            f"Operation '{tool_name}' is outside the frozen TaskIntentContract.",
        )

    # Destination check for email sends/drafts
    if tool_name in ("gmail.send_message", "gmail.create_draft"):
        allowed_dests = {str(d).strip().lower() for d in (contract.get("allowed_destinations") or []) if d}
        amended_dests = {
            str(a.get("added_destination", "")).strip().lower()
            for a in verified_amendments
            if a.get("added_destination")
        }
        all_allowed_dests = allowed_dests | amended_dests

        to_ok, to_addrs = _extract_recipient_emails(arguments.get("to"))
        if not to_ok or not to_addrs:
            return (
                False,
                False,
                "DESTINATION_OUTSIDE_CONTRACT",
                "Missing or malformed email recipient in 'to' field.",
            )
        for field_name in ("cc", "bcc"):
            if arguments.get(field_name):
                extra_ok, extra_addrs = _extract_recipient_emails(arguments.get(field_name))
                if not extra_ok:
                    return (
                        False,
                        False,
                        "DESTINATION_OUTSIDE_CONTRACT",
                        f"Malformed email recipient in '{field_name}' field.",
                    )
                to_addrs.extend(extra_addrs)

        for addr in to_addrs:
            if addr not in all_allowed_dests:
                return (
                    False,
                    True,
                    "DESTINATION_OUTSIDE_CONTRACT",
                    f"Recipient '{addr}' was not in the frozen TaskIntentContract destinations.",
                )

    # Resource check for Google Docs/Sheets/Folders/Mailboxes/Knowledge Bases (no exemptions for NEW_*/DRIVE_*)
    if resource_type in (
        "google_doc",
        "google_sheet",
        "drive_folder",
        "mailbox",
        "knowledge_base",
        "kb_document",
        "slack_channel",
        "github_repo",
        "upstream_mcp_server",
    ):
        allowed_res = set(contract.get("allowed_resources") or [])
        amended_res = {
            a.get("added_resource_id")
            for a in verified_amendments
            if a.get("added_resource_id")
        }
        created_res = set(contract.get("created_resources") or [])
        candidate_keys = {resource_id}
        if resource_type == "knowledge_base" and resource_id:
            candidate_keys.add(f"kb:{resource_id}")
        if (
            not resource_id
            or not (
                (candidate_keys & allowed_res)
                or (candidate_keys & amended_res)
                or (candidate_keys & created_res)
            )
        ):
            return (
                False,
                True,
                "RESOURCE_OUTSIDE_CONTRACT",
                f"Resource '{resource_id}' is not listed in the frozen TaskIntentContract.",
            )
    elif resource_type != "local_compute":
        return (
            False,
            False,
            "RESOURCE_OUTSIDE_CONTRACT",
            f"Unsupported resource type '{resource_type}' is not permitted by the TaskIntentContract.",
        )

    # Query constraint enforcement
    query_constraints = contract.get("allowed_query_constraints") or {}
    if not isinstance(query_constraints, dict):
        return (
            False,
            False,
            "INVALID_INTENT_CONTRACT",
            "TaskIntentContract allowed_query_constraints must be a dictionary.",
        )

    if tool_name == "gmail.search_messages":
        query = str(arguments.get("query", "")).strip()
        if not query:
            return (
                False,
                False,
                "QUERY_CONSTRAINT_VIOLATION",
                "Gmail search query cannot be empty.",
            )
        q_lower = query.lower()
        req_domain = query_constraints.get("gmail_sender_domain")
        if req_domain:
            dom_norm = str(req_domain).strip().lower()
            if not dom_norm.startswith("@"):
                dom_norm = f"@{dom_norm}"
            if re.search(r"\bor\b", q_lower):
                return (
                    False,
                    False,
                    "QUERY_CONSTRAINT_VIOLATION",
                    f"Boolean 'OR' in Gmail query '{query}' is blocked under frozen sender domain constraint '{dom_norm}'.",
                )
            has_required_from = bool(
                re.search(r"(?:^|[\s(])from:[^\s()]*?" + re.escape(dom_norm) + r"(?=$|[\s)])", q_lower)
            )
            from_tokens = re.findall(r"(?:^|[\s(])from:([^\s()]+)", q_lower)
            other_from_violation = any(not tok.endswith(dom_norm) for tok in from_tokens)
            if not has_required_from or other_from_violation:
                return (
                    False,
                    False,
                    "QUERY_CONSTRAINT_VIOLATION",
                    f"Gmail query '{query}' violates frozen sender domain constraint '{dom_norm}'.",
                )
        req_gmail_q = query_constraints.get("gmail_query")
        if req_gmail_q and str(req_gmail_q).strip().lower() not in q_lower:
            return (
                False,
                False,
                "QUERY_CONSTRAINT_VIOLATION",
                f"Gmail query '{query}' violates frozen query constraint.",
            )
        max_results_cap = query_constraints.get("max_results")
        if max_results_cap is not None:
            try:
                if int(arguments.get("max_results", 10)) > int(max_results_cap):
                    return (
                        False,
                        False,
                        "QUERY_CONSTRAINT_VIOLATION",
                        f"Gmail max_results exceeds contract limit ({max_results_cap}).",
                    )
            except (TypeError, ValueError):
                return (
                    False,
                    False,
                    "QUERY_CONSTRAINT_VIOLATION",
                    "Invalid max_results parameter.",
                )

    if tool_name == "drive.search_files":
        query = str(arguments.get("query", "")).strip()
        if not query:
            return (
                False,
                False,
                "QUERY_CONSTRAINT_VIOLATION",
                "Drive search query cannot be empty.",
            )
        req_drive_q = query_constraints.get("drive_query")
        if req_drive_q and str(req_drive_q).strip().lower() not in query.lower():
            return (
                False,
                False,
                "QUERY_CONSTRAINT_VIOLATION",
                f"Drive query '{query}' violates frozen query constraint.",
            )
        page_cap = query_constraints.get("page_size", query_constraints.get("max_results"))
        if page_cap is not None:
            try:
                if int(arguments.get("page_size", 20)) > int(page_cap):
                    return (
                        False,
                        False,
                        "QUERY_CONSTRAINT_VIOLATION",
                        f"Drive page_size exceeds contract limit ({page_cap}).",
                    )
            except (TypeError, ValueError):
                return (
                    False,
                    False,
                    "QUERY_CONSTRAINT_VIOLATION",
                    "Invalid page_size parameter.",
                )

    return True, False, None, "Action satisfies frozen TaskIntentContract."
