"""poll answers can be a choice

Revision ID: engage_0004e
Revises: engage_0004d

Adds a nullable ``picks`` column to poll answers, holding the option numbers a reader chose on a
single or multiple choice poll, and lets a poll be of kind ``single`` or ``multi``. Existing polls
and answers are untouched. Rollback deletes the choice polls (their answers go with them) before it
narrows the kind check again, and drops the column.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "engage_0004e"
down_revision = "engage_0004d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("en_responses", sa.Column("picks", JSONB, nullable=True))
    op.drop_constraint("ck_en_polls_kind", "en_polls")
    op.create_check_constraint(
        "ck_en_polls_kind", "en_polls", "kind IN ('scale1d', 'scale2d', 'single', 'multi')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM en_polls WHERE kind IN ('single', 'multi')")
    op.drop_constraint("ck_en_polls_kind", "en_polls")
    op.create_check_constraint("ck_en_polls_kind", "en_polls", "kind IN ('scale1d', 'scale2d')")
    op.drop_column("en_responses", "picks")
