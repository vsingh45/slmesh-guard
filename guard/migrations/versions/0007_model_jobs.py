"""model jobs: an admin asks for a retrain, reviews the result, and releases it or rolls back

Revision ID: 0007
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.create_table(
        "model_jobs",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("stage", sa.Text, nullable=False),      # text | tool_call: which of the two models
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("labels_used", sa.Integer), sa.Column("labels_skipped", sa.Integer),
        sa.Column("version", sa.Text), sa.Column("result", sa.Text), sa.Column("note", sa.Text),
        sa.Column("requested_by", sa.Text), sa.Column("requested_at", sa.Text, nullable=False),
        sa.Column("released_by", sa.Text), sa.Column("released_at", sa.Text),
    )


def downgrade() -> None:
    op.drop_table("model_jobs")
