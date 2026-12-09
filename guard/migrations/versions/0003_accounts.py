"""dashboard users, workspace memberships with roles, sessions, audit log

Revision ID: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
T = sa.Text
SEQ = sa.BigInteger().with_variant(sa.Integer, "sqlite")


def upgrade() -> None:
    op.create_table("users",
        sa.Column("id", T, primary_key=True), sa.Column("email", T, nullable=False, unique=True),
        sa.Column("password_hash", T, nullable=False), sa.Column("name", T), sa.Column("created_at", T, nullable=False),
        sa.Column("disabled", sa.Integer, nullable=False, server_default="0"))
    op.create_table("memberships",
        sa.Column("user_id", T, nullable=False), sa.Column("tenant_id", T, nullable=False), sa.Column("role", T, nullable=False),
        sa.Column("created_at", T, nullable=False), sa.PrimaryKeyConstraint("user_id", "tenant_id"))
    op.create_index("memberships_tenant", "memberships", ["tenant_id"])
    op.create_table("sessions",
        sa.Column("token_hash", T, primary_key=True), sa.Column("user_id", T, nullable=False), sa.Column("tenant_id", T, nullable=False),
        sa.Column("created_at", T, nullable=False), sa.Column("expires_at", T, nullable=False))
    op.create_table("audit_log",
        sa.Column("seq", SEQ, primary_key=True, autoincrement=True), sa.Column("id", T, nullable=False, unique=True),
        sa.Column("tenant_id", T, nullable=False), sa.Column("actor", T, nullable=False), sa.Column("action", T, nullable=False),
        sa.Column("target", T), sa.Column("detail", T), sa.Column("at", T, nullable=False))
    op.create_index("audit_tenant", "audit_log", ["tenant_id", "seq"])


def downgrade() -> None:
    for t in ("audit_log", "sessions", "memberships", "users"):
        op.drop_table(t)
