"""row-level security on every engage table

Revision ID: engage_0003
Revises: engage_0002

Polls, poll answers, read receipts, streaks, points, badges, onboarding steps and takes hold what
readers did and wrote. Postgres now shows a transaction only the rows of the organization it is
scoped to (tsp.db.scope_org), or all of them for maintenance (tsp.db.scope_all_orgs). Poll answers
inherit their poll's visibility. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "engage_0003"
down_revision = "engage_0002"
branch_labels = None
depends_on = None

TABLES = (
    "en_polls",
    "en_receipts",
    "en_streaks",
    "en_points",
    "en_badges",
    "en_onboarding",
    "en_submissions",
)
RESPONSES_USING = "EXISTS (SELECT 1 FROM en_polls p WHERE p.id = poll_id)"


def upgrade() -> None:
    stmts = [s for t in TABLES for s in org_policy_sql(t)]
    stmts += org_policy_sql("en_responses", using=RESPONSES_USING)
    for stmt in stmts:
        op.execute(stmt)


def downgrade() -> None:
    stmts = drop_org_policy_sql("en_responses")
    stmts += [s for t in reversed(TABLES) for s in drop_org_policy_sql(t)]
    for stmt in stmts:
        op.execute(stmt)
