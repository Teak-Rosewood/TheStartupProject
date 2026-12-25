"""jobs.priority

Higher numbers run first among the jobs that are due; the default 0 keeps today's order (oldest
first). Additive: old rows get 0 and old workers ignore the column.

Revision ID: jobs_0004
Revises: jobs_0003
"""

import sqlalchemy as sa
from alembic import op

revision = "jobs_0004"
down_revision = "jobs_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jobs", sa.Column("priority", sa.SmallInteger, server_default="0", nullable=False)
    )
    op.create_index(
        "ix_jobs_queue_status_priority_run_at",
        "jobs",
        ["queue", "status", sa.text("priority DESC"), "run_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_jobs_queue_status_priority_run_at", table_name="jobs")
    op.drop_column("jobs", "priority")
