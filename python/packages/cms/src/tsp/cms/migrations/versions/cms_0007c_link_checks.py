"""link checks on published stories

Revision ID: cms_0007c
Revises: cms_0007b

``cms_link_checks`` keeps the latest result for each link in an item: one row per (item, url).
``cms_items.links_checked_at`` says when the item was last checked, so the job takes the stalest
first. The table is per organization and has the same row-level security as the others. Rollback
drops the table and the column.
"""

import sqlalchemy as sa
from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "cms_0007c"
down_revision = "cms_0007b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cms_items", sa.Column("links_checked_at", sa.DateTime(timezone=True)))
    op.create_table(
        "cms_link_checks",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column(
            "item_id",
            sa.dialects.postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cms_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),  # internal | external
        sa.Column("state", sa.Text, nullable=False),  # ok | broken | unreachable | restricted
        sa.Column("status", sa.Integer),
        sa.Column("detail", sa.Text, server_default="", nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("item_id", "url", name="uq_cms_link_checks"),
    )
    op.create_index("ix_cms_link_checks_state", "cms_link_checks", ["org_id", "state"])
    for stmt in org_policy_sql("cms_link_checks"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("cms_link_checks"):
        op.execute(stmt)
    op.drop_table("cms_link_checks")
    op.drop_column("cms_items", "links_checked_at")
