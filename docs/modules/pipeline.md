# AI workflows (`tsp.pipeline`)

Multi-step AI work that survives crashes, stays under a budget and can be inspected afterwards. A workflow is a small graph of steps; each step runs as a `tsp.jobs` job, its output is stored as a checkpoint, and the run's cost and trace are in the database. Examples use summarising product reviews.

Install `tsp-pipeline`, add `tsp.pipeline` to `TSP_MIGRATE_MODULES` (it also needs `tsp.jobs`), create a `Runner`, and register it with your job registry: `runner.register(registry)` adds the `pipeline.step` job.

## Define a workflow

```python
wf = Workflow("summarise_reviews", version=1)

@wf.step("collect")
async def collect(ctx, inp: dict) -> dict: ...

@wf.step("draft", after=["collect"], model="claude-sonnet-5-5", prompt="reviews.draft", retries=2)
async def draft(ctx, collected: Collected) -> Draft:
    return await ctx.llm({"reviews": collected.text}, response_schema=Draft)

@wf.step("approve", after=["draft"], kind="human")      # the run waits here
async def approve(ctx, inp): ...

@wf.step("publish", after=["approve"])
async def publish(ctx, decision): ...
```

- The second argument is the run input for a first step, the previous step's output for one `after` entry, or `{step: output}` for several. A pydantic annotation validates it. Outputs must be JSON (pydantic models are dumped).
- Steps whose dependencies are done run in parallel. `ctx.map(items, fn, concurrency=4)` fans out inside a step; the step is the checkpoint.
- Bump `version` when step names or meaning change. A run started under another version fails with a clear error instead of mixing old and new steps.

## Run it

```python
runner = Runner(db, [wf], llm=client, flags=flags, prices={"claude-sonnet-5-5": Price(3.0, 15.0)})
run_id = await runner.start(org_id, wf, {"product": "Widget"}, budget_usd=2.0)
await runner.resume(run_id, "approve", {"ok": True})     # supply a human step's output
await runner.cancel(run_id)
```

`start` and the others take `session=` to join your transaction. Statuses: `running`, `waiting` (for human input, or paused by the kill switch), `succeeded`, `failed`, `cancelled`.

**Crashes and retries.** A finished step is never run again. If a worker dies mid-step, its job is redelivered after the lease and only that step runs again, so write steps that are safe to repeat (use idempotency keys for outside effects). A step that raises is retried up to `retries` times with backoff (`retry_delay`), each attempt a row in `pl_steps`; after the last one the run fails with the step's error.

**Budgets.** `prices` gives USD per million tokens for each model id; `Price(0, 0)` marks a free model. Before every `ctx.llm` call the run's spend plus the projected cost of the call (estimated input plus `max_tokens`) must fit the budget, otherwise the run fails with `budget: ...` and the model is not called. A budgeted run refuses a model with no price (fail closed). Each call first holds its projected cost on the run (`pl_runs.spent_usd`, in a transaction of its own) and swaps it for the real cost when the reply comes back, so parallel steps and `ctx.map` fan-outs see each other's calls and together never pass the budget. While a call is out, `spent_usd` includes what it holds. The spend is kept even if the step's transaction rolls back, because the model was paid for.

**Kill switch.** Switching on the flag `kill:pipeline` makes `start` raise `PipelineDisabled`; running runs finish the steps already queued, then wait. Call `resume(run_id)` after the switch is off.

## Batches

`ctx.batch(requests, ...)` sends many model requests as one Anthropic Message Batch, at about half the price of single calls, and waits for it without holding a worker. Batches can take hours, so the step goes back in the queue while the batch runs and looks again after `poll_every` (default 5 minutes).

```python
@wf.step("rate", model="claude-haiku-5-5", prompt="reviews.rate")
async def rate(ctx, reviews: dict) -> dict:
    return await ctx.batch({rid: {"text": t} for rid, t in reviews.items()}, max_tokens=200)
```

- Keys are your ids for the requests: 1 to 64 letters, digits, `-` or `_`. With a prompt (the step's or `prompt=`) each value is a dict of the prompt's variables; without one, a list of messages. The model id goes to Anthropic as it is, so use a model Anthropic knows; the runner's `llm` must be an `LLMClient` with an Anthropic key.
- The result is `{id: reply text}`, or validated `response_schema` models (the schema is asked for as in `ctx.llm`, with no repair round trip). A request that errored, expired, was cancelled or did not match the schema raises `BatchFailed` with each id and its reason; the step fails and its retry sends a new batch. With `allow_errors=True` those ids are left out of the result instead.
- **Everything in the step before the call runs again on every look**, so put `ctx.batch` first, or in a step of its own. Do not catch `BatchPending`: it is how the step tells the runner to look later.
- The batch is found again by a key made from the requests, the model and prompt named in the step or the call, their parameters and the schema, so looking again never sends a second batch, and activating a new prompt version while one is out does not either. The batch id is kept in the trace (`batch.submitted`, then `step.batch_waiting` for each look and `batch.collected` with tokens and cost).
- **Budget.** Before submitting, the run holds the batch's projected cost (estimated input plus `max_tokens` for every request) at the batch discount; when the results come back the held amount is swapped for the real cost, once. Cancelling the run asks Anthropic to stop any batch a step is still waiting on (`batch.cancelled`, or `batch.cancel_failed` with the error, in the trace; the run stays cancelled either way). Requests that finished before the cancel are still billed, so the held amount stays on the run.

## Prompts

`ctx.llm(variables, ...)` renders the step's prompt (`{{name}}` placeholders; a missing variable is an error) from the registry's **active** version, sends it as the user message (or the system message when you pass `messages`), and records the key and version on the step. The prompt's `model_hint` and `params` (for example `temperature`) are defaults. The model comes from the call, the step, or the hint, in that order.

```
prompts/reviews.draft.md
---
key: reviews.draft
model_hint: claude-sonnet-5-5
params: {"temperature": 0.2}
---
Summarise these reviews of {{product}}:
{{reviews}}
```

```bash
DATABASE_URL=... tsp-pipeline prompts push prompts/        # new version only if the text, hint or params changed
DATABASE_URL=... tsp-pipeline prompts activate reviews.draft 2
tsp-pipeline prompts check prompts/                        # lint without a database; exits 1 on problems
```

Prompts are validated when they are loaded: the body must not be empty, every `{{` or `}}` must belong to a well-formed `{{name}}` variable, and two files must not share a key. An optional front-matter line `variables: product, reviews` declares the variables; when present, the body must use exactly those, so a renamed variable is caught before a run fails with a missing-variable error. `push` and `push_dir` refuse a prompt with problems; `PromptVersion.variables` lists what a version needs.

The first version of a key becomes active; later ones wait for `activate`, so a push never changes production by itself.

## Structured output

`ctx.llm(..., response_schema=MyModel)` asks for JSON matching the schema, validates it, and if it does not match sends the error back once (two calls at most). Both calls are counted in tokens and cost. The same helper is `tsp.ai.structured.structured`.

## Trace, cost and API

`pl_runs` holds status, budget and spend; `pl_steps` one row per attempt with model, prompt version, tokens, cost and error; `pl_events` the ordered trace (`run.started`, `step.queued`, `llm.call` with tokens and cost, `step.failed`, ...). `build_router(runner, org_of, session)` serves `GET /pipeline/runs`, `GET /pipeline/runs/{id}` (steps and events) and `POST /pipeline/runs/{id}/resume`, limited to the caller's organization. Use an `org_of` that requires an admin role: resuming approves work. `tsp.pipeline.admin.PIPELINE_VIEWS` (extra `admin`) are read-only staff console views of runs, steps, events, prompt versions and prompt evaluations, across organizations, for the support and superadmin roles; the sample API mounts them.

**Row-level security.** `pl_runs` has a Postgres policy (migration `pipeline_0003`), and steps and events follow their run: a transaction sees only the organization set with `tsp.db.scope_org`. `start` scopes to the run's organization; `resume`, `cancel` and each step job find the run by id in any organization and then scope to its own, so a step function's `ctx.session` is scoped to the run's organization (and the runner scopes back after the step, in case the function moved it). Prompts and eval runs are shared by every organization and have no policy. The pipeline tests run entirely as an ordinary role. Rollback: downgrading `pipeline_0003` drops the policies and touches no data.

## Evals

An eval suite is a folder `evals/<suite>/` with `cases.jsonl` (one JSON object per line: `input`, and `expected` or `rubric`; `id` optional) and optionally `rubric.md` (instructions for the LLM judge) or `scorer.py` (`def score(case, output) -> float | (float, reason)`, between 0 and 1; it is your own code and runs as you).

```bash
tsp-pipeline eval words --prompt translate.word@2 --model claude-haiku-5-5 --threshold 0.9 --max-drop 0.05
```

Each case renders the prompt with the case `input` as variables and scores the reply: `exact` (equals `expected`), `python` (the suite's `scorer.py`) or `judge` (an LLM grades it against the case's or the suite's rubric, `--judge-model`). The scorer is chosen by what the suite contains unless `--scorer` says otherwise. The mean score and every case's output, score and reason are stored in `pl_eval_runs`. Unless `--no-compare` is given, the **active** prompt version is scored on the same cases too: the run fails (exit code 1) if the mean is under `--threshold`, or more than `--max-drop` below the active version. A case that raises scores 0 and is counted in `n_errors`; it does not stop the run. In CI use a cheap model and a threshold. From Python: `run_eval(session, load_suite("evals", "words"), "key@2", target)`, where `target(case_input, prompt)` can run a whole workflow instead of a single prompt.

## Not built yet

The rest of the K3 brief is in `tsp.ai` (see [the AI client](ai.md)).
