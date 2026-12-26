"""notification preferences: one row per user, category and channel

Revision ID: notify_0005
Revises: notify_0004

Only choices a person made are stored; everything else follows the category's defaults in code
(``tsp.notify.prefs``). Not tenant data: rows belong to a person, not to an organization.
"""

import sqlalchemy as sa
from alembic import op

revision = "notify_0005b"
down_revision = "notify_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notification_preferences",
        sa.Column("user_sub", sa.Text, nullable=False),
        sa.Column("category", sa.Text, nullable=False),
        sa.Column("channel", sa.Text, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("user_sub", "category", "channel"),
    )


def downgrade() -> None:
    op.drop_table("notification_preferences")
