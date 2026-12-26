"""retention policies

Revision ID: compliance_0003
Revises: compliance_0002

One row per data class whose retention an operator changed or switched off, plus when the purge
last ran for it. A class with no row uses the default written in code.
"""

import sqlalchemy as sa
from alembic import op

revision = "compliance_0003"
down_revision = "compliance_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retention_policies",
        sa.Column("data_class", sa.Text, primary_key=True),
        sa.Column("days", sa.Integer),  # null: the class's default
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_deleted", sa.Integer),
    )


def downgrade() -> None:
    op.drop_table("retention_policies")
