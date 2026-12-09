"""per-tenant provider keys, stored encrypted (envelope encryption)

Revision ID: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
T = sa.Text


def upgrade() -> None:
    op.create_table("provider_keys",
        sa.Column("tenant_id", T, nullable=False), sa.Column("provider", T, nullable=False),
        sa.Column("ciphertext", T, nullable=False), sa.Column("wrapped_key", T, nullable=False),
        sa.Column("last4", T, nullable=False), sa.Column("created_at", T, nullable=False), sa.Column("created_by", T),
        sa.PrimaryKeyConstraint("tenant_id", "provider"))


def downgrade() -> None:
    op.drop_table("provider_keys")
