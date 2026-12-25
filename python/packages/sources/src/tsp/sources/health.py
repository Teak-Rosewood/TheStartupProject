"""How each source is doing: last success, how far behind it is, and how often it fails.

``source_health`` reads the run and check tables and returns one ``SourceHealth`` per source, ready for
the operator API (``GET /api/sources/health``) and the staff console page. A source is:

* ``disabled`` when switched off;
* ``never_run`` when it has no run yet;
* ``failing`` when its last two runs failed;
* ``stale`` when it has a ``schedule`` and its next run is more than one schedule interval overdue;
* ``degraded`` when its last run failed or was partial, or more than 30% of the runs in the window
  had errors;
* ``healthy`` otherwise.

The first matching state wins, in that order.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import scope_all_orgs
from tsp.jobs import next_run

from .models import Check, Run, Source

WINDOW_DAYS = 7
DEGRADED_ERROR_RATE = 0.3


@dataclass(frozen=True)
class SourceHealth:
    key: str
    name: str
    status: str
    enabled: bool
    schedule: str | None
    last_run_at: datetime | None
    last_success_at: datetime | None
    lag_seconds: float | None  # now minus the last success
    consecutive_failures: int
    runs: int  # in the window
    runs_with_errors: int
    error_rate: float  # runs with errors (failed, partial or any error counted) / runs
    items_new: int  # in the window
    last_error: str | None
    reachable: bool | None  # from the latest check
    robots_ok: bool | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _as_utc(d: datetime | None) -> datetime | None:
    return None if d is None else d if d.tzinfo else d.replace(tzinfo=UTC)


def _overdue(schedule: str | None, last_success: datetime | None, now: datetime) -> bool:
    if not schedule or last_success is None:
        return False
    try:
        due = next_run(schedule, last_success)
        interval = next_run(schedule, due) - due
    except Exception:  # a schedule this module cannot read is not evidence of staleness
        return False
    return now > due + interval


def _status(h: dict[str, Any], runs: list[Run], now: datetime) -> str:
    if not h["enabled"]:
        return "disabled"
    if not runs and h["last_run_at"] is None:
        return "never_run"
    if h["consecutive_failures"] >= 2:
        return "failing"
    if _overdue(h["schedule"], h["last_success_at"], now):
        return "stale"
    latest = runs[0] if runs else None
    if (latest is not None and latest.status in ("failed", "partial")) or (
        h["runs"] and h["error_rate"] > DEGRADED_ERROR_RATE
    ):
        return "degraded"
    return "healthy"


async def source_health(
    session: AsyncSession, *, now: datetime | None = None, window_days: int = WINDOW_DAYS
) -> list[SourceHealth]:
    """Health of every source, sorted worst first and then by key. Reads every organization's
    sources, so call it from operator code (the API route scopes the session)."""
    now = _as_utc(now) or datetime.now(UTC)
    since = now - timedelta(days=window_days)
    await scope_all_orgs(session)
    sources = list((await session.execute(select(Source).order_by(Source.key))).scalars())
    out: list[SourceHealth] = []
    for src in sources:
        runs = list(
            (
                await session.execute(
                    select(Run)
                    .where(Run.source_id == src.id)
                    .order_by(Run.started_at.desc())
                    .limit(500)
                )
            ).scalars()
        )
        window = [r for r in runs if (_as_utc(r.started_at) or now) >= since]
        streak = 0
        for r in runs:
            if r.status != "failed":
                break
            streak += 1
        success = next((r for r in runs if r.status == "ok"), None)
        last_success = _as_utc(success.finished_at or success.started_at) if success else None
        with_errors = [r for r in window if r.status in ("failed", "partial") or r.errors > 0]
        check = (
            await session.execute(
                select(Check)
                .where(Check.source_id == src.id)
                .order_by(Check.checked_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        failed = next(
            (r for r in runs if r.status in ("failed", "partial") and r.error_summary), None
        )
        h: dict[str, Any] = {
            "key": src.key,
            "name": src.name,
            "enabled": src.enabled,
            "schedule": src.schedule,
            "last_run_at": _as_utc(runs[0].started_at) if runs else None,
            "last_success_at": last_success,
            "lag_seconds": (now - last_success).total_seconds() if last_success else None,
            "consecutive_failures": streak,
            "runs": len(window),
            "runs_with_errors": len(with_errors),
            "error_rate": round(len(with_errors) / len(window), 4) if window else 0.0,
            "items_new": sum(r.items_new for r in window),
            "last_error": (failed.error_summary or "")[:500] or None if failed else None,
            "reachable": check.reachable if check else None,
            "robots_ok": check.robots_ok if check else None,
        }
        out.append(SourceHealth(status=_status(h, runs, now), **h))
    order = ["failing", "stale", "degraded", "never_run", "healthy", "disabled"]
    return sorted(out, key=lambda x: (order.index(x.status), x.key))


def render_html(rows: list[SourceHealth]) -> str:
    """A plain table for the staff console."""
    head = ("Source", "Status", "Last success", "Lag (h)", "Error rate", "New (7d)", "Last error")
    body = "".join(
        "<tr>"
        + "".join(
            f"<td>{escape(str(c))}</td>"
            for c in (
                r.key,
                r.status,
                r.last_success_at.isoformat(timespec="minutes") if r.last_success_at else "never",
                f"{r.lag_seconds / 3600:.1f}" if r.lag_seconds is not None else "",
                f"{r.error_rate:.0%}",
                r.items_new,
                r.last_error or "",
            )
        )
        + "</tr>"
        for r in rows
    )
    th = "".join(f"<th>{h}</th>" for h in head)
    return f'<table class="table table-striped"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>'
