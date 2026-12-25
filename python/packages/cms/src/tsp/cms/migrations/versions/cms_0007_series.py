"""Series: ordered groups of stories.

Revision ID: cms_0007
Revises: cms_0006

A series (``cms_series``) has a slug unique per organization. ``cms_series_items`` puts items in
order; an item belongs to at most one series. Both have row-level security, the second through its
series.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "cms_0007"
down_revision = "cms_0006"
branch_labels = None
depends_on = None

SERIES_USING = "EXISTS (SELECT 1 FROM cms_series s WHERE s.id = series_id)"


def upgrade() -> None:
    op.create_table(
        "cms_series",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("slug", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("org_id", "slug", name="uq_cms_series_slug"),
    )
    op.create_table(
        "cms_series_items",
        sa.Column(
            "series_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cms_series.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cms_items.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("position", sa.Integer, nullable=False),
        sa.UniqueConstraint("item_id", name="uq_cms_series_items_item"),
    )
    for stmt in org_policy_sql("cms_series"):
        op.execute(stmt)
    for stmt in org_policy_sql("cms_series_items", using=SERIES_USING):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("cms_series_items"):
        op.execute(stmt)
    for stmt in drop_org_policy_sql("cms_series"):
        op.execute(stmt)
    op.drop_table("cms_series_items")
    op.drop_table("cms_series")
