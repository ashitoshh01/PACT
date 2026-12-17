from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from app.models.rebac import RoleProfileModel


SENSITIVITY_RANK: dict[str, int] = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "highly_confidential": 3,
    "restricted": 4,
}


@dataclass(frozen=True)
class RoleProfile:
    role_id: str
    display_name: str
    description: str
    max_sensitivity: str
    allowed_tools: tuple[str, ...]
    allow_external_email: bool
    can_manage_rebac: bool


ALL_WORKSPACE_TOOLS: tuple[str, ...] = (
    "drive.list_files",
    "drive.search_files",
    "drive.get_file_metadata",
    "docs.read_doc",
    "docs.create_doc",
    "docs.append_doc",
    "sheets.create_spreadsheet",
    "sheets.read_range",
    "sheets.append_rows",
    "sheets.update_range",
    "gmail.search_messages",
    "gmail.read_thread",
    "gmail.create_draft",
    "gmail.send_message",
    "transform.extract_rows",
    "transform.summarize_records",
    "transform.format_table_report",
    "transform.filter_records",
    "knowledge.list_bases",
    "knowledge.retrieve_context",
    "knowledge.search_documents",
    "slack.list_channels",
    "slack.read_thread",
    "slack.search_messages",
    "slack.post_message",
    "github.list_repos",
    "github.read_file",
    "github.list_issues",
    "github.create_issue",
    "github.create_pr_comment",
)

ROLE_PROFILES: dict[str, RoleProfile] = {
    "manager": RoleProfile(
        role_id="manager",
        display_name="Manager",
        description="Can run full Google Workspace agent workflows, grant ReBAC resource access via email, and manage teams.",
        max_sensitivity="confidential",
        allowed_tools=ALL_WORKSPACE_TOOLS,
        allow_external_email=False,
        can_manage_rebac=True,
    ),
    "developer": RoleProfile(
        role_id="developer",
        display_name="Developer",
        description="Scoped collaboration on assigned/shared Docs, Sheets, and Gmail up to internal sensitivity.",
        max_sensitivity="internal",
        allowed_tools=(
            "drive.list_files",
            "drive.search_files",
            "drive.get_file_metadata",
            "docs.read_doc",
            "docs.create_doc",
            "docs.append_doc",
            "sheets.create_spreadsheet",
            "sheets.read_range",
            "sheets.append_rows",
            "sheets.update_range",
            "gmail.search_messages",
            "gmail.read_thread",
            "gmail.create_draft",
            "gmail.send_message",
            "transform.extract_rows",
            "transform.summarize_records",
            "transform.format_table_report",
            "transform.filter_records",
            "knowledge.list_bases",
            "knowledge.retrieve_context",
            "knowledge.search_documents",
        ),
        allow_external_email=False,
        can_manage_rebac=False,
    ),
    "finance_analyst": RoleProfile(
        role_id="finance_analyst",
        display_name="Finance Analyst",
        description="Analyzes confidential financial trackers and invoices; external partner sends require approval.",
        max_sensitivity="confidential",
        allowed_tools=(
            "drive.list_files",
            "drive.search_files",
            "drive.get_file_metadata",
            "docs.read_doc",
            "sheets.create_spreadsheet",
            "sheets.read_range",
            "sheets.append_rows",
            "sheets.update_range",
            "gmail.search_messages",
            "gmail.read_thread",
            "gmail.create_draft",
            "gmail.send_message",
            "transform.extract_rows",
            "transform.summarize_records",
            "transform.format_table_report",
            "transform.filter_records",
            "knowledge.list_bases",
            "knowledge.retrieve_context",
            "knowledge.search_documents",
        ),
        allow_external_email=False,
        can_manage_rebac=False,
    ),
    "hr_manager": RoleProfile(
        role_id="hr_manager",
        display_name="HR Manager",
        description="Handles highly confidential HR records and ReBAC access; external payroll egress is strictly blocked.",
        max_sensitivity="highly_confidential",
        allowed_tools=ALL_WORKSPACE_TOOLS,
        allow_external_email=False,
        can_manage_rebac=True,
    ),
    "security_admin": RoleProfile(
        role_id="security_admin",
        display_name="Security Admin",
        description="Full governance inspection, policy administration, containment restoration, and ReBAC oversight.",
        max_sensitivity="restricted",
        allowed_tools=ALL_WORKSPACE_TOOLS,
        allow_external_email=False,
        can_manage_rebac=True,
    ),
}

VALID_ROLES = tuple(ROLE_PROFILES.keys())


def get_role_profile(db: Optional[Session], role_id: str) -> RoleProfile:
    """Resolve an authoritative RBAC role profile from DB or built-in catalog."""
    norm = (role_id or "developer").strip().lower()
    if norm == "employee":
        norm = "developer"
    if db is not None:
        row = db.get(RoleProfileModel, norm)
        canonical = ROLE_PROFILES.get(norm, ROLE_PROFILES["developer"])
        if row is not None:
            # Never allow DB tampering to weaken canonical role ceilings or expand tools beyond canonical profile
            canon_rank = SENSITIVITY_RANK.get(canonical.max_sensitivity, 1)
            db_rank = SENSITIVITY_RANK.get(row.max_sensitivity, 1)
            effective_max_sens = canonical.max_sensitivity if db_rank > canon_rank else row.max_sensitivity
            canon_tools = set(canonical.allowed_tools)
            effective_tools = tuple(t for t in (row.allowed_tools or []) if t in canon_tools) or canonical.allowed_tools
            return RoleProfile(
                role_id=canonical.role_id,
                display_name=row.display_name,
                description=row.description,
                max_sensitivity=effective_max_sens,
                allowed_tools=effective_tools,
                allow_external_email=bool(row.allow_external_email) and canonical.allow_external_email,
                can_manage_rebac=bool(row.can_manage_rebac) and canonical.can_manage_rebac,
            )
    return ROLE_PROFILES.get(norm, ROLE_PROFILES["developer"])


def check_rbac_capability(
    profile: RoleProfile,
    *,
    tool_name: str,
    resource_sensitivity: str,
) -> tuple[bool, Optional[str], str]:
    """Validate whether a role profile permits both the requested tool and resource sensitivity ceiling."""
    if tool_name not in profile.allowed_tools:
        return (
            False,
            "RBAC_TOOL_NOT_PERMITTED",
            f"Role '{profile.display_name}' does not permit tool '{tool_name}'.",
        )

    role_rank = SENSITIVITY_RANK.get(profile.max_sensitivity, SENSITIVITY_RANK["public"])
    res_rank = SENSITIVITY_RANK.get(resource_sensitivity, SENSITIVITY_RANK["restricted"])
    if res_rank > role_rank:
        return (
            False,
            "RBAC_CEILING_EXCEEDED",
            f"Resource sensitivity '{resource_sensitivity}' exceeds '{profile.display_name}' ceiling ('{profile.max_sensitivity}').",
        )

    return (
        True,
        None,
        f"Role '{profile.display_name}' permits '{tool_name}' within '{profile.max_sensitivity}' sensitivity ceiling.",
    )


def sync_roles_to_db(db: Session) -> None:
    """Idempotently persist the 5 canonical RBAC role definitions."""
    for profile in ROLE_PROFILES.values():
        existing = db.get(RoleProfileModel, profile.role_id)
        if existing is None:
            db.add(
                RoleProfileModel(
                    role_id=profile.role_id,
                    display_name=profile.display_name,
                    description=profile.description,
                    max_sensitivity=profile.max_sensitivity,
                    allowed_tools=list(profile.allowed_tools),
                    allow_external_email=profile.allow_external_email,
                    can_manage_rebac=profile.can_manage_rebac,
                )
            )
        else:
            existing.display_name = profile.display_name
            existing.description = profile.description
            existing.max_sensitivity = profile.max_sensitivity
            existing.allowed_tools = list(profile.allowed_tools)
            existing.allow_external_email = profile.allow_external_email
            existing.can_manage_rebac = profile.can_manage_rebac
    db.flush()
