import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from tsp.jobs import (
    CronJob,
    Job,
    JobRegistry,
    Worker,
    claim_jobs,
    enqueue,
    finish_job,
    next_run,
    parse_schedule,
    release_key,
    worker_lifespan,
)


def make(db, **kw):
    reg = JobRegistry()
    calls = []

    @reg.job("ok")
    async def ok(ctx, payload):
        calls.append(("ok", payload, ctx.attempt))

    @reg.job("flaky")
    async def flaky(ctx, payload):
        calls.append(("flaky", ctx.attempt))
        if ctx.attempt < 3:
            raise RuntimeError("temporary")

    @reg.job("always_fails")
    async def bad(ctx, payload):
        raise ValueError("nope")

    return reg, Worker(reg, db, poll_interval=0.05, **kw), calls


async def rows(db):
    async with db.session() as s:
        return (await s.execute(select(Job).order_by(Job.id))).scalars().all()


async def test_enqueue_and_run(db):
    reg, w, calls = make(db)
    async with db.session() as s:
        await enqueue(s, "ok", {"x": 1})
    assert await w.run_once() == 1
    assert calls == [("ok", {"x": 1}, 1)]
    (job,) = await rows(db)
    assert (job.status, job.attempts, job.finished_at is not None) == ("done", 1, True)
    assert await w.run_once() == 0


async def test_workers_claim_only_their_queues(db):
    reg, default, calls = make(db)
    other = Worker(reg, db, poll_interval=0.05, queues=["render"])
    both = Worker(reg, db, poll_interval=0.05, queues=["default", "render"])
    async with db.session() as s:
        await enqueue(s, "ok", {"n": "plain"})
        await enqueue(s, "ok", {"n": "render"}, queue="render")
    assert await default.run_once() == 1 and calls[-1][1] == {"n": "plain"}
    assert await default.run_once() == 0  # the render job is not theirs
    assert await other.run_once() == 1 and calls[-1][1] == {"n": "render"}
    async with db.session() as s:
        await enqueue(s, "ok", {"n": "a"})
        await enqueue(s, "ok", {"n": "b"}, queue="render")
    assert await both.run_once() == 2


async def test_enqueue_is_transactional(db):
    with pytest.raises(RuntimeError):
        async with db.session() as s:
            await enqueue(s, "ok")
            raise RuntimeError("the surrounding change failed")
    assert await rows(db) == []  # no job without the change that wanted it


async def test_unique_key_dedupes(db):
    async with db.session() as s:
        a = await enqueue(s, "ok", unique_key="welcome:u1")
        b = await enqueue(s, "ok", unique_key="welcome:u1")
    assert a is not None and b is None and len(await rows(db)) == 1


async def test_a_key_is_released_only_once_its_job_has_finished(db):
    reg, w, calls = make(db)
    async with db.session() as s:
        await enqueue(s, "ok", unique_key="rebuild")
        await release_key(s, "rebuild")  # still queued: stays taken
        assert await enqueue(s, "ok", unique_key="rebuild") is None
    assert await w.run_once() == 1
    async with db.session() as s:
        assert await enqueue(s, "ok", unique_key="rebuild") is None  # done, but not released
        await release_key(s, "rebuild")
        assert await enqueue(s, "ok", unique_key="rebuild") is not None


async def test_future_jobs_wait(db):
    reg, w, calls = make(db)
    async with db.session() as s:
        await enqueue(s, "ok", run_at=datetime.now(UTC) + timedelta(hours=1))
    assert await w.run_once() == 0 and calls == []


async def test_failures_retry_with_backoff_then_succeed(db):
    reg, w, calls = make(db)
    async with db.session() as s:
        await enqueue(s, "flaky")
    await w.run_once()
    (job,) = await rows(db)
    assert job.status == "queued" and job.attempts == 1 and "temporary" in job.last_error
    assert job.run_at > datetime.now(UTC) + timedelta(seconds=5)  # backed off
    async with db.session() as s:  # fast-forward the backoff
        await s.execute(text("UPDATE jobs SET run_at = now()"))
    await w.run_once()
    async with db.session() as s:
        await s.execute(text("UPDATE jobs SET run_at = now()"))
    await w.run_once()
    (job,) = await rows(db)
    assert (job.status, job.attempts, job.last_error) == ("done", 3, None)


async def test_jobs_that_keep_failing_end_up_dead_not_retried_forever(db):
    reg, w, _ = make(db)
    async with db.session() as s:
        await enqueue(s, "always_fails", max_attempts=2)
    for _ in range(3):
        await w.run_once()
        async with db.session() as s:
            await s.execute(text("UPDATE jobs SET run_at = now() WHERE status = 'queued'"))
    (job,) = await rows(db)
    assert job.status == "dead" and job.attempts == 2


async def test_a_worker_leaves_jobs_it_has_no_handler_for_queued(db):
    reg, w, _ = make(db)
    async with db.session() as s:
        await enqueue(s, "someone_elses_job")
    assert await w.run_once() == 0
    (job,) = await rows(db)
    assert (job.status, job.attempts, job.locked_by, job.last_error) == ("queued", 0, None, None)


async def test_workers_with_different_registries_share_a_database(db):
    ran = []
    api_reg, worker_reg = JobRegistry(), JobRegistry()

    @api_reg.job("send_email")
    async def send(ctx, payload):
        ran.append(("api", ctx.name))

    @worker_reg.job("fetch_sources")
    async def fetch(ctx, payload):
        ran.append(("worker", ctx.name))

    api, worker = Worker(api_reg, db), Worker(worker_reg, db)
    async with db.session() as s:
        for _ in range(3):
            await enqueue(s, "fetch_sources")
            await enqueue(s, "send_email")
    assert await api.run_once(limit=10) == 3
    assert await worker.run_once(limit=10) == 3
    assert sorted(set(ran)) == [("api", "send_email"), ("worker", "fetch_sources")]
    assert {j.status for j in await rows(db)} == {"done"}


async def test_a_claimed_job_with_no_handler_is_dead(db):
    from tsp.jobs import claim_jobs

    reg, w, _ = make(db)
    async with db.session() as s:
        await enqueue(s, "unknown_job", max_attempts=5)
    (job,) = await claim_jobs(db, ["default"], w.id, w.lease, 1)  # no name filter
    await w._run(job)
    (row,) = await rows(db)
    assert row.status == "dead" and "no handler" in row.last_error


async def test_a_crashed_worker_lease_expires(db):
    reg, w, calls = make(db, lease=timedelta(seconds=1))
    async with db.session() as s:
        await enqueue(s, "ok")
        await s.execute(
            text(
                "UPDATE jobs SET status = 'running', locked_at = now() - interval '5 seconds', locked_by = 'dead', attempts = 1"
            )
        )
    assert await w.run_once() == 1
    assert calls and calls[0][2] == 2 and (await rows(db))[0].status == "done"


async def test_many_workers_never_run_a_job_twice(db):
    reg = JobRegistry()
    seen = []

    @reg.job("count")
    async def count(ctx, payload):
        seen.append(payload["i"])
        await asyncio.sleep(0.01)

    async with db.session() as s:
        for i in range(40):
            await enqueue(s, "count", {"i": i})
    workers = [Worker(reg, db, concurrency=5, worker_id=f"w{i}") for i in range(4)]
    for _ in range(6):
        await asyncio.gather(*(w.run_once() for w in workers))
    assert sorted(seen) == list(range(40))  # every job exactly once


async def test_a_handler_that_fails_rolls_back_its_own_writes(db, owner):
    reg = JobRegistry()

    @reg.job("half")
    async def half(ctx, payload):
        await ctx.session.execute(text("INSERT INTO job_side_effect VALUES (1)"))
        raise RuntimeError("fail after writing")

    async with owner.session() as s:  # the app role may not create tables
        await s.execute(text("CREATE TABLE IF NOT EXISTS job_side_effect (n int)"))
    async with db.session() as s:
        await enqueue(s, "half", max_attempts=1)
    await Worker(reg, db).run_once()
    async with db.session() as s:
        assert (await s.execute(text("select count(*) from job_side_effect"))).scalar_one() == 0
    async with owner.session() as s:
        await s.execute(text("DROP TABLE job_side_effect"))


def test_schedule_parsing():
    assert (
        parse_schedule("Every 15m") == "every 15m"
        and parse_schedule("daily 02:30") == "daily 02:30"
    )
    for bad in ("every 0m", "hourly", "daily 25:00", "every 5x", ""):
        with pytest.raises(ValueError):
            parse_schedule(bad)
    t = datetime(2026, 10, 12, 10, 0, tzinfo=UTC)
    assert next_run("every 15m", t) == t + timedelta(minutes=15)
    assert next_run("daily 02:30", t) == datetime(2026, 10, 13, 2, 30, tzinfo=UTC)
    assert next_run("daily 12:00", t) == datetime(2026, 10, 12, 12, 0, tzinfo=UTC)
    assert next_run("daily 10:00", t) == datetime(2026, 10, 13, 10, 0, tzinfo=UTC)  # strictly after


async def test_cron_enqueues_once_even_if_workers_race(db):
    reg = JobRegistry()
    runs = []

    @reg.job("tick")
    async def tick(ctx, payload):
        runs.append(payload)

    reg.schedule("hourly-tick", "every 1h", "tick", {"a": 1})
    w1, w2 = Worker(reg, db), Worker(reg, db)
    await w1.sync_schedules()
    async with db.session() as s:
        await s.execute(text("UPDATE cron_jobs SET next_run_at = now() - interval '1 minute'"))
    made = await asyncio.gather(w1.enqueue_due_cron(), w2.enqueue_due_cron())
    assert sum(made) == 1
    await w1.run_once()
    assert runs == [{"a": 1}]
    async with db.session() as s:
        c = (await s.execute(select(CronJob))).scalar_one()
    assert c.next_run_at > datetime.now(UTC) + timedelta(minutes=50) and c.last_run_at is not None
    assert await w1.enqueue_due_cron() == 0  # not due again until the next hour


async def test_changing_a_schedule_in_code_updates_the_table(db):
    reg = JobRegistry()
    reg.schedule("x", "every 1h", "tick")
    w = Worker(reg, db)
    await w.sync_schedules()
    reg.schedule("x", "every 5m", "tick")
    await w.sync_schedules()
    async with db.session() as s:
        assert (await s.execute(select(CronJob.schedule))).scalar_one() == "every 5m"


async def test_worker_runs_inside_an_app_lifespan(db):
    from fastapi import FastAPI

    reg = JobRegistry()
    done = asyncio.Event()

    @reg.job("ping")
    async def ping(ctx, payload):
        done.set()

    app = FastAPI()
    app.state.db = db
    async with worker_lifespan(reg, poll_interval=0.05)(app):
        async with db.session() as s:
            await enqueue(s, "ping")
        await asyncio.wait_for(done.wait(), timeout=5)
    assert (await rows(db))[0].status == "done"


async def test_handlers_get_the_workers_database(db):
    reg = JobRegistry()
    seen = []

    @reg.job("own_sessions")
    async def own_sessions(ctx, payload):
        seen.append(ctx.database)
        async with ctx.database.session() as s:  # a session of its own, as pollers use
            assert (await s.execute(text("SELECT 1"))).scalar() == 1

    async with db.session() as s:
        await enqueue(s, "own_sessions")
    assert await Worker(reg, db).run_once() == 1
    assert seen == [db]


async def test_a_long_job_keeps_its_lease_so_no_second_worker_takes_it(db):
    reg = JobRegistry()
    runs = []
    started = asyncio.Event()

    @reg.job("slow")
    async def slow(ctx, payload):
        runs.append(ctx.attempt)
        started.set()
        await asyncio.sleep(1.0)  # well past the 0.3 s lease

    lease = timedelta(seconds=0.3)
    first, second = Worker(reg, db, lease=lease), Worker(reg, db, lease=lease)
    async with db.session() as s:
        await enqueue(s, "slow")
    running = asyncio.create_task(first.run_once())
    await started.wait()
    for _ in range(5):
        await asyncio.sleep(0.2)
        assert await second.run_once() == 0  # the lease is renewed while the handler works
    assert await running == 1
    assert runs == [1] and (await rows(db))[0].status == "done"


async def test_a_worker_that_lost_its_lease_cannot_finish_or_fail_the_job(db):
    reg = JobRegistry()

    async def taken_over(ctx):
        async with db.session() as s:  # the lease ran out and another worker claimed the job
            await s.execute(
                text("UPDATE jobs SET locked_by = 'other', attempts = attempts + 1 WHERE id = :id"),
                {"id": ctx.job_id},
            )

    @reg.job("finishes")
    async def finishes(ctx, payload):
        await taken_over(ctx)

    @reg.job("fails")
    async def fails(ctx, payload):
        await taken_over(ctx)
        raise RuntimeError("late")

    async with db.session() as s:
        await enqueue(s, "finishes")
        await enqueue(s, "fails")
    assert await Worker(reg, db).run_once() == 2
    for job in await rows(db):
        assert (job.status, job.locked_by, job.attempts, job.last_error) == (
            "running",
            "other",
            2,
            None,
        )  # left to the worker that holds it now


def _slow_registry(seconds: float):
    reg = JobRegistry()
    started = asyncio.Event()

    @reg.job("slow")
    async def slow(ctx, payload):
        started.set()
        await asyncio.sleep(seconds)

    return reg, started


async def test_stopping_lets_running_jobs_finish_within_the_grace_period(db):
    reg, started = _slow_registry(0.3)
    async with db.session() as s:
        await enqueue(s, "slow")
    stop = asyncio.Event()
    run = asyncio.create_task(Worker(reg, db, poll_interval=0.05).run_forever(stop, grace=5))
    await started.wait()
    stop.set()
    await asyncio.wait_for(run, 5)
    assert (await rows(db))[0].status == "done"


async def test_a_job_still_running_when_the_grace_ends_goes_back_to_the_queue(db):
    reg, started = _slow_registry(30)
    async with db.session() as s:
        await enqueue(s, "slow")
    stop = asyncio.Event()
    run = asyncio.create_task(Worker(reg, db, poll_interval=0.05).run_forever(stop, grace=0.2))
    await started.wait()
    stop.set()
    await asyncio.wait_for(run, 5)
    (job,) = await rows(db)
    assert (job.status, job.attempts, job.locked_by) == ("queued", 0, None)  # no attempt used
    assert job.run_at <= datetime.now(UTC)  # free to run again at once


async def test_cancelling_the_worker_hands_its_jobs_back(db):
    reg, started = _slow_registry(30)
    async with db.session() as s:
        await enqueue(s, "slow")
    run = asyncio.create_task(Worker(reg, db, poll_interval=0.05).run_forever())
    await started.wait()
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    (job,) = await rows(db)
    assert (job.status, job.attempts, job.locked_by) == ("queued", 0, None)


async def test_the_worker_command_stops_cleanly_on_sigterm(db, tmp_path):
    import signal
    import subprocess
    import sys

    url = db.engine.url.render_as_string(hide_password=False)  # the app role, as deployed
    (tmp_path / "slow_jobs.py").write_text(
        "import asyncio\n"
        "from tsp.jobs import JobRegistry\n"
        "registry = JobRegistry()\n"
        "@registry.job('slow')\n"
        "async def slow(ctx, payload):\n"
        "    await asyncio.sleep(30)\n"
    )
    async with db.session() as s:
        await enqueue(s, "slow")
    env = {**os.environ, "PYTHONPATH": str(tmp_path), "DATABASE_URL": url}
    proc = subprocess.Popen(
        [sys.executable, "-m", "tsp.jobs.cli", "worker", "--registry", "slow_jobs:registry",
         "--grace", "0.5"],
        env=env, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        for _ in range(100):
            await asyncio.sleep(0.1)
            if (await rows(db))[0].status == "running":
                break
        else:
            raise AssertionError("the worker never started the job")
        proc.send_signal(signal.SIGTERM)
        assert await asyncio.to_thread(proc.wait, 15) == 0, proc.stderr.read()
    finally:
        proc.kill()
    (job,) = await rows(db)
    assert (job.status, job.attempts, job.locked_by) == ("queued", 0, None)


async def test_a_job_that_stops_its_worker_is_given_up_on(db):
    reg, w, calls = make(db, lease=timedelta(seconds=1))
    async with db.session() as s:
        await enqueue(s, "ok", max_attempts=2)
        await s.execute(
            text(  # the worker died during the last attempt, so nothing recorded the failure
                "UPDATE jobs SET status = 'running', locked_at = now() - interval '5 seconds', "
                "locked_by = 'dead', attempts = 2"
            )
        )
    assert await w.run_once() == 0 and calls == []
    (job,) = await rows(db)
    assert (job.status, job.attempts, job.locked_by) == ("dead", 2, None)
    assert "worker stopped" in job.last_error and job.finished_at is not None


async def test_workers_starting_together_share_the_schedules(db):
    reg, _, _ = make(db)
    for i in range(20):
        reg.schedule(f"tick-{i}", "every 1m", "ok")
    await asyncio.gather(*(Worker(reg, db, worker_id=f"w{i}").sync_schedules() for i in range(4)))
    async with db.session() as s:
        assert len((await s.execute(select(CronJob))).scalars().all()) == 20


async def test_a_schedule_removed_from_the_code_stops_firing(db):
    reg, w, calls = make(db)
    reg.schedule("old", "every 1m", "ok")
    await w.sync_schedules()
    async with db.session() as s:
        await s.execute(text("UPDATE cron_jobs SET next_run_at = now() - interval '1 second'"))
    newer, after, _ = make(db)  # the next release no longer registers it
    await after.sync_schedules()
    assert await after.enqueue_due_cron() == 0
    assert await w.enqueue_due_cron() == 1  # a worker that still has it goes on running it


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def test_cron_expressions():
    t = utc(2026, 12, 25, 18, 0)  # a Friday
    assert next_run("cron */15 * * * *", t) == utc(2026, 12, 25, 18, 15)
    assert next_run("cron 30 2 * * mon-fri", t) == utc(2026, 12, 28, 2, 30)  # skips the weekend
    assert next_run("cron 0 9 1 * *", t) == utc(2027, 1, 1, 9, 0)
    assert next_run("cron 0 0 29 2 *", t) == utc(2028, 2, 29, 0, 0)  # the next leap day
    assert next_run("cron 0 9 * jan,mar *", t) == utc(2027, 1, 1, 9, 0)
    # a day-of-month and a weekday together: either matches (Vixie cron)
    assert next_run("cron 0 8 13 * fri", utc(2026, 12, 25, 18, 0)) == utc(2027, 1, 1, 8, 0)
    assert next_run("cron 0 8 * * 7", t) == utc(2026, 12, 27, 8, 0)  # 7 is Sunday too
    assert parse_schedule("CRON  0 9  * * *") == "cron 0 9 * * *"
    for bad in (
        "cron 1 2 3",
        "cron 61 * * * *",
        "cron * * 31 2 *",
        "cron */0 * * * *",
        "cron a * * * *",
    ):
        with pytest.raises(ValueError):
            next_run(bad, t)


def test_schedules_in_a_time_zone_follow_the_wall_clock():
    t = utc(2026, 12, 25, 18, 0)
    assert parse_schedule("daily 09:00 @Asia/Kolkata") == "daily 09:00 @Asia/Kolkata"
    assert next_run("daily 09:00 @Asia/Kolkata", t) == utc(2026, 12, 26, 3, 30)
    # New York: 09:00 is 14:00 UTC in winter and 13:00 UTC in summer
    assert next_run("cron 0 9 * * * @America/New_York", utc(2026, 3, 1, 0, 0)) == utc(
        2026, 3, 1, 14, 0
    )
    assert next_run("cron 0 9 * * * @America/New_York", utc(2026, 4, 1, 0, 0)) == utc(
        2026, 4, 1, 13, 0
    )
    # 02:30 does not exist on 2026-03-08 in New York: that day is skipped
    assert next_run("daily 02:30 @America/New_York", utc(2026, 3, 8, 0, 0)) == utc(
        2026, 3, 9, 6, 30
    )
    # 01:30 happens twice on 2026-11-01: it runs once
    first = next_run("daily 01:30 @America/New_York", utc(2026, 11, 1, 0, 0))
    assert first == utc(2026, 11, 1, 5, 30)
    assert next_run("daily 01:30 @America/New_York", first) == utc(2026, 11, 2, 6, 30)
    for bad in ("daily 09:00 @Nowhere/Land", "every 5m @UTC"):
        with pytest.raises(ValueError):
            parse_schedule(bad)


async def test_a_missed_run_happens_once_or_is_skipped_by_policy(db):
    reg = JobRegistry()

    @reg.job("tick")
    async def tick(ctx, payload):
        pass

    reg.schedule("late-ok", "every 1h", "tick")  # default: run once when a worker is back
    reg.schedule("only-on-time", "every 1h", "tick", missed="skip", grace=timedelta(minutes=5))
    with pytest.raises(ValueError, match="missed"):
        reg.schedule("x", "every 1h", "tick", missed="catch_up")
    w = Worker(reg, db)
    await w.sync_schedules()
    async with db.session() as s:
        await s.execute(text("UPDATE cron_jobs SET next_run_at = now() - interval '3 hours'"))
    assert await w.enqueue_due_cron() == 1  # one run for the three missed hours; the skip one waits
    async with db.session() as s:
        rows = {c.name: c for c in (await s.execute(select(CronJob))).scalars()}
    assert rows["only-on-time"].last_run_at is None
    assert rows["only-on-time"].next_run_at > datetime.now(UTC) + timedelta(minutes=50)
    # within the grace period it still runs
    async with db.session() as s:
        await s.execute(
            text(
                "UPDATE cron_jobs SET next_run_at = now() - interval '1 minute' WHERE name = 'only-on-time'"
            )
        )
    assert await w.enqueue_due_cron() == 1


async def test_higher_priority_runs_first_then_oldest(db):
    async with db.session() as s:
        a = await enqueue(s, "ok", {"n": "a"})
        b = await enqueue(s, "ok", {"n": "b"}, priority=10)
        c = await enqueue(s, "ok", {"n": "c"}, priority=-5)
        d = await enqueue(s, "ok", {"n": "d"}, priority=10)
        with pytest.raises(ValueError, match="priority"):
            await enqueue(s, "ok", {}, priority=101)
    got = await claim_jobs(db, ["default"], "w", timedelta(minutes=5), 10)
    assert [j["id"] for j in got] == [b, d, a, c]


async def test_a_queue_limit_holds_across_workers_and_frees_up_when_jobs_finish(db):
    async with db.session() as s:
        for i in range(5):
            await enqueue(s, "ok", {"i": i}, queue="slow")
        for i in range(3):
            await enqueue(s, "ok", {"i": i}, queue="fast")
    lease = timedelta(minutes=5)
    limits = {"slow": 2}
    first = await claim_jobs(db, ["slow", "fast"], "w1", lease, 3, limits=limits)
    assert [j["queue"] for j in first] == ["slow", "slow", "fast"]  # slow is capped at 2
    again = await claim_jobs(db, ["slow", "fast"], "w2", lease, 5, limits=limits)
    assert [j["queue"] for j in again] == ["fast", "fast"]  # slow still has 2 running
    await finish_job(db, first[0]["id"], worker_id="w1", attempt=first[0]["attempts"])
    more = await claim_jobs(db, ["slow"], "w2", lease, 5, limits=limits)
    assert len(more) == 1  # one finished, so one more may start
    paused = await claim_jobs(db, ["slow"], "w3", lease, 5, limits={"slow": 0})
    assert paused == []
    with pytest.raises(ValueError, match="negative"):
        Worker(JobRegistry(), db, queue_limits={"slow": -1})


async def test_two_workers_claiming_at_once_do_not_exceed_a_queue_limit(db):
    async with db.session() as s:
        for i in range(10):
            await enqueue(s, "ok", {"i": i}, queue="slow")
    results = await asyncio.gather(
        *(
            claim_jobs(db, ["slow"], f"w{i}", timedelta(minutes=5), 5, limits={"slow": 3})
            for i in range(4)
        )
    )
    assert sum(len(r) for r in results) == 3
