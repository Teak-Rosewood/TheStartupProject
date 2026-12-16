"""feedback

Revision ID: growth_0002
Revises: growth_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "growth_0002"
down_revision = "growth_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "feedback",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("user_sub", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("path", sa.Text),
        sa.CheckConstraint("kind IN ('bug', 'idea', 'praise', 'other')", name="ck_feedback_kind"),
    )
    op.create_index("ix_feedback_created_at", "feedback", ["created_at"])
    op.create_index("ix_feedback_user_sub", "feedback", ["user_sub"])


def downgrade() -> None:
    op.drop_table("feedback")
