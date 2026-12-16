"""paywall policies remember when they were made

Revision ID: paywall_0003
Revises: paywall_0002

With more than one active policy for an organization, the paywall used to take the first one by its
random id. It now prefers a policy that names the item's type over a catch-all one, then the newest,
so it needs to know when each policy was made. Existing policies get the time of this migration.
"""

import sqlalchemy as sa
from alembic import op

revision = "paywall_0003"
down_revision = "paywall_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pw_policies",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("pw_policies", "created_at")
