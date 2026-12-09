"""agent runs and per-workspace agent settings (Phase 5)

Revision ID: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
T = sa.Text


def upgrade() -> None:
    op.create_table("agent_runs",
        sa.Column("seq", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("id", T, nullable=False, unique=True), sa.Column("tenant_id", T, nullable=False),
        sa.Column("kind", T, nullable=False), sa.Column("goal", T, nullable=False),
        sa.Column("status", T, nullable=False, server_default="queued"),
        sa.Column("requested_by", T), sa.Column("provider", T), sa.Column("model", T),
        sa.Column("steps", T), sa.Column("answer", T), sa.Column("proposal_ids", T), sa.Column("error", T),
        sa.Column("tokens_in", sa.Integer, nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", T, nullable=False), sa.Column("finished_at", T))
    op.create_index("ix_agent_runs_tenant", "agent_runs", ["tenant_id", "seq"])
    op.add_column("tenants", sa.Column("agent_enabled", sa.Integer, nullable=False, server_default="0"))
    op.add_column("tenants", sa.Column("agent_provider", T))
    op.add_column("tenants", sa.Column("agent_model", T))
    op.add_column("tenants", sa.Column("agent_runs_per_day", sa.Integer, nullable=False, server_default="20"))
    op.add_column("tenants", sa.Column("agent_tokens_per_day", sa.Integer, nullable=False, server_default="200000"))


def downgrade() -> None:
    for c in ("agent_tokens_per_day", "agent_runs_per_day", "agent_model", "agent_provider", "agent_enabled"):
        op.drop_column("tenants", c)
    op.drop_index("ix_agent_runs_tenant", "agent_runs")
    op.drop_table("agent_runs")
