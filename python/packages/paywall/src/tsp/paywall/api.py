from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import client_ip

from .meter import COOKIE, MAX_AGE_S
from .service import Decision, InsufficientCredits, Item, Paywall, Reason, Visitor


class ItemIn(BaseModel):
    org_id: str
    item_id: str = Field(min_length=1, max_length=200)
    type: str = Field(default="article", max_length=40)


class GiftIn(ItemIn):
    max_uses: int = Field(default=3, ge=1, le=20)
    days: int = Field(default=7, ge=1, le=30)


def visitor_from_request(request: Request, user_id: str | None = None) -> Visitor:
    return Visitor(
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
        accept_language=request.headers.get("accept-language", ""),
        meter_cookie=request.cookies.get(COOKIE),
        gift=request.query_params.get("g"),
        user_id=user_id,
    )


class AccessOut(BaseModel):
    """Whether this reader may read the item now, and why."""

    allowed: bool
    reason: Reason = Field(
        description="entitled (subscriber), free_quota, gift, unlocked, crawler, open (no "
        "policy applies) or wall"
    )
    remaining: int = Field(
        description="further new items this reader may open in the window; -1 when not metered"
    )
    wall: Literal["hard", "soft"]
    require_account: bool = Field(description="the wall here asks for a free account")


class GiftOut(BaseModel):
    token: str = Field(description="add as ?g=<token> to the item's link")


class UnlockOut(BaseModel):
    unlocked: bool
    newly_unlocked: bool = Field(description="false when the item was already unlocked")
    credits: int = Field(description="the reader's credits left with this organization")


def _out(d: Decision) -> AccessOut:
    return AccessOut(
        allowed=d.allowed,
        reason=d.reason,
        remaining=d.remaining,
        wall=d.wall,
        require_account=d.require_account,
    )


def build_router(
    pw: Paywall,
    account: Callable[..., Any],
    optional_user: Callable[..., Any],
    session: Callable[..., Any],
    *,
    secure_cookie: bool = True,
) -> APIRouter:
    """``GET /paywall/status`` and ``POST /paywall/read`` work for anyone (``optional_user`` returns a
    user id or None); gifts and unlocks need a signed-in account. Call ``read`` when the page is shown."""
    r = APIRouter(prefix="/paywall")

    def stamp(resp: Response, d: Decision) -> None:
        if d.set_cookie:
            resp.set_cookie(
                COOKIE,
                d.set_cookie,
                max_age=MAX_AGE_S,
                httponly=True,
                samesite="lax",
                secure=secure_cookie,
            )
        resp.headers["Cache-Control"] = "private, no-store"

    @r.get("/status")
    async def status(
        request: Request,
        response: Response,
        org_id: str,
        item: str,
        type: str = "article",
        uid: str | None = Depends(optional_user),
        s: AsyncSession = Depends(session),
    ) -> AccessOut:
        d = await pw.check(s, visitor_from_request(request, uid), Item(item, org_id, type))
        stamp(response, d)
        return _out(d)

    @r.post("/read")
    async def read(
        body: ItemIn,
        request: Request,
        response: Response,
        uid: str | None = Depends(optional_user),
        s: AsyncSession = Depends(session),
    ) -> AccessOut:
        v, it = visitor_from_request(request, uid), Item(body.item_id, body.org_id, body.type)
        d = await pw.check(s, v, it)
        await pw.record_read(s, v, it, d)
        stamp(response, d)
        return _out(d)

    @r.post("/gifts", status_code=201)
    async def gift(
        body: GiftIn, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> GiftOut:
        try:
            token = await pw.create_gift(
                s,
                u.sub,
                Item(body.item_id, body.org_id, body.type),
                max_uses=body.max_uses,
                days=body.days,
            )
        except ValueError as e:
            raise HTTPException(429, detail={"type": "rate_limited", "message": str(e)}) from e
        return GiftOut(token=token)

    @r.post("/unlock")
    async def unlock(
        body: ItemIn, u: Any = Depends(account), s: AsyncSession = Depends(session)
    ) -> UnlockOut:
        try:
            new = await pw.unlock(s, u.sub, Item(body.item_id, body.org_id, body.type))
        except InsufficientCredits as e:
            raise HTTPException(
                402, detail={"type": "insufficient_credits", "message": str(e)}
            ) from e
        return UnlockOut(
            unlocked=True, newly_unlocked=new, credits=await pw.balance(s, u.sub, body.org_id)
        )

    return r
