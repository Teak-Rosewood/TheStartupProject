"""``tsp-worker``: run the sample worker.

    tsp-worker migrate             # tables for a database of its own (see README: not the API's)
    tsp-worker seed                # the sample source row and trends topics
    tsp-worker jobs                # every job and its schedule
    tsp-worker run-job graph.ingest [--payload '{"force": true}']
    tsp-worker run [--concurrency 4]

Settings come from the environment (``tsp_worker.settings.Settings.from_env``).
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import signal
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any

from tsp.db import Database, upgrade
from tsp.jobs import JobContext, Worker
from tsp.sources.cli import import_csv
from tsp.telemetry import TelemetryConfig, setup

from .composition import build, build_registry
from .settings import Settings

# Everything the jobs touch. The CMS needs audit, jobs and flags; sources needs metering.
MODULES = [
    "tsp.audit",
    "tsp.jobs",
    "tsp.notify",
    "tsp.metering",
    "tsp.flags",
    "tsp.cms",
    "tsp.sources",
    "tsp.trends",
    "tsp.graph",
]


def sample_file(name: str) -> str:
    return str(files("tsp_worker") / "sample" / name)


def migrations_dir() -> Path:
    return Path(str(files("tsp_worker") / "migrations"))


def read_topics(path: str) -> list[dict[str, Any]]:
    """``key,label,keywords,langs,regions``; list cells use ``;`` between values."""

    def split(v: str | None) -> list[str]:
        return [x.strip() for x in (v or "").split(";") if x.strip()]

    with open(path, newline="", encoding="utf-8") as f:
        return [
            {
                "key": r["key"].strip(),
                "label": r["label"].strip(),
                "keywords": split(r.get("keywords")),
                "langs": split(r.get("langs")),
                "regions": split(r.get("regions")),
            }
            for r in csv.DictReader(f)
        ]


async def seed(settings: Settings, db: Database, sources: str, topics: str) -> tuple[int, int]:
    parts = build(settings, db)
    n_sources = await import_csv(db, sources)
    rows = read_topics(topics)
    async with db.session() as s:
        for t in rows:
            await parts.trends.upsert_topic(
                s,
                settings.org_id,
                t["key"],
                t["label"],
                t["keywords"],
                langs=t["langs"],
                regions=t["regions"],
            )
    return n_sources, len(rows)


async def run_job(settings: Settings, db: Database, name: str, payload: dict[str, Any]) -> None:
    registry = build_registry(build(settings, db))
    handler = registry.handlers.get(name)
    if handler is None:
        raise SystemExit(f"no job {name!r}; see `tsp-worker jobs`")
    async with db.session() as s:
        await handler(JobContext(s, 0, 1, name, database=db), payload)


async def run(settings: Settings, db: Database, concurrency: int) -> None:
    worker = Worker(build_registry(build(settings, db)), db, concurrency=concurrency)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await worker.run_forever(stop)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tsp-worker")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="create the tables in a database of the worker's own")
    sd = sub.add_parser("seed", help="import source rows and trends topics")
    sd.add_argument("--sources", default=sample_file("sources.csv"))
    sd.add_argument("--topics", default=sample_file("topics.csv"))
    sub.add_parser("jobs", help="list jobs and schedules")
    rj = sub.add_parser("run-job", help="run one job now, in this process")
    rj.add_argument("name")
    rj.add_argument("--payload", default="{}")
    r = sub.add_parser("run", help="run scheduled jobs until stopped")
    r.add_argument("--concurrency", type=int, default=4)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs can hold secrets
    settings = Settings.from_env()

    if args.cmd == "jobs":
        registry = build_registry(build(settings, Database("postgresql://unused/unused")))
        scheduled = {job: spec for spec, job, _ in registry.schedules.values()}
        for name in sorted(registry.handlers):
            print(f"{name:26} {scheduled.get(name, 'on demand')}")
        return 0
    if not settings.database_url:
        print("DATABASE_URL is required", file=sys.stderr)
        return 2
    if args.cmd == "migrate":
        owner = settings.migration_database_url
        upgrade(
            owner or settings.database_url,
            migrations_dir(),
            modules=MODULES,
            app_url=settings.database_url if owner else None,
        )
        return 0

    telemetry = setup(TelemetryConfig.from_env(), service_name="tsp-worker")

    async def go() -> None:
        db = Database(settings.database_url)
        try:
            if args.cmd == "seed":
                n, t = await seed(settings, db, args.sources, args.topics)
                print(f"{n} sources, {t} topics for {settings.org_id}")
            elif args.cmd == "run-job":
                await run_job(settings, db, args.name, json.loads(args.payload))
            else:
                await run(settings, db, args.concurrency)
        finally:
            await db.dispose()

    try:
        asyncio.run(go())
    finally:
        telemetry.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
