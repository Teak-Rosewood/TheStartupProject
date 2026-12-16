"""CloudWatch metrics for the job queues: how long due jobs wait, and how many die.

``queue_stats`` reads, per queue, how long the oldest due job has waited, how many jobs are due,
how many are running and how many died in the last 24 hours. ``QueueMetrics`` sends those every
minute to CloudWatch (namespace ``TSP/Jobs``, dimension ``Queue``) from a background task in the
process, not from a job: a backed-up queue would otherwise delay the very metric that shows it.

When the default queue's age keeps crossing its alarm while the API runs the worker inline, that is
the signal to move the worker out of the API (``TSP_JOBS_INLINE=0`` and a separate
``tsp-jobs worker`` service; see docs/modules/jobs-notify.md).

``cloudwatch`` is a boto3 CloudWatch client; its blocking calls run in a thread, and a failed read or
send is logged and dropped, never raised into the app.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

log = logging.getLogger("tsp.jobs.metrics")

NAMESPACE = "TSP/Jobs"


@dataclass(frozen=True)
class QueueStats:
    queue: str
    oldest_due_seconds: float  # how long the oldest due queued job has waited; 0 when none
    due: int  # queued and due now
    running: int
    dead_24h: int  # failed for good in the last 24 hours


async def queue_stats(session: Any, *, queues: tuple[str, ...] = ("default",)) -> list[QueueStats]:
    """One row per queue that has jobs, plus each queue in ``queues`` even when it has none, so
    its metric reads 0 instead of going missing. Ordered by queue name."""
    rows = (
        await session.execute(
            text(
                "SELECT queue, "
                "COALESCE(EXTRACT(EPOCH FROM now() - "
                "min(run_at) FILTER (WHERE status = 'queued' AND run_at <= now())), 0), "
                "count(*) FILTER (WHERE status = 'queued' AND run_at <= now()), "
                "count(*) FILTER (WHERE status = 'running'), "
                "count(*) FILTER (WHERE status = 'dead' AND finished_at > now() - interval '24 hours') "
                "FROM jobs WHERE status IN ('queued', 'running') "
                "OR (status = 'dead' AND finished_at > now() - interval '24 hours') "
                "GROUP BY queue"
            )
        )
    ).all()
    found = {
        r[0]: QueueStats(r[0], max(0.0, float(r[1])), int(r[2]), int(r[3]), int(r[4])) for r in rows
    }
    for q in queues:
        found.setdefault(q, QueueStats(q, 0.0, 0, 0, 0))
    return [found[q] for q in sorted(found)]


def datums(stats: list[QueueStats]) -> list[dict[str, Any]]:
    """The ``MetricData`` for ``put_metric_data``: four metrics per queue."""
    out: list[dict[str, Any]] = []
    for s in stats:
        dims = [{"Name": "Queue", "Value": s.queue}]
        out += [
            {
                "MetricName": "QueueAgeSeconds",
                "Dimensions": dims,
                "Value": s.oldest_due_seconds,
                "Unit": "Seconds",
            },
            {"MetricName": "JobsDue", "Dimensions": dims, "Value": s.due, "Unit": "Count"},
            {"MetricName": "JobsRunning", "Dimensions": dims, "Value": s.running, "Unit": "Count"},
            {"MetricName": "JobsDead", "Dimensions": dims, "Value": s.dead_24h, "Unit": "Count"},
        ]
    return out


class QueueMetrics:
    """Send ``queue_stats`` to CloudWatch every ``interval`` seconds while the app runs."""

    _PER_CALL = 1000  # CloudWatch takes up to 1000 datums in one put_metric_data call

    def __init__(
        self,
        cloudwatch: Any,
        *,
        namespace: str = NAMESPACE,
        interval: float = 60,
        queues: tuple[str, ...] = ("default",),
    ) -> None:
        self._cw, self.namespace, self.interval, self.queues = (
            cloudwatch,
            namespace,
            interval,
            queues,
        )

    async def publish(self, db: Any) -> list[QueueStats]:
        """Read the queues once and send what was read. Returns the stats, or [] when either failed."""
        try:
            async with db.session() as s:
                stats = await queue_stats(s, queues=self.queues)
        except Exception:
            log.exception("could not read job queue stats")
            return []
        data = datums(stats)
        try:
            for i in range(0, len(data), self._PER_CALL):
                await asyncio.to_thread(
                    self._cw.put_metric_data,
                    Namespace=self.namespace,
                    MetricData=data[i : i + self._PER_CALL],
                )
        except Exception:
            log.exception("could not publish job queue metrics")
            return []
        return stats

    async def run(self, db: Any) -> None:
        """Publish now and then every ``interval`` seconds until cancelled."""
        while True:
            await self.publish(db)
            await asyncio.sleep(self.interval)

    def lifespan(self) -> Callable[[Any], Any]:
        """For ``create_app(background=[...])``: publish while the app runs, using its database."""

        @contextlib.asynccontextmanager
        async def run(app: Any) -> AsyncIterator[None]:
            db = getattr(app.state, "db", None)
            task = (
                asyncio.create_task(self.run(db), name="tsp-jobs-metrics")
                if db is not None
                else None
            )
            try:
                yield
            finally:
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

        return run
