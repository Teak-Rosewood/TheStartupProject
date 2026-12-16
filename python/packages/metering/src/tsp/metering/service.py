from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from fnmatch import fnmatchcase
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import org_scope

from .models import UsageRecord


@dataclass(frozen=True)
class Rates:
    """Credits charged per 1,000 tokens. Output usually costs more than input; set them from your
    provider prices plus margin (docs/startup/03-metrics.md: know your cost per request)."""

    in_per_1k: float = 1.0
    out_per_1k: float = 3.0
    min_charge: int = 1  # every successful call costs at least this

    def __post_init__(self) -> None:
        if min(self.in_per_1k, self.out_per_1k) < 0 or self.min_charge < 0:
            raise ValueError("rates cannot be negative")


@dataclass(frozen=True)
class RateTable:
    """Rates per model, for when models cost you different amounts. ``by_model`` keys are a model
    name (``llama-3.3-70b``), a provider and model (``groq/llama-3.3-70b``) or a pattern with ``*``
    (``claude-*``, ``openai/*``). ``for_model`` tries the exact names first, then the longest
    matching pattern, then ``default``."""

    default: Rates = field(default_factory=Rates)
    by_model: Mapping[str, Rates] = field(default_factory=dict)

    def for_model(self, model: str | None, provider: str | None = None) -> Rates:
        if not model:
            return self.default
        names = [f"{provider}/{model}", model] if provider else [model]
        for name in names:
            if name in self.by_model:
                return self.by_model[name]
        patterns = sorted((k for k in self.by_model if "*" in k), key=len, reverse=True)
        for pattern in patterns:
            if any(fnmatchcase(name, pattern) for name in names):
                return self.by_model[pattern]
        return self.default

    @classmethod
    def parse(cls, data: Mapping[str, Any], default: Rates | None = None) -> RateTable:
        """Read ``{"model": {"in": 2, "out": 6, "min": 1}}``. A missing ``in``, ``out`` or ``min``
        takes the default's; anything else that is not a number of credits is a ``ValueError``."""
        base = default or Rates()
        table: dict[str, Rates] = {}
        for name, entry in data.items():
            if not isinstance(entry, Mapping) or not set(entry) <= {"in", "out", "min"}:
                raise ValueError(f"rates for {name!r} must be an object with in, out and min")
            values = [
                entry.get(k, d)
                for k, d in (
                    ("in", base.in_per_1k),
                    ("out", base.out_per_1k),
                    ("min", base.min_charge),
                )
            ]
            if any(isinstance(v, bool) or not isinstance(v, int | float) for v in values):
                raise ValueError(f"rates for {name!r} must be numbers")
            if not float(values[2]).is_integer():
                raise ValueError(f"the minimum charge for {name!r} must be a whole number")
            table[name] = Rates(float(values[0]), float(values[1]), int(values[2]))
        return cls(base, table)


def rates_for(rates: Rates | RateTable, model: str | None, provider: str | None = None) -> Rates:
    """``rates`` itself, or the table's rates for ``model``."""
    return rates.for_model(model, provider) if isinstance(rates, RateTable) else rates


def price_credits(tokens_in: int, tokens_out: int, rates: Rates) -> int:
    """Whole credits, rounded up so fractions never become free usage."""
    raw = tokens_in / 1000 * rates.in_per_1k + tokens_out / 1000 * rates.out_per_1k
    return max(rates.min_charge, math.ceil(raw))


def estimate_tokens(text_: str) -> int:
    """Rough count (about 4 characters per token) for providers that report no usage and for streams."""
    return max(1, math.ceil(len(text_) / 4)) if text_ else 0


async def record_usage(
    session: AsyncSession,
    *,
    org_id: str,
    kind: str,
    api_key_id: str | None = None,
    model: str | None = None,
    provider: str | None = None,
    units_in: int = 0,
    units_out: int = 0,
    credits: int = 0,
    latency_ms: int | None = None,
    status: str = "ok",
    request_id: str | None = None,
    **meta: Any,
) -> None:
    """Add one record. ``usage_records`` has row-level security (migration ``metering_0002``): the
    record is written under its own organization's scope and the caller's scope is then put back,
    so this is safe to call from any module, mid-transaction."""
    async with org_scope(session, org_id):
        session.add(
            UsageRecord(
                org_id=org_id,
                api_key_id=api_key_id,
                kind=kind,
                model=model,
                provider=provider,
                units_in=units_in,
                units_out=units_out,
                credits=credits,
                latency_ms=latency_ms,
                status=status,
                request_id=request_id,
                meta=meta,
            )
        )


async def usage_count(session: AsyncSession, org_id: str, kind: str, since: datetime) -> int:
    """How many records of ``kind`` ``org_id`` has had since ``since`` (any status), for caps such
    as a monthly page allowance. Puts the caller's scope back afterwards."""
    async with org_scope(session, org_id):
        return int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(UsageRecord)
                    .where(
                        UsageRecord.org_id == org_id,
                        UsageRecord.kind == kind,
                        UsageRecord.ts >= since,
                    )
                )
            ).scalar_one()
        )


async def summary(session: AsyncSession, org_id: str, days: int = 30) -> dict[str, Any]:
    async with org_scope(session, org_id):
        return await _summary(session, org_id, days)


async def _summary(session: AsyncSession, org_id: str, days: int) -> dict[str, Any]:
    """Requests, tokens and credits count successful calls only; ``errors`` and ``blocked`` count
    the rest. Latency percentiles come from successful calls that recorded one."""
    days = max(1, min(days, 366))
    window = "WHERE org_id = :o AND ts > now() - make_interval(days => :d)"
    args = {"o": org_id, "d": days}
    totals = (
        await session.execute(
            text(
                "SELECT count(*) FILTER (WHERE status = 'ok'), "
                "COALESCE(sum(units_in) FILTER (WHERE status = 'ok'), 0), "
                "COALESCE(sum(units_out) FILTER (WHERE status = 'ok'), 0), "
                "COALESCE(sum(credits) FILTER (WHERE status = 'ok'), 0), "
                "count(*) FILTER (WHERE status = 'error'), "
                f"count(*) FILTER (WHERE status = 'blocked') FROM usage_records {window}"
            ),
            args,
        )
    ).one()
    ok_latency = "FILTER (WHERE status = 'ok' AND latency_ms IS NOT NULL)"
    by_model = (
        await session.execute(
            text(
                "SELECT COALESCE(model, 'unknown'), count(*) FILTER (WHERE status = 'ok'), "
                "COALESCE(sum(credits) FILTER (WHERE status = 'ok'), 0), "
                "COALESCE(sum(units_in) FILTER (WHERE status = 'ok'), 0), "
                "COALESCE(sum(units_out) FILTER (WHERE status = 'ok'), 0), "
                "count(*) FILTER (WHERE status = 'error'), "
                f"percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) {ok_latency}, "
                f"percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) {ok_latency} "
                f"FROM usage_records {window} AND status IN ('ok', 'error') "
                "GROUP BY 1 ORDER BY 3 DESC, 2 DESC LIMIT 20"
            ),
            args,
        )
    ).all()
    by_kind = (
        await session.execute(
            text(
                "SELECT kind, count(*), sum(credits) "
                f"FROM usage_records {window} AND status = 'ok' GROUP BY 1 ORDER BY 3 DESC, 1"
            ),
            args,
        )
    ).all()
    by_day = (
        await session.execute(
            text(
                "SELECT ts::date, count(*) FILTER (WHERE status = 'ok'), "
                "COALESCE(sum(credits) FILTER (WHERE status = 'ok'), 0), "
                "count(*) FILTER (WHERE status = 'error') "
                f"FROM usage_records {window} AND status IN ('ok', 'error') GROUP BY 1 ORDER BY 1"
            ),
            args,
        )
    ).all()

    def ms(v: Any) -> int | None:
        return None if v is None else round(float(v))

    return {
        "days": days,
        "requests": int(totals[0]),
        "tokens_in": int(totals[1]),
        "tokens_out": int(totals[2]),
        "credits": int(totals[3]),
        "errors": int(totals[4]),
        "blocked": int(totals[5]),
        "by_model": [
            {
                "model": m,
                "requests": int(n),
                "credits": int(c),
                "tokens_in": int(ti),
                "tokens_out": int(to),
                "errors": int(e),
                "p50_ms": ms(p50),
                "p95_ms": ms(p95),
            }
            for m, n, c, ti, to, e, p50, p95 in by_model
        ],
        "by_kind": [{"kind": k, "requests": int(n), "credits": int(c)} for k, n, c in by_kind],
        "by_day": [
            {"day": str(d), "requests": int(n), "credits": int(c), "errors": int(e)}
            for d, n, c, e in by_day
        ],
    }
