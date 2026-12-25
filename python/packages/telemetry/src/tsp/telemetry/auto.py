"""Client spans for SQL statements and outgoing HTTP requests, added by ``setup()``.

Both hook in process-wide (SQLAlchemy engine events, ``httpx`` client ``send``), so the code that
makes the call needs no change. They record what helps find slow or failing calls and nothing
that tends to hold secrets or personal data: SQL text but never its bound parameters, and a URL
without its query string (a request sent with the ``tsp_hide_url_path`` extension, such as a
webhook whose path is its secret, records no path either). No trace headers are added to outgoing requests, since most of them go
to third parties.

``install()`` is reference-counted like the tracer provider: every ``setup()`` that turns tracing
on adds a user, and the hooks come off when the last one shuts down.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from . import tracing

log = logging.getLogger("tsp.telemetry")

_lock = threading.Lock()
_users = 0
_undo: list[Callable[[], None]] = []

# Long statements (bulk inserts, generated SQL) are cut; the start says which query it was.
MAX_STATEMENT = 2000
_SPAN_ATTR = "_tsp_span"


def install() -> Callable[[], None]:
    """Add the hooks (once per process) and return the matching ``uninstall``."""
    global _users
    with _lock:
        if _users == 0:
            for hook in (_install_sqlalchemy, _install_httpx):
                try:
                    undo = hook()
                except Exception:
                    log.warning("could not add automatic spans", exc_info=True)
                    continue
                if undo is not None:
                    _undo.append(undo)
        _users += 1
    done = False

    def uninstall() -> None:
        global _users
        nonlocal done
        with _lock:
            if done:
                return
            done = True
            _users -= 1
            if _users == 0:
                while _undo:
                    _undo.pop()()

    return uninstall


def installed() -> bool:
    return _users > 0


# --- SQL -----------------------------------------------------------------------------------------


def _operation(statement: str) -> str:
    words = statement.lstrip().split(None, 1)
    return words[0].upper() if words else "SQL"


def _install_sqlalchemy() -> Callable[[], None] | None:
    try:
        from sqlalchemy import event
        from sqlalchemy.engine import Engine
    except ImportError:
        return None
    from opentelemetry.trace import SpanKind, Status, StatusCode

    def before(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
    ) -> None:
        if context is None:
            return
        op = _operation(statement)
        database = conn.engine.url.database or ""
        attrs: dict[str, str | bool] = {
            "db.system.name": conn.dialect.name,
            "db.operation.name": op,
            "db.query.text": statement[:MAX_STATEMENT],
        }
        if database:
            attrs["db.namespace"] = database
        if executemany:
            attrs["db.operation.batch"] = True
        span = tracing._tracer("tsp.db").start_span(
            f"{op} {database}".strip(), kind=SpanKind.CLIENT, attributes=attrs
        )
        setattr(context, _SPAN_ATTR, span)

    def after(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
    ) -> None:
        span = getattr(context, _SPAN_ATTR, None)
        if span is not None:
            setattr(context, _SPAN_ATTR, None)
            if cursor is not None and getattr(cursor, "rowcount", -1) >= 0:
                span.set_attribute("db.response.returned_rows", cursor.rowcount)
            span.end()

    def failed(exc_context: Any) -> None:
        context = exc_context.execution_context
        span = getattr(context, _SPAN_ATTR, None) if context is not None else None
        if span is not None:
            setattr(context, _SPAN_ATTR, None)
            exc = exc_context.original_exception
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            span.end()

    hooks = (("before_cursor_execute", before), ("after_cursor_execute", after),
             ("handle_error", failed))  # fmt: skip
    for name, fn in hooks:
        event.listen(Engine, name, fn)

    def undo() -> None:
        for name, fn in hooks:
            event.remove(Engine, name, fn)

    return undo


# --- HTTP ----------------------------------------------------------------------------------------


def _attributes(request: Any) -> dict[str, str | int]:
    url = request.url
    port = url.port
    path = "" if request.extensions.get("tsp_hide_url_path") else url.path
    attrs: dict[str, str | int] = {
        "http.request.method": request.method,
        "server.address": url.host,
        # Scheme, host and path only: a query string can carry keys or personal data.
        "url.full": f"{url.scheme}://{url.netloc.decode('ascii', 'replace')}{path}",
    }
    if port is not None:
        attrs["server.port"] = port
    return attrs


def _name(request: Any) -> str:
    return f"{request.method} {request.url.host}"


def _finish(sp: tracing.Span, response: Any) -> None:
    sp.set_attribute("http.response.status_code", response.status_code)
    if response.status_code >= 500:
        sp.set_error(f"HTTP {response.status_code}")


def _install_httpx() -> Callable[[], None] | None:
    try:
        import httpx
    except ImportError:
        return None
    sync_send = httpx.Client.send
    async_send = httpx.AsyncClient.send

    def send(self: httpx.Client, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        with tracing.span(
            _name(request), kind="client", attributes=_attributes(request), tracer="tsp.http"
        ) as sp:
            response = sync_send(self, request, **kwargs)
            _finish(sp, response)
            return response

    async def asend(
        self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any
    ) -> httpx.Response:
        with tracing.span(
            _name(request), kind="client", attributes=_attributes(request), tracer="tsp.http"
        ) as sp:
            response = await async_send(self, request, **kwargs)
            _finish(sp, response)
            return response

    httpx.Client.send = send  # type: ignore[method-assign]
    httpx.AsyncClient.send = asend  # type: ignore[method-assign]

    def undo() -> None:
        httpx.Client.send = sync_send  # type: ignore[method-assign]
        httpx.AsyncClient.send = async_send  # type: ignore[method-assign]

    return undo
