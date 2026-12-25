"""digest preferences: topics and a preferred send hour

Revision ID: notify_0005
Revises: notify_0004

``topics`` narrows the weekly digest to those topics (none means everything); ``send_hour`` and
``tz`` say when in the reader's day it should arrive.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "notify_0005"
down_revision = "notify_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "email_preferences",
        sa.Column("topics", postgresql.ARRAY(sa.Text), nullable=False, server_default="{}"),
    )
    op.add_column("email_preferences", sa.Column("send_hour", sa.Integer))
    op.add_column("email_preferences", sa.Column("tz", sa.Text))
    op.create_check_constraint(
        "ck_email_preferences_send_hour",
        "email_preferences",
        "send_hour IS NULL OR (send_hour >= 0 AND send_hour <= 23)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_email_preferences_send_hour", "email_preferences")
    op.drop_column("email_preferences", "tz")
    op.drop_column("email_preferences", "send_hour")
    op.drop_column("email_preferences", "topics")
