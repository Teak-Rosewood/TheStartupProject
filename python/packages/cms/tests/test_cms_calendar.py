"""The editorial calendar: placement by date, filters, assignees, CSV and ICS."""

from datetime import UTC, datetime, timedelta

import pytest
from cms_support import ORG, OTHER, URL
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from tsp.audit import Actor, AuditLog
from tsp.cms import (
    CalendarEntry,
    CmsService,
    Principal,
    build_calendar_router,
    calendar_entries,
    set_assignee,
    to_csv,
    to_ics,
)
from tsp.db import Database

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [{"type": "paragraph", "text": "Words."}]


@pytest.fixture
def svc(session, clock):
    return CmsService(session, clock=clock)


async def make(svc, clock, slug, title=None, *, state="draft", org=ORG, days=0):
    clock.at += timedelta(hours=1)
    item = await svc.create(org, "article", slug, "ann")
    await svc.save_version(
        org, item.id, "en", title=title or slug.title(), body=BODY, created_by="ann"
    )
    if state != "draft":
        await svc.submit(org, item.id, ANN)
        await svc.approve(org, item.id, BO)
    if state == "scheduled":
        await svc.schedule(org, item.id, clock.at + timedelta(days=days), BO)
    if state == "published":
        await svc.publish(org, item.id, BO)
    return item


async def test_stories_sit_where_they_are_planned_published_or_created(svc, clock):
    start = clock.at
    idea = await make(svc, clock, "idea")
    soon = await make(svc, clock, "soon", state="scheduled", days=3)
    done = await make(svc, clock, "done", state="published")
    await make(svc, clock, "theirs", org=OTHER)
    end = start + timedelta(days=10)
    got = await calendar_entries(svc, ORG, start, end)
    assert [(e.slug, e.kind) for e in got] == [
        ("idea", "created"), ("done", "published"), ("soon", "planned"),
    ]  # fmt: skip
    assert got[2].when == soon.publish_at and got[0].title == "Idea"
    only = await calendar_entries(svc, ORG, start, end, states=["scheduled", "published"])
    assert [e.slug for e in only] == ["done", "soon"]
    narrow = await calendar_entries(svc, ORG, start + timedelta(days=2), end)
    assert [e.slug for e in narrow] == ["soon"]  # the range is by calendar time, not creation
    assert idea.id and done.id
    with pytest.raises(ValueError, match="before"):
        await calendar_entries(svc, ORG, end, start)
    with pytest.raises(ValueError, match="timezone"):
        await calendar_entries(svc, ORG, start.replace(tzinfo=None), end)


async def test_assignees_filter_and_are_audited(svc, clock):
    a = await make(svc, clock, "a")
    await make(svc, clock, "b")
    await set_assignee(svc, ORG, a.id, "  Dev  ", ANN)
    await set_assignee(svc, ORG, a.id, "Dev", ANN)  # no change: no second audit row
    start, end = clock.at - timedelta(days=1), clock.at + timedelta(days=1)
    mine = await calendar_entries(svc, ORG, start, end, assignee="Dev")
    assert [(e.slug, e.assignee) for e in mine] == [("a", "Dev")]
    await set_assignee(svc, ORG, a.id, None, ANN)
    assert await calendar_entries(svc, ORG, start, end, assignee="Dev") == []
    with pytest.raises(ValueError):
        await set_assignee(svc, ORG, a.id, "x" * 101, ANN)
    with pytest.raises(LookupError):
        await set_assignee(svc, OTHER, a.id, "Dev", ANN)
    rows = (await svc.s.execute(select(AuditLog.action))).scalars().all()
    assert rows.count("cms.item.assign") == 2


def test_csv_quotes_formulas_and_ics_escapes_and_folds():
    at = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)
    e = CalendarEntry(
        __import__("uuid").UUID(int=1), "=cmd", "Budget, \"2027\"; part 1\nnext", "article",
        "scheduled", at, "planned", "@ann",
    )  # fmt: skip
    csv_text = to_csv([e])
    assert csv_text.splitlines()[0] == "when,kind,state,type,slug,title,assignee"
    assert "'=cmd" in csv_text and "'@ann" in csv_text and "2026-12-25T09:30:00+00:00" in csv_text
    ics = to_ics([e])
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "DTSTART:20261225T093000Z" in ics and "SUMMARY:Budget\\, " in ics
    assert "\\;" in ics and "\\n" in ics
    long = CalendarEntry(
        __import__("uuid").UUID(int=2), "s", "é" * 80, "a", "draft", at, "created", None
    )
    for line in to_ics([long]).split("\r\n"):
        assert len(line.encode()) <= 75


async def test_calendar_routes_need_a_role_and_export(db, svc, clock, session):
    start = clock.at
    item = await make(svc, clock, "soon", state="scheduled", days=2)
    await session.commit()
    app = FastAPI()
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        d = Database(URL)
        try:
            async with d.session() as s:
                yield s
        finally:
            await d.dispose()

    app.include_router(build_calendar_router(lambda: who["p"], sess), prefix="/api")
    c = TestClient(app)
    q = {"start": start.isoformat(), "end": (start + timedelta(days=9)).isoformat()}
    assert c.put(f"/api/cms/items/{item.id}/assignee", json={"assignee": "Dev"}).json() == {
        "assignee": "Dev"
    }
    got = c.get("/api/cms/calendar", params={**q, "assignee": "Dev"}).json()["entries"]
    assert [(e["slug"], e["kind"], e["assignee"]) for e in got] == [("soon", "planned", "Dev")]
    csv_r = c.get("/api/cms/calendar.csv", params=q)
    assert csv_r.headers["content-type"].startswith("text/csv") and "soon" in csv_r.text
    ics_r = c.get("/api/cms/calendar.ics", params=q)
    assert (
        ics_r.headers["content-type"].startswith("text/calendar") and "BEGIN:VEVENT" in ics_r.text
    )
    assert c.get("/api/cms/calendar", params={**q, "end": q["start"]}).status_code == 422
    far = {"start": q["start"], "end": (start + timedelta(days=400)).isoformat()}
    assert c.get("/api/cms/calendar", params=far).status_code == 422
    who["p"] = Principal(ORG, "zed", frozenset())
    assert c.get("/api/cms/calendar", params=q).status_code == 403
    assert c.put(f"/api/cms/items/{item.id}/assignee", json={"assignee": "x"}).status_code == 403
    who["p"] = Principal(ORG, "rev", frozenset({"reviewer"}))
    assert c.get("/api/cms/calendar", params=q).status_code == 200
    assert c.put(f"/api/cms/items/{item.id}/assignee", json={"assignee": "x"}).status_code == 403
