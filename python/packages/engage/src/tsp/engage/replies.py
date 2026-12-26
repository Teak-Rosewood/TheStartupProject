"""Replies to takes, with a depth cap.

Off by default: ``EngageConfig.reply_depth`` is 0. With ``reply_depth=2`` a reader may reply to an
accepted take (depth 1) and to a reply of that take (depth 2), and no deeper.

**Moderation is inherited.** A reply is only shown when it is accepted, every reply above it is
accepted, and the take itself is accepted. So a take or a reply that is later rejected, removed or
erased takes everything under it out of view, with no work on each descendant. A reply is checked
when it is written by the cheap moderators you give (length, a blocklist; the model rubrics that
judge takes are not run on replies): a reply that fails is stored as ``rejected`` with the reason,
shown to its author only, and purged by the retention job like a rejected take. Staff can
``remove`` any reply.

Replying needs what submitting a take needs (signed in, subscribed when that is required, onboarded
and having read the item), asked through ``can_reply``.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record

from .config import EngageConfig
from .models import Reply, Submission
from .moderation import Draft, Moderator
from .scope import scope, scope_all

MAX_THREAD = 500  # replies read for one take


class ReplyError(Exception):
    pass


@dataclass
class Node:
    """A visible reply and the visible replies under it, oldest first."""

    reply: Reply
    children: list[Node]


CanReply = Callable[[str | None, str, str], Awaitable[Any]]  # (user, org, item) -> .ok / .reasons


def _now() -> datetime:
    return datetime.now(UTC)


class Replies:
    def __init__(
        self,
        session: AsyncSession,
        cfg: EngageConfig,
        moderators: Sequence[Moderator] = (),
        *,
        can_reply: CanReply | None = None,
        clock: Callable[[], datetime] = _now,
    ):
        self.s, self.cfg, self.moderators, self.can_reply, self.now = (
            session,
            cfg,
            list(moderators),
            can_reply,
            clock,
        )

    async def _take(self, org_id: str, take_id: uuid.UUID) -> Submission:
        await scope(self.s, org_id)
        take = (
            await self.s.execute(
                select(Submission).where(Submission.id == take_id, Submission.org_id == org_id)
            )
        ).scalar_one_or_none()
        if take is None:
            raise LookupError("no such take")
        return take

    async def _all(self, take_id: uuid.UUID) -> list[Reply]:
        return list(
            (
                await self.s.execute(
                    select(Reply)
                    .where(Reply.take_id == take_id)
                    .order_by(Reply.created_at, Reply.id)
                    .limit(MAX_THREAD)
                )
            )
            .scalars()
            .all()
        )

    @staticmethod
    def _visible(rows: list[Reply]) -> dict[uuid.UUID, Reply]:
        """The replies whose own status and every ancestor's is accepted."""
        by_id = {r.id: r for r in rows}
        ok: dict[uuid.UUID, Reply] = {}
        for r in sorted(rows, key=lambda x: x.depth):
            if r.status == "accepted" and (r.parent_id is None or r.parent_id in ok):
                ok[r.id] = r
        return {k: v for k, v in ok.items() if k in by_id}

    async def reply(
        self,
        user_id: str,
        org_id: str,
        take_id: uuid.UUID,
        body: str,
        *,
        parent_id: uuid.UUID | None = None,
        author_name: str = "",
    ) -> Reply:
        """Add a reply. Raises ``ReplyError`` when replies are off, the take or parent is not open to
        replies, the depth cap is reached or the reader may not reply yet. A reply the moderators
        refuse is returned with ``status == "rejected"`` and the reason."""
        if self.cfg.reply_depth < 1:
            raise ReplyError("replies are not switched on")
        body = body.strip()
        if not body:
            raise ReplyError("write something")
        take = await self._take(org_id, take_id)
        if take.status != "accepted":
            raise ReplyError("you can only reply to an accepted take")
        if self.can_reply is not None:
            e = await self.can_reply(user_id, org_id, take.item_id)
            if not e.ok:
                raise ReplyError("not allowed yet: " + ", ".join(e.reasons))
        depth = 1
        if parent_id is not None:
            rows = await self._all(take_id)
            parent = self._visible(rows).get(parent_id)
            if parent is None:
                raise ReplyError("you can only reply to a reply that is showing")
            depth = parent.depth + 1
        if depth > self.cfg.reply_depth:
            raise ReplyError(f"replies go at most {self.cfg.reply_depth} deep")
        if len(body) > self.cfg.reply_max_chars:
            raise ReplyError(f"keep a reply to {self.cfg.reply_max_chars} characters")
        r = Reply(
            id=uuid.uuid4(),
            org_id=org_id,
            item_id=take.item_id,
            take_id=take_id,
            parent_id=parent_id,
            depth=depth,
            user_id=user_id,
            author_name=author_name[:80],
            body=body,
            created_at=datetime.now(
                UTC
            ),  # the database's now() is one value for a whole transaction
        )
        draft = Draft(str(r.id), org_id, take.item_id, user_id, take.side, body)
        for m in self.moderators:
            v = await m.run(draft, None)  # type: ignore[arg-type]
            if v.status != "pass":
                r.status, r.reason, r.decided_at = "rejected", v.reason, self.now()
                break
        self.s.add(r)
        await self.s.flush()
        return r

    async def thread(self, org_id: str, take_id: uuid.UUID) -> list[Node]:
        """The take's visible replies as a tree. Nothing for a take that is not accepted."""
        take = await self._take(org_id, take_id)
        if take.status != "accepted":
            return []
        ok = self._visible(await self._all(take_id))
        nodes = {i: Node(r, []) for i, r in ok.items()}
        roots: list[Node] = []
        for i, r in ok.items():  # already oldest first
            (nodes[r.parent_id].children if r.parent_id else roots).append(nodes[i])
        return roots

    async def remove(
        self, org_id: str, reply_id: uuid.UUID, actor: Actor, reason: str = ""
    ) -> Reply:
        """Staff take a reply down. Everything under it goes out of view with it."""
        await scope(self.s, org_id)
        r = (
            await self.s.execute(
                select(Reply).where(Reply.id == reply_id, Reply.org_id == org_id).with_for_update()
            )
        ).scalar_one_or_none()
        if r is None:
            raise LookupError("no such reply")
        if r.status != "removed":
            r.status, r.reason, r.decided_at = "removed", reason.strip()[:300], self.now()
            await self.s.flush()
            await record(
                self.s, "engage.reply.removed", actor=actor, target=("reply", str(r.id)),
                org_id=org_id, take=str(r.take_id), reason=r.reason,
            )  # fmt: skip
        return r

    async def mine(self, user_id: str) -> list[Reply]:
        """The reader's own replies, with every publisher, newest first, whatever their status."""
        await scope_all(self.s)
        return list(
            (
                await self.s.execute(
                    select(Reply)
                    .where(Reply.user_id == user_id)
                    .order_by(Reply.created_at.desc(), Reply.id)
                    .limit(200)
                )
            )
            .scalars()
            .all()
        )
