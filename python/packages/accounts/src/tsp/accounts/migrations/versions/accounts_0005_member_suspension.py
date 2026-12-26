"""suspending a member without removing them

Revision ID: accounts_0005
Revises: accounts_0004

A suspended member keeps their place (and seat) but cannot act in the organization until
reactivated. Both columns are nullable; no data changes.
"""

import sqlalchemy as sa
from alembic import op

revision = "accounts_0005"
down_revision = "accounts_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("memberships", sa.Column("suspended_at", sa.DateTime(timezone=True)))
    op.add_column("memberships", sa.Column("suspended_reason", sa.Text))


def downgrade() -> None:
    op.drop_column("memberships", "suspended_reason")
    op.drop_column("memberships", "suspended_at")
