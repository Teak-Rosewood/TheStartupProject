import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime

import httpx
import pytest
from compliance_support import *  # noqa: F403
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from tsp.audit import Actor, record
from tsp.compliance import (
    ACTIVITY,
    CONTROLS,
    Compliance,
    Evidence,
    Period,
    export_zip,
    github_runs,
)
from tsp.compliance.evidence import canonical, control_status

# Audit rows are stamped by the database, so "now" in these tests is the real month.
NOW = datetime.now(UTC)
THIS = Period.of(NOW)
NEXT_MONTH = THIS.end


def test_periods():
    p = Period.parse("2026-01")
    assert (p.name, p.previous().name, p.end) == (
        "2026-01",
        "2025-12",
        datetime(2026, 2, 1, tzinfo=UTC),
    )
    assert Period.parse("2026-12").end == datetime(2027, 1, 1, tzinfo=UTC)
    for bad in ("2026-13", "2026-1", "26-01", "2026-01-01", "0000-01", "../x"):
        with pytest.raises(ValueError):
            Period.parse(bad)


def test_every_control_names_its_criteria_and_says_what_is_manual():
    ids = [c.id for c in CONTROLS]
    assert len(ids) == len(set(ids))
    for c in CONTROLS:
        assert c.soc2 and c.iso27001, c.id
        assert c.collectors or c.manual, c.id
    status = {s["id"]: s for s in control_status({"audit-summary"})}
    assert status["audit-log"]["status"] == "partial"
    assert status["audit-log"]["missing"] == ["database-controls"]
    assert status["consent"]["status"] == "missing"
    assert status["training"]["status"] == "manual"


async def _rows(db):
    async with db.session() as s:
        q = select(Evidence).order_by(Evidence.id)
        return {(r.collector, r.period): r for r in (await s.execute(q)).scalars()}


async def test_snapshots_run_this_month_and_activity_after_it_ends(db):
    c = Compliance(None)
    async with db.session() as s:
        await record(s, "admin.viewed", actor=Actor("staff-1", "support"), email="x@example.com")
        await record(s, "org.role_changed", actor=Actor("u1"), role="admin", reason="promotion")
    async with db.session() as s:
        first = await c.collect_evidence(s, now=NOW)
    assert first.failed == {}
    assert f"database-controls {THIS.name}" in first.saved
    assert f"admin-actions {THIS.previous().name}" in first.saved
    async with db.session() as s:
        assert (await c.collect_evidence(s, now=NOW)).saved == []  # nothing new is due

    # Once the month is over its activity is collected, with what happened in it.
    async with db.session() as s:
        later = await c.collect_evidence(s, now=NEXT_MONTH)
    assert f"admin-actions {THIS.name}" in later.saved
    rows = await _rows(db)
    staff = rows["admin-actions", THIS.name].data["entries"]
    assert [(e["actor"], e["action"]) for e in staff] == [("staff-1", "admin.viewed")]
    assert "x@example.com" not in json.dumps(staff)  # only the reason and role are copied
    changes = rows["access-changes", THIS.name].data["entries"]
    assert [(e["action"], e["role"], e["reason"]) for e in changes] == [
        ("org.role_changed", "admin", "promotion")
    ]
    assert rows["audit-summary", THIS.name].data["total"] == 2
    database = rows["database-controls", THIS.name].data
    assert database["role"]["name"]
    assert {t["trigger"] for t in database["append_only_triggers"] if t["enabled"]} >= {
        "audit_log_no_update_delete",
        "evidence_no_update_delete",
    }


async def test_a_record_made_during_the_month_does_not_close_it(db):
    c = Compliance(None)
    async with db.session() as s:
        now = await c.collect_evidence(s, now=NOW, everything=True)
    assert f"audit-summary {THIS.name}" in now.saved
    async with db.session() as s:
        later = await c.collect_evidence(s, now=NEXT_MONTH)
    assert f"audit-summary {THIS.name}" in later.saved


async def test_one_failing_collector_does_not_stop_the_others(db):
    c = Compliance(None)

    async def broken(session, period):
        await session.execute(text("SELECT * FROM no_such_table"))  # aborts its savepoint only

    c.register_evidence("broken", broken, kind=ACTIVITY)
    async with db.session() as s:
        result = await c.collect_evidence(s, now=NOW)
    assert list(result.failed) == ["broken"]
    assert ("consents", THIS.previous().name) in await _rows(db)

    with pytest.raises(RuntimeError, match="broken"):
        async with db.session() as s:
            await c.run_evidence_job(s)
    with pytest.raises(ValueError):
        c.register_evidence("../etc", broken)


async def test_evidence_cannot_be_changed(db, owner):
    async with db.session() as s:
        await Compliance(None).collect_evidence(s, now=NOW)
    changes = ("UPDATE evidence SET sha256 = 'x'", "DELETE FROM evidence")
    # The trigger stops the app and the owner alike; the app may not truncate at all.
    for who, statements, why in (
        (db, changes, "append-only"),
        (db, ("TRUNCATE evidence",), "permission denied"),
        (owner, (*changes, "TRUNCATE evidence"), "append-only"),
    ):
        for sql in statements:
            with pytest.raises(DBAPIError, match=why):
                async with who.session() as s:
                    await s.execute(text(sql))


async def test_export_is_a_zip_an_auditor_can_check(db):
    c = Compliance(None)

    async def sneaky(session, period):
        return {"b": 1, "a": "=HYPERLINK()", "when": NOW}

    c.register_evidence("extra", sneaky)
    async with db.session() as s:
        await c.collect_evidence(s, now=NOW, everything=True)
    async with db.session() as s:
        blob = await export_zip(s, THIS)
        empty = await export_zip(s, THIS.previous())
    z = zipfile.ZipFile(io.BytesIO(blob))
    manifest = json.loads(z.read("manifest.json"))
    assert manifest["period"] == THIS.name
    assert sorted(f["path"] for f in manifest["files"]) == sorted(
        n for n in z.namelist() if n != "manifest.json"
    )
    for f in manifest["files"]:
        assert hashlib.sha256(z.read(f["path"])).hexdigest() == f["sha256"]
    collected = [f for f in manifest["files"] if "collector" in f]
    assert collected and all(
        f["unchanged"] and f["recorded_sha256"] == f["sha256"] for f in collected
    )
    controls = {s["id"]: s for s in json.loads(z.read("controls.json"))}
    assert controls["consent"]["status"] == "collected"
    assert b"tenant-isolation" in z.read("controls.csv")
    other = zipfile.ZipFile(io.BytesIO(empty))
    assert not [n for n in other.namelist() if n.startswith("evidence/")]


def test_canonical_json_is_stable():
    assert canonical({"b": 1, "a": "é"}) == '{"a":"é","b":1}'.encode()
    with pytest.raises(TypeError):
        canonical({"x": object()})


async def test_workflow_runs_are_collected_page_by_page():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        page = int(request.url.params["page"])
        runs = [{"id": i, "conclusion": "success", "actor": {"login": "x"}} for i in range(100)]
        return httpx.Response(
            200, json={"total_count": 101, "workflow_runs": runs if page == 1 else runs[:1]}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        fn = github_runs("acme/app", "security.yml", token="t0ken", http=http)
        data = await fn(None, Period(2026, 2))
    assert (data["total"], len(data["runs"]), data["truncated"]) == (101, 101, False)
    assert "actor" not in data["runs"][0] and "t0ken" not in json.dumps(data)
    assert seen[0].url.params["created"] == "2026-02-01..2026-02-28"
    assert seen[0].headers["authorization"] == "Bearer t0ken"
    assert seen[0].url.path == "/repos/acme/app/actions/workflows/security.yml/runs"
    for bad in ("acme", "acme/app/../x", "https://github.com/acme/app"):
        with pytest.raises(ValueError):
            github_runs(bad, "security.yml")
