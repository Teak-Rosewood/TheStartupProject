"""gift links remember when they were made

Revision ID: paywall_0004
Revises: paywall_0003

The daily limit on gift links counted every link that had not yet expired, so it held for as long as
the links lasted. Counting by day needs to know when each was made. Existing links get the time of
this migration.
"""

import sqlalchemy as sa
from alembic import op

revision = "paywall_0004"
down_revision = "paywall_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pw_gifts",
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("pw_gifts", "created_at")
