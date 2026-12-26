"""``/engage/takes/{id}/replies``: threaded replies to accepted takes (only when replies are on)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .replies import Node, Replies, ReplyError


class ReplyBody(BaseModel):
    org_id: str
    body: str = Field(min_length=1, max_length=2000)
    parent_id: uuid.UUID | None = Field(
        default=None, description="the reply this answers; none for the take itself"
    )
    author_name: str = Field(default="", max_length=80)


class ReasonBody(BaseModel):
    reason: str = Field(default="", max_length=300)


class ReplyOut(BaseModel):
    id: str
    take_id: str
    parent_id: str | None
    depth: int
    body: str
    author: str
    status: str = Field(
        description="accepted, rejected (the author's own, with a reason) or removed"
    )
    reason: str
    at: datetime | None


class ReplyNode(ReplyOut):
    children: list[ReplyNode]


ReplyNode.model_rebuild()


class ThreadOut(BaseModel):
    total: int
    max_depth: int = Field(description="how deep replies may go; 0 when replies are off")
    replies: list[ReplyNode]


def _out(r: Any, *, mine: bool = False) -> ReplyOut:
    return ReplyOut(
        id=str(r.id),
        take_id=str(r.take_id),
        parent_id=str(r.parent_id) if r.parent_id else None,
        depth=r.depth,
        body=r.body,
        author=r.author_name or "Reader",
        status=r.status,
        reason=r.reason if mine else "",
        at=r.created_at,
    )


def _tree(n: Node) -> ReplyNode:
    return ReplyNode(**_out(n.reply).model_dump(), children=[_tree(c) for c in n.children])


def _size(nodes: list[Node]) -> int:
    return sum(1 + _size(n.children) for n in nodes)


def build_replies_router(
    account: Callable[..., Any],
    session: Callable[..., Any],
    replies_factory: Callable[[AsyncSession], Replies],
    principal: Callable[..., Any] | None = None,
    *,
    allow_reply: Callable[[str], Awaitable[bool]] | None = None,
) -> APIRouter:
    """Readers write replies (``account`` is the signed-in user); anyone reads a take's thread;
    staff with the reviewer role (``principal``) remove replies. ``allow_reply(user_sub)`` is asked
    before each reply and answers 429 ``rate_limited`` when it says no."""
    r = APIRouter(prefix="/engage")

    async def guard(coro: Any) -> Any:
        try:
            return await coro
        except LookupError as ex:
            raise HTTPException(404, str(ex)) from ex
        except ReplyError as ex:
            raise HTTPException(422, detail={"type": "reply_refused", "message": str(ex)}) from ex

    @r.get("/takes/{take_id}/replies")
    async def thread(
        take_id: uuid.UUID, org_id: str, s: AsyncSession = Depends(session)
    ) -> ThreadOut:
        """The take's replies as a tree, oldest first. Only accepted replies under an accepted
        take show; the tree is empty when replies are off."""
        rep = replies_factory(s)
        nodes: list[Node] = await guard(rep.thread(org_id, take_id))
        return ThreadOut(
            total=_size(nodes), max_depth=rep.cfg.reply_depth, replies=[_tree(n) for n in nodes]
        )

    @r.post("/takes/{take_id}/replies", status_code=201)
    async def reply(
        take_id: uuid.UUID,
        body: ReplyBody,
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> ReplyOut:
        """Reply to an accepted take or to one of its replies. A reply the checks refuse is
        answered with its status ``rejected`` and the reason."""
        if allow_reply is not None and not await allow_reply(u.sub):
            raise HTTPException(429, detail={"type": "rate_limited", "message": "slow down"})
        got = await guard(
            replies_factory(s).reply(
                u.sub,
                body.org_id,
                take_id,
                body.body,
                parent_id=body.parent_id,
                author_name=body.author_name,
            )  # fmt: skip
        )
        return _out(got, mine=True)

    @r.get("/me/replies")
    async def mine(
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> list[ReplyOut]:
        """The reader's own replies, every status, with the reason for a refused one."""
        return [_out(x, mine=True) for x in (await replies_factory(s).mine(u.sub))[:limit]]

    if principal is not None:
        from tsp.audit import Actor

        @r.post("/staff/replies/{reply_id}/remove")
        async def remove(
            reply_id: uuid.UUID,
            body: ReasonBody,
            p: Any = Depends(principal),
            s: AsyncSession = Depends(session),
        ) -> ReplyOut:
            """Take a reply down; the replies under it leave with it."""
            if "reviewer" not in p.roles:
                raise HTTPException(403, "needs the reviewer role")
            got = await guard(
                replies_factory(s).remove(p.org_id, reply_id, Actor(p.sub, "reviewer"), body.reason)
            )
            return _out(got, mine=True)

    return r
