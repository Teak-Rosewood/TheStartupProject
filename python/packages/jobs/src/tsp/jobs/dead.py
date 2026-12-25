"""The dead-letter queue: jobs that used up their attempts (or had no handler), to list, retry or purge.

Every change is an audit row written in the caller's transaction."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record

from .models import Job


@dataclass(frozen=True)
class DeadJob:
    id: int
    name: str
    queue: str
    attempts: int
    last_error: str | None
    created_at: datetime
    died_at: datetime | None
    payload: dict[str, Any]


def _view(j: Job) -> DeadJob:
    return DeadJob(
        j.id, j.name, j.queue, j.attempts, j.last_error, j.created_at, j.finished_at, j.payload
    )


def _filters(name: str | None, queue: str | None, older_than: timedelta | None) -> list[Any]:
    conds: list[Any] = [Job.status == "dead"]
    if name:
        conds.append(Job.name == name)
    if queue:
        conds.append(Job.queue == queue)
    if older_than is not None:
        conds.append(Job.finished_at < datetime.now(UTC) - older_than)
    return conds


async def list_dead(
    session: AsyncSession,
    *,
    name: str | None = None,
    queue: str | None = None,
    before_id: int | None = None,
    limit: int = 50,
) -> list[DeadJob]:
    """Dead jobs, newest first. Pass the last id as ``before_id`` for the next page."""
    stmt = select(Job).where(*_filters(name, queue, None))
    if before_id is not None:
        stmt = stmt.where(Job.id < before_id)
    rows = await session.execute(stmt.order_by(Job.id.desc()).limit(min(max(limit, 1), 500)))
    return [_view(j) for j in rows.scalars()]


async def dead_summary(session: AsyncSession) -> list[dict[str, Any]]:
    """Dead jobs per job name and queue, with the newest failure, for spotting what is broken."""
    rows = await session.execute(
        select(Job.name, Job.queue, func.count(), func.max(Job.finished_at))
        .where(Job.status == "dead")
        .group_by(Job.name, Job.queue)
        .order_by(func.count().desc(), Job.name)
    )
    return [
        {"name": n, "queue": q, "count": int(c), "last_died_at": at} for n, q, c, at in rows.all()
    ]


async def retry_dead(
    session: AsyncSession,
    *,
    actor: Actor,
    ids: list[int] | None = None,
    name: str | None = None,
    queue: str | None = None,
    limit: int = 1000,
    request: Any = None,
) -> int:
    """Put dead jobs back on the queue with a fresh set of attempts, by id or by name and queue.
    Returns how many were requeued. Without ``ids`` or ``name`` or ``queue`` it refuses: say what."""
    if not (ids or name or queue):
        raise ValueError("say which jobs: ids, a name or a queue")
    conds = _filters(name, queue, None)
    if ids:
        conds.append(Job.id.in_(ids))
    picked = (
        (await session.execute(select(Job.id).where(*conds).order_by(Job.id).limit(limit)))
        .scalars()
        .all()
    )
    if not picked:
        return 0
    await session.execute(
        update(Job)
        .where(Job.id.in_(picked), Job.status == "dead")
        .values(
            status="queued",
            attempts=0,
            run_at=func.now(),
            finished_at=None,
            locked_at=None,
            locked_by=None,
        )
    )
    await record(
        session,
        "jobs.dead_retried",
        actor=actor,
        request=request,
        count=len(picked),
        ids=list(picked[:50]),
        name=name,
        queue=queue,
    )
    return len(picked)


async def purge_dead(
    session: AsyncSession,
    *,
    actor: Actor,
    older_than: timedelta,
    name: str | None = None,
    queue: str | None = None,
    request: Any = None,
) -> int:
    """Delete dead jobs that died more than ``older_than`` ago (which frees their unique keys).
    Returns how many were deleted."""
    if older_than < timedelta(0):
        raise ValueError("older_than cannot be negative")
    result = await session.execute(
        delete(Job).where(*_filters(name, queue, older_than)).returning(Job.id)
    )
    n = len(result.all())
    if n:
        await record(
            session,
            "jobs.dead_purged",
            actor=actor,
            request=request,
            count=n,
            older_than_days=older_than.total_seconds() / 86400,
            name=name,
            queue=queue,
        )
    return n
