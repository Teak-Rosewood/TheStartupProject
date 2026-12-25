from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import org_scope

from .models import UsageBudget
from .service import summary
from .statements import current_period, set_budget, statement, statement_csv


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


class StatementLine(BaseModel):
    kind: str
    model: str
    requests: int
    tokens_in: int
    tokens_out: int
    credits: int
    errors: int


class UsageStatement(BaseModel):
    org_id: str
    period: str
    from_: str = Field(alias="from")
    to: str = Field(description="The first day after the month")
    requests: int
    tokens_in: int
    tokens_out: int
    credits: int
    errors: int
    budget_credits: int | None
    percent_of_budget: float | None
    lines: list[StatementLine]


class BudgetIn(BaseModel):
    monthly_credits: int | None = Field(description="Credits per month, or null to remove it", gt=0)


class BudgetOut(BaseModel):
    monthly_credits: int | None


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

    @r.get(
        "/orgs/{org_id}/usage/statement",
        response_model=UsageStatement,
        response_model_by_alias=True,
    )
    async def usage_statement(
        org_id: str,
        period: str | None = Query(None, description="YYYY-MM, UTC; the current month if left out"),
        format: str = Query("json", pattern="^(json|csv)$"),
        _m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> Any:
        try:
            st = await statement(s, org_id, period or current_period())
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        if format == "csv":
            return Response(
                statement_csv(st),
                media_type="text/csv",
                headers={"content-disposition": f'attachment; filename="usage-{st["period"]}.csv"'},
            )
        return st

    @r.get("/orgs/{org_id}/usage/budget")
    async def get_budget(
        org_id: str, _m: Any = Depends(admin), s: AsyncSession = Depends(session)
    ) -> BudgetOut:
        async with org_scope(s, org_id):
            row = await s.get(UsageBudget, org_id)
        return BudgetOut(monthly_credits=row.monthly_credits if row else None)

    @r.put("/orgs/{org_id}/usage/budget")
    async def put_budget(
        org_id: str,
        body: BudgetIn,
        _m: Any = Depends(admin),
        s: AsyncSession = Depends(session),
    ) -> BudgetOut:
        await set_budget(s, org_id, body.monthly_credits)
        return BudgetOut(monthly_credits=body.monthly_credits)

    return r
