"""Steps for the seed tests (importable as ``seedsteps:steps`` by the command line)."""

from __future__ import annotations

from tsp.sources import SeedItem

WORK = {"a": "1", "b": "1", "c": "1"}
LOG: list[str] = []


class Upper:
    name = "parse"
    fail_on: set[str] = set()
    break_after: int | None = None

    async def inputs(self, ctx, source):
        for n, (k, v) in enumerate(sorted(WORK.items())):
            if self.break_after is not None and n >= self.break_after:
                raise RuntimeError("listing broke")
            yield SeedItem(k, v)

    async def process(self, ctx, item):
        LOG.append(item.id)
        if item.id in self.fail_on:
            raise ValueError(f"cannot parse {item.id}")
        return {"chars": len(item.id)}


def steps():
    return {"parse": Upper()}
