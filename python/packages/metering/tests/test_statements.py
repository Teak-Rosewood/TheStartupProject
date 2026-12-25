import csv
import io
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from tsp.db import scope_org
from tsp.metering import check_all_budgets, check_budget, set_budget, statement, statement_csv
from tsp.metering.statements import month_bounds

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)


async def add(s, org, ts, kind="ai.chat", model="llama", credits=1, status="ok", tin=10, tout=20):
    async with s.begin_nested():
        await scope_org(s, org)
        await s.execute(
            text(
                "INSERT INTO usage_records (org_id, ts, kind, model, units_in, units_out, credits, status) "
                "VALUES (:o, :t, :k, :m, :i, :u, :c, :s)"
            ),
            {
                "o": org,
                "t": ts,
                "k": kind,
                "m": model,
                "i": tin,
                "u": tout,
                "c": credits,
                "s": status,
            },
        )


def test_month_bounds():
    a, b = month_bounds("2026-12")
    assert (a.isoformat(), b.isoformat()) == (
        "2026-12-01T00:00:00+00:00",
        "2027-01-01T00:00:00+00:00",
    )
    for bad in ("2026-13", "december", "2026-1-1", ""):
        with pytest.raises(ValueError):
            month_bounds(bad)


async def test_a_statement_covers_one_month_of_one_organization(db):
    async with db.session() as s:
        await add(s, "o1", datetime(2026, 11, 30, 23, 59, tzinfo=UTC), credits=50)  # last month
        await add(s, "o1", datetime(2026, 12, 1, 0, 0, tzinfo=UTC), credits=3)
        await add(s, "o1", datetime(2026, 12, 5, tzinfo=UTC), credits=2, tin=5, tout=5)
        await add(
            s, "o1", datetime(2026, 12, 6, tzinfo=UTC), kind="ai.embed", model="e5", credits=1
        )
        await add(s, "o1", datetime(2026, 12, 7, tzinfo=UTC), credits=0, status="error")
        await add(s, "o1", datetime(2026, 12, 8, tzinfo=UTC), credits=0, status="blocked")
        await add(s, "o1", datetime(2027, 1, 1, 0, 0, tzinfo=UTC), credits=40)  # next month
        await add(s, "o2", datetime(2026, 12, 5, tzinfo=UTC), credits=99)
        await set_budget(s, "o1", 12)
    async with db.session() as s:
        st = await statement(s, "o1", "2026-12")
    assert (st["requests"], st["credits"], st["errors"]) == (3, 6, 1)
    assert (st["tokens_in"], st["tokens_out"]) == (25, 45)
    assert st["from"] == "2026-12-01" and st["to"] == "2027-01-01"
    assert st["budget_credits"] == 12 and st["percent_of_budget"] == 50.0
    assert [
        (r["kind"], r["model"], r["requests"], r["credits"], r["errors"]) for r in st["lines"]
    ] == [
        ("ai.chat", "llama", 2, 5, 1),
        ("ai.embed", "e5", 1, 1, 0),
    ]
    async with db.session() as s:
        assert (await statement(s, "o1", "2026-10"))["lines"] == []
        assert (await statement(s, "o3", "2026-12"))["budget_credits"] is None


async def test_the_csv_has_a_total_row_and_defuses_formulas(db):
    async with db.session() as s:
        await add(s, "o1", datetime(2026, 12, 5, tzinfo=UTC), kind="=cmd()", model="m", credits=4)
    async with db.session() as s:
        text_ = statement_csv(await statement(s, "o1", "2026-12"))
    rows = list(csv.reader(io.StringIO(text_)))
    assert rows[0][:3] == ["period", "kind", "model"]
    assert rows[1][1] == "'=cmd()"
    assert rows[-1][:2] == ["2026-12", "total"] and rows[-1][6] == "4"


async def test_alerts_fire_once_per_level_per_month(db):
    sent: list[tuple[str, int, int, int]] = []

    async def on_alert(org, level, used, budget):
        sent.append((org, level, used, budget))

    async with db.session() as s:
        await set_budget(s, "o1", 10)
        await add(s, "o1", datetime(2026, 12, 2, tzinfo=UTC), credits=7)
    async with db.session() as s:
        assert await check_budget(s, "o1", on_alert, now=NOW) is None  # 70 percent
    assert sent == []
    async with db.session() as s:
        await add(s, "o1", datetime(2026, 12, 3, tzinfo=UTC), credits=1)
    async with db.session() as s:
        assert await check_budget(s, "o1", on_alert, now=NOW) == 80
        assert await check_budget(s, "o1", on_alert, now=NOW) == 80  # no second 80 alert
    assert sent == [("o1", 80, 8, 10)]
    async with db.session() as s:
        await add(s, "o1", datetime(2026, 12, 4, tzinfo=UTC), credits=5)  # 13 of 10
    async with db.session() as s:
        assert await check_budget(s, "o1", on_alert, now=NOW) == 100
        await check_budget(s, "o1", on_alert, now=NOW)
    assert sent == [("o1", 80, 8, 10), ("o1", 100, 13, 10)]
    # A new month starts over; changing the budget does too.
    async with db.session() as s:
        await add(s, "o1", datetime(2027, 1, 2, tzinfo=UTC), credits=9)
    async with db.session() as s:
        await check_budget(s, "o1", on_alert, now=datetime(2027, 1, 10, tzinfo=UTC))
    assert sent[-1] == ("o1", 80, 9, 10)
    async with db.session() as s:
        await set_budget(s, "o1", 11)
        await check_budget(s, "o1", on_alert, now=datetime(2027, 1, 10, tzinfo=UTC))
    assert sent[-1] == ("o1", 80, 9, 11) and len(sent) == 4


async def test_a_jump_past_both_levels_sends_both_and_the_sweep_covers_every_budget(db):
    sent: list[tuple[str, int]] = []

    async def on_alert(org, level, used, budget):
        sent.append((org, level))

    async with db.session() as s:
        await set_budget(s, "o1", 10)
        await set_budget(s, "o2", 10)
        await add(s, "o1", datetime(2026, 12, 2, tzinfo=UTC), credits=30)
        await add(s, "o2", datetime(2026, 12, 2, tzinfo=UTC), credits=1)
        await add(s, "o3", datetime(2026, 12, 2, tzinfo=UTC), credits=100)  # no budget
    async with db.session() as s:
        assert await check_all_budgets(s, on_alert, now=NOW) == 2
    assert sorted(sent) == [("o1", 80), ("o1", 100)]
    async with db.session() as s:
        await set_budget(s, "o1", None)
        with pytest.raises(ValueError):
            await set_budget(s, "o2", 0)


async def test_statement_and_budget_routes(db):
    from types import SimpleNamespace

    import httpx
    from fastapi import FastAPI
    from tsp.metering import build_router

    async def session():
        async with db.session() as s:
            yield s

    app = FastAPI()
    app.include_router(build_router(lambda _role: lambda: SimpleNamespace(), session))
    async with db.session() as s:
        await add(s, "o1", datetime(2026, 12, 5, tzinfo=UTC), credits=4)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.put("/orgs/o1/usage/budget", json={"monthly_credits": 8})
        assert r.status_code == 200 and r.json() == {"monthly_credits": 8}
        assert (await c.get("/orgs/o1/usage/budget")).json() == {"monthly_credits": 8}
        r = await c.get("/orgs/o1/usage/statement?period=2026-12")
        assert r.status_code == 200
        body = r.json()
        assert (
            body["credits"] == 4
            and body["percent_of_budget"] == 50.0
            and body["from"] == "2026-12-01"
        )
        r = await c.get("/orgs/o1/usage/statement?period=2026-12&format=csv")
        assert r.headers["content-type"].startswith("text/csv")
        assert "usage-2026-12.csv" in r.headers["content-disposition"]
        assert r.text.splitlines()[-1].startswith("2026-12,total")
        assert (await c.get("/orgs/o1/usage/statement?period=nope")).status_code == 422
        assert (
            await c.put("/orgs/o1/usage/budget", json={"monthly_credits": 0})
        ).status_code == 422
        r = await c.put("/orgs/o1/usage/budget", json={"monthly_credits": None})
        assert r.status_code == 422 or r.json() == {"monthly_credits": None}
