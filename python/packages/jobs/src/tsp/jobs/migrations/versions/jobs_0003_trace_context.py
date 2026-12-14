"""jobs.trace_context

Keeps the W3C trace headers of the request that enqueued a job, so the job's span can link back
to it when tracing is on (docs/aws/08-observability.md). Nullable and additive: old rows and old
workers ignore it, and it stays empty while tracing is off.

Revision ID: jobs_0003
Revises: jobs_0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "jobs_0003"
down_revision = "jobs_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("trace_context", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "trace_context")
