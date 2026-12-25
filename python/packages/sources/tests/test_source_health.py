from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from fastapi import FastAPI
from tsp.sources import build_router, source_health
from tsp.sources.health import render_html
from tsp.sources.models import Check, Run, Source

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)


def run(source_id, hours_ago, status="ok", *, new=5, errors=0, summary=None):
    start = NOW - timedelta(hours=hours_ago)
    return Run(
        source_id=source_id, stream="s", started_at=start, finished_at=start + timedelta(minutes=2),
        status=status, items_new=new, errors=errors, error_summary=summary,
    )  # fmt: skip


async def seed(owner):
    async with owner.session() as s:
        rows = {
            "good": Source(key="good", name="Good", url="https://g.test", schedule="every 6h"),
            "late": Source(key="late", name="Late", url="https://l.test", schedule="every 6h"),
            "flaky": Source(key="flaky", name="Flaky", url="https://f.test"),
            "dead": Source(key="dead", name="Dead", url="https://d.test"),
            "new": Source(key="new", name="New", url="https://n.test"),
            "off": Source(key="off", name="Off", url="https://o.test", enabled=False),
        }
        s.add_all(rows.values())
        await s.flush()
        ids = {k: v.id for k, v in rows.items()}
        s.add_all(
            [run(ids["good"], h) for h in (1, 7, 13)]
            + [run(ids["late"], h) for h in (20, 26)]  # 6h schedule, nothing for 20h
            + [run(ids["flaky"], 2, "partial", errors=3, summary="blocked: 403"), run(ids["flaky"], 30), run(ids["flaky"], 40)]
            + [run(ids["dead"], 1, "failed", new=0, errors=1, summary="boom"), run(ids["dead"], 2, "failed", new=0, errors=1, summary="old boom"), run(ids["dead"], 50)]
            + [run(ids["off"], 1)]
            + [Check(source_id=ids["good"], reachable=True, robots_ok=True)]
        )  # fmt: skip


async def test_each_state_is_told_apart_and_worst_comes_first(db, owner) -> None:
    await seed(owner)
    async with owner.session() as s:
        rows = {h.key: h for h in await source_health(s, now=NOW)}
        order = [h.key for h in await source_health(s, now=NOW)]
    assert {k: h.status for k, h in rows.items()} == {
        "good": "healthy", "late": "stale", "flaky": "degraded", "dead": "failing",
        "new": "never_run", "off": "disabled",
    }  # fmt: skip
    assert order == ["dead", "late", "flaky", "new", "good", "off"]


async def test_numbers_behind_the_states(db, owner) -> None:
    await seed(owner)
    async with owner.session() as s:
        rows = {h.key: h for h in await source_health(s, now=NOW)}
    good, flaky, dead = rows["good"], rows["flaky"], rows["dead"]
    assert good.runs == 3 and good.items_new == 15 and good.error_rate == 0.0
    assert good.last_success_at == NOW - timedelta(hours=1) + timedelta(minutes=2)
    assert good.lag_seconds == (timedelta(hours=1) - timedelta(minutes=2)).total_seconds()
    assert good.reachable is True and good.robots_ok is True and rows["late"].reachable is None
    assert flaky.runs == 3 and flaky.runs_with_errors == 1 and flaky.error_rate == 0.3333
    assert flaky.last_error == "blocked: 403" and flaky.consecutive_failures == 0
    assert (
        dead.consecutive_failures == 2
        and dead.last_error == "boom"
        and dead.last_success_at is not None
    )
    assert rows["new"].last_run_at is None and rows["new"].lag_seconds is None


async def test_window_limits_the_counts(db, owner) -> None:
    await seed(owner)
    async with owner.session() as s:
        week = {h.key: h for h in await source_health(s, now=NOW)}
        day = {h.key: h for h in await source_health(s, now=NOW, window_days=1)}
    assert week["dead"].runs == 3 and day["dead"].runs == 2  # the 50-hour-old run: week only
    assert day["good"].runs == 3 and day["late"].runs == 1


async def test_the_operator_route_and_html(db, owner) -> None:
    await seed(owner)

    async def session():
        async with db.session() as s:
            yield s

    app = FastAPI()
    app.include_router(build_router(lambda: None, session, lambda: None))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        got = (await c.get("/api/sources/health")).json()
        assert [x["key"] for x in got][:2] == ["dead", "late"] or got[0]["status"] in (
            "failing",
            "stale",
        )
        assert {x["key"] for x in got} == {"good", "late", "flaky", "dead", "new", "off"}
    async with owner.session() as s:
        html = render_html(await source_health(s, now=NOW))
    assert "<td>dead</td>" in html and "boom" in html and "never" in html
    assert render_html([]).count("<tr>") == 1
