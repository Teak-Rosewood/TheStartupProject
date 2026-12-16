import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from sqlalchemy import select
from tsp.jobs import Job, JobRegistry, Worker, claim_jobs, enqueue
from tsp.telemetry import (
    TelemetryConfig,
    add_error_reporter,
    clear_error_reporters,
    setup,
    span,
)


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    t = setup(TelemetryConfig(tracing="console"), exporter=exporter)
    yield exporter
    t.shutdown()
    clear_error_reporters()


def registry():
    reg = JobRegistry()

    @reg.job("ok")
    async def ok(ctx, payload):
        pass

    @reg.job("bad")
    async def bad(ctx, payload):
        raise ValueError("nope")

    return reg


async def stored(db):
    async with db.session() as s:
        return (await s.execute(select(Job).order_by(Job.id))).scalars().all()


async def test_no_trace_context_is_stored_when_tracing_is_off(db):
    async with db.session() as s:
        await enqueue(s, "ok")
    (job,) = await stored(db)
    assert job.trace_context is None


async def test_job_span_links_back_to_the_request_that_enqueued_it(db, spans):
    with span("POST /stories", kind="server"):
        async with db.session() as s:
            await enqueue(s, "ok", {"x": 1})
    (job,) = await stored(db)
    assert job.trace_context["traceparent"].startswith("00-")
    assert await Worker(registry(), db).run_once() == 1
    request = next(s for s in spans.get_finished_spans() if s.name == "POST /stories")
    run = next(s for s in spans.get_finished_spans() if s.name == "job ok")
    assert run.kind is SpanKind.CONSUMER
    assert run.links[0].context.trace_id == request.context.trace_id
    assert run.context.trace_id != request.context.trace_id  # its own trace, linked
    assert (run.attributes["tsp.job.id"], run.attributes["tsp.job.attempt"]) == (job.id, 1)
    assert run.attributes["tsp.job.queue"] == "default"


async def test_only_the_final_failure_is_reported(db, spans):
    seen = []
    add_error_reporter(lambda exc, ctx: seen.append(dict(ctx)))
    async with db.session() as s:
        await enqueue(s, "bad", max_attempts=2)
    w = Worker(registry(), db)
    await w.run_once()
    assert seen == []  # a retry is expected, not an incident
    async with db.session() as s:
        (job,) = (await s.execute(select(Job))).scalars().all()
        job.run_at = job.created_at  # due again now
    await w.run_once()
    (ctx,) = seen
    assert (ctx["job_name"], ctx["attempts"]) == ("bad", 2) and ctx["trace_id"]
    (job,) = await stored(db)
    assert job.status == "dead"
    failed = [s for s in spans.get_finished_spans() if s.name == "job bad"]
    assert len(failed) == 2 and all(s.status.status_code is StatusCode.ERROR for s in failed)


async def test_unknown_job_is_reported_at_once(db, spans):
    seen = []
    add_error_reporter(lambda exc, ctx: seen.append(exc))
    async with db.session() as s:
        await enqueue(s, "missing")
    w = Worker(registry(), db)
    assert await w.run_once() == 0  # a worker leaves jobs it has no handler for queued
    (job,) = await claim_jobs(db, ["default"], w.id, w.lease, 1)  # claimed without that filter
    await w._run(job)
    (exc,) = seen
    assert isinstance(exc, LookupError)
