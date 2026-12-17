"""McpAgentClient delegated external agent identity table

Revision ID: 0005_mcp_agent_clients
Revises: 0004_dify_rag_knowledge_base
Create Date: 2026-12-11

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_mcp_agent_clients"
down_revision: Union[str, None] = "0004_dify_rag_knowledge_base"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mcp_agent_clients",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("client_type", sa.String(length=32), nullable=False, server_default="custom"),
        sa.Column("key_prefix", sa.String(length=24), nullable=False),
        sa.Column("api_key_hash", sa.String(length=128), nullable=False),
        sa.Column("bound_user_id", sa.String(length=64), nullable=False),
        sa.Column("role_ceiling", sa.String(length=64), nullable=False, server_default="analyst"),
        sa.Column("allowed_providers", sa.JSON(), nullable=False),
        sa.Column("allowed_tools", sa.JSON(), nullable=False),
        sa.Column("default_max_sensitivity", sa.String(length=32), nullable=False, server_default="internal"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["bound_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("api_key_hash"),
    )
    op.create_index("ix_mcp_agent_clients_api_key_hash", "mcp_agent_clients", ["api_key_hash"])
    op.create_index("ix_mcp_agent_clients_user_active", "mcp_agent_clients", ["bound_user_id", "is_active"])


def downgrade() -> None:
    op.drop_index("ix_mcp_agent_clients_user_active", table_name="mcp_agent_clients")
    op.drop_index("ix_mcp_agent_clients_api_key_hash", table_name="mcp_agent_clients")
    op.drop_table("mcp_agent_clients")
