from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .report import WeeklyReport, week_of, weekly_report
from .service import TrendsService

ReportSink = Callable[[str, WeeklyReport], Awaitable[None]]


def register_jobs(
    registry: Any, service: TrendsService, *, report_sink: ReportSink | None = None
) -> None:
    """``trends.collect`` hourly (all signals, all organizations), ``trends.scan`` daily at 05:00 UTC
    for the day just ended, ``trends.prune`` daily. With ``report_sink``, ``trends.weekly_report``
    runs daily at 06:30 UTC and on Mondays builds last week's "what moved" report for every
    organization with topics and hands each to ``report_sink(org_id, report)`` (write it to a bucket,
    mail it, post it). Running it again for the same week gives the same report."""

    @registry.job("trends.collect")
    async def collect(ctx: Any, payload: dict[str, Any]) -> None:
        await service.collect_all()

    @registry.job("trends.scan")
    async def scan(ctx: Any, payload: dict[str, Any]) -> None:
        day = (datetime.now(UTC) - timedelta(days=1)).date()
        await service.scan_all(day)

    @registry.job("trends.prune")
    async def prune(ctx: Any, payload: dict[str, Any]) -> None:
        await service.prune()

    if report_sink is not None:

        @registry.job("trends.weekly_report")
        async def weekly(ctx: Any, payload: dict[str, Any]) -> None:
            today = datetime.now(UTC).date()
            if today.weekday() != 0 and not payload.get("force"):
                return  # scheduled daily, builds once a week
            week = week_of(today) - timedelta(days=7)
            if payload.get("week"):
                week = date.fromisoformat(str(payload["week"]))
            for org in await service.orgs():
                async with service.db.session() as s:
                    report = await weekly_report(s, org, week)
                await report_sink(org, report)

        registry.schedule("trends-weekly-report", "daily 06:30", "trends.weekly_report")

    registry.schedule("trends-collect", "every 1h", "trends.collect")
    registry.schedule("trends-scan", "daily 05:00", "trends.scan")
    registry.schedule("trends-prune", "daily 06:00", "trends.prune")
