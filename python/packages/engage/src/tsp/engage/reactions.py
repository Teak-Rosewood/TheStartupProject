from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Reaction, Receipt
from .scope import adopt, scope


class ReactionError(Exception):
    """The reaction is refused; the message says why."""


class TooManyReactions(Exception):
    pass


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Reactions:
    """One reaction per reader per item. Sending another kind replaces it, sending the same kind
    again takes it back. Anti-abuse: the reader must have been served the full item (a read
    receipt exists, unless ``need_read`` is off), the kind must be one the publisher configured,
    and ``allow(user)`` can rate limit."""

    def __init__(
        self,
        session: AsyncSession,
        kinds: tuple[str, ...],
        *,
        need_read: bool = True,
        clock: Callable[[], datetime] = _utcnow,
        allow: Callable[[str], Awaitable[bool]] | None = None,
    ):
        self.s, self.kinds, self.need_read, self.now, self.allow = (
            session,
            kinds,
            need_read,
            clock,
            allow,
        )

    async def react(self, user_id: str, org_id: str, item_id: str, kind: str) -> str | None:
        """Returns the reader's reaction afterwards: ``kind``, or ``None`` when it was taken back."""
        if kind not in self.kinds:
            raise ReactionError(f"unknown reaction: choose one of {', '.join(self.kinds)}")
        if self.allow is not None and not await self.allow(user_id):
            raise TooManyReactions(user_id)
        if self.need_read:
            receipt = await adopt(self.s, Receipt, (user_id, item_id))
            if receipt is None or receipt.org_id != org_id or not receipt.served_full:
                raise ReactionError("read the story before reacting to it")
        await scope(self.s, org_id)
        mine = await self.s.get(Reaction, (user_id, item_id))
        if mine is None:
            self.s.add(
                Reaction(user_id=user_id, item_id=item_id, org_id=org_id, kind=kind, at=self.now())
            )
            await self.s.flush()
            return kind
        if mine.org_id != org_id:
            raise ReactionError("no such story")
        if mine.kind == kind:
            await self.s.delete(mine)
            await self.s.flush()
            return None
        mine.kind, mine.at = kind, self.now()
        await self.s.flush()
        return kind

    async def mine(self, user_id: str, item_id: str) -> str | None:
        r = await adopt(self.s, Reaction, (user_id, item_id))
        return r.kind if r else None

    async def counts(self, org_id: str, item_id: str) -> dict[str, int]:
        """Every configured kind with its count (zero when nobody chose it)."""
        await scope(self.s, org_id)
        rows = await self.s.execute(
            select(Reaction.kind, func.count())
            .where(Reaction.org_id == org_id, Reaction.item_id == item_id)
            .group_by(Reaction.kind)
        )
        got = dict(rows.tuples().all())
        return {k: int(got.get(k, 0)) for k in self.kinds}
