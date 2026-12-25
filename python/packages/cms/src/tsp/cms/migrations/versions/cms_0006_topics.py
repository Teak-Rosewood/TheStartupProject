"""Topics on content items, for the public topic pages and related stories.

Revision ID: cms_0006
Revises: cms_0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "cms_0006"
down_revision = "cms_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "cms_items",
        sa.Column("topics", postgresql.ARRAY(sa.Text), nullable=False, server_default="{}"),
    )
    op.create_index("ix_cms_items_topics", "cms_items", ["topics"], postgresql_using="gin")


def downgrade() -> None:
    op.drop_index("ix_cms_items_topics", table_name="cms_items")
    op.drop_column("cms_items", "topics")
