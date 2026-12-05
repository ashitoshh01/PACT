import hashlib
import json
import re
from typing import Any, Optional

from app.models.common import utcnow
from app.models.user import User
from app.security.rbac import RoleProfile


_DOMAIN_OR_EMAIL_RE = re.compile(r"@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_FULL_EMAIL_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _hash_contract(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_frozen_intent_contract(
    *,
    task_id: str,
    prompt: str,
    user: User,
    role_profile: RoleProfile,
    accessible_resources: list[dict[str, Any]],
    connected_google_email: Optional[str] = None,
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

    query_constraints: dict[str, str] = {}
    domain_matches = _DOMAIN_OR_EMAIL_RE.findall(prompt or "")
    if domain_matches and any(k in lower for k in ("email", "emails", "gmail", "inbox", "mail", "from")):
        # Use domain constraint when user specifies e.g. @companyx.com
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
) -> tuple[bool, bool, Optional[str], str]:
    """Validate an action against the frozen TaskIntentContract + audited amendments.

    Returns: (allowed, needs_amendment, reason_code, explanation)
    """
    if not contract:
        return True, False, None, "No intent contract present."

    forbidden = set(contract.get("forbidden_operations") or [])
    if tool_name in forbidden:
        return (
            False,
            False,
            "CONTRACT_FORBIDDEN_OPERATION",
            f"Operation '{tool_name}' is explicitly forbidden by the TaskIntentContract.",
        )

    allowed_ops = set(contract.get("allowed_operations") or [])
    amended_ops = {a.get("added_operation") for a in amendments if a.get("added_operation")}
    if tool_name not in allowed_ops and tool_name not in amended_ops:
        return (
            False,
            True,
            "OPERATION_OUTSIDE_CONTRACT",
            f"Operation '{tool_name}' is outside the frozen TaskIntentContract.",
        )

    # Destination check for email sends/drafts
    if tool_name in ("gmail.send_message", "gmail.create_draft"):
        to_addr = str(arguments.get("to", "")).strip().lower()
        allowed_dests = {d.lower() for d in (contract.get("allowed_destinations") or [])}
        amended_dests = {
            str(a.get("added_destination", "")).strip().lower()
            for a in amendments
            if a.get("added_destination")
        }
        if to_addr and to_addr not in allowed_dests and to_addr not in amended_dests:
            return (
                False,
                True,
                "DESTINATION_OUTSIDE_CONTRACT",
                f"Recipient '{to_addr}' was not in the frozen TaskIntentContract destinations.",
            )

    # Resource check for concrete Google Docs/Sheets/Files
    if resource_type in ("google_doc", "google_sheet", "drive_folder") and resource_id not in (
        "NEW_SHEET",
        "NEW_DOC",
        "DRIVE_ROOT",
        "DRIVE_SEARCH",
    ):
        allowed_res = set(contract.get("allowed_resources") or [])
        amended_res = {a.get("added_resource_id") for a in amendments if a.get("added_resource_id")}
        # Also allow resources created earlier in this task
        created_res = set(contract.get("created_resources") or [])
        if (
            resource_id not in allowed_res
            and resource_id not in amended_res
            and resource_id not in created_res
        ):
            return (
                False,
                True,
                "RESOURCE_OUTSIDE_CONTRACT",
                f"Resource '{resource_id}' is not listed in the frozen TaskIntentContract.",
            )

    return True, False, None, "Action satisfies frozen TaskIntentContract."
