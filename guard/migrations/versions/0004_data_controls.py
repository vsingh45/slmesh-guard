"""per-tenant retention

Revision ID: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.add_column("tenants", sa.Column("retention_days", sa.Integer, nullable=False, server_default="90"))


def downgrade() -> None:
    op.drop_column("tenants", "retention_days")
