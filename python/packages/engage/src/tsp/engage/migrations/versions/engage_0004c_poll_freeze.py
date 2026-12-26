"""polls that are frozen when they close

Revision ID: engage_0004c
Revises: engage_0004b

``frozen_at`` is set by the closing job; ``final`` is the result as it stood then, which is what
the poll keeps showing from then on.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "engage_0004c"
down_revision = "engage_0004b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("en_polls", sa.Column("frozen_at", sa.DateTime(timezone=True)))
    op.add_column("en_polls", sa.Column("final", JSONB))
    op.create_index(
        "ix_en_polls_closing",
        "en_polls",
        ["closes_at"],
        postgresql_where=sa.text("frozen_at IS NULL AND closes_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_en_polls_closing", table_name="en_polls")
    op.drop_column("en_polls", "final")
    op.drop_column("en_polls", "frozen_at")
