"""scheduled flag changes

Revision ID: flags_0003
Revises: flags_0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "flags_0003"
down_revision = "flags_0002"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "flag_schedules",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("flag_key", sa.Text, nullable=False),
        sa.Column("change", JSONB, nullable=False),
        sa.Column("apply_at", TS, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("created_by", sa.Text),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("applied_at", TS),
        sa.Column("cancelled_at", TS),
        sa.Column("error", sa.Text),
    )
    op.create_index(
        "ix_flag_schedules_due",
        "flag_schedules",
        ["apply_at"],
        postgresql_where=sa.text("applied_at IS NULL AND cancelled_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("flag_schedules")
