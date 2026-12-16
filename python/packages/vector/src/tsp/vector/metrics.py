"""CloudWatch metrics for vector search: search latency and the ingest queue.

``SearchMetrics`` collects the time each search takes and sends it about once a minute as one
``SearchLatency`` metric (milliseconds) with every value and its count, so CloudWatch can give
percentiles such as p95. ``register_metrics_job`` adds a ``vector.metrics`` job that runs every minute
and sends ``IngestQueueAgeSeconds`` (how long the oldest due indexing job has waited) and
``IngestJobsDead`` (indexing jobs that failed for good in the last 24 hours).

``cloudwatch`` is a boto3 CloudWatch client; its blocking calls run in a thread, and a failed send is
logged and dropped, never raised into a search or a job.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import Any

from sqlalchemy import text

from .service import INGEST_JOB

log = logging.getLogger("tsp.vector.metrics")

NAMESPACE = "TSP/Vector"
METRICS_JOB = "vector.metrics"
_VALUES_PER_DATUM = 150  # CloudWatch's limit on distinct values in one datum


def _round_ms(ms: float) -> int:
    """Two significant figures (87, 120, 4300): plenty for a percentile, and few distinct values."""
    n = max(0, round(ms))
    digits = len(str(n))
    return n if digits <= 2 else round(n, 2 - digits)


class SearchMetrics:
    """Search latency for CloudWatch. ``observe`` is called by ``VectorService.search``; ``flush``
    sends what was observed since the last flush, and ``run`` flushes every ``interval`` seconds."""

    def __init__(self, cloudwatch: Any, *, namespace: str = NAMESPACE, interval: float = 60):
        self._cw, self.namespace, self.interval = cloudwatch, namespace, interval
        self._ms: Counter[int] = Counter()

    def observe(self, seconds: float) -> None:
        self._ms[_round_ms(seconds * 1000)] += 1

    def datums(self) -> list[dict[str, Any]]:
        """The ``MetricData`` for what was observed so far, and forget it."""
        counts, self._ms = sorted(self._ms.items()), Counter()
        return [
            {
                "MetricName": "SearchLatency",
                "Unit": "Milliseconds",
                "Values": [float(v) for v, _ in part],
                "Counts": [float(c) for _, c in part],
            }
            for part in (
                counts[i : i + _VALUES_PER_DATUM] for i in range(0, len(counts), _VALUES_PER_DATUM)
            )
        ]

    async def flush(self) -> None:
        data = self.datums()
        if not data:
            return
        try:
            await asyncio.to_thread(
                self._cw.put_metric_data, Namespace=self.namespace, MetricData=data
            )
        except Exception:
            log.exception("could not publish vector search metrics")

    async def run(self) -> None:
        """Flush every ``interval`` seconds until cancelled; what is left is flushed on the way out."""
        try:
            while True:
                await asyncio.sleep(self.interval)
                await self.flush()
        finally:
            await asyncio.shield(self.flush())


async def ingest_stats(session: Any) -> tuple[float, int]:
    """(seconds the oldest due queued indexing job has waited, indexing jobs dead in the last day)."""
    row = (
        await session.execute(
            text(
                "SELECT COALESCE(EXTRACT(EPOCH FROM now() - "
                "(min(run_at) FILTER (WHERE status = 'queued' AND run_at <= now()))), 0), "
                "count(*) FILTER (WHERE status = 'dead' AND finished_at > now() - interval '24 hours') "
                "FROM jobs WHERE name = :name"
            ),
            {"name": INGEST_JOB},
        )
    ).one()
    return float(row[0]), int(row[1])


def register_metrics_job(registry: Any, cloudwatch: Any, *, namespace: str = NAMESPACE) -> None:
    """``vector.metrics`` every minute: the ingest queue's age and its dead jobs."""

    @registry.job(METRICS_JOB)
    async def publish(ctx: Any, payload: dict[str, Any]) -> None:
        age, dead = await ingest_stats(ctx.session)
        data = [
            {"MetricName": "IngestQueueAgeSeconds", "Value": age, "Unit": "Seconds"},
            {"MetricName": "IngestJobsDead", "Value": dead, "Unit": "Count"},
        ]
        try:
            await asyncio.to_thread(
                cloudwatch.put_metric_data, Namespace=namespace, MetricData=data
            )
        except Exception:
            log.exception("could not publish vector ingest metrics")

    registry.schedule("vector-metrics", "every 1m", METRICS_JOB)
