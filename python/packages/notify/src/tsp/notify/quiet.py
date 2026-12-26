"""Quiet hours and push batching.

A person can set quiet hours (say 22:00 to 07:00 in their time zone) and a batching window (say 15
minutes). A push sent through :meth:`Delivery.push` during quiet hours is held until they end; with a
window, pushes that arrive within it go out together as one. The in-app notification itself is
never held: it is passive, it is there when they open the app.

Held pushes are sent by :meth:`Delivery.flush`, which a scheduled job runs every minute
(:func:`register_push_flush`). Several held pushes for one person go out as a single push.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import HeldPush, NotificationSettings

Send = Callable[[AsyncSession, str, str, str, Mapping[str, str] | None], Awaitable[int]]
FLUSH_JOB = "notify.flush_pushes"


def quiet_ends(now: datetime, tz: str, start: time | None, end: time | None) -> datetime | None:
    """When the quiet period ``now`` falls in ends (UTC), or None if it is not quiet. ``start`` and
    ``end`` are wall-clock times in ``tz``; a period with ``start > end`` runs past midnight."""
    if start is None or end is None or start == end:
        return None
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    t = local.time().replace(tzinfo=None)
    if start < end:
        inside = start <= t < end
        end_day = local.date()
    else:
        inside = t >= start or t < end
        end_day = local.date() + timedelta(days=1) if t >= start else local.date()
    if not inside:
        return None
    return datetime.combine(end_day, end, tzinfo=zone).astimezone(UTC)


class Delivery:
    """Decides when a push goes out. ``send`` is the function ``push_to_user(pusher)`` returns."""

    def __init__(self, send: Send, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._send = send
        self._clock = clock

    async def settings(self, session: AsyncSession, user_sub: str) -> NotificationSettings | None:
        return await session.get(NotificationSettings, user_sub)

    async def set_settings(
        self,
        session: AsyncSession,
        user_sub: str,
        *,
        timezone: str = "UTC",
        quiet_start: time | None = None,
        quiet_end: time | None = None,
        batch_minutes: int | None = None,
    ) -> None:
        """Replace a person's settings. Quiet hours need both times; ``None`` for both turns them off."""
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError, OSError) as e:
            raise ValueError(f"unknown time zone {timezone!r}") from e
        if (quiet_start is None) != (quiet_end is None):
            raise ValueError("quiet hours need both a start and an end")
        if batch_minutes is not None and not 1 <= batch_minutes <= 1440:
            raise ValueError("batch_minutes must be between 1 and 1440")
        values = {
            "timezone": timezone,
            "quiet_start": quiet_start,
            "quiet_end": quiet_end,
            "batch_minutes": batch_minutes,
            "updated_at": self._clock(),
        }
        stmt = insert(NotificationSettings).values(user_sub=user_sub, **values)
        await session.execute(stmt.on_conflict_do_update(index_elements=["user_sub"], set_=values))

    async def push(
        self,
        session: AsyncSession,
        user_sub: str,
        title: str,
        body: str = "",
        data: Mapping[str, str] | None = None,
        *,
        urgent: bool = False,
    ) -> str:
        """Send now, or hold. Returns ``"sent"`` (devices reached or not), ``"held"`` (quiet hours)
        or ``"batched"`` (waiting for the person's window). ``urgent`` skips both."""
        cfg = await self.settings(session, user_sub)
        now = self._clock()
        if not urgent and cfg is not None:
            ends = quiet_ends(now, cfg.timezone, cfg.quiet_start, cfg.quiet_end)
            if ends is not None:
                await self._hold(session, user_sub, title, body, data, ends)
                return "held"
            if cfg.batch_minutes:
                # one window per person: later pushes join the batch that is already waiting
                due = (
                    await session.execute(
                        select(HeldPush.send_after)
                        .where(HeldPush.user_sub == user_sub, HeldPush.sent_at.is_(None))
                        .order_by(HeldPush.send_after)
                        .limit(1)
                    )
                ).scalar_one_or_none()
                at = due if due is not None else now + timedelta(minutes=cfg.batch_minutes)
                await self._hold(session, user_sub, title, body, data, at)
                return "batched"
        await self._send(session, user_sub, title, body, data)
        return "sent"

    async def _hold(
        self,
        session: AsyncSession,
        user_sub: str,
        title: str,
        body: str,
        data: Mapping[str, str] | None,
        send_after: datetime,
    ) -> None:
        session.add(
            HeldPush(
                user_sub=user_sub,
                title=title,
                body=body,
                data=dict(data or {}),
                created_at=self._clock(),
                send_after=send_after,
            )
        )
        await session.flush()

    async def flush(self, session: AsyncSession, *, limit: int = 500) -> int:
        """Send everything that is due, one push per person (several are combined). Returns how many
        people were pushed to. A person still inside quiet hours keeps their held pushes."""
        now = self._clock()
        rows = (
            (
                await session.execute(
                    select(HeldPush)
                    .where(HeldPush.sent_at.is_(None), HeldPush.send_after <= now)
                    .order_by(HeldPush.id)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        by_user: dict[str, list[HeldPush]] = {}
        for r in rows:
            by_user.setdefault(r.user_sub, []).append(r)
        pushed = 0
        for user_sub, held in by_user.items():
            cfg = await self.settings(session, user_sub)
            if cfg is not None and quiet_ends(now, cfg.timezone, cfg.quiet_start, cfg.quiet_end):
                continue  # their quiet hours were set after this was held
            if len(held) == 1:
                title, body, data = held[0].title, held[0].body, held[0].data
            else:
                title = f"{len(held)} new notifications"
                body = "\n".join(h.title for h in held[:5]) + (
                    f"\n+{len(held) - 5} more" if len(held) > 5 else ""
                )
                data = {"batched": str(len(held))}
            await self._send(session, user_sub, title, body, {k: str(v) for k, v in data.items()})
            await session.execute(
                update(HeldPush).where(HeldPush.id.in_([h.id for h in held])).values(sent_at=now)
            )
            pushed += 1
        return pushed


def register_push_flush(registry: Any, delivery: Delivery) -> None:
    """Add the job that sends held pushes, every minute."""

    @registry.job(FLUSH_JOB)
    async def flush(ctx: Any, payload: dict[str, Any]) -> None:
        await delivery.flush(ctx.session)

    registry.schedule("notify-flush-pushes", "every 1m", FLUSH_JOB)
