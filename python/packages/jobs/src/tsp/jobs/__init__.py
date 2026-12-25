"""Background jobs on Postgres."""

from pathlib import Path

from .api import build_admin_router
from .dead import DeadJob, dead_summary, list_dead, purge_dead, retry_dead
from .metrics import QueueMetrics, QueueStats, queue_stats
from .models import CronJob, Job
from .registry import JobContext, JobRegistry, enqueue, release_key
from .schedule import next_run, parse_schedule
from .worker import (
    Worker,
    claim_jobs,
    fail_job,
    finish_job,
    release_job,
    renew_lease,
    worker_lifespan,
)

__all__ = [
    "CronJob",
    "DeadJob",
    "Job",
    "JobContext",
    "JobRegistry",
    "QueueMetrics",
    "QueueStats",
    "Worker",
    "build_admin_router",
    "claim_jobs",
    "dead_summary",
    "list_dead",
    "purge_dead",
    "retry_dead",
    "enqueue",
    "release_key",
    "fail_job",
    "finish_job",
    "release_job",
    "renew_lease",
    "migrations_path",
    "next_run",
    "parse_schedule",
    "queue_stats",
    "worker_lifespan",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.jobs"])``."""
    return Path(__file__).parent / "migrations" / "versions"
