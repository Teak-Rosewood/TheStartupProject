import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import text
from tsp.jobs import enqueue
from tsp.jobs.metrics import QueueMetrics, QueueStats, datums, queue_stats


class FakeCloudWatch:
    def __init__(self, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    def put_metric_data(self, **kw):
        if self.fail:
            raise RuntimeError("throttled")
        self.calls.append(kw)


async def _seed(db):
    now = datetime.now(UTC)
    async with db.session() as s:
        await enqueue(s, "a", run_at=now - timedelta(minutes=10))  # waited 10 minutes
        await enqueue(s, "b", run_at=now - timedelta(minutes=2))
        await enqueue(s, "later", run_at=now + timedelta(hours=1))  # not due: not counted
        await enqueue(s, "r", queue="render", run_at=now - timedelta(seconds=30))
        await s.execute(
            text(
                "INSERT INTO jobs (name, queue, status, finished_at) VALUES "
                "('gone', 'default', 'dead', now() - interval '1 hour'), "
                "('old', 'default', 'dead', now() - interval '3 days'), "
                "('busy', 'default', 'running', NULL), "
                "('fine', 'default', 'done', now())"
            )
        )
        await s.commit()


async def test_queue_stats_counts_due_running_and_recent_dead_per_queue(db):
    await _seed(db)
    async with db.session() as s:
        stats = await queue_stats(s, queues=("default", "mail"))
    by = {q.queue: q for q in stats}
    assert [q.queue for q in stats] == ["default", "mail", "render"]
    d = by["default"]
    assert 590 <= d.oldest_due_seconds <= 660
    assert (d.due, d.running, d.dead_24h) == (2, 1, 1)
    assert by["mail"] == QueueStats("mail", 0.0, 0, 0, 0)  # listed queue with no jobs reads 0
    assert by["render"].due == 1 and 25 <= by["render"].oldest_due_seconds <= 90


async def test_publish_sends_four_metrics_per_queue_with_the_queue_dimension(db):
    await _seed(db)
    cw = FakeCloudWatch()
    stats = await QueueMetrics(cw).publish(db)
    assert {s.queue for s in stats} == {"default", "render"}
    (call,) = cw.calls
    assert call["Namespace"] == "TSP/Jobs"
    names = {(d["MetricName"], d["Dimensions"][0]["Value"]) for d in call["MetricData"]}
    assert ("QueueAgeSeconds", "default") in names and ("JobsDead", "render") in names
    assert len(call["MetricData"]) == 8


async def test_a_failed_send_is_logged_and_dropped(db, caplog):
    assert await QueueMetrics(FakeCloudWatch(fail=True)).publish(db) == []
    assert "could not publish job queue metrics" in caplog.text


async def test_more_than_a_thousand_datums_go_in_several_calls(db, monkeypatch):
    import tsp.jobs.metrics as m

    stats = [QueueStats(f"q{i}", 1.0, 1, 0, 0) for i in range(300)]
    assert len(datums(stats)) == 1200

    async def many(session, *, queues):
        return stats

    monkeypatch.setattr(m, "queue_stats", many)
    cw = FakeCloudWatch()
    await QueueMetrics(cw).publish(db)
    assert [len(c["MetricData"]) for c in cw.calls] == [1000, 200]


async def test_lifespan_publishes_while_the_app_runs_and_stops_after(db):
    cw = FakeCloudWatch()
    app = SimpleNamespace(state=SimpleNamespace(db=db))
    async with QueueMetrics(cw, interval=0.05).lifespan()(app):
        await asyncio.sleep(0.2)
    sent = len(cw.calls)
    assert sent >= 2
    await asyncio.sleep(0.1)
    assert len(cw.calls) == sent


async def test_lifespan_does_nothing_without_a_database():
    cw = FakeCloudWatch()
    async with QueueMetrics(cw, interval=0.01).lifespan()(SimpleNamespace(state=SimpleNamespace())):
        await asyncio.sleep(0.05)
    assert cw.calls == []
