"""holds remember a digest of the exact arguments, so an approval covers only that call

Revision ID: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.add_column("holds", sa.Column("args_digest", sa.Text))
