"""row-level security on runs, steps and events

Revision ID: pipeline_0003
Revises: pipeline_0002

Runs hold each organization's inputs, outputs and model spend. Postgres now shows a transaction only
the runs of the organization it is scoped to (tsp.db.scope_org), or all of them for maintenance
(tsp.db.scope_all_orgs). Steps and trace events inherit their run's visibility. Prompts and eval
runs are shared by every organization and stay as they are. No data changes.
"""

from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "pipeline_0003"
down_revision = "pipeline_0002"
branch_labels = None
depends_on = None

CHILDREN = ("pl_steps", "pl_events")
RUN_USING = "EXISTS (SELECT 1 FROM pl_runs r WHERE r.id = run_id)"


def upgrade() -> None:
    stmts = org_policy_sql("pl_runs")
    stmts += [s for t in CHILDREN for s in org_policy_sql(t, using=RUN_USING)]
    for stmt in stmts:
        op.execute(stmt)


def downgrade() -> None:
    stmts = [s for t in reversed(CHILDREN) for s in drop_org_policy_sql(t)]
    stmts += drop_org_policy_sql("pl_runs")
    for stmt in stmts:
        op.execute(stmt)
