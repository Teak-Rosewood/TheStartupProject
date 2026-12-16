"""``ctx.batch``: send many model requests as one Message Batch and wait for it inside a step.

A batch can take hours, so the step does not hold a worker while it waits. The first call submits
the batch, notes its id in the run's trace (``batch.submitted``) and raises :class:`BatchPending`;
the runner puts the step back in the queue to look again after ``poll_every``. When the step runs
again its code reaches the same ``ctx.batch`` call, which finds the batch by a key made from the
requests and either waits again or returns the results (``batch.collected``).

Everything in the step before the call runs again on every look, so put ``ctx.batch`` first, or in
a step of its own.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.ai.batches import BATCH_DISCOUNT, BatchRequest, BatchResult
from tsp.ai.structured import parse_json_object, schema_instruction
from tsp.db import scope_org

from . import trace
from .budget import BudgetExceeded, UnpricedModel, estimate_tokens
from .models import Event

if TYPE_CHECKING:
    from .runner import StepContext

M = TypeVar("M", bound=BaseModel)

_CUSTOM_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # what the Message Batches API accepts


class BatchPending(Exception):
    """The step's batch has not ended yet; the runner looks again at ``at``. Do not catch it."""

    def __init__(self, batch_id: str, at: datetime):
        super().__init__(f"batch {batch_id} has not ended")
        self.batch_id, self.at = batch_id, at


class BatchFailed(Exception):
    """Some requests in the batch did not give a usable answer. ``failures`` maps each one's id to
    the reason (errored, expired, cancelled, or a reply that did not match the schema)."""

    def __init__(self, batch_id: str, failures: Mapping[str, str]):
        self.batch_id, self.failures = batch_id, dict(failures)
        listed = ", ".join(f"{k}: {v}" for k, v in list(self.failures.items())[:5])
        super().__init__(f"batch {batch_id}: {len(self.failures)} request(s) failed ({listed})")


def _now() -> datetime:
    return datetime.now(UTC)


def batch_key(
    requests: Mapping[str, Any],
    model: str,
    prompt: str | None,
    params: Mapping[str, Any],
    schema: type[BaseModel] | None,
) -> str:
    """Names a batch by what was asked, not by the prompt version, so activating a new prompt
    version while a batch is out does not send a second one."""
    body = json.dumps(
        {
            "requests": requests,
            "model": model,
            "prompt": prompt,
            "params": params,
            "schema": schema.__qualname__ if schema else None,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(body.encode()).hexdigest()


async def _events(ctx: StepContext, kind: str, key: str) -> list[Event]:
    return list(
        (
            await ctx.session.execute(
                select(Event)
                .where(
                    Event.run_id == ctx.run_id,
                    Event.step == ctx.step,
                    Event.kind == kind,
                    Event.data["key"].astext == key,
                )
                .order_by(Event.id)
            )
        ).scalars()
    )


async def outstanding_batches(s: AsyncSession, run_id: uuid.UUID) -> list[tuple[str | None, str]]:
    """``(step, batch_id)`` for each batch the run submitted and never collected."""
    rows = (
        await s.execute(
            select(Event.step, Event.kind, Event.data)
            .where(Event.run_id == run_id, Event.kind.in_(("batch.submitted", "batch.collected")))
            .order_by(Event.id)
        )
    ).all()
    collected = {d.get("batch_id") for _, k, d in rows if k == "batch.collected"}
    out: list[tuple[str | None, str]] = []
    for step, k, d in rows:
        bid = d.get("batch_id")
        if k == "batch.submitted" and bid not in collected and (step, bid) not in out:
            out.append((step, str(bid)))
    return out


async def _emit_now(ctx: StepContext, kind: str, **data: Any) -> None:
    """Write a trace event in a transaction of its own, so it is kept even if the step's own
    transaction rolls back: the batch exists at the provider either way."""
    async with ctx.runner.db.session() as s:
        await scope_org(s, ctx.org_id)
        await trace.emit(s, ctx.run_id, kind, ctx.step, **data)


async def run_batch(
    ctx: StepContext,
    requests: Mapping[str, Mapping[str, Any] | list[dict[str, Any]]],
    *,
    model: str | None,
    prompt: str | None,
    response_schema: type[M] | None,
    allow_errors: bool,
    poll_every: timedelta,
    params: Mapping[str, Any],
) -> dict[str, Any]:
    if not requests:
        raise ValueError("ctx.batch needs at least one request")
    bad = [k for k in requests if not _CUSTOM_ID.match(k)]
    if bad:
        raise ValueError(f"batch request ids must be 1-64 letters, digits, - or _: {bad[:3]}")
    batches = getattr(ctx.runner.llm, "batches", None)
    if batches is None:
        raise TypeError("ctx.batch needs an llm client with message batches (tsp.ai.LLMClient)")

    key_name = prompt or ctx.prompt_key
    # The key leaves out what the prompt version adds (its model hint and params), so activating
    # a new version while the batch is out does not send a second batch.
    key = batch_key(dict(requests), model or ctx.model or "", key_name, params, response_schema)
    submitted = await _events(ctx, "batch.submitted", key)
    collected = await _events(ctx, "batch.collected", key)
    current = submitted[-1] if submitted else None
    if current is not None:
        done = [e for e in collected if e.data.get("batch_id") == current.data["batch_id"]]
        # A batch that came back with failures in an earlier attempt is not reused by a retry.
        if done and done[-1].data.get("failed") and int(current.data["attempt"]) < ctx.attempt:
            current = None

    if current is None:
        call_params: dict[str, Any] = {}
        hint: str | None = None
        p = None
        if key_name:
            p = await ctx.runner.prompts.get(ctx.session, key_name)
            ctx.prompt_key, ctx.prompt_version = p.key, p.version
            hint, call_params = p.model_hint, dict(p.params)
        call_params.update(params)
        chosen = model or ctx.model or hint
        if not chosen:
            raise ValueError(
                "no model: set model= on the step, the prompt's model_hint or the call"
            )
        built: list[BatchRequest] = []
        estimated = 0
        for cid, value in requests.items():
            if p is not None:
                if not isinstance(value, Mapping):
                    raise TypeError(f"request {cid}: with a prompt, give a dict of its variables")
                msgs = [{"role": "user", "content": p.render(dict(value))}]
            else:
                if isinstance(value, Mapping):
                    raise TypeError(f"request {cid}: without a prompt, give a list of messages")
                msgs = list(value)
            if response_schema is not None:
                msgs.append({"role": "system", "content": schema_instruction(response_schema)})
            estimated += estimate_tokens(" ".join(str(m.get("content", "")) for m in msgs))
            built.append(BatchRequest(cid, chosen, msgs, dict(call_params)))
        held = await _hold(ctx, chosen, estimated, call_params.get("max_tokens"), len(built))
        try:
            batch_id = await batches.submit(built)
        except BaseException:
            await ctx._settle(held, Decimal(0))
            raise
        await _emit_now(
            ctx,
            "batch.submitted",
            key=key,
            batch_id=batch_id,
            attempt=ctx.attempt,
            requests=len(built),
            model=chosen,
            held_usd=str(held),
            prompt=f"{p.key}@{p.version}" if p is not None else None,
        )
        raise BatchPending(batch_id, _now() + poll_every)

    chosen = str(current.data["model"])
    batch_id = str(current.data["batch_id"])
    if prompt_ref := current.data.get("prompt"):
        name, _, v = str(prompt_ref).rpartition("@")
        ctx.prompt_key, ctx.prompt_version = name, int(v)
    status = await batches.poll(batch_id)
    if not status.done:
        raise BatchPending(batch_id, _now() + poll_every)

    results: list[BatchResult] = await batches.results(batch_id)
    out: dict[str, Any] = {}
    failures: dict[str, str] = {}
    tin = tout = 0
    for r in results:
        if r.status != "succeeded" or r.response is None:
            failures[r.custom_id] = r.error or r.status
            continue
        if r.response.usage:
            tin += r.response.usage.prompt_tokens
            tout += r.response.usage.completion_tokens
        reply = "".join(c.message.content or "" for c in r.response.choices)
        if response_schema is None:
            out[r.custom_id] = reply
            continue
        try:
            out[r.custom_id] = response_schema.model_validate(parse_json_object(reply))
        except (ValueError, ValidationError) as e:
            failures[r.custom_id] = f"did not match {response_schema.__name__}: {str(e)[:200]}"
    for cid in requests:
        if cid not in out and cid not in failures:
            failures[cid] = "missing from the results"

    if not any(e.data.get("batch_id") == batch_id for e in collected):
        # First time these results are seen: swap the held amount for the real cost, once.
        price = ctx._price(chosen)
        if price is None and ctx.budget is not None:
            raise UnpricedModel(f"model {chosen!r} has no price; add it to Runner(prices=...)")
        cost = price.cost(tin, tout) * Decimal(str(BATCH_DISCOUNT)) if price else Decimal(0)
        await ctx._settle(Decimal(str(current.data.get("held_usd") or 0)), cost)
        ctx.tokens_in += tin
        ctx.tokens_out += tout
        ctx.cost += cost
        ctx._models.append(chosen)
        await _emit_now(
            ctx,
            "batch.collected",
            key=key,
            batch_id=batch_id,
            succeeded=len(out),
            failed=len(failures),
            tokens_in=tin,
            tokens_out=tout,
            cost_usd=str(cost),
            priced=price is not None,
        )
    if failures and not allow_errors:
        raise BatchFailed(batch_id, failures)
    return out


async def _hold(
    ctx: StepContext, model: str, estimated_in: int, max_out: int | None, n: int
) -> Decimal:
    """Hold the batch's projected cost (at the batch discount) on the run before submitting it."""
    if ctx.budget is None:
        return Decimal(0)
    price = ctx._price(model)
    if price is None:
        raise UnpricedModel(f"model {model!r} has no price; add it to Runner(prices=...)")
    projected = price.cost(estimated_in, (max_out or 0) * n) * Decimal(str(BATCH_DISCOUNT))
    if ctx.spent + projected > ctx.budget:
        raise BudgetExceeded(
            f"the batch could cost up to ${ctx.spent + projected} of ${ctx.budget}"
        )
    async with ctx.runner.db.session() as s:
        await scope_org(s, ctx.org_id)
        held = (
            await s.execute(
                text(
                    "UPDATE pl_runs SET spent_usd = spent_usd + :p WHERE id = :id "
                    "AND spent_usd + :p <= budget_usd RETURNING spent_usd"
                ),
                {"p": projected, "id": ctx.run_id},
            )
        ).first()
    if held is None:
        raise BudgetExceeded(f"the batch could cost more than the ${ctx.budget} budget allows")
    return projected
