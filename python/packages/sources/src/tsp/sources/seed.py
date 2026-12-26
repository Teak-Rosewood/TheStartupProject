"""A skeleton for building a corpus in steps: register, fetch, parse, normalise, embed, link, extract,
verify, snapshot, restore.

Each step is a ``SeedStep`` that lists its work (``inputs``: id and checksum of each unit) and does
one unit (``process``). ``run_step`` keeps an append-only manifest per step and source,
``<root>/manifests/<step>/<source>.jsonl``, with one line per unit tried:

* a unit already ``done`` with the same checksum is not done again, so running a step twice does
  nothing the second time and a crashed run resumes where it stopped;
* a unit whose checksum changed is processed again;
* a failed unit is recorded and the run goes on (up to ``max_failures``); it is retried only with
  ``retry_failed``;
* ``dry_run`` counts what would be done and writes nothing.

A summary lands next to the manifest as ``<source>.summary.json``. ``verify_counts`` compares the
manifest of one step with the number of units another step produced. The steps themselves are yours:
this module ships the runner and the ``tsp-seed`` command line (``tsp-seed run <step> --steps
mypkg.seed:steps``), not the fetching, parsing or embedding.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import sys
from collections.abc import AsyncIterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

STEP_ORDER = (
    "register", "fetch", "parse", "normalise", "embed", "link", "extract", "series", "verify",
    "snapshot", "restore",
)  # fmt: skip


@dataclass(frozen=True)
class SeedItem:
    id: str
    checksum: str  # of the unit's input: a new checksum means the unit must be done again
    payload: Any = None


@dataclass(frozen=True)
class ManifestEntry:
    id: str
    checksum: str
    status: str  # done | failed
    at: str
    detail: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass(frozen=True)
class SeedSummary:
    step: str
    source: str
    planned: int  # units listed
    done: int  # processed now
    skipped: int  # already done with the same checksum
    failed: int  # failed now
    dry_run: bool = False
    aborted: str | None = None


class SeedStep(Protocol):
    name: str

    def inputs(self, ctx: SeedContext, source: str) -> AsyncIterator[SeedItem]: ...

    async def process(self, ctx: SeedContext, item: SeedItem) -> dict[str, Any]:
        """Do one unit; return details to keep in the manifest (counts, output paths)."""
        ...


@dataclass
class SeedContext:
    root: Path
    options: Mapping[str, Any] = field(default_factory=dict)

    def manifest_path(self, step: str, source: str) -> Path:
        return self.root / "manifests" / step / f"{_safe(source)}.jsonl"

    def summary_path(self, step: str, source: str) -> Path:
        return self.root / "manifests" / step / f"{_safe(source)}.summary.json"


def _safe(name: str) -> str:
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise ValueError(f"bad name {name!r}")
    return name


def read_manifest(path: Path) -> dict[str, ManifestEntry]:
    """Latest entry per unit. A torn last line (a crash mid-write) is ignored."""
    out: dict[str, ManifestEntry] = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        try:
            d = json.loads(line)
            out[d["id"]] = ManifestEntry(**d)
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _append(path: Path, entry: ManifestEntry) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(entry), ensure_ascii=False, default=str) + "\n")
        f.flush()


async def run_step(
    step: SeedStep,
    ctx: SeedContext,
    source: str,
    *,
    limit: int | None = None,
    retry_failed: bool = False,
    dry_run: bool = False,
    max_failures: int = 50,
) -> SeedSummary:
    path = ctx.manifest_path(step.name, source)
    known = read_manifest(path)
    planned = done = skipped = failed = 0
    aborted: str | None = None
    try:
        async for item in step.inputs(ctx, source):
            planned += 1
            prior = known.get(item.id)
            if prior and prior.checksum == item.checksum:
                if prior.status == "done" or (prior.status == "failed" and not retry_failed):
                    skipped += 1
                    continue
            if limit is not None and done + failed >= limit:
                continue
            if dry_run:
                done += 1
                continue
            now = datetime.now(UTC).isoformat()
            try:
                detail = await step.process(ctx, item)
            except Exception as e:
                failed += 1
                _append(
                    path,
                    ManifestEntry(
                        item.id,
                        item.checksum,
                        "failed",
                        now,
                        error=f"{type(e).__name__}: {e}"[:500],
                    ),
                )
                if failed >= max_failures:
                    aborted = f"stopped after {failed} failures"
                    break
                continue
            done += 1
            _append(path, ManifestEntry(item.id, item.checksum, "done", now, detail=detail or {}))
    except (
        Exception
    ) as e:  # the listing itself broke: what was done is kept, the rest resumes later
        aborted = f"{type(e).__name__}: {e}"[:500]
    summary = SeedSummary(step.name, source, planned, done, skipped, failed, dry_run, aborted)
    if not dry_run:
        sp = ctx.summary_path(step.name, source)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(asdict(summary), indent=2))
    return summary


def counts(ctx: SeedContext, step: str, source: str) -> dict[str, int]:
    entries = read_manifest(ctx.manifest_path(step, source)).values()
    return {
        "done": sum(e.status == "done" for e in entries),
        "failed": sum(e.status == "failed" for e in entries),
    }


def verify_counts(ctx: SeedContext, source: str, earlier: str, later: str) -> list[str]:
    """Problems between two steps' manifests: failed units, or fewer ``later`` than ``earlier`` units
    done. An empty list means the corpus is consistent so far."""
    a, b = counts(ctx, earlier, source), counts(ctx, later, source)
    problems = []
    if a["failed"]:
        problems.append(f"{earlier}: {a['failed']} units failed")
    if b["failed"]:
        problems.append(f"{later}: {b['failed']} units failed")
    if b["done"] < a["done"]:
        problems.append(f"{later} has {b['done']} units but {earlier} has {a['done']}")
    return problems


def load_steps(spec: str) -> dict[str, SeedStep]:
    """``package.module:name`` where ``name`` is a dict of steps or a function returning one."""
    module, _, attr = spec.partition(":")
    if not module or not attr:
        raise ValueError("steps must be given as package.module:name")
    obj = getattr(importlib.import_module(module), attr)
    steps = obj() if callable(obj) else obj
    return (
        {s.name: s for s in steps.values()}
        if isinstance(steps, Mapping)
        else {s.name: s for s in steps}
    )


async def _main(args: argparse.Namespace) -> int:
    steps = load_steps(args.steps)
    ctx = SeedContext(Path(args.root))
    if args.cmd == "status":
        for name in STEP_ORDER:
            for source in args.source or ["*"]:
                if source == "*":
                    for p in (
                        sorted((ctx.root / "manifests" / name).glob("*.jsonl"))
                        if (ctx.root / "manifests" / name).exists()
                        else []
                    ):
                        c = counts(ctx, name, p.stem)
                        print(f"{name:10} {p.stem:20} done={c['done']} failed={c['failed']}")
        return 0
    if args.step not in steps:
        print(
            f"unknown step {args.step!r}; this app has: {', '.join(sorted(steps))}", file=sys.stderr
        )
        return 2
    rc = 0
    for source in args.source:
        s = await run_step(
            steps[args.step], ctx, source, limit=args.limit, retry_failed=args.retry_failed,
            dry_run=args.dry_run, max_failures=args.max_failures,
        )  # fmt: skip
        print(json.dumps(asdict(s)))
        rc = rc or (1 if s.failed or s.aborted else 0)
    return rc


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="tsp-seed", description="Run the steps of a corpus build.")
    p.add_argument("--steps", required=True, help="package.module:name giving the app's steps")
    p.add_argument("--root", default="seed", help="folder for manifests (default ./seed)")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one step for one or more sources")
    r.add_argument("step")
    r.add_argument("--source", action="append", required=True)
    r.add_argument("--limit", type=int)
    r.add_argument("--retry-failed", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--max-failures", type=int, default=50)
    st = sub.add_parser("status", help="done and failed counts from the manifests")
    st.add_argument("--source", action="append")
    sys.exit(asyncio.run(_main(p.parse_args(argv))))
