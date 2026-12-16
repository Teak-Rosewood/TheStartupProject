import json
import sys
import types

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from tsp.telemetry import (
    TelemetryConfig,
    add_error_reporter,
    clear_error_reporters,
    current_trace_id,
    inject,
    report_error,
    setup,
    span,
)
from tsp.telemetry.errors import sentry_reporter


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    t = setup(TelemetryConfig(tracing="console"), service_name="test", exporter=exporter)
    yield exporter
    t.shutdown()


@pytest.fixture(autouse=True)
def _no_reporters():
    yield
    clear_error_reporters()


def test_config_defaults_to_off():
    c = TelemetryConfig.from_env({})
    assert (c.tracing, c.error_tracker, c.sample_ratio, c.enabled) == ("off", "off", 1.0, False)


def test_config_from_env():
    c = TelemetryConfig.from_env(
        {
            "TSP_TRACING": "OTLP",
            "TSP_TRACE_SAMPLE_RATIO": "0.25",
            "OTEL_SERVICE_NAME": "news-api",
            "TSP_ERROR_TRACKER": "sentry",
            "SENTRY_DSN": "https://key@example.invalid/1",
            "TSP_ENV": "prod",
        }
    )
    assert (c.tracing, c.sample_ratio, c.service_name, c.error_tracker, c.environment) == (
        "otlp",
        0.25,
        "news-api",
        "sentry",
        "prod",
    )
    assert "example.invalid" not in repr(c)  # the DSN is a secret


@pytest.mark.parametrize(
    "env",
    [
        {"TSP_TRACING": "xray"},
        {"TSP_TRACE_SAMPLE_RATIO": "2"},
        {"TSP_TRACE_SAMPLE_RATIO": "lots"},
        {"TSP_ERROR_TRACKER": "rollbar"},
        {"TSP_ERROR_TRACKER": "sentry"},  # no DSN
    ],
)
def test_bad_config_fails_at_start(env):
    with pytest.raises(ValueError):
        TelemetryConfig.from_env(env)


def test_everything_is_a_noop_when_off():
    t = setup(TelemetryConfig())
    assert not t.tracing
    with span("work") as sp:
        sp.set_attribute("a", 1)
        assert not sp.recording and sp.trace_id is None
    assert inject() == {} and current_trace_id() is None
    t.shutdown()


def test_span_is_exported_with_attributes(spans):
    with span("work", attributes={"a": 1}) as sp:
        sp.set_attribute("b", "two")
        assert sp.trace_id == current_trace_id()
    (s,) = spans.get_finished_spans()
    assert (s.name, s.attributes["a"], s.attributes["b"]) == ("work", 1, "two")
    assert s.resource.attributes["service.name"] == "test"


def test_exception_is_recorded_and_reraised(spans):
    with pytest.raises(RuntimeError), span("boom"):
        raise RuntimeError("bad")
    (s,) = spans.get_finished_spans()
    assert s.status.status_code is StatusCode.ERROR
    assert s.events[0].name == "exception"


def test_parent_headers_join_the_callers_trace(spans):
    parent = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    with span("GET /x", kind="server", parent={"traceparent": parent}):
        pass
    (s,) = spans.get_finished_spans()
    assert f"{s.context.trace_id:032x}" == "0af7651916cd43dd8448eb211c80319c"
    assert s.kind is SpanKind.SERVER


def test_link_points_back_without_joining(spans):
    with span("request"):
        saved = inject()
    assert saved["traceparent"].startswith("00-")
    with span("job", kind="consumer", link=saved):
        pass
    request, job = spans.get_finished_spans()
    assert job.context.trace_id != request.context.trace_id
    assert job.links[0].context.span_id == request.context.span_id


def test_setup_twice_shares_one_provider(spans):
    second = setup(TelemetryConfig(tracing="console"), exporter=InMemorySpanExporter())
    second.shutdown()  # the first owner is still running
    with span("still traced") as sp:
        assert sp.recording
    assert len(spans.get_finished_spans()) == 1


def test_sample_ratio_zero_records_nothing():
    exporter = InMemorySpanExporter()
    t = setup(TelemetryConfig(tracing="console", sample_ratio=0.0), exporter=exporter)
    with span("dropped") as sp:
        assert not sp.recording
    t.shutdown()
    assert exporter.get_finished_spans() == ()


def test_report_error_calls_reporters_with_trace_id(spans):
    seen = []
    remove = add_error_reporter(lambda exc, ctx: seen.append((exc, dict(ctx))))
    err = ValueError("x")
    with span("work") as sp:
        trace_id = sp.trace_id
        report_error(err, job_name="send")
    assert trace_id and seen == [(err, {"job_name": "send", "trace_id": trace_id})]
    remove()
    report_error(err)
    assert len(seen) == 1


def test_a_failing_reporter_never_raises(caplog):
    def broken(exc, ctx):
        raise RuntimeError("tracker down")

    seen = []
    add_error_reporter(broken)
    add_error_reporter(lambda exc, ctx: seen.append(exc))
    report_error(ValueError("x"))
    assert len(seen) == 1 and "error reporter" in caplog.text


def test_sentry_reporter_is_registered_and_flushed(monkeypatch):
    calls = []

    class Scope:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def set_tag(self, k, v):
            calls.append(("tag", k, v))

    fake = types.SimpleNamespace(
        init=lambda **kw: calls.append(("init", kw)),
        new_scope=Scope,
        capture_exception=lambda exc: calls.append(("capture", exc)),
        flush=lambda timeout: calls.append(("flush", timeout)),
    )
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)
    t = setup(
        TelemetryConfig(
            error_tracker="sentry",
            error_tracker_dsn="https://k@example.invalid/1",
            environment="dev",
        )
    )
    init = calls[0][1]
    assert (init["dsn"], init["environment"], init["default_integrations"]) == (
        "https://k@example.invalid/1",
        "dev",
        False,
    )
    assert init["include_local_variables"] is False and init["send_default_pii"] is False
    err = KeyError("k")
    report_error(err, request_id="r1")
    assert ("tag", "request_id", "r1") in calls and ("capture", err) in calls
    t.shutdown()
    assert calls[-1] == ("flush", 2)
    report_error(err)  # removed on shutdown
    assert calls.count(("capture", err)) == 1


def test_sentry_3_gets_its_privacy_options_under_data_collection(monkeypatch):
    seen = {}
    fake = types.SimpleNamespace(VERSION="3.1.0", init=lambda **kw: seen.update(kw))
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)
    sentry_reporter("https://k@example.invalid/1")
    assert seen["data_collection"] == {
        "stack_frame_variables": False,
        "user_info": False,
        "http_bodies": [],
    }
    assert "include_local_variables" not in seen


def test_sentry_events_carry_no_local_variables(monkeypatch):
    """With the real SDK: the stack goes out, the values of local variables do not."""
    sentry_sdk = pytest.importorskip("sentry_sdk")
    from sentry_sdk.transport import Transport

    events = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            events.extend(i.payload.json for i in envelope.items if i.type == "event")

    real_init = sentry_sdk.init
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: real_init(transport=Capture, **kw))
    report, flush = sentry_reporter("https://k@example.invalid/1", environment="test")

    def leaky():
        api_key = "sk-" + "do-not-send".upper()  # noqa: F841 (built so the source never holds it)
        raise RuntimeError("boom")

    try:
        try:
            leaky()
        except RuntimeError as e:
            report(e, {"request_id": "r1"})
        flush()
    finally:
        sentry_sdk.get_client().close()
        real_init()  # no DSN: back to the no-op client
    assert len(events) == 1
    frames = events[0]["exception"]["values"][0]["stacktrace"]["frames"]
    assert any(f["function"] == "leaky" for f in frames)
    assert all("vars" not in f for f in frames)
    assert "sk-DO-NOT-SEND" not in json.dumps(events)
    assert events[0]["tags"]["request_id"] == "r1"
