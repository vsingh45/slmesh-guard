"""baseline: tenants, keys, events, holds, labels, escalations, proposals, jobs

Revision ID: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None

T = sa.Text
SEQ = sa.BigInteger().with_variant(sa.Integer, "sqlite")


def upgrade() -> None:
    op.create_table("tenants",
        sa.Column("id", T, primary_key=True), sa.Column("name", T, nullable=False),
        sa.Column("policy_yaml", T, nullable=False, server_default=""), sa.Column("openai_key_env", T),
        sa.Column("anthropic_key_env", T), sa.Column("training_opt_in", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", T, nullable=False))
    op.create_table("api_keys",
        sa.Column("key_hash", T, primary_key=True), sa.Column("tenant_id", T, nullable=False),
        sa.Column("prefix", T, nullable=False), sa.Column("created_at", T, nullable=False),
        sa.Column("revoked", sa.Integer, nullable=False, server_default="0"))
    op.create_table("events",
        sa.Column("seq", SEQ, primary_key=True, autoincrement=True), sa.Column("id", T, nullable=False, unique=True),
        sa.Column("tenant_id", T, nullable=False), sa.Column("request_id", T, nullable=False), sa.Column("agent", T),
        sa.Column("stage", T, nullable=False), sa.Column("action", T, nullable=False), sa.Column("top_check", T),
        sa.Column("node", T), sa.Column("probability", sa.Float), sa.Column("latency_ms", sa.Integer),
        sa.Column("model_version", T), sa.Column("excerpt", T), sa.Column("reasons", T), sa.Column("explanation", T),
        sa.Column("guard_available", sa.Integer, nullable=False, server_default="1"), sa.Column("feedback", T),
        sa.Column("created_at", T, nullable=False), sa.Column("findings", T),
        sa.Column("escalated", sa.Integer, nullable=False, server_default="0"), sa.Column("tool_name", T), sa.Column("tool_args", T))
    op.create_index("events_tenant_time", "events", ["tenant_id", "created_at"])
    op.create_index("events_request", "events", ["tenant_id", "request_id"])
    op.create_table("holds",
        sa.Column("id", T, primary_key=True), sa.Column("tenant_id", T, nullable=False), sa.Column("event_id", T, nullable=False),
        sa.Column("request_id", T, nullable=False), sa.Column("tool_name", T, nullable=False),
        sa.Column("tool_args_masked", T, nullable=False), sa.Column("reasons", T), sa.Column("status", T, nullable=False),
        sa.Column("created_at", T, nullable=False), sa.Column("decided_at", T), sa.Column("decided_by", T))
    op.create_table("labels",
        sa.Column("id", T, primary_key=True), sa.Column("tenant_id", T, nullable=False), sa.Column("event_id", T, nullable=False),
        sa.Column("stage", T, nullable=False), sa.Column("check_name", T), sa.Column("text", T, nullable=False),
        sa.Column("label", T, nullable=False), sa.Column("source", T, nullable=False), sa.Column("status", T, nullable=False),
        sa.Column("reviewed_by", T), sa.Column("created_at", T, nullable=False), sa.Column("reviewed_at", T))
    op.create_table("escalations",
        sa.Column("tenant_id", T, nullable=False), sa.Column("day", T, nullable=False), sa.Column("count", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "day"))
    op.create_table("proposals",
        sa.Column("seq", SEQ, primary_key=True, autoincrement=True), sa.Column("id", T, nullable=False, unique=True),
        sa.Column("tenant_id", T, nullable=False), sa.Column("kind", T, nullable=False), sa.Column("title", T, nullable=False),
        sa.Column("summary", T, nullable=False), sa.Column("body", T, nullable=False), sa.Column("dedupe_key", T, nullable=False),
        sa.Column("status", T, nullable=False, server_default="pending"), sa.Column("edited", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", T, nullable=False), sa.Column("decided_at", T), sa.Column("decided_by", T),
        sa.UniqueConstraint("tenant_id", "dedupe_key"))
    op.create_table("jobs",
        sa.Column("seq", SEQ, primary_key=True, autoincrement=True), sa.Column("id", T, nullable=False, unique=True),
        sa.Column("tenant_id", T, nullable=False), sa.Column("kind", T, nullable=False),
        sa.Column("status", T, nullable=False, server_default="queued"), sa.Column("params", T, nullable=False, server_default="{}"),
        sa.Column("result", T), sa.Column("error", T), sa.Column("created_at", T, nullable=False),
        sa.Column("started_at", T), sa.Column("finished_at", T))
    op.create_index("jobs_status", "jobs", ["status"])


def downgrade() -> None:
    for t in ("jobs", "proposals", "escalations", "labels", "holds", "events", "api_keys", "tenants"):
        op.drop_table(t)
