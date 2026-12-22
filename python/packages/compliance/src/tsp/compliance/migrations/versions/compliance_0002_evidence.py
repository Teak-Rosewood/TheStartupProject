"""append-only evidence

Revision ID: compliance_0002
Revises: compliance_0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "compliance_0002"
down_revision = "compliance_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evidence",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("period", sa.Text, nullable=False),
        sa.Column("collector", sa.Text, nullable=False),
        sa.Column(
            "collected_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("data", postgresql.JSONB, nullable=False),
        sa.Column("sha256", sa.Text, nullable=False),
    )
    op.create_index("ix_evidence_period_collector", "evidence", ["period", "collector"])
    op.execute("""
        CREATE OR REPLACE FUNCTION tsp_evidence_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'evidence is append-only'; END $$
    """)
    op.execute("""
        CREATE TRIGGER evidence_no_update_delete BEFORE UPDATE OR DELETE ON evidence
        FOR EACH ROW EXECUTE FUNCTION tsp_evidence_immutable()
    """)
    op.execute("""
        CREATE TRIGGER evidence_no_truncate BEFORE TRUNCATE ON evidence
        FOR EACH STATEMENT EXECUTE FUNCTION tsp_evidence_immutable()
    """)


def downgrade() -> None:
    op.drop_table("evidence")
    op.execute("DROP FUNCTION IF EXISTS tsp_evidence_immutable()")
