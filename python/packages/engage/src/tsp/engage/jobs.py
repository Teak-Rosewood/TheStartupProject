from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.pipeline.models import Run

from .models import Poll, Submission


from .models import Submission
from .polls import Polls


from .models import Reply, Submission
from .scope import scope_all

SNAPSHOT = "engage.snapshot_polls"
PURGE = "engage.purge_rejected"
UNSTICK = "engage.queue_unchecked"
UNCHECKED = "the automatic check did not finish"


async def purge_rejected(
    session: AsyncSession, *, keep_days: int = 90, now: datetime | None = None
) -> int:
    """Delete rejected takes and rejected replies older than ``keep_days`` (the retention schedule). Appealed takes are kept."""
    await scope_all(session)  # the retention schedule covers every organization
    cutoff = (now or datetime.now(UTC)) - timedelta(days=keep_days)
    res = await session.execute(
        delete(Submission).where(Submission.status == "rejected", Submission.decided_at < cutoff)
    )
    gone = int(res.rowcount or 0)  # type: ignore[attr-defined]
    old = await session.execute(
        delete(Reply).where(Reply.status == "rejected", Reply.decided_at < cutoff)
    )
    return gone + int(old.rowcount or 0)  # type: ignore[attr-defined]


async def queue_unchecked(
    session: AsyncSession, *, after_hours: int = 6, now: datetime | None = None
) -> int:
    """Send takes whose automatic check failed, or has not finished after ``after_hours``, to a
    person. Without this nobody can decide them: the review queue only holds flagged takes."""
    await scope_all(session)
    cutoff = (now or datetime.now(UTC)) - timedelta(hours=after_hours)
    takes = (
        (
            await session.execute(
                select(Submission)
                .join(Run, Run.id == Submission.run_id)
                .where(
                    Submission.status == "pending",
                    Submission.needs_review.is_(False),
                    or_(Run.status.in_(("failed", "cancelled")), Run.started_at < cutoff),
                )
                .with_for_update(of=Submission, skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    for take in takes:
        take.needs_review, take.reasons = True, [UNCHECKED]
    return len(takes)


async def snapshot_polls(
    session: AsyncSession,
    *,
    min_k: int = 20,
    bins: int = 10,
    now: datetime | None = None,
    limit: int = 1000,
) -> int:
    """Store this hour's aggregate for every poll that is open or closed within the last day and
    has answers. Returns how many snapshots were written."""
    from .polls import Polls

    at = now or datetime.now(UTC)
    await scope_all(session)
    ids = (
        (
            await session.execute(
                select(Poll.id)
                .where(
                    or_(Poll.opens_at.is_(None), Poll.opens_at <= at),
                    or_(Poll.closes_at.is_(None), Poll.closes_at > at - timedelta(days=1)),
                )
                .order_by(Poll.id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    polls = Polls(session, clock=lambda: at, min_k=min_k, bins=bins)
    written = 0
    for poll_id in ids:
        if await polls.snapshot(poll_id, at) is not None:
            written += 1
    return written


CLOSE_POLLS = "engage.close_polls"


async def close_polls(
    session: AsyncSession, *, min_k: int = 20, bins: int = 10, now: datetime | None = None
) -> int:
    """Freeze the polls whose closing time has passed (see ``Polls.freeze_due``)."""
    clock = (lambda: now) if now else (lambda: datetime.now(UTC))
    polls = Polls(session, clock=clock, min_k=min_k, bins=bins)
    return await polls.freeze_due()


def register_jobs(registry: Any, *, keep_days: int = 90, min_k: int = 20, bins: int = 10) -> None:
    """A daily job that applies the retention schedule to rejected takes, and an hourly one that
    queues takes the automatic check left undecided."""

    @registry.job(PURGE)
    async def purge(ctx: Any, payload: dict[str, Any]) -> None:
        await purge_rejected(ctx.session, keep_days=keep_days)

    registry.schedule("engage-purge", "daily 03:50", PURGE)

    @registry.job(UNSTICK)
    async def unstick(ctx: Any, payload: dict[str, Any]) -> None:
        await queue_unchecked(ctx.session)

    registry.schedule("engage-unchecked", "every 1h", UNSTICK)

    @registry.job(SNAPSHOT)
    async def snapshot(ctx: Any, payload: dict[str, Any]) -> None:
        await snapshot_polls(ctx.session, min_k=min_k, bins=bins)

    registry.schedule("engage-poll-snapshots", "every 1h", SNAPSHOT)


    @registry.job(CLOSE_POLLS)
    async def close(ctx: Any, payload: dict[str, Any]) -> None:
        await close_polls(ctx.session, min_k=min_k, bins=bins)

    registry.schedule("engage-close-polls", "every 15m", CLOSE_POLLS)
