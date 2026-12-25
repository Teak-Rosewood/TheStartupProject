from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .config import EngageConfig
from .reactions import ReactionError, Reactions, TooManyReactions


class ReactionBody(BaseModel):
    org_id: str
    kind: str = Field(min_length=1, max_length=40)


class ReactionCounts(BaseModel):
    counts: dict[str, int] = Field(
        description="Every configured kind, with how many readers chose it"
    )
    mine: str | None = Field(default=None, description="The signed-in reader's own reaction")


def build_reactions_router(
    account: Callable[..., Any],
    session: Callable[..., Any],
    cfg: EngageConfig | None = None,
    *,
    allow_react: Callable[[str], Awaitable[bool]] | None = None,
) -> APIRouter:
    """Reactions to a story. ``PUT /engage/reactions/{item_id}`` sets (or, sent again, takes back)
    the signed-in reader's one reaction; ``GET /public/engage/reactions/{item_id}?org_id=`` shows
    the counts to anyone, and ``GET /engage/reactions/{item_id}?org_id=`` adds the reader's own."""
    cfg = cfg or EngageConfig()
    r = APIRouter()

    def reactions(s: AsyncSession) -> Reactions:
        return Reactions(
            s, cfg.reaction_kinds, need_read=cfg.reactions_need_read, allow=allow_react
        )

    @r.get("/public/engage/reactions/{item_id}")
    async def public_counts(
        item_id: str, org_id: str, response: Response, s: AsyncSession = Depends(session)
    ) -> ReactionCounts:
        response.headers["Cache-Control"] = "public, max-age=60"
        return ReactionCounts(counts=await reactions(s).counts(org_id, item_id))

    @r.get("/engage/reactions/{item_id}")
    async def mine(
        item_id: str, org_id: str, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> ReactionCounts:
        rx = reactions(s)
        return ReactionCounts(
            counts=await rx.counts(org_id, item_id), mine=await rx.mine(u.sub, item_id)
        )

    @r.put("/engage/reactions/{item_id}")
    async def react(
        item_id: str,
        body: ReactionBody,
        u: Any = Depends(account),
        s: AsyncSession = Depends(session),
    ) -> ReactionCounts:
        rx = reactions(s)
        try:
            now = await rx.react(u.sub, body.org_id, item_id, body.kind)
        except TooManyReactions as ex:
            raise HTTPException(429, detail={"type": "rate_limited"}) from ex
        except ReactionError as ex:
            raise HTTPException(
                422, detail={"type": "reaction_rejected", "message": str(ex)}
            ) from ex
        return ReactionCounts(counts=await rx.counts(body.org_id, item_id), mine=now)

    return r
