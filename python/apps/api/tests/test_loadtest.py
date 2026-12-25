import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI, Response
from tsp_api import loadtest
from tsp_api.loadtest import Report, Route, RouteStats, percentile, run


def target():
    app = FastAPI()
    seen = {"auth": set()}

    @app.get("/fast")
    async def fast():
        return {"ok": True}

    @app.get("/slow")
    async def slow():
        await asyncio.sleep(0.02)
        return {"ok": True}

    @app.get("/broken")
    async def broken():
        return Response(status_code=503)

    @app.get("/missing")
    async def missing():
        return Response(status_code=404)

    @app.post("/echo")
    async def echo(body: dict):
        return body

    @app.middleware("http")
    async def note_auth(request, call_next):
        seen["auth"].add(request.headers.get("authorization"))
        return await call_next(request)

    return app, seen


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=5)


def test_routes_parse_with_weights():
    assert Route.parse("GET", "/api/health:3") == Route("GET", "/api/health", 3)
    assert Route.parse("GET", "/api/stories") == Route("GET", "/api/stories", 1)
    assert Route.parse("GET", "/a:b") == Route("GET", "/a:b", 1)
    for bad in ("api/health", "/x:0"):
        with pytest.raises(ValueError):
            Route.parse("GET", bad)


def test_percentiles_use_the_nearest_rank():
    values = [0.001 * i for i in range(1, 101)]
    assert percentile(values, 50) == pytest.approx(0.050)
    assert percentile(values, 95) == pytest.approx(0.095)
    assert percentile(values, 99) == pytest.approx(0.099)
    assert percentile([], 95) == 0.0


async def test_a_run_counts_requests_errors_and_latency_per_route():
    app, seen = target()
    routes = [
        Route("GET", "/fast", 3),
        Route("GET", "/slow", 1),
        Route("GET", "/broken", 1),
        Route("GET", "/missing", 1),
        Route("POST", "/echo", 1, {"a": 1}),
    ]
    auth = {"Authorization": "Bearer t"}
    async with client(app) as c:
        # An app's first request builds its routes, which on a busy runner outlasts the whole run.
        await c.get("/fast", headers=auth)
        report = await run(c, routes, clients=4, seconds=0.5, headers=auth, seed=1)
    s = report.summary()
    r = s["routes"]
    assert report.requests > 20 and set(r) == {x.name for x in routes}
    assert r["GET /fast"]["requests"] > r["GET /slow"]["requests"]  # weight 3 against 1
    assert r["GET /broken"]["errors"] == r["GET /broken"]["requests"] > 0
    assert r["GET /missing"]["errors"] == 0 and r["GET /missing"]["statuses"] == {
        "404": r["GET /missing"]["requests"]
    }
    assert r["POST /echo"]["statuses"] == {"200": r["POST /echo"]["requests"]}
    assert r["GET /slow"]["p50_ms"] >= 20
    assert report.errors == r["GET /broken"]["requests"]
    assert seen["auth"] == {"Bearer t"}


async def test_timeouts_and_refused_connections_are_errors():
    async def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    for handler, status in ((slow, "timeout"), (refused, "connection")):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="http://t"
        ) as c:
            report = await run(c, [Route("GET", "/x")], clients=2, seconds=0.05)
        assert report.error_rate == 1.0 and set(report.routes["GET /x"].statuses) == {status}


async def test_limits_on_clients_and_duration():
    async with httpx.AsyncClient(base_url="http://t") as c:
        for kw in ({"clients": 0, "seconds": 1}, {"clients": 501, "seconds": 1}, {"clients": 1, "seconds": 0},
                   {"clients": 1, "seconds": 3601}):  # fmt: skip
            with pytest.raises(ValueError):
                await run(c, [Route("GET", "/x")], **kw)
        with pytest.raises(ValueError):
            await run(c, [], clients=1, seconds=1)


def test_broken_limits_are_named():
    stats = RouteStats()
    for ms in range(1, 101):
        stats.add(ms / 1000, "200" if ms <= 98 else "500", ms > 98)
    report = Report(1.0, {"GET /x": stats})
    assert report.broken(max_p95_ms=None, max_error_rate=None) == []
    assert report.broken(max_p95_ms=100, max_error_rate=0.05) == []
    assert report.broken(max_p95_ms=50, max_error_rate=0.01) == [
        "p95 95 ms is over 50 ms",
        "error rate 2.00% is over 1.00%",
    ]
    assert Report(1.0, {"GET /x": RouteStats()}).broken(max_p95_ms=None, max_error_rate=None) == [
        "no request finished"
    ]


def test_command_line_exits_one_when_a_limit_breaks(monkeypatch, capsys):
    app, seen = target()
    real = httpx.AsyncClient

    def with_app(**kw):
        kw.pop("limits", None)
        return real(transport=httpx.ASGITransport(app=app), **kw)

    monkeypatch.setattr(loadtest.httpx, "AsyncClient", with_app)
    monkeypatch.setenv("LOADTEST_TOKEN", "tok")
    ok = loadtest.main(["http://t", "--get", "/fast:2", "--post", "/echo", "--body", '{"n": 1}',
                        "--clients", "2", "--seconds", "0.2", "--max-error-rate", "0", "--json"])  # fmt: skip
    out = json.loads(capsys.readouterr().out)
    assert (
        ok == 0
        and set(out["routes"]) == {"GET /fast", "POST /echo"}
        and out["total"]["errors"] == 0
    )
    assert seen["auth"] == {"Bearer tok"}
    bad = loadtest.main(["http://t", "--get", "/broken", "--clients", "1", "--seconds", "0.1",
                         "--max-error-rate", "0.01"])  # fmt: skip
    captured = capsys.readouterr()
    assert bad == 1 and "FAILED: error rate 100.00% is over 1.00%" in captured.err
    assert "GET /broken" in captured.out
    with pytest.raises(SystemExit):
        loadtest.main(["http://t", "--get", "no-slash"])
