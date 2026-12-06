"""OAuth single-use state nonces and automation DB execution claims

Revision ID: 0003_oauth_nonces_and_claims
Revises: 0002_v2_ecosystem
Create Date: 2026-12-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_oauth_nonces_and_claims"
down_revision: Union[str, None] = "0002_v2_ecosystem"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "oauth_state_nonces",
        sa.Column("nonce", sa.String(length=128), primary_key=True),
        sa.Column("flow", sa.String(length=64), nullable=False, server_default="login"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_oauth_state_nonces_expires", "oauth_state_nonces", ["expires_at"])

    op.add_column("automations", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("automations", sa.Column("last_claimed_slot", sa.String(length=64), nullable=True))

    op.add_column("automation_runs", sa.Column("idempotency_key", sa.String(length=128), nullable=True))
    op.add_column("automation_runs", sa.Column("worker_id", sa.String(length=64), nullable=True))
    op.add_column(
        "automation_runs",
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column("automation_runs", sa.Column("error_message", sa.Text(), nullable=True))
    op.add_column("automation_runs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("automation_runs", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint("uq_automation_runs_idempotency_key", "automation_runs", ["idempotency_key"])


def downgrade() -> None:
    op.drop_constraint("uq_automation_runs_idempotency_key", "automation_runs", type_="unique")
    op.drop_column("automation_runs", "completed_at")
    op.drop_column("automation_runs", "started_at")
    op.drop_column("automation_runs", "error_message")
    op.drop_column("automation_runs", "attempt_count")
    op.drop_column("automation_runs", "worker_id")
    op.drop_column("automation_runs", "idempotency_key")

    op.drop_column("automations", "last_claimed_slot")
    op.drop_column("automations", "locked_until")

    op.drop_index("ix_oauth_state_nonces_expires", table_name="oauth_state_nonces")
    op.drop_table("oauth_state_nonces")
