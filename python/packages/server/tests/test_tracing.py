import json
import logging

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from tsp.server import Settings, create_app
from tsp.server.logging import JsonFormatter, configure_logging
from tsp.telemetry import (
    TelemetryConfig,
    add_error_reporter,
    clear_error_reporters,
    current_trace_id,
    inject,
    setup,
)

ON = TelemetryConfig(tracing="console")


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    t = setup(ON, exporter=exporter)  # the app's own setup() shares this provider
    yield exporter
    t.shutdown()
    clear_error_reporters()


def test_settings_read_telemetry_from_env():
    s = Settings.from_env({"TSP_TRACING": "otlp", "TSP_TRACE_SAMPLE_RATIO": "0.1"})
    assert (s.telemetry.tracing, s.telemetry.sample_ratio) == ("otlp", 0.1)
    assert Settings.from_env({}).telemetry.tracing == "off"


def test_tracing_off_by_default_exports_nothing():
    exporter = InMemorySpanExporter()
    app = create_app(Settings())
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
    assert exporter.get_finished_spans() == ()


def test_request_span_uses_the_route_template_and_joins_the_callers_trace(spans):
    app = create_app(Settings(telemetry=ON))

    @app.get("/api/items/{item_id}")
    async def item(item_id: int):
        return {"trace_id": current_trace_id(), "headers": inject()}

    parent = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    with TestClient(app) as c:
        body = c.get(
            "/api/items/7?token=secret", headers={"traceparent": parent, "x-request-id": "r1"}
        ).json()
    (s,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER]
    assert s.name == "GET /api/items/{item_id}"
    assert s.attributes["http.route"] == "/api/items/{item_id}"
    assert s.attributes["http.response.status_code"] == 200
    assert s.attributes["tsp.request_id"] == "r1"
    assert f"{s.context.trace_id:032x}" == "0af7651916cd43dd8448eb211c80319c"
    assert "secret" not in json.dumps(dict(s.attributes))  # no query strings in spans
    # Inside the handler the trace is visible, so enqueued jobs and errors can carry it.
    assert body["trace_id"] == "0af7651916cd43dd8448eb211c80319c"
    assert body["headers"]["traceparent"].startswith("00-0af7651916cd43dd8448eb211c80319c-")


def test_unhandled_error_is_reported_once_with_its_trace(spans):
    seen = []
    add_error_reporter(lambda exc, ctx: seen.append((exc, dict(ctx))))
    app = create_app(Settings(telemetry=ON))

    @app.get("/api/boom")
    async def boom():
        raise RuntimeError("bad")

    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/api/boom", headers={"x-request-id": "r2"})
    assert r.status_code == 500
    ((exc, ctx),) = seen
    assert isinstance(exc, RuntimeError)
    assert (ctx["request_id"], ctx["path"], ctx["method"]) == ("r2", "/api/boom", "GET")
    (s,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER]
    assert ctx["trace_id"] == f"{s.context.trace_id:032x}"
    assert s.status.status_code is StatusCode.ERROR


def test_http_errors_are_not_reported(spans):
    seen = []
    add_error_reporter(lambda exc, ctx: seen.append(exc))
    with TestClient(create_app(Settings(telemetry=ON))) as c:
        assert c.get("/api/nope").status_code == 404
    assert seen == []
    (s,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER]
    assert s.status.status_code is not StatusCode.ERROR


def test_rejected_origin_is_traced_as_403(spans):
    with TestClient(create_app(Settings(origin_verify="s" * 32, telemetry=ON))) as c:
        assert c.get("/api/ready").status_code == 403
    (s,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER]
    assert s.attributes["http.response.status_code"] == 403


def test_request_log_line_carries_the_trace_id(spans, caplog):
    caplog.set_level(logging.INFO, logger="tsp.server")
    with TestClient(create_app(Settings(telemetry=ON))) as c:
        c.get("/api/health")
    (record,) = [r for r in caplog.records if r.getMessage() == "request"]
    line = json.loads(JsonFormatter().format(record))
    (s,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER]
    assert line["trace_id"] == f"{s.context.trace_id:032x}"


def test_queries_inside_a_request_are_child_spans(spans):
    import sqlalchemy as sa

    app = create_app(Settings(telemetry=ON))
    engine = sa.create_engine("sqlite://")

    @app.get("/api/count")
    def count():
        with engine.connect() as conn:
            return {"n": conn.execute(sa.text("select 1")).scalar()}

    with TestClient(app) as c:
        assert c.get("/api/count").json() == {"n": 1}
    (server,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER]
    (query,) = [s for s in spans.get_finished_spans() if s.name == "SELECT"]
    assert query.context.trace_id == server.context.trace_id
    assert query.attributes["db.query.text"] == "select 1"


def test_request_urls_are_not_logged():
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    httpx_log = logging.getLogger("httpx")
    before = httpx_log.level
    try:
        configure_logging()
        assert not httpx_log.isEnabledFor(logging.INFO)  # a URL can be a secret
        assert httpx_log.isEnabledFor(logging.WARNING)
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        httpx_log.setLevel(before)
