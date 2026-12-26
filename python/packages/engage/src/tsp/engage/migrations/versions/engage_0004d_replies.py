"""threaded replies on accepted takes

Revision ID: engage_0004d
Revises: engage_0004c

One row per reply. A reply belongs to a take (and is deleted with it) and may answer another reply
of the same take; ``depth`` is 1 for a reply to the take itself. Replies are off until
``EngageConfig.reply_depth`` is set. Per organization, so the table has the same row-level
security as the others. Rollback drops the table and the replies in it.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "engage_0004d"
down_revision = "engage_0004c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "en_replies",
        sa.Column(
            "id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("item_id", sa.Text, nullable=False),
        sa.Column(
            "take_id",
            UUID(as_uuid=True),
            sa.ForeignKey("en_submissions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_id", UUID(as_uuid=True), sa.ForeignKey("en_replies.id", ondelete="CASCADE")
        ),
        sa.Column("depth", sa.Integer, nullable=False),
        sa.Column("user_id", sa.Text, nullable=False),
        sa.Column("author_name", sa.Text, server_default="", nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("status", sa.Text, server_default="accepted", nullable=False),
        sa.Column("reason", sa.Text, server_default="", nullable=False),
        # clock_timestamp, not now(): replies made in one transaction still keep their order
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()")
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_en_replies_take", "en_replies", ["take_id", "created_at"])
    op.create_index("ix_en_replies_user", "en_replies", ["user_id"])
    for stmt in org_policy_sql("en_replies"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("en_replies"):
        op.execute(stmt)
    op.drop_table("en_replies")
