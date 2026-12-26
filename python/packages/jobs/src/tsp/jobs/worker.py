from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import random
import socket
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker
from tsp.db import Database
from tsp.telemetry import report_error, span

from .models import CronJob
from .registry import JobContext, JobRegistry, enqueue
from .schedule import next_run

log = logging.getLogger("tsp.jobs")


def backoff(attempt: int) -> timedelta:
    """10 s, 20 s, 40 s ... capped at one hour, with jitter so retries do not stampede."""
    return timedelta(seconds=min(3600, 10 * 2 ** (attempt - 1)) * random.uniform(0.8, 1.2))


async def claim_jobs(
    db: Database,
    queues: Sequence[str],
    worker_id: str,
    lease: timedelta,
    limit: int,
    names: Sequence[str] | None = None,
    limits: Mapping[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Lease up to ``limit`` due jobs from ``queues`` (``FOR UPDATE SKIP LOCKED``). A job whose
    lease ran out is claimed again, unless that was its last attempt: then it is marked dead. With
    ``names``, only jobs of those names are claimed and the rest stay queued for another worker.
    Due jobs go by priority (highest first), then age. ``limits`` caps how many jobs of a queue may
    be running at once across all workers; queues are served in the order given, so list the
    important one first.
    Callers must end each job with ``finish_job`` or ``fail_job``."""
    only = "" if names is None else "AND name = ANY(:names) "
    named = {} if names is None else {"names": list(names)}
    async with db.session() as s:
        # A job that takes its worker down with it (out of memory, say) never reaches fail_job.
        # Without this it would be claimed again for ever.
        given_up = await s.execute(
            text(
                "UPDATE jobs SET status = 'dead', finished_at = now(), locked_at = NULL, "
                "locked_by = NULL, last_error = 'the worker stopped during the last attempt' "
                "WHERE id IN (SELECT id FROM jobs WHERE queue = ANY(:queues) "
                f"{only}AND status = 'running' AND attempts >= max_attempts "
                "AND locked_at < now() - make_interval(secs => :lease) FOR UPDATE SKIP LOCKED) "
                "RETURNING id, name"
            ),
            {"lease": lease.total_seconds(), "queues": list(queues), **named},
        )
        for row in given_up:
            log.warning("job %s (%s): its worker stopped on the last attempt", row.id, row.name)
        claimed: list[dict[str, Any]] = []
        if not limits:
            groups: list[tuple[list[str], int]] = [(list(queues), limit)]
        else:
            groups = []
            left = limit
            for q in queues:
                if left <= 0:
                    break
                take = left
                if q in limits:
                    # Two workers claiming from one queue must not both see room that is not there.
                    await s.execute(
                        text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"tsp.jobs.q:{q}"}
                    )
                    busy = (
                        await s.execute(
                            text(
                                "SELECT count(*) FROM jobs WHERE queue = :q AND status = 'running' "
                                "AND locked_at >= now() - make_interval(secs => :lease)"
                            ),
                            {"q": q, "lease": lease.total_seconds()},
                        )
                    ).scalar_one()
                    take = min(left, max(limits[q] - int(busy), 0))
                if take > 0:
                    groups.append(([q], take))
                    left -= take
        for qs, n in groups:
            rows = await s.execute(
                text(
                    "UPDATE jobs SET status = 'running', locked_at = now(), locked_by = :w, attempts = attempts + 1 "
                    f"WHERE id IN (SELECT id FROM jobs WHERE queue = ANY(:queues) {only}"
                    "AND ((status = 'queued' AND run_at <= now()) "
                    "OR (status = 'running' AND locked_at < now() - make_interval(secs => :lease))) "
                    "ORDER BY priority DESC, run_at FOR UPDATE SKIP LOCKED LIMIT :n) "
                    "RETURNING id, name, queue, payload, attempts, max_attempts, trace_context, priority, run_at"
                ),
                {
                    "w": worker_id,
                    "lease": lease.total_seconds(),
                    "n": n,
                    "queues": qs,
                    **named,
                },
            )
            # RETURNING has no order of its own: hand them back in the order they were chosen
            claimed.extend(
                sorted(
                    (dict(r._mapping) for r in rows),
                    key=lambda j: (-j["priority"], j["run_at"], j["id"]),
                )
            )
        return claimed


def _owned(worker_id: str | None, attempt: int | None) -> tuple[str, dict[str, Any]]:
    """Extra ``WHERE`` for a write that only the job's current lease holder may make."""
    if worker_id is None:
        return "", {}
    return (
        " AND status = 'running' AND locked_by = :w AND attempts = :a",
        {"w": worker_id, "a": attempt},
    )


async def finish_job(
    db: Database, job_id: int, *, worker_id: str | None = None, attempt: int | None = None
) -> bool:
    """Mark the job done. With ``worker_id`` and ``attempt``, only while that worker still holds
    this attempt's lease (a worker that lost it changes nothing). Returns whether it was marked."""
    cond, params = _owned(worker_id, attempt)
    async with db.session() as s:
        r = await s.execute(
            text(
                "UPDATE jobs SET status = 'done', finished_at = now(), locked_at = NULL, locked_by = NULL, "
                "last_error = NULL WHERE id = :id" + cond
            ),
            {"id": job_id, **params},
        )
        return bool(r.rowcount)  # type: ignore[attr-defined]


async def renew_lease(db: Database, job_id: int, worker_id: str, attempt: int) -> bool:
    """Push the lease of a job this worker is running forward. False once another worker has it."""
    async with db.session() as s:
        r = await s.execute(
            text(
                "UPDATE jobs SET locked_at = now() WHERE id = :id AND status = 'running' "
                "AND locked_by = :w AND attempts = :a"
            ),
            {"id": job_id, "w": worker_id, "a": attempt},
        )
        return bool(r.rowcount)  # type: ignore[attr-defined]


async def release_job(db: Database, job: dict[str, Any], worker_id: str) -> bool:
    """Hand a job this worker is running back to the queue at once, without using up the attempt
    (the worker is stopping, the job did not fail)."""
    async with db.session() as s:
        r = await s.execute(
            text(
                "UPDATE jobs SET status = 'queued', attempts = attempts - 1, run_at = now(), "
                "locked_at = NULL, locked_by = NULL WHERE id = :id AND status = 'running' "
                "AND locked_by = :w AND attempts = :a"
            ),
            {"id": job["id"], "w": worker_id, "a": job["attempts"]},
        )
        return bool(r.rowcount)  # type: ignore[attr-defined]


async def fail_job(
    db: Database,
    job: dict[str, Any],
    error: str,
    *,
    dead: bool = False,
    worker_id: str | None = None,
) -> bool:
    """Retry later with backoff, or mark dead once ``max_attempts`` is used up (or ``dead``). With
    ``worker_id``, only while that worker still holds this attempt's lease."""
    dead = dead or job["attempts"] >= job["max_attempts"]
    cond, params = _owned(worker_id, job["attempts"])
    async with db.session() as s:
        r = await s.execute(
            text(
                "UPDATE jobs SET status = :st, last_error = :err, run_at = :at, locked_at = NULL, locked_by = NULL, "
                "finished_at = CASE WHEN :st = 'dead' THEN now() ELSE NULL END WHERE id = :id"
                + cond
            ),
            {
                "st": "dead" if dead else "queued",
                "err": error[:1000],
                "at": datetime.now(UTC) + backoff(job["attempts"]),
                "id": job["id"],
                **params,
            },
        )
        return bool(r.rowcount)  # type: ignore[attr-defined]


class Worker:
    """Claims due jobs with ``FOR UPDATE SKIP LOCKED``, so any number of workers can run side by side.
    It claims only jobs its registry has handlers for, so workers with different registries can
    share a database.

    Delivery is at-least-once: a job whose worker dies is picked up again after ``lease``. Write
    handlers so a repeat is harmless (use idempotency keys, as ``tsp.payments`` does).
    """

    def __init__(
        self,
        registry: JobRegistry,
        database: Database,
        *,
        concurrency: int = 4,
        poll_interval: float = 2.0,
        lease: timedelta = timedelta(minutes=10),
        worker_id: str | None = None,
        queues: Sequence[str] = ("default",),
        queue_limits: Mapping[str, int] | None = None,
    ):
        self.registry = registry
        self.db = database
        self.concurrency = concurrency
        self.poll = poll_interval
        self.lease = lease
        self.queues = list(queues)
        self.queue_limits = dict(queue_limits or {})
        if any(n < 0 for n in self.queue_limits.values()):
            raise ValueError("a queue limit cannot be negative (0 pauses the queue)")
        self.id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self._sessions = async_sessionmaker(database.engine, expire_on_commit=False)

    async def sync_schedules(self) -> None:
        now = datetime.now(UTC)
        async with self.db.session() as s:
            # Workers that start together would otherwise both insert the same schedule.
            await s.execute(text("SELECT pg_advisory_xact_lock(hashtext('tsp.jobs.schedules'))"))
            for name, (spec, job, payload) in self.registry.schedules.items():
                existing = await s.get(CronJob, name)
                if existing is None:
                    s.add(
                        CronJob(
                            name=name,
                            schedule=spec,
                            job_name=job,
                            payload=payload,
                            next_run_at=next_run(spec, now),
                        )
                    )
                elif (existing.schedule, existing.job_name, existing.payload) != (
                    spec,
                    job,
                    payload,
                ):
                    existing.schedule, existing.job_name, existing.payload = spec, job, payload
                    existing.next_run_at = next_run(spec, now)

    async def enqueue_due_cron(self) -> int:
        """Turn this registry's due schedules into jobs. The unique key makes two workers racing
        here harmless."""
        now = datetime.now(UTC)
        n = 0
        async with self.db.session() as s:
            due = (
                (
                    await s.execute(
                        select(CronJob)
                        # Not every row: one for a schedule removed from the code stays behind.
                        .where(
                            CronJob.next_run_at <= now,
                            CronJob.name.in_(list(self.registry.schedules)),
                        )
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            for c in due:
                grace = self.registry.grace.get(c.name)
                if grace is not None and now - c.next_run_at > grace:
                    c.last_run_at, c.next_run_at = c.last_run_at, next_run(c.schedule, now)
                    continue  # missed while no worker ran, and this one is only worth running on time
                if await enqueue(
                    s,
                    c.job_name,
                    c.payload,
                    unique_key=f"cron:{c.name}:{c.next_run_at.isoformat()}",
                ):
                    n += 1
                c.last_run_at, c.next_run_at = now, next_run(c.schedule, now)
        return n

    @asynccontextmanager
    async def _holding(self, job: dict[str, Any]) -> AsyncIterator[None]:
        """Renew ``job``'s lease every third of the lease while the block runs."""
        every = max(self.lease.total_seconds() / 3, 0.05)

        async def beat() -> None:
            while True:
                await asyncio.sleep(every)
                try:
                    if not await renew_lease(self.db, job["id"], self.id, job["attempts"]):
                        return  # another worker has it now; finishing will be refused
                except Exception:
                    log.warning("job %s: could not renew its lease", job["id"], exc_info=True)

        task = asyncio.create_task(beat(), name=f"tsp-jobs-lease-{job['id']}")
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _claim(self, limit: int) -> list[dict[str, Any]]:
        # Only jobs this worker can run, so workers with other registries can share the database.
        return await claim_jobs(
            self.db,
            self.queues,
            self.id,
            self.lease,
            limit,
            names=list(self.registry.handlers),
            limits=self.queue_limits,
        )

    async def _run(self, job: dict[str, Any]) -> None:
        handler = self.registry.handlers.get(job["name"])
        # One span per attempt, linked to the request that enqueued the job (when tracing is on).
        with span(
            f"job {job['name']}",
            kind="consumer",
            link=job.get("trace_context"),
            attributes={
                "tsp.job.id": job["id"],
                "tsp.job.name": job["name"],
                "tsp.job.queue": job.get("queue") or "default",
                "tsp.job.attempt": job["attempts"],
            },
            tracer="tsp.jobs",
        ) as sp:
            try:
                if handler is None:
                    raise LookupError(f"no handler registered for job {job['name']!r}")
                # The handler's session commits only if it returns normally. The lease is renewed
                # while it runs, so a long job is not claimed by a second worker.
                async with self._holding(job), self.db.session() as s:
                    ctx = JobContext(s, job["id"], job["attempts"], job["name"], database=self.db)
                    await handler(ctx, job["payload"])
            except asyncio.CancelledError:
                # The worker is stopping: give the job back now rather than after the lease.
                with contextlib.suppress(Exception):
                    await asyncio.shield(release_job(self.db, job, self.id))
                raise
            except Exception as e:
                sp.record_error(e)
                log.warning(
                    "job %s (%s) failed on attempt %s: %s",
                    job["id"],
                    job["name"],
                    job["attempts"],
                    e,
                )
                dead = handler is None or job["attempts"] >= job["max_attempts"]
                if dead:  # retries are expected; only the final failure goes to the error tracker
                    report_error(
                        e,
                        job_id=job["id"],
                        job_name=job["name"],
                        attempts=job["attempts"],
                    )
                if not await fail_job(
                    self.db, job, f"{type(e).__name__}: {e}", dead=dead, worker_id=self.id
                ):
                    log.warning(
                        "job %s: lease lost while it ran; left to its new worker", job["id"]
                    )
                return
            if not await finish_job(self.db, job["id"], worker_id=self.id, attempt=job["attempts"]):
                log.warning("job %s: lease lost while it ran; left to its new worker", job["id"])

    async def run_once(self, limit: int | None = None) -> int:
        """Claim and run up to ``limit`` due jobs (concurrently). Returns how many were attempted."""
        await self.enqueue_due_cron()
        jobs = await self._claim(limit or self.concurrency)
        await asyncio.gather(*(self._run(j) for j in jobs))
        return len(jobs)

    async def run_forever(self, stop: asyncio.Event | None = None, *, grace: float = 30.0) -> None:
        """Run until ``stop`` is set. Then no new job is claimed; running jobs get ``grace``
        seconds to finish, and any still running are handed back to the queue (as they are when
        this coroutine is cancelled)."""
        stop = stop or asyncio.Event()
        await self.sync_schedules()
        while not stop.is_set():
            batch = asyncio.create_task(self._batch(), name="tsp-jobs-batch")
            try:
                busy = await self._settle(batch, stop, grace)
            except asyncio.CancelledError:
                await _abandon(batch)
                raise
            if not busy and not stop.is_set():
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=self.poll)

    async def _batch(self) -> int:
        try:
            return await self.run_once()
        except Exception as e:
            log.exception("worker loop error; continuing")
            report_error(e, worker=self.id)
            return 0

    async def _settle(self, batch: asyncio.Task[int], stop: asyncio.Event, grace: float) -> int:
        stopping = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait({batch, stopping}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stopping.cancel()
        if not batch.done():  # asked to stop while jobs run
            await asyncio.wait({batch}, timeout=grace)
            if not batch.done():
                log.warning("stopping: handing unfinished jobs back to the queue")
                await _abandon(batch)
                return 0
        return batch.result()


async def _abandon(batch: asyncio.Task[int]) -> None:
    batch.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await batch


def worker_lifespan(registry: JobRegistry, **worker_kwargs: Any) -> Callable[[Any], Any]:
    """For ``create_app(background=[...])``: run a worker inside the API process.

    Stage 0 has no spare memory for a second container; the worker is a few asyncio tasks. It uses
    the app's own database, so the job and the request share one connection pool.
    """

    @asynccontextmanager
    async def run(app: Any) -> AsyncIterator[None]:
        db = getattr(app.state, "db", None)
        if db is None:  # no database configured: nothing to run
            yield
            return
        worker = Worker(registry, db, **worker_kwargs)
        app.state.job_worker = worker
        stop = asyncio.Event()
        task = asyncio.create_task(worker.run_forever(stop, grace=10), name="tsp-jobs-worker")
        try:
            yield
        finally:
            stop.set()
            # Running jobs get 10 s; a job still running after that is handed back to the queue.
            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=15)

    return run
