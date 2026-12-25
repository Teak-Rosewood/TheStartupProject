"""free quota per topic

Revision ID: paywall_0005
Revises: paywall_0004

A policy with ``per_topic`` counts a reader's free items separately for each topic (the item's
first topic; items without one share a bucket), so "3 free stories a month" becomes "3 a month in
each topic". Reads remember the topic they were counted under.
"""

import sqlalchemy as sa
from alembic import op

revision = "paywall_0005"
down_revision = "paywall_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pw_policies", sa.Column("per_topic", sa.Boolean, nullable=False, server_default="false")
    )
    op.add_column("pw_reads", sa.Column("topic", sa.Text, nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("pw_reads", "topic")
    op.drop_column("pw_policies", "per_topic")
