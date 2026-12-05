"""PACT V2 ecosystem: conversations, Google OAuth vault, RBAC/ReBAC handshake, provenance, and automations

Revision ID: 0002_v2_ecosystem
Revises: 0001_initial_schema
Create Date: 2026-12-05

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_v2_ecosystem"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Remove legacy V1 fictional demo accounts & tables so zero hardcoded demo data remains
    op.execute(
        sa.text(
            "DELETE FROM users WHERE email IN ('normal.demo@pact.local', 'secure.demo@pact.local')"
        )
    )
    op.drop_table("simulated_emails")
    op.drop_table("projects")
    op.drop_table("employees")
    op.drop_table("documents")

    # 2. Extend users for Google OAuth & role onboarding
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column("password_hash", existing_type=sa.String(length=255), nullable=True)
        batch_op.add_column(
            sa.Column("role_confirmed", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch_op.add_column(
            sa.Column("auth_provider", sa.String(length=32), nullable=False, server_default="local")
        )
        batch_op.add_column(sa.Column("google_sub", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("avatar_url", sa.String(length=512), nullable=True))
        batch_op.create_unique_constraint("uq_users_google_sub", ["google_sub"])
        batch_op.create_index("ix_users_role", ["role"])

    op.execute(sa.text("UPDATE users SET environment = 'protected' WHERE environment != 'protected'"))
    op.execute(
        sa.text("UPDATE users SET role = 'developer' WHERE role = 'employee'")
    )

    # 3. Conversations & Messages (ChatGPT-style thread persistence)
    op.create_table(
        "conversations",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_conversations_user_updated", "conversations", ["user_id", "updated_at"])

    # 4. OAuth Token Vault
    op.create_table(
        "oauth_connections",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_email", sa.String(length=255), nullable=False),
        sa.Column("encrypted_access_token", sa.Text(), nullable=False),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("granted_scopes", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "provider", name="uq_oauth_connections_user_provider"),
    )
    op.create_index("ix_oauth_connections_user_status", "oauth_connections", ["user_id", "status"])

    # 5. RBAC & ReBAC Tables
    op.create_table(
        "roles",
        sa.Column("role_id", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("max_sensitivity", sa.String(length=32), nullable=False),
        sa.Column("allowed_tools", sa.JSON(), nullable=False),
        sa.Column("allow_external_email", sa.Boolean(), nullable=False),
        sa.Column("can_manage_rebac", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("role_id"),
    )

    op.create_table(
        "teams",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("department", sa.String(length=120), nullable=False),
        sa.Column("manager_user_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["manager_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_teams_manager", "teams", ["manager_user_id"])

    op.create_table(
        "team_memberships",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("team_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("team_role", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("team_id", "user_id", name="uq_team_memberships_team_user"),
    )
    op.create_index("ix_team_memberships_user", "team_memberships", ["user_id"])

    op.create_table(
        "resource_registry",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("owner_user_id", sa.String(length=64), nullable=False),
        sa.Column("sensitivity", sa.String(length=32), nullable=False),
        sa.Column("external_untrusted_source", sa.Boolean(), nullable=False),
        sa.Column("web_view_link", sa.String(length=512), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_user_id", "resource_type", "external_id", name="uq_resource_owner_type_ext"),
    )
    op.create_index("ix_resource_registry_external", "resource_registry", ["resource_type", "external_id"])
    op.create_index("ix_resource_registry_owner", "resource_registry", ["owner_user_id"])

    op.create_table(
        "access_share_requests",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=False),
        sa.Column("granted_by_user_id", sa.String(length=64), nullable=False),
        sa.Column("target_email", sa.String(length=255), nullable=False),
        sa.Column("target_user_id", sa.String(length=64), nullable=True),
        sa.Column("relation", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["granted_by_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resource_id"], ["resource_registry.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_share_requests_target_email", "access_share_requests", ["target_email"])
    op.create_index("ix_share_requests_target_status", "access_share_requests", ["target_email", "status"])
    op.create_index("ix_share_requests_grantor", "access_share_requests", ["granted_by_user_id"])

    op.create_table(
        "rebac_tuples",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("subject_type", sa.String(length=32), nullable=False),
        sa.Column("subject_id", sa.String(length=128), nullable=False),
        sa.Column("relation", sa.String(length=32), nullable=False),
        sa.Column("object_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.String(length=255), nullable=False),
        sa.Column("granted_by_user_id", sa.String(length=64), nullable=True),
        sa.Column("share_request_id", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["granted_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["share_request_id"], ["access_share_requests.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "subject_type",
            "subject_id",
            "relation",
            "object_type",
            "object_id",
            name="uq_rebac_tuple_unique",
        ),
    )
    op.create_index("ix_rebac_subject", "rebac_tuples", ["subject_type", "subject_id"])
    op.create_index("ix_rebac_object", "rebac_tuples", ["object_type", "object_id"])

    # 6. Automations
    op.create_table(
        "automations",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("owner_user_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("prompt_template", sa.Text(), nullable=False),
        sa.Column("trigger_type", sa.String(length=32), nullable=False),
        sa.Column("cron_expression", sa.String(length=120), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("steps_template", sa.JSON(), nullable=False),
        sa.Column("intent_contract_template", sa.JSON(), nullable=False),
        sa.Column("required_connectors", sa.JSON(), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_automations_owner_enabled", "automations", ["owner_user_id", "enabled"])

    # 7. Extend tasks, task_steps, agent_actions, security_decisions, audit_logs
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(sa.Column("conversation_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("automation_id", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("run_mode", sa.String(length=32), nullable=False, server_default="live_google")
        )
        batch_op.add_column(sa.Column("intent_contract_json", sa.JSON(), nullable=False, server_default="{}"))
        batch_op.add_column(sa.Column("contract_amendments_json", sa.JSON(), nullable=False, server_default="[]"))
        batch_op.create_foreign_key(
            "fk_tasks_conversation_id", "conversations", ["conversation_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_foreign_key(
            "fk_tasks_automation_id", "automations", ["automation_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index("ix_tasks_conversation", ["conversation_id"])

    with op.batch_alter_table("task_steps") as batch_op:
        batch_op.add_column(
            sa.Column("connector_name", sa.String(length=64), nullable=False, server_default="pact")
        )
        batch_op.add_column(sa.Column("input_bindings", sa.JSON(), nullable=False, server_default="{}"))
        batch_op.add_column(sa.Column("output_json", sa.JSON(), nullable=False, server_default="{}"))

    with op.batch_alter_table("agent_actions") as batch_op:
        batch_op.alter_column(
            "resource_id",
            existing_type=sa.String(length=128),
            type_=sa.String(length=255),
            nullable=False,
        )
        batch_op.add_column(sa.Column("arguments_hash", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("token_consumed_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("security_decisions") as batch_op:
        batch_op.add_column(
            sa.Column("policy_version", sa.String(length=32), nullable=False, server_default="v2.0")
        )
        batch_op.add_column(sa.Column("arguments_hash", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("approval_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column("decision_receipt_json", sa.JSON(), nullable=False, server_default="{}")
        )

    with op.batch_alter_table("audit_logs") as batch_op:
        batch_op.alter_column(
            "resource_id",
            existing_type=sa.String(length=128),
            type_=sa.String(length=255),
            nullable=False,
        )

    # 8. Messages, AutomationRuns, Provenance, TrainingTraces
    op.create_table(
        "messages",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("conversation_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=True),
        sa.Column("artifacts_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_messages_conv_created", "messages", ["conversation_id", "created_at"])
    op.create_index("ix_messages_task_id", "messages", ["task_id"])

    op.create_table(
        "automation_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("automation_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("triggered_by", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["automation_id"], ["automations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_automation_runs_auto_created", "automation_runs", ["automation_id", "created_at"])

    op.create_table(
        "data_provenance_records",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("step_id", sa.String(length=64), nullable=True),
        sa.Column("source_type", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.String(length=255), nullable=False),
        sa.Column("trust_label", sa.String(length=64), nullable=False),
        sa.Column("classification", sa.String(length=32), nullable=False),
        sa.Column("parent_data_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["step_id"], ["task_steps.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_provenance_task_created", "data_provenance_records", ["task_id", "created_at"])

    op.create_table(
        "training_traces",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=True),
        sa.Column("trace_type", sa.String(length=64), nullable=False),
        sa.Column("user_role", sa.String(length=64), nullable=False),
        sa.Column("input_prompt_redacted", sa.Text(), nullable=False),
        sa.Column("output_json", sa.JSON(), nullable=False),
        sa.Column("provider_used", sa.String(length=64), nullable=False),
        sa.Column("validated_success", sa.Boolean(), nullable=False),
        sa.Column("user_accepted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_training_traces_type_created", "training_traces", ["trace_type", "created_at"])


def downgrade() -> None:
    op.drop_table("training_traces")
    op.drop_table("data_provenance_records")
    op.drop_table("automation_runs")
    op.drop_table("messages")
    with op.batch_alter_table("security_decisions") as batch_op:
        batch_op.drop_column("decision_receipt_json")
        batch_op.drop_column("approval_expires_at")
        batch_op.drop_column("arguments_hash")
        batch_op.drop_column("policy_version")
    with op.batch_alter_table("agent_actions") as batch_op:
        batch_op.drop_column("token_consumed_at")
        batch_op.drop_column("arguments_hash")
    with op.batch_alter_table("task_steps") as batch_op:
        batch_op.drop_column("output_json")
        batch_op.drop_column("input_bindings")
        batch_op.drop_column("connector_name")
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_index("ix_tasks_conversation")
        batch_op.drop_constraint("fk_tasks_automation_id", type_="foreignkey")
        batch_op.drop_constraint("fk_tasks_conversation_id", type_="foreignkey")
        batch_op.drop_column("contract_amendments_json")
        batch_op.drop_column("intent_contract_json")
        batch_op.drop_column("run_mode")
        batch_op.drop_column("automation_id")
        batch_op.drop_column("conversation_id")
    op.drop_table("automations")
    op.drop_table("rebac_tuples")
    op.drop_table("access_share_requests")
    op.drop_table("resource_registry")
    op.drop_table("team_memberships")
    op.drop_table("teams")
    op.drop_table("roles")
    op.drop_table("oauth_connections")
    op.drop_table("conversations")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_index("ix_users_role")
        batch_op.drop_constraint("uq_users_google_sub", type_="unique")
        batch_op.drop_column("avatar_url")
        batch_op.drop_column("google_sub")
        batch_op.drop_column("auth_provider")
        batch_op.drop_column("role_confirmed")
