from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from pipeline_support import FakeLLM
from pydantic import BaseModel
from sqlalchemy import select
from tsp.ai.batches import BatchResult, BatchStatus
from tsp.ai.models import ChatCompletionResponse, Choice, ChoiceMessage, Usage
from tsp.db import scope_all_orgs
from tsp.pipeline import Run, Step, Workflow
from tsp.pipeline.models import Event

ORG = "org-1"


class FakeBatches:
    """A Message Batches stand-in: each batch ends after ``looks`` polls."""

    def __init__(self, replies=None, looks=1, tin=100, tout=50, errors=()):
        self.replies, self.looks, self.tin, self.tout = dict(replies or {}), looks, tin, tout
        self.errors = set(errors)
        self.submitted: list[list] = []
        self.polls: dict[str, int] = {}
        self.cancelled: list[str] = []
        self.cancel_error: Exception | None = None

    async def cancel(self, batch_id):
        if self.cancel_error is not None:
            raise self.cancel_error
        self.cancelled.append(batch_id)
        return BatchStatus(batch_id, "canceling", {})

    async def submit(self, requests):
        self.submitted.append(list(requests))
        batch_id = f"msgbatch_{len(self.submitted)}"
        self.polls[batch_id] = 0
        return batch_id

    async def poll(self, batch_id):
        self.polls[batch_id] += 1
        done = self.polls[batch_id] > self.looks
        return BatchStatus(batch_id, "ended" if done else "in_progress", {})

    async def results(self, batch_id):
        n = int(batch_id.rsplit("_", 1)[1])
        out = []
        for r in self.submitted[n - 1]:
            if r.custom_id in self.errors:
                out.append(BatchResult(r.custom_id, "errored", None, "overloaded"))
                continue
            out.append(
                BatchResult(
                    r.custom_id,
                    "succeeded",
                    ChatCompletionResponse(
                        model=r.model,
                        routed_via=f"anthropic/{r.model}",
                        usage=Usage(
                            prompt_tokens=self.tin,
                            completion_tokens=self.tout,
                            total_tokens=self.tin + self.tout,
                        ),
                        choices=[
                            Choice(
                                message=ChoiceMessage(content=self.replies.get(r.custom_id, "ok"))
                            )
                        ],
                    ),
                )
            )
        return out


def llm_with(batches):
    llm = FakeLLM()
    llm.batches = batches
    return llm


async def run_of(db, run_id):
    async with db.session() as s:
        await scope_all_orgs(s)
        return await s.get(Run, run_id)


async def events_of(db, run_id):
    async with db.session() as s:
        await scope_all_orgs(s)
        return list(
            (
                await s.execute(select(Event).where(Event.run_id == run_id).order_by(Event.id))
            ).scalars()
        )


async def steps_of(db, run_id):
    async with db.session() as s:
        await scope_all_orgs(s)
        rows = (await s.execute(select(Step).where(Step.run_id == run_id))).scalars()
        return {(r.name, r.attempt): r for r in rows}


def batch_workflow(seen, retries=0, **kw):
    wf = Workflow("batched")

    @wf.step("rate", model="m-cheap", retries=retries)
    async def rate(ctx, inp):
        seen.append("rate")
        return await ctx.batch(
            {f"r{i}": [{"role": "user", "content": t}] for i, t in enumerate(inp["texts"])},
            poll_every=timedelta(0),
            max_tokens=100,
            **kw,
        )

    @wf.step("join", after=["rate"])
    async def join(ctx, rated):
        return {"all": [rated[k] for k in sorted(rated)]}

    return wf


async def test_a_step_waits_for_its_batch_without_holding_a_worker(db, make):
    batches = FakeBatches({"r0": "good", "r1": "bad"}, looks=2)
    seen: list[str] = []
    wf = batch_workflow(seen)
    h = make([wf], llm=llm_with(batches))
    run_id = await h.runner.start(ORG, wf, {"texts": ["a", "b"]}, budget_usd=1.0)
    await h.drain()

    run = await run_of(db, run_id)
    assert run.status == "succeeded" and run.output == {"join": {"all": ["good", "bad"]}}
    assert len(batches.submitted) == 1  # looking again never sends a second batch
    assert [r.custom_id for r in batches.submitted[0]] == ["r0", "r1"]
    assert batches.submitted[0][0].options == {"max_tokens": 100}
    assert seen == ["rate"] * 4  # submit, two looks while running, then the results

    kinds = [e.kind for e in await events_of(db, run_id)]
    assert kinds.count("batch.submitted") == 1 and kinds.count("batch.collected") == 1
    assert kinds.count("step.batch_waiting") == 3
    # 2 x (100 in + 50 out) at $10/M, half price for a batch
    cost = Decimal("10") * 300 / 1_000_000 * Decimal("0.5")
    assert Decimal(str(run.spent_usd)) == cost  # the held amount was swapped for the real cost
    step = (await steps_of(db, run_id))[("rate", 1)]
    assert step.status == "succeeded" and step.tokens_in == 200 and step.tokens_out == 100
    assert Decimal(str(step.cost_usd)) == cost


async def test_the_batch_holds_its_projected_cost_against_the_budget(db, make):
    batches = FakeBatches(looks=5)
    wf = batch_workflow([])
    h = make([wf], llm=llm_with(batches))
    run_id = await h.runner.start(ORG, wf, {"texts": ["a" * 40] * 3}, budget_usd=1.0)
    await h.worker.run_once()  # submits the batch and goes back in the queue
    run = await run_of(db, run_id)
    # 3 x (about 10 tokens in + 100 max out) at $10/M, half price
    assert run.status == "running" and Decimal(str(run.spent_usd)) > 0
    assert Decimal(str(run.spent_usd)) == Decimal("10") * (3 * 10 + 300) / 1_000_000 * Decimal(
        "0.5"
    )

    small = make([batch_workflow([])], llm=llm_with(FakeBatches()))
    tight = await small.runner.start(ORG, wf, {"texts": ["a"] * 3}, budget_usd=0.000001)
    await small.drain()
    run = await run_of(db, tight)
    assert run.status == "failed" and run.error.startswith("budget:")


async def test_failed_requests_fail_the_step_and_a_retry_sends_a_new_batch(db, make):
    batches = FakeBatches({"r0": "good"}, looks=0, errors={"r1"})
    wf = batch_workflow([], retries=1)
    h = make([wf], llm=llm_with(batches))
    run_id = await h.runner.start(ORG, wf, {"texts": ["a", "b"]})
    await h.drain()
    run = await run_of(db, run_id)
    assert run.status == "failed" and "r1: overloaded" in run.error
    assert len(batches.submitted) == 2  # the retry did not reuse the batch that failed


async def test_allow_errors_leaves_failed_requests_out(db, make):
    batches = FakeBatches({"r0": "good"}, looks=0, errors={"r1"})
    wf = batch_workflow([], allow_errors=True)
    h = make([wf], llm=llm_with(batches))
    run_id = await h.runner.start(ORG, wf, {"texts": ["a", "b"]})
    await h.drain()
    run = await run_of(db, run_id)
    assert run.status == "succeeded" and run.output == {"join": {"all": ["good"]}}


async def test_batch_replies_are_validated_against_a_schema(db, make):
    class Verdict(BaseModel):
        stars: int

    wf = Workflow("schema")

    @wf.step("go", model="m-cheap")
    async def go(ctx, inp):
        got = await ctx.batch(
            {"a": [{"role": "user", "content": "x"}], "b": [{"role": "user", "content": "y"}]},
            response_schema=Verdict,
            allow_errors=True,
            poll_every=timedelta(0),
        )
        return {k: v.stars for k, v in got.items()}

    batches = FakeBatches({"a": '{"stars": 4}', "b": "no idea"}, looks=0)
    h = make([wf], llm=llm_with(batches))
    run_id = await h.runner.start(ORG, wf, {})
    await h.drain()
    assert (await run_of(db, run_id)).output == {"go": {"a": 4}}
    sent = batches.submitted[0][0].messages
    assert sent[-1]["role"] == "system" and "JSON Schema" in sent[-1]["content"]
    collected = [e for e in await events_of(db, run_id) if e.kind == "batch.collected"]
    assert collected[0].data["failed"] == 1


async def test_a_batch_renders_the_steps_prompt_and_records_its_version(db, make):
    wf = Workflow("prompted")

    @wf.step("go", model="m-cheap", prompt="rate.one")
    async def go(ctx, inp):
        return await ctx.batch({"a": {"text": "soup"}}, poll_every=timedelta(0))

    batches = FakeBatches({"a": "fine"}, looks=1)
    h = make([wf], llm=llm_with(batches))
    async with db.session() as s:
        await h.runner.prompts.push(s, "rate.one", "Rate {{text}}", params={"temperature": 0})
    run_id = await h.runner.start(ORG, wf, {})
    await h.drain()
    assert (await run_of(db, run_id)).output == {"go": {"a": "fine"}}
    req = batches.submitted[0][0]
    assert req.messages == [{"role": "user", "content": "Rate soup"}]
    assert req.options == {"temperature": 0}
    step = (await steps_of(db, run_id))[("go", 1)]
    assert (step.prompt_key, step.prompt_version) == ("rate.one", 1)


async def test_a_bad_request_id_or_a_client_without_batches_is_refused(db, make):
    wf = Workflow("bad")

    @wf.step("go", model="m-cheap")
    async def go(ctx, inp):
        return await ctx.batch({inp["id"]: [{"role": "user", "content": "x"}]})

    h = make([wf], llm=llm_with(FakeBatches()))
    run_id = await h.runner.start(ORG, wf, {"id": "has space"})
    await h.drain()
    assert "letters, digits" in (await run_of(db, run_id)).error

    plain = make([wf], llm=SimpleNamespace(chat=FakeLLM().chat))
    run_id = await plain.runner.start(ORG, wf, {"id": "ok"})
    await plain.drain()
    assert "message batches" in (await run_of(db, run_id)).error


async def test_cancelling_the_run_stops_its_outstanding_batch(db, make):
    batches = FakeBatches(looks=5)
    wf = batch_workflow([])
    h = make([wf], llm=llm_with(batches))
    run_id = await h.runner.start(ORG, wf, {"texts": ["a", "b"]}, budget_usd=1.0)
    await h.worker.run_once()  # submits the batch
    held = Decimal(str((await run_of(db, run_id)).spent_usd))
    await h.runner.cancel(run_id)
    await h.drain()

    run = await run_of(db, run_id)
    assert run.status == "cancelled" and batches.cancelled == ["msgbatch_1"]
    assert Decimal(str(run.spent_usd)) == held  # finished requests are still billed
    ev = [e for e in await events_of(db, run_id) if e.kind == "batch.cancelled"]
    assert len(ev) == 1 and ev[0].step == "rate"
    assert ev[0].data == {"batch_id": "msgbatch_1", "status": "canceling"}
    await h.runner.cancel(run_id)  # cancelling again asks nothing more of the provider
    assert batches.cancelled == ["msgbatch_1"]


async def test_a_collected_batch_is_not_cancelled(db, make):
    batches = FakeBatches({"r0": "x"}, looks=0)
    wf = Workflow("then-wait")

    @wf.step("rate", model="m-cheap")
    async def rate(ctx, inp):
        return await ctx.batch({"r0": [{"role": "user", "content": "a"}]}, poll_every=timedelta(0))

    @wf.step("ask", after=["rate"], kind="human")
    async def ask(ctx, rated):
        return None

    h = make([wf], llm=llm_with(batches))
    run_id = await h.runner.start(ORG, wf, {})
    await h.drain()
    await h.runner.cancel(run_id)
    assert batches.cancelled == []
    assert (await run_of(db, run_id)).status == "cancelled"


async def test_a_provider_error_on_cancel_is_recorded_and_the_run_stays_cancelled(db, make):
    batches = FakeBatches(looks=5)
    batches.cancel_error = RuntimeError("batch already ended")
    wf = batch_workflow([])
    h = make([wf], llm=llm_with(batches))
    run_id = await h.runner.start(ORG, wf, {"texts": ["a"]})
    await h.worker.run_once()
    await h.runner.cancel(run_id)
    assert (await run_of(db, run_id)).status == "cancelled"
    ev = [e for e in await events_of(db, run_id) if e.kind == "batch.cancel_failed"]
    assert len(ev) == 1 and ev[0].data["error"] == "batch already ended"
