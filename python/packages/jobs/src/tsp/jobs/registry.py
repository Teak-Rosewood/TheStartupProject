from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.telemetry import inject

from .schedule import parse_schedule


@dataclass
class JobContext:
    """Passed to every handler. ``session`` commits when the handler returns, rolls back if it raises."""

    session: AsyncSession
    job_id: int
    attempt: int
    name: str
    database: Any = None  # the worker's Database, for handlers that manage their own sessions


Handler = Callable[[JobContext, dict[str, Any]], Awaitable[None]]


@dataclass
class JobRegistry:
    handlers: dict[str, Handler] = field(default_factory=dict)
    schedules: dict[str, tuple[str, str, dict[str, Any]]] = field(
        default_factory=dict
    )  # cron name -> (spec, job, payload)
    # cron name -> how long after its due time a run may still start; absent = always run
    # (a schedule missed while no worker was running then runs once when one is back)
    grace: dict[str, timedelta] = field(default_factory=dict)

    def job(self, name: str) -> Callable[[Handler], Handler]:
        def deco(fn: Handler) -> Handler:
            if name in self.handlers:
                raise ValueError(f"job {name!r} is already registered")
            self.handlers[name] = fn
            return fn

        return deco

    def schedule(
        self,
        cron_name: str,
        spec: str,
        job_name: str,
        payload: dict[str, Any] | None = None,
        *,
        missed: str = "run_once",
        grace: timedelta = timedelta(minutes=5),
    ) -> None:
        """Run ``job_name`` on a schedule. Cron names are unique; re-registering replaces the schedule.

        ``missed`` is what happens when no worker was running at the due time: ``run_once`` (the
        default) runs it once as soon as a worker is back, however late; ``skip`` drops the run if it
        is more than ``grace`` late and waits for the next one (for work that is only useful on time,
        such as a morning digest)."""
        if missed not in ("run_once", "skip"):
            raise ValueError("missed must be 'run_once' or 'skip'")
        self.schedules[cron_name] = (parse_schedule(spec), job_name, payload or {})
        if missed == "skip":
            self.grace[cron_name] = grace
        else:
            self.grace.pop(cron_name, None)


async def enqueue(
    session: AsyncSession,
    name: str,
    payload: dict[str, Any] | None = None,
    *,
    run_at: datetime | None = None,
    unique_key: str | None = None,
    max_attempts: int = 5,
    queue: str = "default",
    priority: int = 0,
) -> int | None:
    """Queue a job in the caller's transaction (the job exists only if the surrounding change commits).

    With ``unique_key`` a second enqueue of the same key is ignored and returns None. ``queue``
    picks which workers may run the job (see ``Worker(queues=...)``). When tracing is on, the
    current trace is saved with the job so the worker's span links back to it. ``priority``
    (-100 to 100, default 0): among due jobs, higher runs first.
    """
    import json

    if not -100 <= priority <= 100:
        raise ValueError("priority must be between -100 and 100")

    trace_context = inject()
    row = await session.execute(
        text(
            "INSERT INTO jobs (name, payload, run_at, max_attempts, unique_key, queue, trace_context, priority) "
            "VALUES (:n, CAST(:p AS jsonb), COALESCE(:r, now()), :m, :u, :q, CAST(:t AS jsonb), :pr) "
            "ON CONFLICT (unique_key) DO NOTHING RETURNING id"
        ),
        {
            "n": name,
            "p": json.dumps(payload or {}),
            "r": run_at,
            "m": max_attempts,
            "u": unique_key,
            "q": queue,
            "pr": priority,
            "t": json.dumps(trace_context) if trace_context else None,
        },
    )
    found = row.first()
    return int(found[0]) if found else None


async def release_key(session: AsyncSession, unique_key: str) -> None:
    """Let ``unique_key`` be used again once the job that holds it has finished (done or dead).
    A key held by a queued or running job stays taken, so the same work is never queued twice.

    For work that can rightly be asked for again: call it before ``enqueue``."""
    await session.execute(
        text(
            "UPDATE jobs SET unique_key = NULL WHERE unique_key = :u AND status IN ('done', 'dead')"
        ),
        {"u": unique_key},
    )
