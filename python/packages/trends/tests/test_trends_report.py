"""The weekly "what moved" report: content, JSON, Markdown and the job."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_trends_service import ORG, OTHER, make  # noqa: F401
from tsp.db import scope_all_orgs
from tsp.jobs import JobRegistry
from tsp.trends import CandidateRow, SignalRow, WeeklyReport, register_jobs, week_of, weekly_report

MON = date(2026, 2, 23)
LO = datetime(2026, 2, 23, tzinfo=UTC)


async def seed(owner, svc, db):
    async with db.session() as s:
        fryer = await svc.upsert_topic(s, ORG, "fryer", "Air fryer", ["air fryer"])
        ramen = await svc.upsert_topic(s, ORG, "ramen", "Ramen", ["ramen"])
        tiny = await svc.upsert_topic(s, ORG, "tiny", "Tiny", ["tiny"])
    async with owner.session() as s:
        await scope_all_orgs(s)

        def sig(org, topic, days_from_lo, value, label=None):
            s.add(
                SignalRow(
                    org_id=org, topic_id=topic, signal="feed_volume", region="",
                    at=LO + timedelta(days=days_from_lo, hours=1), value=Decimal(value),
                    attrs={"label": label} if label else {},
                )
            )  # fmt: skip

        sig(ORG, fryer.id, 1, 60)  # this week: 60 + 40
        sig(ORG, fryer.id, 4, 40)
        sig(ORG, fryer.id, -3, 50)  # last week: 50  -> +100%
        sig(ORG, ramen.id, 2, 20)  # 20 against 80 -> -75%
        sig(ORG, ramen.id, -2, 80)
        sig(ORG, tiny.id, 2, 3)  # below the volume floor
        sig(ORG, None, 3, 30, label="viral dal")  # an emerging term, new this week
        sig(ORG, None, -5, 15, label="old term")  # only last week: not new, and it fell to zero
        sig(OTHER, None, 3, 99, label="their term")  # another organization's
        s.add(
            CandidateRow(org_id=ORG, day=MON, label="Air fryer", region="", score=3.0,
                         status="dismissed")
        )  # fmt: skip
        s.add(
            CandidateRow(org_id=ORG, day=MON + timedelta(days=2), label="Air fryer", region="",
                         score=6.5, status="picked", picked_by="ed", note="Monday lead")
        )  # fmt: skip
        s.add(
            CandidateRow(
                org_id=ORG, day=MON + timedelta(days=3), label="Dal", region="IN", score=4.0
            )
        )
        s.add(
            CandidateRow(
                org_id=ORG, day=MON - timedelta(days=1), label="Last week", region="", score=9
            )
        )
        s.add(CandidateRow(org_id=OTHER, day=MON, label="Theirs", region="", score=9))


async def test_the_report_names_what_trended_rose_fell_and_is_new(db, owner, web):
    svc = make(db, web)
    await seed(owner, svc, db)
    async with db.session() as s:
        r = await weekly_report(s, ORG, MON, now=LO)
    assert (r.week_start, r.week_end) == (MON, date(2026, 3, 1))
    assert [(t.label, t.best_score, t.days, t.status) for t in r.top] == [
        ("Air fryer", 6.5, 2, "picked"),  # the best of its two days, with the latest decision
        ("Dal", 4.0, 1, "new"),
    ]
    assert r.top[0].best_day == MON + timedelta(days=2) and r.top[1].region == "IN"
    assert [(m.label, m.this_week, m.last_week, m.change) for m in r.risers] == [
        ("Air fryer", 100.0, 50.0, 1.0)
    ]
    assert [(m.label, m.change) for m in r.fallers] == [("old term", -1.0), ("Ramen", -0.75)]
    assert [(m.label, m.this_week) for m in r.new_terms] == [("viral dal", 30.0)]
    assert r.totals == {"candidates": 3, "picked": 1, "dismissed": 1, "undecided": 1}
    assert [(p.label, p.by, p.note) for p in r.picked] == [("Air fryer", "ed", "Monday lead")]
    assert "Tiny" not in {m.label for m in (*r.risers, *r.fallers)}  # too small to report
    assert "their term" not in {m.label for m in r.new_terms}


async def test_json_and_markdown_say_the_same_thing(db, owner, web):
    svc = make(db, web)
    await seed(owner, svc, db)
    async with db.session() as s:
        r = await weekly_report(s, ORG, MON, now=LO)
    data = r.to_json()
    json.dumps(data)  # plain data only
    assert data["week_start"] == "2026-02-23" and data["top"][0]["best_day"] == "2026-02-25"
    assert data["risers"][0] == {
        "label": "Air fryer",
        "this_week": 100.0,
        "last_week": 50.0,
        "change": 1.0,
    }
    md = r.to_markdown()
    assert md.startswith("# What moved: week of 2026-02-23\n")
    assert "| Air fryer | all | 6.5 | 2 | picked |" in md
    assert "| Dal | IN | 4.0 | 1 | new |" in md
    assert "| Air fryer | 100 | 50 | +100% |" in md and "| Ramen | 20 | 80 | -75% |" in md
    assert "| viral dal | 30 | 0 | new |" in md
    assert "| Air fryer | 2026-02-25 | ed | Monday lead |" in md
    assert md.endswith("\n") and "\n\n\n" not in md


async def test_a_quiet_week_still_gives_a_readable_report(db, owner, web):
    async with db.session() as s:
        r = await weekly_report(s, ORG, MON, now=LO)
    md = r.to_markdown()
    for line in (
        "Nothing scored high enough this week.",
        "No topic rose enough to report.",
        "No new terms appeared.",
        "Nothing was picked.",
    ):
        assert line in md
    assert r.totals["candidates"] == 0


async def test_table_cells_cannot_break_the_markdown(db, owner, web):
    async with owner.session() as s:
        await scope_all_orgs(s)
        s.add(
            CandidateRow(
                org_id=ORG,
                day=MON,
                label="a | b\nc",
                region="",
                score=5,
                status="picked",
                note="x|y",
            )
        )
    async with db.session() as s:
        md = (await weekly_report(s, ORG, MON)).to_markdown()
    assert "| a \\| b c |" in md and "x\\|y" in md


async def test_a_report_starts_on_a_monday_and_week_of_finds_it(db):
    assert week_of(date(2026, 3, 1)) == MON and week_of(MON) == MON
    async with db.session() as s:
        with pytest.raises(ValueError, match="Monday"):
            await weekly_report(s, ORG, date(2026, 2, 24))


async def test_the_job_builds_last_weeks_report_for_every_organization_and_hands_it_on(
    db, owner, web
):
    svc = make(db, web)
    await seed(owner, svc, db)
    got: list[tuple[str, WeeklyReport]] = []

    async def sink(org, report):
        got.append((org, report))

    reg = JobRegistry()
    register_jobs(reg, svc, report_sink=sink)
    assert "trends.weekly_report" in reg.handlers and "trends-weekly-report" in reg.schedules
    await reg.handlers["trends.weekly_report"](
        SimpleNamespace(), {"force": True, "week": "2026-02-23"}
    )
    assert [(o, r.week_start) for o, r in got] == [(ORG, MON)]
    assert got[0][1].totals["picked"] == 1
    plain = JobRegistry()
    register_jobs(plain, svc)
    assert "trends.weekly_report" not in plain.handlers  # off without a sink
