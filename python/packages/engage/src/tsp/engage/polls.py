from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Poll, PollSnapshot, Response
from .scope import adopt, scope, scope_all


class PollError(Exception):
    """A response the poll does not accept; the message says why."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _axis(axes: dict[str, Any], name: str) -> tuple[float, float]:
    a = axes[name]
    return float(a["min"]), float(a["max"])


KINDS = ("scale1d", "scale2d", "single", "multi")
CHOICE = ("single", "multi")


def _check_options(kind: str, axes: dict[str, Any]) -> dict[str, Any]:
    """A choice poll needs 2 to 20 distinct, non-empty options; ``max_picks`` (multi only) caps how
    many a reader may tick and defaults to all of them."""
    raw = axes.get("options")
    if not isinstance(raw, list) or not 2 <= len(raw) <= 20:
        raise PollError("options must list 2 to 20 choices")
    opts = [o.strip() if isinstance(o, str) else "" for o in raw]
    if not all(opts) or len(set(opts)) != len(opts):
        raise PollError("options must be distinct, non-empty text")
    out = {**axes, "options": opts}
    if kind == "single":
        out["max_picks"] = 1
    else:
        m = axes.get("max_picks", len(opts))
        if isinstance(m, bool) or not isinstance(m, int) or not 1 <= m <= len(opts):
            raise PollError("max_picks must be between 1 and the number of options")
        out["max_picks"] = m
    return out


def _check_picks(p: Poll, picks: list[int] | None) -> list[int]:
    n = len(p.axes["options"])
    if not picks:
        raise PollError("pick at least one option")
    if any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < n for i in picks):
        raise PollError(f"picks must be option numbers from 0 to {n - 1}")
    if len(set(picks)) != len(picks):
        raise PollError("each option can be picked once")
    cap = int(p.axes["max_picks"])
    if len(picks) > cap:
        raise PollError("pick one option" if cap == 1 else f"pick at most {cap} options")
    return sorted(picks)


class Polls:
    """Where a reader stands on a scale before reading and again after. Answers are final: a reader
    cannot revise the 'before' once they have seen the argument."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        clock: Callable[[], datetime] = _utcnow,
        min_k: int = 20,
        bins: int = 10,
    ):
        self.s, self.now, self.min_k, self.bins = session, clock, min_k, bins

    async def create(
        self,
        org_id: str,
        item_id: str,
        kind: str,
        axes: dict[str, Any],
        *,
        opens_at: datetime | None = None,
        closes_at: datetime | None = None,
    ) -> Poll:
        if kind not in KINDS:
            raise PollError("kind must be scale1d, scale2d, single or multi")
        if kind in CHOICE:
            axes = _check_options(kind, axes)
        else:
            for name in ("x", "y") if kind == "scale2d" else ("x",):
                if (
                    name not in axes
                    or not {"min", "max"} <= set(axes[name])
                    or axes[name]["min"] >= axes[name]["max"]
                ):
                    raise PollError(f"axis {name} needs min below max")
        if opens_at and closes_at and closes_at <= opens_at:
            raise PollError("a poll must close after it opens")
        await scope(self.s, org_id)
        p = Poll(
            org_id=org_id,
            item_id=item_id,
            kind=kind,
            axes=axes,
            opens_at=opens_at,
            closes_at=closes_at,
        )
        self.s.add(p)
        await self.s.flush()
        return p

    async def reschedule(
        self,
        org_id: str,
        poll_id: uuid.UUID,
        *,
        opens_at: datetime | None,
        closes_at: datetime | None,
    ) -> Poll:
        """Set when a poll opens and closes (``None`` for no limit). A frozen poll cannot change.
        Once a poll has opened its opening time stays, because readers have already answered under it;
        its closing time can still move, later or earlier."""
        p = await self.get(poll_id)
        if p.org_id != org_id:
            raise LookupError("no such poll")
        if p.frozen_at is not None:
            raise PollError("this poll is closed and frozen")
        now = self.now()
        if opens_at and closes_at and closes_at <= opens_at:
            raise PollError("a poll must close after it opens")
        if p.opens_at and p.opens_at <= now and opens_at != p.opens_at:
            raise PollError("this poll has opened: its opening time cannot change")
        p.opens_at, p.closes_at = opens_at, closes_at
        await self.s.flush()
        return p

    async def close_now(self, org_id: str, poll_id: uuid.UUID) -> Poll:
        """Close a poll at this moment and freeze its result."""
        p = await self.get(poll_id)
        if p.org_id != org_id:
            raise LookupError("no such poll")
        if p.frozen_at is None:
            now = self.now()
            if p.closes_at is None or p.closes_at > now:
                p.closes_at = now
            await self._freeze(p)
        return p

    async def _freeze(self, p: Poll) -> None:
        p.final = await self.aggregate(p.id)
        p.frozen_at = self.now()
        await self.s.flush()

    async def freeze_due(self) -> int:
        """Freeze every poll, of any organization, whose closing time has passed: its result as it
        stands is stored and shown from then on. Safe to run again; returns how many were frozen."""
        await scope_all(self.s)
        due = (
            (
                await self.s.execute(
                    select(Poll.id).where(
                        Poll.frozen_at.is_(None),
                        Poll.closes_at.is_not(None),
                        Poll.closes_at <= self.now(),
                    )
                )
            )
            .scalars()
            .all()
        )
        n = 0
        for pid in due:
            p = await self.get(pid)  # scopes to the poll's organization
            if p.frozen_at is None:
                await self._freeze(p)
                n += 1
            await scope_all(self.s)
        return n

    async def get(self, poll_id: uuid.UUID) -> Poll:
        """The poll, with the transaction scoped to its organization."""
        p = await adopt(self.s, Poll, poll_id)
        if p is None:
            raise LookupError("no such poll")
        return p

    async def for_item(self, org_id: str, item_id: str) -> list[Poll]:
        await scope(self.s, org_id)
        rows = await self.s.execute(
            select(Poll).where(Poll.org_id == org_id, Poll.item_id == item_id)
        )
        return list(rows.scalars())

    async def respond(
        self,
        user_id: str,
        poll_id: uuid.UUID,
        phase: str,
        x: float | None = None,
        y: float | None = None,
        picks: list[int] | None = None,
    ) -> Response:
        p = await self.get(poll_id)
        if phase not in ("before", "after"):
            raise PollError("phase must be before or after")
        now = self.now()
        if (
            p.frozen_at is not None
            or (p.opens_at and now < p.opens_at)
            or (p.closes_at and now >= p.closes_at)
        ):
            raise PollError("this poll is not open")
        if p.kind in CHOICE:
            if x is not None or y is not None:
                raise PollError("this is a choice poll: answer with picks")
            chosen = _check_picks(p, picks)
            x = 0.0
        else:
            if picks is not None:
                raise PollError("this poll takes a position, not picks")
            if x is None:
                raise PollError("this poll needs x")
            chosen = None
            lo, hi = _axis(p.axes, "x")
            if not lo <= x <= hi:
                raise PollError(f"x must be between {lo:g} and {hi:g}")
            if p.kind == "scale2d":
                if y is None:
                    raise PollError("this poll needs both x and y")
                ylo, yhi = _axis(p.axes, "y")
                if not ylo <= y <= yhi:
                    raise PollError(f"y must be between {ylo:g} and {yhi:g}")
            elif y is not None:
                raise PollError("this poll has one axis")
        have = {r.phase for r in await self._mine(user_id, poll_id)}
        if phase in have:
            raise PollError(f"you already answered {phase}")
        if phase == "after" and "before" not in have and p.axes.get("before_required", True):
            raise PollError("answer before reading first")
        r = Response(poll_id=poll_id, user_id=user_id, phase=phase, x=x, y=y, picks=chosen, at=now)
        self.s.add(r)
        await self.s.flush()
        return r

    async def _mine(self, user_id: str, poll_id: uuid.UUID) -> list[Response]:
        rows = await self.s.execute(
            select(Response).where(Response.poll_id == poll_id, Response.user_id == user_id)
        )
        return list(rows.scalars())

    async def shift(self, user_id: str, poll_id: uuid.UUID) -> tuple[float, float | None] | None:
        """(dx, dy) from before to after, or None until both are answered. dy is None on one-axis polls."""
        if await adopt(self.s, Poll, poll_id) is None:
            return None
        mine = {r.phase: r for r in await self._mine(user_id, poll_id)}
        if "before" not in mine or "after" not in mine:
            return None
        b, a = mine["before"], mine["after"]
        if b.picks is not None or a.picks is not None:
            return 0.0, None  # choice polls have no distance; compare picks instead
        return a.x - b.x, (a.y - b.y) if a.y is not None and b.y is not None else None

    async def answers(self, user_id: str, poll_id: uuid.UUID) -> dict[str, dict[str, Any] | None]:
        """The reader's own 'before' and 'after' answers (None until given), so a page knows which
        to ask for. Only ever returned to that reader."""
        if await adopt(self.s, Poll, poll_id) is None:
            return {"before": None, "after": None}
        mine = {r.phase: r for r in await self._mine(user_id, poll_id)}
        return {
            phase: {"x": r.x, "y": r.y, "picks": r.picks, "at": r.at}
            if (r := mine.get(phase))
            else None
            for phase in ("before", "after")
        }

    def _tally(self, rows: list[Response], poll: Poll) -> list[int]:
        counts = [0] * len(poll.axes["options"])
        for r in rows:
            for i in r.picks or ():
                counts[i] += 1
        return counts

    def _hist(self, values: list[tuple[float, float | None]], poll: Poll) -> list[Any]:
        lo, hi = _axis(poll.axes, "x")

        def bucket(v: float, lo_: float, hi_: float) -> int:
            return min(self.bins - 1, int((v - lo_) / (hi_ - lo_) * self.bins))

        if poll.kind == "scale1d":
            h = [0] * self.bins
            for x, _ in values:
                h[bucket(x, lo, hi)] += 1
            return h
        ylo, yhi = _axis(poll.axes, "y")
        grid = [[0] * self.bins for _ in range(self.bins)]
        for x, y in values:
            grid[bucket(y if y is not None else ylo, ylo, yhi)][bucket(x, lo, hi)] += 1
        return grid

    async def aggregate(self, poll_id: uuid.UUID) -> dict[str, Any]:
        """Histograms for before and after, and the mean shift. Anything based on fewer than ``min_k``
        people is withheld, so a small crowd cannot be read person by person."""
        p = await self.get(poll_id)
        if p.final is not None:
            return dict(p.final)  # frozen: what it showed when it closed, whatever happened since
        rows = (
            (await self.s.execute(select(Response).where(Response.poll_id == poll_id)))
            .scalars()
            .all()
        )
        by_phase: dict[str, dict[str, Response]] = {"before": {}, "after": {}}
        for r in rows:
            by_phase[r.phase][r.user_id] = r
        out: dict[str, Any] = {
            "n_before": len(by_phase["before"]), "n_after": len(by_phase["after"]),
            "before": None, "after": None, "mean_shift": None, "min_k": self.min_k,
        }  # fmt: skip
        for phase in ("before", "after"):
            if len(by_phase[phase]) >= self.min_k:
                rows_ = list(by_phase[phase].values())
                out[phase] = (
                    self._tally(rows_, p)
                    if p.kind in CHOICE
                    else self._hist([(r.x, r.y) for r in rows_], p)
                )
        both = by_phase["before"].keys() & by_phase["after"].keys()
        if len(both) >= self.min_k and p.kind in CHOICE:
            moved = sum(by_phase["after"][u].picks != by_phase["before"][u].picks for u in both)
            out["mean_shift"] = {"n": len(both), "dx": round(moved / len(both), 3), "dy": None}
        elif len(both) >= self.min_k:
            n = len(both)
            dx = sum(by_phase["after"][u].x - by_phase["before"][u].x for u in both) / n
            ys = [(by_phase["after"][u].y, by_phase["before"][u].y) for u in both]
            dy = (
                sum(a - b for a, b in ys if a is not None and b is not None) / n
                if p.kind == "scale2d"
                else None
            )
            out["mean_shift"] = {
                "n": n,
                "dx": round(dx, 3),
                "dy": round(dy, 3) if dy is not None else None,
            }
        return out

    async def snapshot(self, poll_id: uuid.UUID, at: datetime | None = None) -> PollSnapshot | None:
        """Store the poll's aggregate for the hour of ``at`` (now), replacing one already taken in
        that hour. The same ``min_k`` withholding applies, so a snapshot never shows more than the
        live aggregate does. Returns ``None`` while nobody has answered."""
        p = await self.get(poll_id)
        agg = await self.aggregate(poll_id)
        if not agg["n_before"] and not agg["n_after"]:
            return None
        hour = (at or self.now()).astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        values = {
            "poll_id": poll_id, "at": hour, "org_id": p.org_id,
            "n_before": agg["n_before"], "n_after": agg["n_after"],
            "before": agg["before"], "after": agg["after"], "mean_shift": agg["mean_shift"],
        }  # fmt: skip
        await self.s.execute(
            insert(PollSnapshot)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["poll_id", "at"],
                set_={k: v for k, v in values.items() if k not in ("poll_id", "at")},
            )
        )
        await self.s.flush()
        return await self.s.get(PollSnapshot, (poll_id, hour), populate_existing=True)

    async def snapshots(self, poll_id: uuid.UUID, limit: int = 500) -> list[PollSnapshot]:
        """The poll's snapshots, oldest first (the newest ``limit``)."""
        await self.get(poll_id)
        rows = await self.s.execute(
            select(PollSnapshot)
            .where(PollSnapshot.poll_id == poll_id)
            .order_by(PollSnapshot.at.desc())
            .limit(max(1, min(limit, 2000)))
        )
        return sorted(rows.scalars(), key=lambda x: x.at)

    async def history(self, user_id: str) -> list[dict[str, Any]]:
        """The reader's own answers and shifts, with every publisher. Only ever returned to that reader."""
        await scope_all(self.s)
        rows = (
            (
                await self.s.execute(
                    select(Response).where(Response.user_id == user_id).order_by(Response.at)
                )
            )
            .scalars()
            .all()
        )
        polls: dict[uuid.UUID, dict[str, Any]] = {}
        for r in rows:
            e = polls.setdefault(r.poll_id, {"poll_id": str(r.poll_id)})
            e[r.phase] = {"x": r.x, "y": r.y, "picks": r.picks, "at": r.at}
        for pid, e in polls.items():
            e["shift"] = await self.shift(user_id, pid)
        return list(polls.values())
