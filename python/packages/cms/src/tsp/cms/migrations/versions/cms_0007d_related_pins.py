"""manual related-story pins

Revision ID: cms_0007d
Revises: cms_0007c

An editor pins stories under another story: ``item_id`` shows ``related_id`` first, in
``position`` order. Both ends are deleted with their story. Per organization, with the same
row-level security as the other CMS tables. Rollback drops the table and its pins.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "cms_0007d"
down_revision = "cms_0007c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cms_related_pins",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column(
            "item_id",
            UUID(as_uuid=True),
            sa.ForeignKey("cms_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "related_id",
            UUID(as_uuid=True),
            sa.ForeignKey("cms_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("pinned_by", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("item_id", "related_id", name="uq_cms_related_pins"),
        sa.CheckConstraint("item_id <> related_id", name="ck_cms_related_pins_self"),
    )
    for stmt in org_policy_sql("cms_related_pins"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("cms_related_pins"):
        op.execute(stmt)
    op.drop_table("cms_related_pins")
