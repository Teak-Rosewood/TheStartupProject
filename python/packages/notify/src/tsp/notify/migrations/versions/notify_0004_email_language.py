"""email preferences remember the reader's language

Revision ID: notify_0004
Revises: notify_0003

``lang`` is set when a reader picks a language for marketing mail; no value means the site's
default language.
"""

import sqlalchemy as sa
from alembic import op

revision = "notify_0004"
down_revision = "notify_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("email_preferences", sa.Column("lang", sa.Text))


def downgrade() -> None:
    op.drop_column("email_preferences", "lang")
