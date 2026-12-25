"""translation memory: approved segment translations reused across stories

Revision ID: cms_0007b
Revises: cms_0006
"""

import sqlalchemy as sa
from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "cms_0007b"
down_revision = "cms_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cms_tm",
        sa.Column("org_id", sa.Text, primary_key=True),
        sa.Column("src_lang", sa.Text, primary_key=True),
        sa.Column("tgt_lang", sa.Text, primary_key=True),
        sa.Column("src_hash", sa.Text, primary_key=True),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("target", sa.Text, nullable=False),
        sa.Column("uses", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    for stmt in org_policy_sql("cms_tm"):
        op.execute(stmt)


def downgrade() -> None:
    for stmt in drop_org_policy_sql("cms_tm"):
        op.execute(stmt)
    op.drop_table("cms_tm")
