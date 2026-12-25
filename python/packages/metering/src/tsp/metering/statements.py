"""Monthly usage statements and budget alerts."""

from __future__ import annotations

import csv
import io
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import all_orgs_scope, org_scope

from .models import UsageBudget

LEVELS = (80, 100)
Alert = Callable[[str, int, int, int], Awaitable[None]]  # org_id, level, used, budget


def month_bounds(period: str) -> tuple[datetime, datetime]:
    """The UTC start and end of ``YYYY-MM``. A bad period is a ``ValueError``."""
    try:
        start = datetime.strptime(period, "%Y-%m").replace(tzinfo=UTC)
    except ValueError as e:
        raise ValueError("period must look like 2026-12") from e
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    return start, end


def current_period(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


async def statement(session: AsyncSession, org_id: str, period: str) -> dict[str, Any]:
    """What an organization used in one UTC month: totals, then one line per model and kind.
    Counts and credits cover successful calls; ``errors`` counts the failures, which are free."""
    start, end = month_bounds(period)
    args = {"o": org_id, "a": start, "b": end}
    window = "FROM usage_records WHERE org_id = :o AND ts >= :a AND ts < :b"
    async with org_scope(session, org_id):
        lines = (
            await session.execute(
                text(
                    "SELECT kind, COALESCE(model, 'unknown'), "
                    "count(*) FILTER (WHERE status = 'ok'), "
                    "COALESCE(sum(units_in) FILTER (WHERE status = 'ok'), 0), "
                    "COALESCE(sum(units_out) FILTER (WHERE status = 'ok'), 0), "
                    "COALESCE(sum(credits) FILTER (WHERE status = 'ok'), 0), "
                    f"count(*) FILTER (WHERE status = 'error') {window} "
                    "AND status IN ('ok', 'error') GROUP BY 1, 2 ORDER BY 6 DESC, 1, 2"
                ),
                args,
            )
        ).all()
        budget = await session.get(UsageBudget, org_id)
    rows = [
        {
            "kind": k,
            "model": m,
            "requests": int(n),
            "tokens_in": int(ti),
            "tokens_out": int(to),
            "credits": int(c),
            "errors": int(e),
        }
        for k, m, n, ti, to, c, e in lines
    ]
    total = {
        f: sum(r[f] for r in rows)
        for f in ("requests", "tokens_in", "tokens_out", "credits", "errors")
    }
    budget_credits = budget.monthly_credits if budget else None
    return {
        "org_id": org_id,
        "period": period,
        "from": start.date().isoformat(),
        "to": end.date().isoformat(),  # exclusive
        **total,
        "budget_credits": budget_credits,
        "percent_of_budget": round(100 * total["credits"] / budget_credits, 1)
        if budget_credits
        else None,
        "lines": rows,
    }


def statement_csv(st: dict[str, Any]) -> str:
    """The statement as CSV: one row per kind and model, then a ``total`` row."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    cols = ("requests", "tokens_in", "tokens_out", "credits", "errors")
    w.writerow(("period", "kind", "model", *cols))
    for r in st["lines"]:
        w.writerow((st["period"], _safe(r["kind"]), _safe(r["model"]), *(r[c] for c in cols)))
    w.writerow((st["period"], "total", "", *(st[c] for c in cols)))
    return out.getvalue()


def _safe(value: str) -> str:
    """Stop a spreadsheet from running a cell that starts like a formula."""
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


async def set_budget(session: AsyncSession, org_id: str, monthly_credits: int | None) -> None:
    """Set the monthly budget in credits, or remove it with ``None``. A new amount starts the alerts over."""
    if monthly_credits is not None and monthly_credits <= 0:
        raise ValueError("the budget must be more than 0 credits")
    async with org_scope(session, org_id):
        row = await session.get(UsageBudget, org_id)
        if monthly_credits is None:
            if row:
                await session.delete(row)
            return
        if row is None:
            session.add(
                UsageBudget(org_id=org_id, monthly_credits=monthly_credits, alerted_level=0)
            )
        else:
            row.monthly_credits = monthly_credits
            row.alerted_period = None
            row.alerted_level = 0
        await session.flush()


async def check_budget(
    session: AsyncSession, org_id: str, on_alert: Alert, *, now: datetime | None = None
) -> int | None:
    """Send the 80 and 100 percent alerts for this month that have not gone out yet; returns the
    highest level reached now (None without a budget). Each level fires once a month: the
    100 alert includes the 80 one only if that was not sent before, and both are marked."""
    period = current_period(now)
    start, end = month_bounds(period)
    async with org_scope(session, org_id):
        row = await session.get(UsageBudget, org_id)
        if row is None:
            return None
        used = int(
            (
                await session.execute(
                    text(
                        "SELECT COALESCE(sum(credits), 0) FROM usage_records "
                        "WHERE org_id = :o AND ts >= :a AND ts < :b AND status = 'ok'"
                    ),
                    {"o": org_id, "a": start, "b": end},
                )
            ).scalar_one()
        )
        done = row.alerted_level if row.alerted_period == period else 0
        reached = max((lv for lv in LEVELS if used * 100 >= row.monthly_credits * lv), default=0)
        for level in LEVELS:
            if done < level <= reached:
                await on_alert(org_id, level, used, row.monthly_credits)
                row.alerted_period, row.alerted_level = period, level
                await session.flush()
        return reached or None


async def check_all_budgets(
    session: AsyncSession, on_alert: Alert, *, now: datetime | None = None
) -> int:
    """``check_budget`` for every organization with a budget; run it hourly. Returns how many were checked."""
    async with all_orgs_scope(session):
        ids = list((await session.execute(select(UsageBudget.org_id))).scalars())
    for org_id in ids:
        await check_budget(session, org_id, on_alert, now=now)
    return len(ids)
