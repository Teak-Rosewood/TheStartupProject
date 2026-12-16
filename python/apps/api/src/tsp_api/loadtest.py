"""A small load test for your own deployment (the launch checklist's "5x expected traffic").

    python -m tsp_api.loadtest https://staging.example.com --get /api/health:3 \\
        --get /api/public/cms/stories:1 --clients 50 --seconds 60 --max-p95-ms 500

A fixed number of clients send requests back to back for a set time, each picking a route by its
weight. The report gives, per route, the requests, errors, requests per second and p50, p95 and
p99 latency; with ``--max-p95-ms`` or ``--max-error-rate`` the exit code is 1 when a limit is
broken, so it can run in CI against a staging stack. ``LOADTEST_TOKEN`` (or ``--token-env``) is
sent as a bearer token for signed-in routes.

Run it only against a stack you own: to anyone else it is an attack.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

MAX_CLIENTS = 500
MAX_SECONDS = 3600


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    weight: int = 1
    body: Any = None

    @classmethod
    def parse(cls, method: str, spec: str) -> Route:
        """``/path`` or ``/path:weight``."""
        path, sep, weight = spec.rpartition(":")
        if not sep or not weight.isdigit():
            path, weight = spec, "1"
        if not path.startswith("/"):
            raise ValueError(f"route {spec!r} must start with /")
        if int(weight) < 1:
            raise ValueError(f"route {spec!r} needs a weight of 1 or more")
        return cls(method, path, int(weight))

    @property
    def name(self) -> str:
        return f"{self.method} {self.path}"


@dataclass
class RouteStats:
    latencies: list[float] = field(default_factory=list)  # seconds, every finished request
    errors: int = 0
    statuses: dict[str, int] = field(default_factory=dict)

    def add(self, seconds: float, status: str, error: bool) -> None:
        self.latencies.append(seconds)
        self.statuses[status] = self.statuses.get(status, 0) + 1
        if error:
            self.errors += 1


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile; 0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * p // 100))  # ceil
    return ordered[int(rank) - 1]


@dataclass
class Report:
    seconds: float
    routes: dict[str, RouteStats]

    @property
    def requests(self) -> int:
        return sum(len(r.latencies) for r in self.routes.values())

    @property
    def errors(self) -> int:
        return sum(r.errors for r in self.routes.values())

    @property
    def error_rate(self) -> float:
        return self.errors / self.requests if self.requests else 0.0

    def p(self, pct: float, route: str | None = None) -> float:
        lat = (
            self.routes[route].latencies
            if route
            else [x for r in self.routes.values() for x in r.latencies]
        )
        return percentile(lat, pct)

    def summary(self) -> dict[str, Any]:
        def line(lat: list[float], n: int, errors: int, statuses: dict[str, int]) -> dict[str, Any]:
            return {
                "requests": n,
                "errors": errors,
                "rps": round(n / self.seconds, 1) if self.seconds else 0.0,
                "p50_ms": round(percentile(lat, 50) * 1000, 1),
                "p95_ms": round(percentile(lat, 95) * 1000, 1),
                "p99_ms": round(percentile(lat, 99) * 1000, 1),
                "statuses": dict(sorted(statuses.items())),
            }

        every = [x for r in self.routes.values() for x in r.latencies]
        statuses: dict[str, int] = {}
        for r in self.routes.values():
            for k, v in r.statuses.items():
                statuses[k] = statuses.get(k, 0) + v
        return {
            "seconds": round(self.seconds, 1),
            "total": line(every, self.requests, self.errors, statuses),
            "routes": {
                name: line(r.latencies, len(r.latencies), r.errors, r.statuses)
                for name, r in self.routes.items()
            },
        }

    def broken(self, *, max_p95_ms: float | None, max_error_rate: float | None) -> list[str]:
        """The limits this run broke, in words; empty when it passed."""
        out = []
        if max_p95_ms is not None and self.p(95) * 1000 > max_p95_ms:
            out.append(f"p95 {self.p(95) * 1000:.0f} ms is over {max_p95_ms:.0f} ms")
        if max_error_rate is not None and self.error_rate > max_error_rate:
            out.append(f"error rate {self.error_rate:.2%} is over {max_error_rate:.2%}")
        if not self.requests:
            out.append("no request finished")
        return out


def is_error(status: int) -> bool:
    """Server errors and rate limiting count; 4xx answers to a well-formed test are the route's
    normal answer (a 404 for a missing story, a 401 without a token) and are only counted."""
    return status >= 500 or status == 429


async def run(
    client: httpx.AsyncClient,
    routes: Sequence[Route],
    *,
    clients: int,
    seconds: float,
    headers: dict[str, str] | None = None,
    seed: int | None = None,
    clock: Any = time.perf_counter,
) -> Report:
    """``clients`` workers send requests back to back for ``seconds``. ``client`` carries the base
    URL and timeout."""
    if not routes:
        raise ValueError("give at least one route")
    if not 1 <= clients <= MAX_CLIENTS:
        raise ValueError(f"clients must be 1 to {MAX_CLIENTS}")
    if not 0 < seconds <= MAX_SECONDS:
        raise ValueError(f"seconds must be over 0 and at most {MAX_SECONDS}")
    stats = {r.name: RouteStats() for r in routes}
    weights = [r.weight for r in routes]
    rng = random.Random(seed)
    start = clock()
    deadline = start + seconds

    async def worker() -> None:
        while clock() < deadline:
            route = rng.choices(routes, weights)[0]
            t0 = clock()
            try:
                resp = await client.request(
                    route.method, route.path, headers=headers, json=route.body
                )
                await resp.aread()
                status, error = str(resp.status_code), is_error(resp.status_code)
            except httpx.TimeoutException:
                status, error = "timeout", True
            except httpx.HTTPError:
                status, error = "connection", True
            stats[route.name].add(clock() - t0, status, error)

    await asyncio.gather(*(worker() for _ in range(clients)))
    return Report(clock() - start, stats)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m tsp_api.loadtest", description=__doc__.split("\n")[0]
    )
    ap.add_argument("base_url", help="the stack to test, e.g. https://staging.example.com")
    ap.add_argument("--get", action="append", default=[], metavar="PATH[:WEIGHT]")
    ap.add_argument("--post", action="append", default=[], metavar="PATH[:WEIGHT]",
                    help="sent with the JSON from --body")  # fmt: skip
    ap.add_argument("--body", default="{}", help="JSON body for --post routes")
    ap.add_argument("--clients", type=int, default=10)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--timeout", type=float, default=10, help="seconds per request")
    ap.add_argument("--token-env", default="LOADTEST_TOKEN",
                    help="environment variable holding a bearer token (optional)")  # fmt: skip
    ap.add_argument("--max-p95-ms", type=float)
    ap.add_argument("--max-error-rate", type=float, help="e.g. 0.01 for 1%%")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    a = ap.parse_args(argv)
    try:
        body = json.loads(a.body)
        routes = [Route.parse("GET", s) for s in a.get] + [
            Route("POST", r.path, r.weight, body) for r in (Route.parse("POST", s) for s in a.post)
        ]
        if not routes:
            routes = [Route("GET", "/api/health")]
    except ValueError as e:
        ap.error(str(e))
    token = os.environ.get(a.token_env)
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    async def go() -> Report:
        async with httpx.AsyncClient(
            base_url=a.base_url,
            timeout=a.timeout,
            limits=httpx.Limits(max_connections=a.clients, max_keepalive_connections=a.clients),
        ) as client:
            return await run(client, routes, clients=a.clients, seconds=a.seconds, headers=headers)

    try:
        report = asyncio.run(go())
    except ValueError as e:
        ap.error(str(e))
    summary = report.summary()
    if a.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"{report.requests} requests in {summary['seconds']} s, {report.errors} errors")
        for name, s in [("all routes", summary["total"]), *summary["routes"].items()]:
            print(
                f"  {name}: {s['requests']} requests, {s['errors']} errors, {s['rps']}/s, "
                f"p50 {s['p50_ms']} ms, p95 {s['p95_ms']} ms, p99 {s['p99_ms']} ms, {s['statuses']}"
            )
    problems = report.broken(max_p95_ms=a.max_p95_ms, max_error_rate=a.max_error_rate)
    for p in problems:
        print(f"FAILED: {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
