"""Provenance confidentiality/integrity columns and upstream MCP server registry

Revision ID: 0006_v4_provenance_and_upstream_mcp
Revises: 0005_mcp_agent_clients
Create Date: 2026-12-14

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0006_v4_provenance_and_upstream_mcp"
down_revision: Union[str, None] = "0005_mcp_agent_clients"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "data_provenance_records",
        sa.Column("confidentiality_level", sa.String(length=32), nullable=False, server_default="internal"),
    )
    op.add_column(
        "data_provenance_records",
        sa.Column("integrity_label", sa.String(length=32), nullable=False, server_default="trusted_internal"),
    )
    op.add_column(
        "data_provenance_records",
        sa.Column("taint_flags", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "data_provenance_records",
        sa.Column("declassified_by", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "data_provenance_records",
        sa.Column("declassification_reason", sa.String(length=255), nullable=True),
    )

    op.create_table(
        "upstream_mcp_servers",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("owner_user_id", sa.String(length=64), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("endpoint_url", sa.String(length=512), nullable=False),
        sa.Column("transport", sa.String(length=32), nullable=False, server_default="streamable_http"),
        sa.Column("encrypted_service_credential", sa.String(length=2048), nullable=True),
        sa.Column("default_confidentiality", sa.String(length=32), nullable=False, server_default="internal"),
        sa.Column("default_integrity", sa.String(length=32), nullable=False, server_default="untrusted_external"),
        sa.Column("allowed_tools", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )
    op.create_index("ix_upstream_mcp_servers_slug", "upstream_mcp_servers", ["slug"])


def downgrade() -> None:
    op.drop_index("ix_upstream_mcp_servers_slug", table_name="upstream_mcp_servers")
    op.drop_table("upstream_mcp_servers")
    op.drop_column("data_provenance_records", "declassification_reason")
    op.drop_column("data_provenance_records", "declassified_by")
    op.drop_column("data_provenance_records", "taint_flags")
    op.drop_column("data_provenance_records", "integrity_label")
    op.drop_column("data_provenance_records", "confidentiality_level")
