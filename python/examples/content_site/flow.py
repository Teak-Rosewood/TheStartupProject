"""A content site end to end, with stand-ins for the model and the network.

graph entity  ->  pipeline run (collect from the graph, draft with a model)  ->  CMS draft
  ->  review and publish  ->  paywall decides what a new reader may open.

Needs an empty Postgres database (the tables of seven modules, no pgvector). Set DATABASE_URL and run
    cd python && DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/site uv run python examples/content_site/flow.py
The sources module is what normally fills the graph (see apps/worker); here the entity is added by hand.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from tsp.ai.models import ChatCompletionResponse, Choice, ChoiceMessage, Usage
from tsp.audit import Actor
from tsp.cms import CmsService
from tsp.db import Database, scope_all_orgs, upgrade
from tsp.graph import GraphService
from tsp.jobs import JobRegistry, Worker
from tsp.paywall import Item, Paywall, Visitor
from tsp.pipeline import Price, Run, Runner, Workflow

ORG = "demo-news"
MODULES = [
    "tsp.audit",
    "tsp.flags",
    "tsp.jobs",
    "tsp.graph",
    "tsp.pipeline",
    "tsp.cms",
    "tsp.paywall",
]


class StandInModel:
    """Writes a fixed paragraph, whatever it is asked, and reports token use."""

    def __init__(self) -> None:
        self.chat = SimpleNamespace(create=self.create)

    async def create(self, model: str, messages: list[dict[str, Any]], **params: Any) -> Any:
        text = f"Draft on: {messages[-1]['content']}"
        return ChatCompletionResponse(
            model=model,
            routed_via=f"stand-in/{model}",
            usage=Usage(prompt_tokens=100, completion_tokens=50, total_tokens=150),
            choices=[Choice(message=ChoiceMessage(content=text))],
        )


class MemoryCache:
    def __init__(self) -> None:
        self.d: dict[str, Any] = {}

    async def get_json(self, key: str) -> Any:
        return self.d.get(key)

    async def set_json(self, key: str, value: Any, ttl: Any = None) -> None:
        self.d[key] = value


class NoDns:
    async def reverse(self, ip: str) -> None:
        return None

    async def forward(self, host: str) -> list[str]:
        return []


async def migrate(url: str) -> None:
    app = Path(tempfile.mkdtemp()) / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, url, app, modules=MODULES)


def story_workflow() -> Workflow:
    wf = Workflow("story", version=1)

    @wf.step("collect")
    async def collect(ctx: Any, inp: dict[str, Any]) -> dict[str, str]:
        found = await GraphService(ctx.session).resolve(ctx.org_id, inp["topic"])
        return {"topic": found[0].entity.name}

    @wf.step("draft", after=["collect"], model="stand-in")
    async def draft(ctx: Any, got: dict[str, str]) -> dict[str, str]:
        reply = await ctx.llm(messages=[{"role": "user", "content": got["topic"]}])
        return {"title": got["topic"], "text": str(reply)}

    @wf.step("save", after=["draft"])
    async def save(ctx: Any, d: dict[str, str]) -> dict[str, str]:
        cms = CmsService(ctx.session)
        item = await cms.create(ORG, "story", d["title"].lower().replace(" ", "-"), "pipeline")
        body = [{"type": "paragraph", "text": d["text"]}]
        await cms.save_version(
            ORG, item.id, "en", title=d["title"], body=body, created_by="pipeline"
        )
        return {"item_id": str(item.id), "slug": item.slug}

    return wf


async def main(url: str) -> list[str]:
    await migrate(url)
    db = Database(url)
    log: list[str] = []
    async with db.session() as s:
        await GraphService(s).upsert_entity(ORG, "topic", "Monsoon Session", aliases=["monsoon"])

    wf = story_workflow()
    runner = Runner(db, [wf], llm=StandInModel(), prices={"stand-in": Price(0, 0)})
    registry = JobRegistry()
    runner.register(registry)
    run_id = await runner.start(ORG, wf, {"topic": "monsoon"})
    worker = Worker(registry, db, poll_interval=0.01)
    while await worker.run_once():
        pass
    async with db.session() as s:
        await scope_all_orgs(s)
        run = await s.get(Run, run_id)
        log.append(f"pipeline: {run.status if run else 'missing'}")

    editor, reviewer = Actor("ann", "editor"), Actor("bo", "reviewer")
    async with db.session() as s:
        cms = CmsService(s)
        slug = "monsoon-session"
        item = await cms.by_slug(ORG, slug)
        await cms.submit(ORG, item.id, editor)
        await cms.approve(ORG, item.id, reviewer)
        done = await cms.publish(ORG, item.id, reviewer)
        log.append(f"cms: {done.state}")

    pw = Paywall(
        "example-secret-with-enough-length-0123456789", cast(Any, MemoryCache()), resolver=NoDns()
    )
    async with db.session() as s:
        await pw.set_policy(s, ORG, "weekly", free_items=1, window_days=7)
    reader = Visitor(
        ip="203.0.113.7", user_agent="Mozilla/5.0 Firefox/130", accept_language="en-IN"
    )
    for n, slug in enumerate(["monsoon-session", "another-story"], start=1):
        async with db.session() as s:
            it = Item(slug, ORG, "story")
            d = await pw.check(s, reader, it)
            await pw.record_read(s, reader, it, d)
            log.append(f"paywall read {n}: allowed={d.allowed} reason={d.reason}")
            reader = replace(reader, meter_cookie=d.set_cookie or reader.meter_cookie)
    await db.dispose()
    return log


if __name__ == "__main__":
    print("\n".join(asyncio.run(main(os.environ["DATABASE_URL"]))))
