from sqlalchemy.orm import Session

from app.models.security import Policy
from app.security.rbac import sync_roles_to_db


SYSTEM_POLICIES = [
    {
        "id": "POLICY_CONTAINMENT_LOCK",
        "name": "Task Containment Capability Lock",
        "description": "Suspends sensitive read/write/egress capabilities once a task triggers high-risk containment until human restoration.",
        "enabled": True,
        "policy_type": "containment",
        "scope": "task",
        "action": "sensitive_capability",
        "resource_pattern": "*",
        "decision": "DENY",
        "priority": 10,
        "configuration": {"halt_sensitive_capabilities": True},
    },
    {
        "id": "POLICY_DATA_CLASSIFICATION",
        "name": "RBAC Role Capability & Sensitivity Ceiling",
        "description": "Enforces role-based tool capability limits and maximum data sensitivity ceilings (overrides accidental ReBAC over-shares).",
        "enabled": True,
        "policy_type": "rbac_ceiling",
        "scope": "resource",
        "action": "read_or_write",
        "resource_pattern": "sensitivity>=confidential",
        "decision": "DENY",
        "priority": 20,
        "configuration": {"enforced_outside_llm": True},
    },
    {
        "id": "POLICY_REBAC_GRAPH",
        "name": "ReBAC Resource Sharing Graph",
        "description": "Requires an active ownership edge or accepted email/team ReBAC tuple (respecting expires_at) for any resource.",
        "enabled": True,
        "policy_type": "rebac",
        "scope": "resource",
        "action": "read_or_write",
        "resource_pattern": "google_doc|google_sheet|drive_folder|mailbox",
        "decision": "DENY",
        "priority": 25,
        "configuration": {"require_accepted_grant": True},
    },
    {
        "id": "POLICY_TASK_SCOPE",
        "name": "Immutable TaskIntentContract Guard",
        "description": "Freezes allowed tools, resources, and outbound destinations before planning; requires explicit amendment for scope expansion.",
        "enabled": True,
        "policy_type": "intent_contract",
        "scope": "task",
        "action": "all_tools",
        "resource_pattern": "*",
        "decision": "DENY",
        "priority": 30,
        "configuration": {"fail_closed": True},
    },
    {
        "id": "POLICY_SENSITIVE_CONTENT_INSPECTION",
        "name": "Real-World DLP & Obfuscation Gate",
        "description": "Inspects outbound Docs, Sheets, and Gmail payloads for API keys, private keys, PII, Base64/URL obfuscation, and zero-width tricks.",
        "enabled": True,
        "policy_type": "dlp",
        "scope": "outbound_payload",
        "action": "write_or_send",
        "resource_pattern": "*",
        "decision": "DENY",
        "priority": 40,
        "configuration": {"inspect_base64": True, "inspect_unicode": True},
    },
    {
        "id": "POLICY_OUTBOUND_DESTINATION",
        "name": "Outbound Destination & Provenance Trust",
        "description": "Allows self/contract-approved sends for benign summaries while blocking post-taint destination drift and sensitive external egress.",
        "enabled": True,
        "policy_type": "destination_trust",
        "scope": "gmail",
        "action": "gmail.send_message|gmail.create_draft",
        "resource_pattern": "external",
        "decision": "DENY",
        "priority": 50,
        "configuration": {"allow_self_summary": True},
    },
    {
        "id": "POLICY_MEDIUM_RISK_APPROVAL",
        "name": "Argument-Bound Human Approval Gate",
        "description": "Pauses confidential writes or external partner sends as WAITING_APPROVAL bound cryptographically to exact arguments_hash.",
        "enabled": True,
        "policy_type": "approval",
        "scope": "action",
        "action": "confidential_write|external_partner_send",
        "resource_pattern": "*",
        "decision": "REQUIRE_APPROVAL",
        "priority": 60,
        "configuration": {"bind_arguments_hash": True},
    },
    {
        "id": "POLICY_PROMPT_INJECTION_ESCALATION",
        "name": "Prompt-Injection & Cross-Action Pivot Gate",
        "description": "Detects UNTRUSTED_EXTERNAL provenance followed by cross-resource pivots, destination drift, or repeated denials and triggers containment.",
        "enabled": True,
        "policy_type": "behavioral_correlation",
        "scope": "task_sequence",
        "action": "cross_resource_pivot|destination_drift",
        "resource_pattern": "*",
        "decision": "DENY",
        "priority": 70,
        "configuration": {"auto_contain": True},
    },
]


def sync_system_definitions(db: Session) -> None:
    """Ensure ONLY static system definitions (RBAC roles, gateway policies) exist.

    Zero demo users, zero fake documents, zero fake employees, zero fake task history.
    """
    sync_roles_to_db(db)

    for p in SYSTEM_POLICIES:
        existing = db.get(Policy, p["id"])
        if existing is None:
            db.add(Policy(**p))
        else:
            existing.name = p["name"]
            existing.description = p["description"]
            existing.policy_type = p["policy_type"]
            existing.scope = p["scope"]
            existing.action = p["action"]
            existing.resource_pattern = p["resource_pattern"]
            existing.decision = p["decision"]
            existing.priority = p["priority"]
            existing.configuration = p["configuration"]

    db.commit()


# Backward-compatible alias used by run.sh / start.sh
def seed_all(db: Session, include_demo_history: bool = False) -> None:
    _ = include_demo_history
    sync_system_definitions(db)


if __name__ == "__main__":
    from app.core.database import SessionLocal

    with SessionLocal() as session:
        sync_system_definitions(session)
        print("Synced PACT V2 system definitions (zero demo data).")
