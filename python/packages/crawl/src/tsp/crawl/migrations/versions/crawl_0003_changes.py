"""change tracking for incremental recrawls

Revision ID: crawl_0003
Revises: crawl_0002

Pages remember the ``lastmod`` their sitemap gave when they were last fetched, so a recrawl can leave
alone the pages the sitemap says did not change, and what happened to each page at its last fetch
(``new``, ``changed``, ``unchanged``, ``gone``) with when it last changed. A source keeps a summary
of its last plan. Existing rows start empty.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "crawl_0003"
down_revision = "crawl_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("crawl_pages", sa.Column("sitemap_lastmod", sa.Text))
    op.add_column("crawl_pages", sa.Column("lastmod_seen", sa.Text))
    op.add_column("crawl_pages", sa.Column("change", sa.Text))
    op.add_column("crawl_pages", sa.Column("changed_at", sa.DateTime(timezone=True)))
    op.add_column("crawl_sources", sa.Column("last_plan", JSONB))
    op.create_index("ix_crawl_pages_source_changed", "crawl_pages", ["source_id", "changed_at"])


def downgrade() -> None:
    op.drop_index("ix_crawl_pages_source_changed", "crawl_pages")
    op.drop_column("crawl_sources", "last_plan")
    for col in ("changed_at", "change", "lastmod_seen", "sitemap_lastmod"):
        op.drop_column("crawl_pages", col)
