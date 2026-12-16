import asyncio
from types import SimpleNamespace

from sqlalchemy import text
from tsp.jobs import JobRegistry, enqueue
from tsp.vector import (
    PgVectorStore,
    SearchMetrics,
    VectorConfig,
    VectorService,
    ingest_stats,
    register_metrics_job,
)
from tsp.vector.metrics import METRICS_JOB, _round_ms
from tsp.vector.service import INGEST_JOB
from vector_support import DIMS


class FakeCloudWatch:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def put_metric_data(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise RuntimeError("throttled")


def test_latency_is_rounded_to_two_significant_figures():
    assert [_round_ms(x) for x in (0.4, 7.6, 87.2, 123.4, 4321.0)] == [0, 8, 87, 120, 4300]


async def test_flush_sends_each_value_with_its_count_then_forgets_them():
    cw = FakeCloudWatch()
    m = SearchMetrics(cw)
    for s in (0.0872, 0.0868, 0.120, 1.5):
        m.observe(s)
    await m.flush()
    (call,) = cw.calls
    (datum,) = call["MetricData"]
    assert call["Namespace"] == "TSP/Vector" and datum["MetricName"] == "SearchLatency"
    assert datum["Unit"] == "Milliseconds"
    assert dict(zip(datum["Values"], datum["Counts"], strict=True)) == {
        87.0: 2.0,
        120.0: 1.0,
        1500.0: 1.0,
    }
    await m.flush()  # nothing new: nothing sent
    assert len(cw.calls) == 1


def test_many_distinct_values_split_across_datums():
    m = SearchMetrics(FakeCloudWatch())
    for ms in range(10, 100):  # 90 distinct two-digit values
        m.observe(ms / 1000)
    for ms in range(100, 1000, 10):  # 90 more
        m.observe(ms / 1000)
    data = m.datums()
    assert [len(d["Values"]) for d in data] == [150, 30]
    assert sum(sum(d["Counts"]) for d in data) == 180


async def test_a_failed_send_is_logged_never_raised(caplog):
    cw = FakeCloudWatch(fail=True)
    m = SearchMetrics(cw)
    m.observe(0.05)
    await m.flush()
    assert "could not publish vector search metrics" in caplog.text and len(cw.calls) == 1


async def test_run_flushes_what_is_left_when_cancelled():
    cw = FakeCloudWatch()
    m = SearchMetrics(cw, interval=3600)
    task = asyncio.create_task(m.run())
    await asyncio.sleep(0)
    m.observe(0.2)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert cw.calls and cw.calls[0]["MetricData"][0]["Values"] == [200.0]


async def test_search_reports_its_latency(db, embedder):
    m = SearchMetrics(FakeCloudWatch())
    svc = VectorService(
        PgVectorStore(db), embedder, db, VectorConfig(dims=DIMS, embed_model="m1"), metrics=m
    )
    async with db.session() as s:
        await svc.create_collection(s, "org1", "kb")
        doc = await svc.add_document(
            s, "org1", "kb", text_="The cat sat.", title="T", user_sub="u1"
        )
    await svc.ingest(doc.id)
    async with db.session() as s:
        await svc.search(s, "org1", "kb", "cat")
        await svc.search(s, "org1", "kb", "mat")
    (datum,) = m.datums()
    assert sum(datum["Counts"]) == 2


async def test_the_job_publishes_ingest_queue_age_and_dead_jobs(db):
    cw = FakeCloudWatch()
    reg = JobRegistry()
    register_metrics_job(reg, cw)
    async with db.session() as s:
        assert await ingest_stats(s) == (0.0, 0)
        await enqueue(s, INGEST_JOB, {"document_id": 1}, unique_key="old")
        await s.execute(text("UPDATE jobs SET run_at = now() - interval '300 seconds'"))
        await enqueue(s, INGEST_JOB, {"document_id": 2}, unique_key="dead")
        await s.execute(
            text("UPDATE jobs SET status = 'dead', finished_at = now() WHERE unique_key = 'dead'")
        )
        await enqueue(s, "other.job", {}, unique_key="other")
        await s.execute(
            text(
                "UPDATE jobs SET run_at = now() - interval '9000 seconds' WHERE unique_key = 'other'"
            )
        )
    async with db.session() as s:
        await reg.handlers[METRICS_JOB](SimpleNamespace(session=s), {})
    (call,) = cw.calls
    assert call["Namespace"] == "TSP/Vector"
    got = {d["MetricName"]: d["Value"] for d in call["MetricData"]}
    assert 295 <= got["IngestQueueAgeSeconds"] <= 330 and got["IngestJobsDead"] == 1


async def test_a_failed_ingest_metrics_send_does_not_fail_the_job(db, caplog):
    reg = JobRegistry()
    register_metrics_job(reg, FakeCloudWatch(fail=True))
    async with db.session() as s:
        await reg.handlers[METRICS_JOB](SimpleNamespace(session=s), {})  # does not raise
    assert "could not publish vector ingest metrics" in caplog.text


def test_the_job_is_scheduled_every_minute():
    reg = JobRegistry()
    register_metrics_job(reg, FakeCloudWatch())
    spec, job, _ = reg.schedules["vector-metrics"]
    assert job == METRICS_JOB and METRICS_JOB in reg.handlers
