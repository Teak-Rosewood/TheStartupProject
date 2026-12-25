from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, AuditLog, record

from .models import Flag, FlagExposure, FlagSchedule

KEY = re.compile(r"^[a-z0-9][a-z0-9_:.-]{0,63}$")


def bucket(key: str, who: str) -> int:
    """Stable 0-99 bucket for (flag, person): the same person always gets the same answer, and raising
    the percentage only adds people (everyone already in stays in)."""
    return int.from_bytes(hashlib.sha256(f"{key}:{who}".encode()).digest()[:4], "big") % 100


@dataclass(frozen=True)
class FlagContext:
    user: str | None = None
    org: str | None = None
    plan: str | None = None


@dataclass(frozen=True)
class FlagUpdate:
    enabled: bool | None = None
    rollout_percent: int | None = None
    rules: dict[str, Any] | None = None
    description: str | None = None
    client_visible: bool | None = None


@dataclass
class _Snapshot:
    at: float
    flags: dict[str, Flag]


class Flags:
    """Reads flags through a short in-process cache (default 30 s), so a flag check costs nothing.
    Changes made in this process show immediately; other processes catch up within the TTL."""

    def __init__(self, *, ttl: float = 30.0, clock: Callable[[], float] = time.monotonic):
        self.ttl, self._clock = ttl, clock
        self._snap: _Snapshot | None = None
        # (flag, subject, result) -> evaluations since the last flush
        self._exposures: Counter[tuple[str, str, bool]] = Counter()

    MAX_PENDING_EXPOSURES = 10_000  # beyond this, new people are dropped until the next flush

    def invalidate(self) -> None:
        self._snap = None

    async def _all(self, session: AsyncSession) -> dict[str, Flag]:
        now = self._clock()
        if self._snap is None or now - self._snap.at > self.ttl:
            rows = (await session.execute(select(Flag))).scalars().all()
            for r in rows:
                session.expunge(r)  # a plain snapshot: no session needed to read it later
            self._snap = _Snapshot(now, {f.key: f for f in rows})
        return self._snap.flags

    @staticmethod
    def evaluate(flag: Flag | None, ctx: FlagContext, default: bool = False) -> bool:
        """Decide for one person. Order: master switch, deny lists, allow lists, plan, then rollout %.

        ``rollout_percent`` applies to everyone not decided earlier (100 = everyone, 0 = nobody), so a
        "Pro-only" feature is simply rollout 0 plus ``plans: ["pro"]``.
        """
        if flag is None:
            return default
        if not flag.enabled:
            return False
        rules = flag.rules or {}
        if (ctx.user and ctx.user in rules.get("deny_users", [])) or (
            ctx.org and ctx.org in rules.get("deny_orgs", [])
        ):
            return False
        if (ctx.user and ctx.user in rules.get("users", [])) or (
            ctx.org and ctx.org in rules.get("orgs", [])
        ):
            return True
        if ctx.plan and ctx.plan in rules.get("plans", []):
            return True
        pct = flag.rollout_percent
        if pct >= 100:
            return True
        who = ctx.org or ctx.user
        return pct > 0 and who is not None and bucket(flag.key, who) < pct

    async def enabled(
        self,
        session: AsyncSession,
        key: str,
        ctx: FlagContext | None = None,
        *,
        default: bool = False,
    ) -> bool:
        ctx = ctx or FlagContext()
        flag = (await self._all(session)).get(key)
        result = self.evaluate(flag, ctx, default)
        who = ctx.org or ctx.user
        if flag is not None and flag.enabled and 0 < flag.rollout_percent < 100 and who:
            k = (key, who, result)
            if k in self._exposures or len(self._exposures) < self.MAX_PENDING_EXPOSURES:
                self._exposures[k] += 1
        return result

    async def flush_exposures(self, session: AsyncSession) -> int:
        """Write the exposures counted since the last flush (a rollout between 1 and 99 percent is
        logged, one row per flag, subject and result). Returns how many rows were written."""
        pending, self._exposures = self._exposures, Counter()
        if not pending:
            return 0
        rows = [
            {"flag_key": k, "subject": who, "enabled": res, "hits": n}
            for (k, who, res), n in pending.items()
        ]
        stmt = insert(FlagExposure).values(rows)
        try:
            await session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["flag_key", "subject", "enabled"],
                    set_={
                        "hits": FlagExposure.hits + stmt.excluded.hits,
                        "last_at": func.now(),
                    },
                )
            )
        except Exception:
            self._exposures.update(pending)  # keep them for the next flush
            raise
        return len(rows)

    async def exposure_summary(self, session: AsyncSession, key: str) -> dict[str, Any]:
        """Who has been exposed to ``key``: distinct subjects and evaluations on each side."""
        rows = (
            await session.execute(
                select(FlagExposure.enabled, func.count(), func.sum(FlagExposure.hits))
                .where(FlagExposure.flag_key == key)
                .group_by(FlagExposure.enabled)
            )
        ).all()
        out: dict[str, Any] = {"on": {"subjects": 0, "hits": 0}, "off": {"subjects": 0, "hits": 0}}
        for enabled, n, hits in rows:
            out["on" if enabled else "off"] = {"subjects": int(n), "hits": int(hits or 0)}
        return out

    async def killed(self, session: AsyncSession, name: str) -> bool:
        """True when the kill switch ``kill:<name>`` is switched on (the feature should refuse to run)."""
        flag = (await self._all(session)).get(f"kill:{name}")
        return bool(flag and flag.enabled)

    async def client_flags(self, session: AsyncSession, ctx: FlagContext) -> dict[str, bool]:
        """What a frontend may know: only flags marked ``client_visible``."""
        return {
            k: self.evaluate(f, ctx)
            for k, f in (await self._all(session)).items()
            if f.client_visible
        }

    async def set(
        self,
        session: AsyncSession,
        key: str,
        update: FlagUpdate,
        *,
        actor: Actor,
        reason: str,
        request: Any = None,
    ) -> Flag:
        if not KEY.match(key):
            raise ValueError(
                "flag keys are lowercase letters, digits and _ : . - (up to 64 characters)"
            )
        if update.rollout_percent is not None and not 0 <= update.rollout_percent <= 100:
            raise ValueError("rollout_percent must be between 0 and 100")
        values: dict[str, Any] = {
            k: v
            for k, v in {
                "enabled": update.enabled,
                "rollout_percent": update.rollout_percent,
                "rules": update.rules,
                "description": update.description,
                "client_visible": update.client_visible,
            }.items()
            if v is not None
        }
        values["updated_by"] = actor.sub
        stmt = insert(Flag).values(
            key=key, **{"rollout_percent": 100, **values}
        )  # a new flag defaults to "everyone"
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["key"], set_={**values, "updated_at": func.now()}
            )
        )
        await record(
            session,
            "flag.changed",
            actor=actor,
            target=("flag", key),
            request=request,
            reason=reason,
            change={k: v for k, v in values.items() if k != "updated_by"},
        )
        self.invalidate()
        flag = (await session.execute(select(Flag).where(Flag.key == key))).scalar_one()
        return flag


SYSTEM = Actor(None, "system")


@dataclass(frozen=True)
class FlagChange:
    at: datetime
    actor: str | None
    action: str
    reason: str | None
    change: dict[str, Any]


async def history(session: AsyncSession, key: str, *, limit: int = 100) -> list[FlagChange]:
    """Changes to ``key``, newest first, from the audit log: who, when, why and what changed."""
    rows = (
        await session.execute(
            select(AuditLog)
            .where(
                AuditLog.target_type == "flag",
                AuditLog.target_id == key,
                AuditLog.action == "flag.changed",
            )
            .order_by(AuditLog.id.desc())
            .limit(limit)
        )
    ).scalars()
    return [
        FlagChange(r.ts, r.actor_sub, r.action, r.meta.get("reason"), r.meta.get("change") or {})
        for r in rows
    ]


async def schedule_change(
    flags: Flags,
    session: AsyncSession,
    key: str,
    update: FlagUpdate,
    at: datetime,
    *,
    actor: Actor,
    reason: str,
    request: Any = None,
) -> FlagSchedule:
    """Change ``key`` at ``at`` (not before) when :func:`apply_due` next runs. The change is checked
    now, so a bad key or a rollout over 100 is refused when it is scheduled, not at midnight."""
    if not KEY.match(key):
        raise ValueError(
            "flag keys are lowercase letters, digits and _ : . - (up to 64 characters)"
        )
    if update.rollout_percent is not None and not 0 <= update.rollout_percent <= 100:
        raise ValueError("rollout_percent must be between 0 and 100")
    change = {k: v for k, v in asdict(update).items() if v is not None}
    if not change:
        raise ValueError("nothing to change")
    if at.tzinfo is None:
        raise ValueError("at needs a time zone")
    row = FlagSchedule(
        flag_key=key, change=change, apply_at=at, reason=reason, created_by=actor.sub
    )
    session.add(row)
    await session.flush()
    await record(
        session,
        "flag.scheduled",
        actor=actor,
        target=("flag", key),
        request=request,
        reason=reason,
        schedule_id=row.id,
        apply_at=at.astimezone(UTC).isoformat(),
        change=change,
    )
    return row


async def cancel_scheduled(
    session: AsyncSession, schedule_id: int, *, actor: Actor, request: Any = None
) -> bool:
    """Cancel a change that has not been applied. Returns whether it was still pending."""
    row = await session.get(FlagSchedule, schedule_id)
    if row is None or row.applied_at or row.cancelled_at:
        return False
    row.cancelled_at = datetime.now(UTC)
    await record(
        session,
        "flag.schedule_cancelled",
        actor=actor,
        target=("flag", row.flag_key),
        request=request,
        schedule_id=row.id,
    )
    return True


async def pending_schedules(session: AsyncSession, key: str | None = None) -> list[FlagSchedule]:
    stmt = select(FlagSchedule).where(
        FlagSchedule.applied_at.is_(None), FlagSchedule.cancelled_at.is_(None)
    )
    if key:
        stmt = stmt.where(FlagSchedule.flag_key == key)
    return list((await session.execute(stmt.order_by(FlagSchedule.apply_at))).scalars())


async def apply_due(
    flags: Flags, session: AsyncSession, *, now: datetime | None = None
) -> list[int]:
    """Apply every scheduled change whose time has come, oldest first, as the system actor (the
    audit row says who scheduled it). A change that cannot be applied is marked with its error and
    not retried. Returns the ids applied. Run it from a job every minute."""
    now = now or datetime.now(UTC)
    due = (
        (
            await session.execute(
                select(FlagSchedule)
                .where(
                    FlagSchedule.applied_at.is_(None),
                    FlagSchedule.cancelled_at.is_(None),
                    FlagSchedule.apply_at <= now,
                )
                .order_by(FlagSchedule.apply_at, FlagSchedule.id)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    done: list[int] = []
    for row in due:
        try:
            async with session.begin_nested():
                await flags.set(
                    session,
                    row.flag_key,
                    FlagUpdate(**row.change),
                    actor=SYSTEM,
                    reason=f"scheduled by {row.created_by}: {row.reason}",
                )
        except Exception as e:
            row.error = str(e)[:500]
        else:
            done.append(row.id)
        row.applied_at = now
    return done


def register_scheduled_flips(registry: Any, flags: Flags) -> None:
    """Add the job that applies due changes, every minute."""

    @registry.job("flags.apply_scheduled")
    async def apply(ctx: Any, payload: dict[str, Any]) -> None:
        await apply_due(flags, ctx.session)

    registry.schedule("flags-apply-scheduled", "every 1m", "flags.apply_scheduled")
