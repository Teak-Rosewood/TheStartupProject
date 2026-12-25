"""quiet hours, push batching and the held-push queue

Revision ID: notify_0006
Revises: notify_0005b
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "notify_0006"
down_revision = "notify_0005b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notification_settings",
        sa.Column("user_sub", sa.Text, primary_key=True),
        sa.Column("timezone", sa.Text, server_default="UTC", nullable=False),
        sa.Column("quiet_start", sa.Time),
        sa.Column("quiet_end", sa.Time),
        sa.Column("batch_minutes", sa.Integer),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "(quiet_start IS NULL) = (quiet_end IS NULL)", name="ck_notification_settings_quiet"
        ),
        sa.CheckConstraint(
            "batch_minutes IS NULL OR batch_minutes BETWEEN 1 AND 1440",
            name="ck_notification_settings_batch",
        ),
    )
    op.create_table(
        "held_pushes",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("user_sub", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text, server_default="", nullable=False),
        sa.Column("data", JSONB, server_default="{}", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("send_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_held_pushes_due",
        "held_pushes",
        ["send_after"],
        postgresql_where=sa.text("sent_at IS NULL"),
    )
    op.create_index("ix_held_pushes_user_sub", "held_pushes", ["user_sub"])


def downgrade() -> None:
    op.drop_table("held_pushes")
    op.drop_table("notification_settings")
