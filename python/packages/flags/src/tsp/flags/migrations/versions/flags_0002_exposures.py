"""flag exposures: who was shown which side of a rollout

Revision ID: flags_0002
Revises: flags_0001
"""

import sqlalchemy as sa
from alembic import op

revision = "flags_0002"
down_revision = "flags_0001"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "flag_exposures",
        sa.Column("flag_key", sa.Text, nullable=False),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("first_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("last_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("hits", sa.BigInteger, server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("flag_key", "subject", "enabled"),
    )


def downgrade() -> None:
    op.drop_table("flag_exposures")
