"""The weekly "what moved" report: which stories trended, which topics rose or fell against the week
before, which new terms appeared, and what the editors picked. Built
from what the service already stores; written as JSON for tools and Markdown for people."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import rescope_org

from .models import CandidateRow, SignalRow, TopicRow


@dataclass
class Trending:
    label: str
    region: str
    best_score: float
    days: int  # how many days of the week it was a candidate
    best_day: date
    status: str  # new | picked | dismissed: the latest decision


@dataclass
class Movement:
    label: str
    this_week: float
    last_week: float
    change: float | None  # relative change; None when last week was zero


@dataclass
class Picked:
    label: str
    day: date
    by: str | None
    note: str | None


@dataclass
class WeeklyReport:
    org_id: str
    week_start: date  # a Monday
    week_end: date  # the Sunday after it
    generated_at: datetime
    top: list[Trending] = field(default_factory=list)
    risers: list[Movement] = field(default_factory=list)
    fallers: list[Movement] = field(default_factory=list)
    new_terms: list[Movement] = field(default_factory=list)
    picked: list[Picked] = field(default_factory=list)
    totals: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        """Plain data: dates and times as ISO strings, so it can go straight to ``json.dumps``."""

        def plain(v: Any) -> Any:
            if isinstance(v, dict):
                return {k: plain(x) for k, x in v.items()}
            if isinstance(v, list):
                return [plain(x) for x in v]
            if isinstance(v, date):  # datetime too
                return v.isoformat()
            return v

        out: dict[str, Any] = plain(asdict(self))
        return out

    def to_markdown(self) -> str:
        t = self.totals
        lines = [
            f"# What moved: week of {self.week_start.isoformat()}",
            "",
            f"{self.week_start.isoformat()} to {self.week_end.isoformat()}. "
            f"{t.get('candidates', 0)} candidates, {t.get('picked', 0)} picked, "
            f"{t.get('dismissed', 0)} dismissed, {t.get('undecided', 0)} not decided.",
            "",
        ]

        def md(text: str) -> str:
            return text.replace("|", "\\|").replace("\n", " ").strip()

        def table(title: str, head: list[str], rows: list[list[str]], empty: str) -> None:
            lines.append(f"## {title}")
            lines.append("")
            if not rows:
                lines.extend([empty, ""])
                return
            lines.append("| " + " | ".join(head) + " |")
            lines.append("|" + "|".join(" --- " for _ in head) + "|")
            lines.extend("| " + " | ".join(r) + " |" for r in rows)
            lines.append("")

        def pct(m: Movement) -> str:
            return "new" if m.change is None else f"{m.change * 100:+.0f}%"

        table(
            "Trending",
            ["Story", "Region", "Best score", "Days", "Status"],
            [
                [md(x.label), x.region or "all", f"{x.best_score:.1f}", str(x.days), x.status]
                for x in self.top
            ],
            "Nothing scored high enough this week.",
        )
        for title, rows, empty in (
            ("Rising", self.risers, "No topic rose enough to report."),
            ("Falling", self.fallers, "No topic fell enough to report."),
            ("New terms", self.new_terms, "No new terms appeared."),
        ):
            table(
                title,
                ["Topic", "This week", "Last week", "Change"],
                [[md(m.label), f"{m.this_week:g}", f"{m.last_week:g}", pct(m)] for m in rows],
                empty,
            )
        table(
            "Picked",
            ["Story", "Day", "By", "Note"],
            [[md(p.label), p.day.isoformat(), p.by or "", md(p.note or "")] for p in self.picked],
            "Nothing was picked.",
        )
        return "\n".join(lines).rstrip() + "\n"


def week_of(day: date) -> date:
    """The Monday of the week that holds ``day``."""
    return day - timedelta(days=day.weekday())


def _start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=UTC)


async def weekly_report(
    session: AsyncSession,
    org_id: str,
    week_start: date,
    *,
    now: datetime | None = None,
    limit: int = 10,
    min_volume: float = 10.0,
    min_change: float = 0.25,
) -> WeeklyReport:
    """The report for the week starting on the Monday ``week_start`` (a UTC week, like the daily
    scans). A topic is "rising" or "falling" when its signal volume changed by at least
    ``min_change`` (0.25 is 25%) from last week and one of the two weeks reached ``min_volume``;
    a term with no volume last week is listed under new terms instead."""
    if week_start.weekday() != 0:
        raise ValueError("a report starts on a Monday")
    await rescope_org(session, org_id)
    week_end = week_start + timedelta(days=6)
    lo, hi, prev = (
        _start(week_start),
        _start(week_start + timedelta(days=7)),
        _start(week_start - timedelta(days=7)),
    )
    report = WeeklyReport(org_id, week_start, week_end, now or datetime.now(UTC))

    cands = list(
        (
            await session.execute(
                select(CandidateRow)
                .where(
                    CandidateRow.org_id == org_id,
                    CandidateRow.day >= week_start,
                    CandidateRow.day <= week_end,
                )
                .order_by(CandidateRow.day, CandidateRow.id)
            )
        ).scalars()
    )
    best: dict[tuple[str, str], Trending] = {}
    for c in cands:
        key = (c.label, c.region)
        cur = best.get(key)
        if cur is None:
            best[key] = Trending(c.label, c.region, c.score, 1, c.day, c.status)
            continue
        cur.days += 1
        cur.status = c.status if c.status != "new" or cur.status == "new" else cur.status
        if c.score > cur.best_score:
            cur.best_score, cur.best_day = c.score, c.day
    report.top = sorted(best.values(), key=lambda t: (-t.best_score, t.label))[:limit]
    report.picked = [
        Picked(c.label, c.day, c.picked_by, c.note) for c in cands if c.status == "picked"
    ]
    report.totals = {
        "candidates": len(cands),
        "picked": sum(c.status == "picked" for c in cands),
        "dismissed": sum(c.status == "dismissed" for c in cands),
        "undecided": sum(c.status == "new" for c in cands),
    }

    labels = {
        t.id: t.label
        for t in (
            await session.execute(select(TopicRow).where(TopicRow.org_id == org_id))
        ).scalars()
    }
    term = SignalRow.attrs["label"].astext

    async def volumes(start: datetime, end: datetime) -> dict[str, tuple[float, bool]]:
        rows = await session.execute(
            select(SignalRow.topic_id, term, func.sum(SignalRow.value))
            .where(SignalRow.org_id == org_id, SignalRow.at > start, SignalRow.at <= end)
            .group_by(SignalRow.topic_id, term)
        )
        out: dict[str, tuple[float, bool]] = {}
        for topic_id, label, total in rows.all():
            name = labels.get(topic_id) if topic_id else label
            if not name:
                continue
            old, _ = out.get(name, (0.0, False))
            out[name] = (old + float(total), topic_id is None)
        return out

    now_v, before_v = await volumes(lo, hi), await volumes(prev, lo)
    risers: list[Movement] = []
    fallers: list[Movement] = []
    for name in sorted({*now_v, *before_v}):
        this, emerging = now_v.get(name, (0.0, before_v.get(name, (0.0, False))[1]))
        last = before_v.get(name, (0.0, False))[0]
        if max(this, last) < min_volume:
            continue
        change = None if last == 0 else (this - last) / last
        m = Movement(
            name, round(this, 2), round(last, 2), None if change is None else round(change, 3)
        )
        if emerging and last == 0 and this > 0:
            report.new_terms.append(m)
        elif last == 0 and this > 0:
            risers.append(m)
        elif change is not None and change >= min_change:
            risers.append(m)
        elif change is not None and change <= -min_change:
            fallers.append(m)
    big = float("inf")
    report.risers = sorted(
        risers, key=lambda m: (-(m.change if m.change is not None else big), m.label)
    )[:limit]
    report.fallers = sorted(
        fallers, key=lambda m: (m.change if m.change is not None else 0, m.label)
    )[:limit]
    report.new_terms = sorted(report.new_terms, key=lambda m: (-m.this_week, m.label))[:limit]

    return report
