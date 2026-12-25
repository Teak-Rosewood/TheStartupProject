"""Background jobs on Postgres."""

from pathlib import Path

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
    "Job",
    "JobContext",
    "JobRegistry",
    "QueueMetrics",
    "QueueStats",
    "Worker",
    "claim_jobs",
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
