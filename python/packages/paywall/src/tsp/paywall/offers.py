"""Trial extensions and winback offers, as rules in plan config.

A rule says who may be offered what: ``trial_extension`` adds days to a trial that is running or
has just ended, ``winback`` brings back someone whose subscription ended a while ago. Rules live in
your plan config (a dict or JSON file, see :func:`load_offers`); this module decides whether a
reader is eligible, records each offer that is made, and tells you in words why a reader is not.
It does not touch billing: a granted offer is a row you apply through your payments code and then
mark ``redeemed``.

Nothing is offered twice by accident: each rule has ``max_per_user`` (default 1) and an optional
``cooldown_days`` since the reader's last offer of any rule. Every grant, redeem and void goes to
``on_offer`` in the caller's transaction, so an audit row commits or rolls back with it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import rescope_org

from .models import OfferGrant

KINDS = ("trial_extension", "winback")


class OfferError(Exception):
    """An offer cannot be made or used. ``reason`` is a short code, the message says it in words."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class OfferRule:
    code: str
    kind: str  # trial_extension | winback
    days: int = 0  # trial_extension: days added
    discount_percent: int = 0  # winback: percent off the first renewal
    plans: tuple[str, ...] = ()  # only readers on (or last on) these plans; empty = any
    #: trial_extension: the trial may be offered this many days before it ends, until this many after
    before_end_days: int = 3
    after_end_days: int = 0
    #: winback: the subscription must have ended at least / at most this many days ago
    min_lapsed_days: int = 30
    max_lapsed_days: int = 180
    max_per_user: int = 1
    cooldown_days: int = 0
    valid_days: int = 14  # how long a granted offer stays redeemable
    active: bool = True


@dataclass(frozen=True)
class Standing:
    """What your billing says about a reader. ``status``: trialing | active | ended | none."""

    status: str
    plan: str | None = None
    trial_ends_at: datetime | None = None
    ended_at: datetime | None = None  # when the last subscription ended


Facts = Callable[[AsyncSession, str, str], Awaitable[Standing]]  # (session, user_id, org_id)
OfferHook = Callable[[AsyncSession, str, str, str, OfferRule, OfferGrant], Awaitable[None]]


@dataclass(frozen=True)
class Eligibility:
    rule: OfferRule
    eligible: bool
    reason: str | None = None  # why not, in words
    code: str | None = None  # short code for the reason


def _rule(raw: dict[str, Any]) -> OfferRule:
    known = set(OfferRule.__dataclass_fields__)
    extra = set(raw) - known
    if extra:
        raise ValueError(f"offer {raw.get('code')!r}: unknown setting {sorted(extra)[0]!r}")
    if not raw.get("code") or raw.get("kind") not in KINDS:
        raise ValueError(
            f"offer {raw.get('code')!r}: needs a code and a kind of {' or '.join(KINDS)}"
        )
    r = OfferRule(**{**raw, "plans": tuple(raw.get("plans", ()))})
    for name in (
        "days", "discount_percent", "before_end_days", "after_end_days", "min_lapsed_days",
        "max_lapsed_days", "cooldown_days",
    ):  # fmt: skip
        if getattr(r, name) < 0:
            raise ValueError(f"offer {r.code!r}: {name} cannot be negative")
    if r.max_per_user < 1 or r.valid_days < 1:
        raise ValueError(f"offer {r.code!r}: max_per_user and valid_days must be at least 1")
    if r.kind == "trial_extension" and r.days < 1:
        raise ValueError(f"offer {r.code!r}: a trial extension needs days")
    if r.kind == "winback" and not 1 <= r.discount_percent <= 100 and r.days < 1:
        raise ValueError(f"offer {r.code!r}: a winback needs discount_percent (1-100) or days")
    if r.kind == "winback" and r.max_lapsed_days < r.min_lapsed_days:
        raise ValueError(f"offer {r.code!r}: max_lapsed_days is below min_lapsed_days")
    return r


def load_offers(source: str | Path | dict[str, Any] | list[dict[str, Any]]) -> list[OfferRule]:
    """Rules from plan config: a list, ``{"offers": [...]}``, or the path of a JSON file with either.
    Raises ``ValueError`` naming the rule that is wrong, so a typo fails at start-up."""
    data: Any = source
    if isinstance(source, str | Path):
        data = json.loads(Path(source).read_text())
    if isinstance(data, dict):
        data = data.get("offers", [])
    rules = [_rule(dict(d)) for d in data]
    codes = [r.code for r in rules]
    if len(set(codes)) != len(codes):
        raise ValueError("two offers have the same code")
    return rules


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Offers:
    rules: list[OfferRule]
    facts: Facts
    on_offer: OfferHook | None = None
    clock: Callable[[], datetime] = field(default=_now)

    def _rule(self, code: str) -> OfferRule:
        for r in self.rules:
            if r.code == code and r.active:
                return r
        raise OfferError("unknown_offer", f"there is no offer {code!r}")

    async def _history(self, s: AsyncSession, user_id: str, org_id: str) -> list[OfferGrant]:
        await rescope_org(s, org_id)
        return list(
            (
                await s.execute(
                    select(OfferGrant)
                    .where(OfferGrant.user_id == user_id, OfferGrant.org_id == org_id)
                    .order_by(OfferGrant.granted_at)
                )
            )
            .scalars()
            .all()
        )

    def _judge(
        self, r: OfferRule, st: Standing, past: list[OfferGrant], now: datetime
    ) -> Eligibility:
        def no(code: str, why: str) -> Eligibility:
            return Eligibility(r, False, why, code)

        if r.plans and st.status != "none" and st.plan not in r.plans:
            return no("plan", "this offer is not for the reader's plan")
        mine = [g for g in past if g.rule_code == r.code and g.state != "void"]
        if len(mine) >= r.max_per_user:
            return no("used", "the reader has already had this offer")
        live = [g.granted_at for g in past if g.state != "void"]
        if r.cooldown_days and live and now < max(live) + timedelta(days=r.cooldown_days):
            return no("cooldown", "the reader had another offer too recently")
        if r.kind == "trial_extension":
            if st.trial_ends_at is None or st.status not in ("trialing", "ended"):
                return no("no_trial", "the reader has no trial to extend")
            if st.status == "ended" and st.ended_at is not None and st.trial_ends_at != st.ended_at:
                return no("no_trial", "the reader's trial was followed by a subscription")
            if now < st.trial_ends_at - timedelta(days=r.before_end_days):
                return no("too_early", "the trial has too long to run to extend it yet")
            if now > st.trial_ends_at + timedelta(days=r.after_end_days):
                return no("too_late", "the trial ended too long ago to extend it")
            return Eligibility(r, True)
        # winback
        if st.status in ("trialing", "active"):
            return no("subscribed", "the reader is subscribed")
        if st.ended_at is None:
            return no("never_subscribed", "the reader never subscribed")
        lapsed = (now - st.ended_at).days
        if lapsed < r.min_lapsed_days:
            return no("too_recent", "the subscription ended too recently for a winback")
        if lapsed > r.max_lapsed_days:
            return no("too_old", "the subscription ended too long ago for a winback")
        return Eligibility(r, True)

    async def check(self, s: AsyncSession, user_id: str, org_id: str) -> list[Eligibility]:
        """Every active rule with whether this reader may have it now, and if not, why."""
        st = await self.facts(s, user_id, org_id)
        past = await self._history(s, user_id, org_id)
        now = self.clock()
        return [self._judge(r, st, past, now) for r in self.rules if r.active]

    async def grant(self, s: AsyncSession, user_id: str, org_id: str, code: str) -> OfferGrant:
        """Make the offer, if the reader is eligible; otherwise raise :class:`OfferError`."""
        r = self._rule(code)
        st = await self.facts(s, user_id, org_id)
        past = await self._history(s, user_id, org_id)  # also scopes the session to the org
        now = self.clock()
        e = self._judge(r, st, past, now)
        if not e.eligible:
            raise OfferError(e.code or "ineligible", e.reason or "not eligible")
        g = OfferGrant(
            id=uuid.uuid4().hex,
            org_id=org_id,
            user_id=user_id,
            rule_code=r.code,
            kind=r.kind,
            days=r.days,
            discount_percent=r.discount_percent,
            state="granted",
            granted_at=now,
            expires_at=now + timedelta(days=r.valid_days),
        )
        s.add(g)
        await s.flush()
        if self.on_offer is not None:
            await self.on_offer(s, "granted", user_id, org_id, r, g)
        return g

    async def _mine(self, s: AsyncSession, user_id: str, org_id: str, offer_id: str) -> OfferGrant:
        await rescope_org(s, org_id)
        g = (
            await s.execute(
                select(OfferGrant)
                .where(OfferGrant.id == offer_id, OfferGrant.org_id == org_id)
                .where(OfferGrant.user_id == user_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if g is None:
            raise OfferError("unknown_offer", "there is no such offer for this reader")
        return g

    async def redeem(self, s: AsyncSession, user_id: str, org_id: str, offer_id: str) -> OfferGrant:
        """Mark a granted offer used, once you have applied it. Refuses one that was used or has
        lapsed. Check again that the reader still qualifies by calling :meth:`check` first if the
        offer has been waiting."""
        g = await self._mine(s, user_id, org_id, offer_id)
        if g.state != "granted":
            raise OfferError("not_open", f"this offer is already {g.state}")
        if self.clock() >= g.expires_at:
            raise OfferError("expired", "this offer has expired")
        g.state, g.redeemed_at = "redeemed", self.clock()
        await s.flush()
        if self.on_offer is not None:
            await self.on_offer(s, "redeemed", user_id, org_id, self._known(g), g)
        return g

    async def void(self, s: AsyncSession, user_id: str, org_id: str, offer_id: str) -> OfferGrant:
        """Withdraw an offer that has not been used. It stops counting against ``max_per_user``."""
        g = await self._mine(s, user_id, org_id, offer_id)
        if g.state != "granted":
            raise OfferError("not_open", f"this offer is already {g.state}")
        g.state = "void"
        await s.flush()
        if self.on_offer is not None:
            await self.on_offer(s, "void", user_id, org_id, self._known(g), g)
        return g

    def _known(self, g: OfferGrant) -> OfferRule:
        for r in self.rules:
            if r.code == g.rule_code:
                return r
        return OfferRule(code=g.rule_code, kind=g.kind, days=g.days)  # a rule since removed

    async def counts(self, s: AsyncSession, org_id: str) -> dict[str, int]:
        """Offers made per rule in an organization, for the staff to see what is being used."""
        await rescope_org(s, org_id)
        rows = await s.execute(
            select(OfferGrant.rule_code, func.count())
            .where(OfferGrant.org_id == org_id, OfferGrant.state != "void")
            .group_by(OfferGrant.rule_code)
        )
        return {code: n for code, n in rows.all()}
