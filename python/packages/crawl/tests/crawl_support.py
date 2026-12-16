from contextlib import asynccontextmanager

from tsp.db import scope_org
from tsp.jobs import Worker


async def drain(db, registry, rounds=50, concurrency=4):
    """Run queued jobs until none are due (jobs enqueue more jobs as they go)."""
    worker = Worker(registry, db, concurrency=concurrency)
    for _ in range(rounds):
        if await worker.run_once() == 0:
            return
    raise AssertionError("jobs did not settle")


@asynccontextmanager
async def as_org(db, org="org1"):
    """A session scoped to ``org``, for checking or arranging rows directly: the suite runs as an
    ordinary role, so row-level security hides rows from an unscoped session."""
    async with db.session() as s:
        await scope_org(s, org)
        yield s
