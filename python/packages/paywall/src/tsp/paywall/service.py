from __future__ import annotations

import hashlib
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.cache import Cache
from tsp.db import rescope_all_orgs, rescope_org

from . import meter
from .crawlers import Resolver, SystemResolver, verify_crawler
from .models import Credit, Gift, Policy, Read, Unlock

Reason = Literal["entitled", "free_quota", "gift", "unlocked", "crawler", "wall", "open"]
Entitled = Callable[
    [AsyncSession, str, str], Awaitable[bool]
]  # (session, user_id, org_id) -> subscribed?
DEVICE_TTL = 24 * 3600
DEVICE_CAP = 200


class InsufficientCredits(Exception):
    pass


GiftHook = Callable[[AsyncSession, str, str, "Item", str], Awaitable[None]]


@dataclass(frozen=True)
class Item:
    id: str
    org_id: str
    type: str = "article"
    topic: str = ""  # the item's main topic; what a ``per_topic`` policy counts under


@dataclass(frozen=True)
class Visitor:
    """What the paywall needs to know about a request. Build it with ``visitor_from_request``."""

    ip: str | None = None
    user_agent: str = ""
    accept_language: str = ""
    meter_cookie: str | None = None
    gift: str | None = None
    user_id: str | None = None


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: Reason
    remaining: int  # further new items this reader may open in the window; -1 = not metered
    wall: Literal["hard", "soft"] = "hard"
    set_cookie: str | None = None  # send as the pw_m cookie when present
    require_account: bool = False  # the wall here is "create a free account"
    meter_id: str | None = None  # internal: carried to record_read


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Paywall:
    """Decides whether a visitor may read an item, and counts what they read.

    Order: verified crawler, subscriber, unlocked item, gift link, free quota, wall.

    Every paywall table has row-level security (migration ``paywall_0002``). Each method scopes the
    session to the organization it works on (the item's, or the ``org_id`` it is given) before it
    queries; ``purge`` and the compliance hooks see every organization. The anonymous
    meter is an HMAC-signed cookie. A coarse device key (network + browser + language, hashed, kept
    in the cache for a day) catches the cookie being cleared, but a key that sees more than
    ``shared_after`` different meters in a day is treated as a shared network and ignored, so an
    office, campus or mobile carrier is never walled for what its neighbours read.
    """

    secret: str
    cache: Cache
    entitled: Entitled | None = None
    resolver: Resolver = field(default_factory=SystemResolver)
    shared_after: int = 3
    #: ``on_gift(session, event, who, item, link)`` after a gift link is made (``"created"``, ``who``
    #: the giver) or used up by a new reader (``"redeemed"``, ``who`` the reader's meter or user
    #: subject). ``link`` is a short fingerprint of the token, never the token. It runs in the
    #: caller's transaction, so an audit row commits or rolls back with the change.
    on_gift: GiftHook | None = None

    # -- policies --------------------------------------------------------------------------

    async def set_policy(
        self,
        session: AsyncSession,
        org_id: str,
        name: str,
        *,
        free_items: int,
        window_days: int,
        wall: Literal["hard", "soft"] = "hard",
        applies_to: list[str] | None = None,
        require_account_after: int | None = None,
        per_topic: bool = False,
        replace: bool = False,
    ) -> Policy:
        """Add a policy. With ``replace``, every other active policy of the organization is
        deactivated in the same transaction, so this one is the only one that applies."""
        if free_items < 0 or window_days < 1:
            raise ValueError("free_items must be 0 or more and window_days at least 1")
        if require_account_after is not None and require_account_after < 0:
            raise ValueError("require_account_after cannot be negative")
        await rescope_org(session, org_id)
        if replace:
            await session.execute(
                update(Policy)
                .where(Policy.org_id == org_id, Policy.active.is_(True))
                .values(active=False)
            )
        p = Policy(
            org_id=org_id,
            name=name,
            free_items=free_items,
            window_days=window_days,
            wall=wall,
            applies_to=applies_to or [],
            require_account_after=require_account_after,
            per_topic=per_topic,
        )
        session.add(p)
        await session.flush()
        return p

    async def deactivate_policy(self, session: AsyncSession, org_id: str, policy_id: str) -> bool:
        """Stop applying a policy (kept for the record). False when the organization has no such
        active policy."""
        await rescope_org(session, org_id)
        done = await session.execute(
            update(Policy)
            .where(Policy.org_id == org_id, Policy.id == policy_id, Policy.active.is_(True))
            .values(active=False)
        )
        return bool(done.rowcount)  # type: ignore[attr-defined]

    async def policies(
        self, session: AsyncSession, org_id: str, *, active_only: bool = True
    ) -> list[Policy]:
        """The organization's policies, newest first."""
        await rescope_org(session, org_id)
        q = select(Policy).where(Policy.org_id == org_id)
        if active_only:
            q = q.where(Policy.active.is_(True))
        return list(
            (await session.execute(q.order_by(Policy.created_at.desc(), Policy.id))).scalars()
        )

    async def _policy(self, session: AsyncSession, item: Item) -> Policy | None:
        """The policy for ``item``: among active ones that cover its type, one that names the type
        beats a catch-all (empty ``applies_to``), and then the newest wins."""
        covering = [
            p
            for p in await self.policies(session, item.org_id)
            if not p.applies_to or item.type in p.applies_to
        ]
        named = [p for p in covering if p.applies_to]
        best = named or covering
        return best[0] if best else None

    # -- identity --------------------------------------------------------------------------

    async def _meter(self, v: Visitor) -> tuple[str, str | None, list[str]]:
        """(this visitor's meter id, cookie to set, other meters counted with it)."""
        existing = meter.verify(self.secret, v.meter_cookie)
        key = f"pw:alias:{existing}" if existing else None
        if existing:
            aliases = (await self.cache.get_json(key)) if key else None
            return existing, None, list(aliases or [])
        mid = meter.new_meter_id()
        dk = meter.device_key(self.secret, v.ip, v.user_agent, v.accept_language)
        seen: list[str] = list((await self.cache.get_json(f"pw:dev:{dk}")) or [])
        inherited: list[str] = []
        if len(seen) < self.shared_after:
            inherited = seen  # the same browser coming back without its cookie
        seen = (seen + [mid])[-DEVICE_CAP:]
        await self.cache.set_json(f"pw:dev:{dk}", seen, DEVICE_TTL)
        if inherited:
            await self.cache.set_json(f"pw:alias:{mid}", inherited, DEVICE_TTL * 30)
        return mid, meter.sign(self.secret, mid), inherited

    @staticmethod
    def _subject(v: Visitor, mid: str) -> list[str]:
        return ([f"u:{v.user_id}"] if v.user_id else []) + [f"m:{mid}"]

    # -- the decision ------------------------------------------------------------------------

    async def check(self, session: AsyncSession, v: Visitor, item: Item) -> Decision:
        if await verify_crawler(v.ip, v.user_agent, self.resolver):
            return Decision(True, "crawler", -1)
        await rescope_org(session, item.org_id)
        mid, cookie, aliases = await self._meter(v)
        base = Decision(False, "wall", 0, set_cookie=cookie, meter_id=mid)
        if v.user_id and self.entitled and await self.entitled(session, v.user_id, item.org_id):
            return replace(base, allowed=True, reason="entitled", remaining=-1)
        subjects = self._subject(v, mid) + [f"m:{a}" for a in aliases]
        if (
            await session.execute(
                select(func.count())
                .select_from(Unlock)
                .where(
                    Unlock.org_id == item.org_id,
                    Unlock.item_id == item.id,
                    Unlock.subject.in_(subjects),
                )
            )
        ).scalar_one():
            return replace(base, allowed=True, reason="unlocked", remaining=-1)
        if v.gift and await self._redeem_gift(session, v.gift, item, subjects[0]):
            return replace(base, allowed=True, reason="gift", remaining=-1)
        policy = await self._policy(session, item)
        if policy is None:
            return replace(base, allowed=True, reason="open", remaining=-1)
        base = replace(base, wall=policy.wall)  # type: ignore[arg-type]
        meters = [mid, *aliases]
        since = _now() - timedelta(days=policy.window_days)
        who = [Read.meter_id.in_(meters)] + ([Read.user_id == v.user_id] if v.user_id else [])
        counted = [Read.org_id == item.org_id, Read.at > since, or_(*who)]
        if policy.per_topic:
            counted.append(Read.topic == item.topic)  # only this topic's reads use up its quota
        read = (
            (await session.execute(select(Read.item_id).where(*counted).distinct())).scalars().all()
        )
        if (
            v.user_id is None
            and policy.require_account_after is not None
            and len(read) >= policy.require_account_after
            and item.id not in read
        ):
            return replace(base, require_account=True)
        if item.id in read:
            return replace(
                base,
                allowed=True,
                reason="free_quota",
                remaining=max(0, policy.free_items - len(read)),
            )
        if len(read) < policy.free_items:
            return replace(
                base, allowed=True, reason="free_quota", remaining=policy.free_items - len(read) - 1
            )
        return base

    async def record_read(self, session: AsyncSession, v: Visitor, item: Item, d: Decision) -> None:
        """Count the read. Only reads that used the free quota count; subscribers, gifts and crawlers do not."""
        if d.reason != "free_quota" or not d.allowed:
            return
        await rescope_org(session, item.org_id)
        policy = await self._policy(session, item)
        if policy is None:
            return
        since = _now() - timedelta(days=policy.window_days)
        meters = [d.meter_id] if d.meter_id else []
        who: list[ColumnElement[bool]] = [Read.meter_id.in_(meters)] if meters else []
        if v.user_id:
            who.append(Read.user_id == v.user_id)
        if (
            who
            and (
                await session.execute(
                    select(func.count())
                    .select_from(Read)
                    .where(
                        Read.org_id == item.org_id,
                        Read.item_id == item.id,
                        Read.at > since,
                        or_(*who),
                    )
                )
            ).scalar_one()
        ):
            return  # already counted in this window
        session.add(
            Read(
                org_id=item.org_id,
                user_id=v.user_id,
                meter_id=d.meter_id,
                item_id=item.id,
                topic=item.topic if policy.per_topic else "",
            )
        )

    async def purge(self, session: AsyncSession, *, keep_days: int = 400) -> int:
        """Forget reads older than ``keep_days`` (the retention schedule says 13 months) and spent gift links."""
        cutoff = _now() - timedelta(days=keep_days)
        await rescope_all_orgs(session)  # the retention schedule covers every organization
        gone = await session.execute(delete(Read).where(Read.at < cutoff))
        await session.execute(delete(Gift).where(Gift.expires_at < cutoff))
        return int(gone.rowcount or 0)  # type: ignore[attr-defined]

    # -- gifts and credits ---------------------------------------------------------------------

    async def create_gift(
        self,
        session: AsyncSession,
        user_id: str,
        item: Item,
        *,
        max_uses: int = 3,
        days: int = 7,
        limit_per_day: int = 10,
    ) -> str:
        """A link token (put it in ``?g=``). Only the hash is stored."""
        await rescope_all_orgs(session)  # the daily limit counts the giver's links everywhere
        since = _now() - timedelta(days=1)
        made = (
            await session.execute(
                select(func.count())
                .select_from(Gift)
                .where(Gift.giver_user_id == user_id, Gift.created_at > since)
            )
        ).scalar_one()
        if made >= limit_per_day:
            raise ValueError("too many gift links today")
        token = secrets.token_urlsafe(18)
        await rescope_org(session, item.org_id)
        session.add(
            Gift(
                token_hash=hash_token(token),
                org_id=item.org_id,
                item_id=item.id,
                giver_user_id=user_id,
                max_uses=max(1, max_uses),
                expires_at=_now() + timedelta(days=days),
            )
        )
        await session.flush()
        if self.on_gift is not None:
            await self.on_gift(session, "created", user_id, item, hash_token(token)[:12])
        return token

    async def _redeem_gift(
        self, session: AsyncSession, token: str, item: Item, subject: str
    ) -> bool:
        gift = await session.get(Gift, hash_token(token))
        if (
            gift is None
            or gift.org_id != item.org_id
            or gift.item_id != item.id
            or gift.expires_at < _now()
        ):
            return False
        have = (
            await session.execute(
                select(func.count())
                .select_from(Unlock)
                .where(
                    Unlock.subject == subject,
                    Unlock.org_id == item.org_id,
                    Unlock.item_id == item.id,
                )
            )
        ).scalar_one()
        if have:
            return True  # this reader already used the gift; coming back is free
        claimed = await session.execute(
            update(Gift)
            .where(Gift.token_hash == gift.token_hash, Gift.uses < Gift.max_uses)
            .values(uses=Gift.uses + 1)
            .returning(Gift.uses)
        )
        if claimed.first() is None:
            return False
        await session.execute(
            insert(Unlock)
            .values(subject=subject, org_id=item.org_id, item_id=item.id, via="gift")
            .on_conflict_do_nothing()
        )
        if self.on_gift is not None:
            await self.on_gift(session, "redeemed", subject, item, gift.token_hash[:12])
        return True

    async def add_credits(self, session: AsyncSession, user_id: str, org_id: str, n: int) -> int:
        """Call this from the payments receipt hook when someone buys a credit pack."""
        if n <= 0:
            raise ValueError("n must be positive")
        await rescope_org(session, org_id)
        row = await session.execute(
            insert(Credit)
            .values(user_id=user_id, org_id=org_id, balance=n)
            .on_conflict_do_update(
                index_elements=["user_id", "org_id"], set_={"balance": Credit.balance + n}
            )
            .returning(Credit.balance)
        )
        return int(row.scalar_one())

    async def balance(self, session: AsyncSession, user_id: str, org_id: str) -> int:
        await rescope_org(session, org_id)
        c = await session.get(Credit, (user_id, org_id))
        return c.balance if c else 0

    async def unlock(self, session: AsyncSession, user_id: str, item: Item) -> bool:
        """Spend one credit to open an item for good. True when it was newly unlocked, False if it already was."""
        await rescope_org(session, item.org_id)
        # One unlock at a time for this reader: a double click would otherwise get past the check
        # below twice and fail on the second insert.
        await session.execute(
            select(Credit.balance)
            .where(Credit.user_id == user_id, Credit.org_id == item.org_id)
            .with_for_update()
        )
        exists = await session.execute(
            select(Unlock.id).where(
                Unlock.subject == f"u:{user_id}",
                Unlock.org_id == item.org_id,
                Unlock.item_id == item.id,
            )
        )
        if exists.first():
            return False
        spent = await session.execute(
            update(Credit)
            .where(Credit.user_id == user_id, Credit.org_id == item.org_id, Credit.balance >= 1)
            .values(balance=Credit.balance - 1)
            .returning(Credit.balance)
        )
        if spent.first() is None:
            raise InsufficientCredits("no credits left")
        session.add(
            Unlock(subject=f"u:{user_id}", org_id=item.org_id, item_id=item.id, via="credit")
        )
        await session.flush()
        return True
