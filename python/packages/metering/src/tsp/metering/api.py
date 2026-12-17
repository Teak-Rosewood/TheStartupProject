from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .service import summary


class ModelUsage(BaseModel):
    model: str
    requests: int  # successful calls
    credits: int
    tokens_in: int = 0
    tokens_out: int = 0
    errors: int = 0  # calls that failed
    p50_ms: int | None = None  # latency of successful calls; None when none recorded one
    p95_ms: int | None = None


class KindUsage(BaseModel):
    kind: str  # ai.chat, ai.embed, ai.retrieve ...
    requests: int
    credits: int


class DayUsage(BaseModel):
    day: str  # YYYY-MM-DD
    requests: int
    credits: int
    errors: int = 0


class UsageSummary(BaseModel):
    days: int
    requests: int
    tokens_in: int
    tokens_out: int
    credits: int
    errors: int = 0  # failed calls, not counted in requests
    blocked: int = 0  # calls the content rules refused before they reached a model
    by_model: list[ModelUsage]
    by_kind: list[KindUsage] = []
    by_day: list[DayUsage]


def build_router(
    org_member: Callable[[str], Callable[..., Any]], session: Callable[..., Any]
) -> APIRouter:
    r = APIRouter()
    admin = org_member("admin")

    @r.get("/orgs/{org_id}/usage")
    async def usage(
        org_id: str,
        days: int = Query(30, ge=1, le=366),
        _m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> UsageSummary:
        return UsageSummary.model_validate(await summary(s, org_id, days))

    return r
