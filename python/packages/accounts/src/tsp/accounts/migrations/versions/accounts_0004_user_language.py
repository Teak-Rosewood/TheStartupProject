"""the language a person reads the app in

Revision ID: accounts_0004
Revises: accounts_0003

A person's choice of interface language (``users.language``), so it follows them across devices.
NULL means they have not chosen one and the browser's language is used.
"""

import sqlalchemy as sa
from alembic import op

revision = "accounts_0004"
down_revision = "accounts_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("language", sa.Text))


def downgrade() -> None:
    op.drop_column("users", "language")
