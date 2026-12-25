from datetime import UTC, datetime, timedelta

import pytest
from compliance_support import URL
from sqlalchemy import text
from tsp.compliance import retention
from tsp.compliance.retention import RetentionClass, purge, set_policy
from tsp.db import Database

NOW = datetime(2026, 12, 25, tzinfo=UTC)
SCRATCH = RetentionClass("scratch", "retention_scratch", "made_at", 10, where="keep = false")


DDL = "CREATE TABLE retention_scratch (id serial PRIMARY KEY, made_at timestamptz, keep boolean)"


async def make_scratch():
    """The table is made by the owner and granted to the ordinary role the suite runs as."""
    owner = Database(URL)
    async with owner.session() as s:
        await s.execute(text("DROP TABLE IF EXISTS retention_scratch"))
        await s.execute(text(DDL))
        await s.execute(
            text("GRANT ALL ON retention_scratch, retention_scratch_id_seq TO tsp_suite_app")
        )
    await owner.dispose()


async def drop_scratch():
    owner = Database(URL)
    async with owner.session() as s:
        await s.execute(text("DROP TABLE IF EXISTS retention_scratch"))
    await owner.dispose()


@pytest.fixture
async def scratch(db):
    await make_scratch()
    async with db.session() as s:
        for age, keep in (
            (1, False),
            (9, False),
            (11, False),
            (11, True),
            (400, False),
            (400, True),
        ):
            await s.execute(
                text("INSERT INTO retention_scratch (made_at, keep) VALUES (:t, :k)"),
                {"t": NOW - timedelta(days=age), "k": keep},
            )
    yield db
    await drop_scratch()


async def count(db):
    async with db.session() as s:
        return (await s.execute(text("SELECT count(*) FROM retention_scratch"))).scalar_one()


def test_a_class_must_be_a_plain_table_and_never_append_only_records():
    for table in ("audit_log", "evidence", "consents", "data_requests"):
        with pytest.raises(ValueError):
            RetentionClass("x", table, "ts", 30)
    for bad in ("events; drop table x", "Events", "a.b"):
        with pytest.raises(ValueError):
            RetentionClass("x", bad, "ts", 30)
        with pytest.raises(ValueError):
            RetentionClass("x", "events", bad, 30)
    with pytest.raises(ValueError):
        RetentionClass("x", "events", "ts", 0)


async def test_a_dry_run_counts_and_deletes_nothing(scratch):
    async with scratch.session() as s:
        res = await purge(s, classes=(SCRATCH,), now=NOW)  # dry run is the default
    assert res[0]["rows"] == 2 and res[0]["skipped"] is None  # 11 and 400 days old, not kept
    assert await count(scratch) == 6


async def test_a_real_purge_removes_old_rows_that_match_and_notes_the_run(scratch):
    async with scratch.session() as s:
        res = await purge(s, classes=(SCRATCH,), dry_run=False, now=NOW)
    assert res[0]["rows"] == 2 and await count(scratch) == 4
    async with scratch.session() as s:
        pol = await retention.policies(s, (SCRATCH,))
    assert pol[0]["last_deleted"] == 2 and pol[0]["last_run_at"] == NOW
    async with scratch.session() as s:
        assert (await purge(s, classes=(SCRATCH,), dry_run=False, now=NOW))[0]["rows"] == 0


async def test_days_can_be_changed_and_a_class_switched_off(scratch):
    async with scratch.session() as s:
        await set_policy(s, "scratch", days=500, classes=(SCRATCH,))
    async with scratch.session() as s:
        assert (await purge(s, classes=(SCRATCH,), now=NOW))[0]["rows"] == 0
        assert (await retention.policies(s, (SCRATCH,)))[0]["days"] == 500
    async with scratch.session() as s:
        await set_policy(s, "scratch", days=None, enabled=False, classes=(SCRATCH,))
    async with scratch.session() as s:
        r = (await purge(s, classes=(SCRATCH,), dry_run=False, now=NOW))[0]
    assert r["skipped"] == "switched off" and await count(scratch) == 6
    async with scratch.session() as s:
        with pytest.raises(ValueError):
            await set_policy(s, "nope", classes=(SCRATCH,))
        with pytest.raises(ValueError):
            await set_policy(s, "scratch", days=0, classes=(SCRATCH,))


async def test_a_table_this_deployment_does_not_have_is_skipped_and_batches_continue(
    db, monkeypatch
):
    ghost = RetentionClass("ghost", "no_such_table", "ts", 5)
    async with db.session() as s:
        assert (await purge(s, classes=(ghost,), now=NOW))[0]["skipped"] == "no such table"
    monkeypatch.setattr(retention, "BATCH", 2)
    await make_scratch()
    async with db.session() as s:
        await s.execute(
            text(
                "INSERT INTO retention_scratch (made_at, keep) SELECT :t, false FROM generate_series(1, 7)"
            ),
            {"t": NOW - timedelta(days=99)},
        )
    async with db.session() as s:
        assert (await purge(s, classes=(SCRATCH,), dry_run=False, now=NOW))[0]["rows"] == 7
    assert await count(db) == 0
    await drop_scratch()


def test_the_job_is_registered_daily():
    class Reg:
        def __init__(self):
            self.jobs, self.sched = {}, []

        def job(self, name):
            return lambda f: self.jobs.setdefault(name, f)

        def schedule(self, *a):
            self.sched.append(a)

    r = Reg()
    retention.register_jobs(r)
    assert (
        r.sched == [("retention-purge", "0 3 * * *", retention.PURGE)] and retention.PURGE in r.jobs
    )
