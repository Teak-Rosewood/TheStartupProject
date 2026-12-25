from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from tsp.auth import CognitoVerifier
from tsp.cache import cache_from_url
from tsp.db import Database, role_problems
from tsp.nosql import Table
from tsp.telemetry import report_error, setup, span

from .body import BodyLimitMiddleware
from .proxy import TrustedProxyMiddleware
from .settings import Settings

log = logging.getLogger("tsp.server")

_TRACE_HEADERS = ("traceparent", "tracestate")


class Health(BaseModel):
    status: str


class Readiness(BaseModel):
    status: str = Field(description="ok, or degraded when a dependency did not answer")
    checks: dict[str, str] = Field(description="ok or fail for each configured dependency")


def _error(status: int, kind: str, message: str, request_id: str | None = None) -> JSONResponse:
    body: dict = {"error": {"type": kind, "message": message}}
    if request_id:
        body["error"]["request_id"] = request_id
    return JSONResponse(body, status_code=status)


async def warn_if_rls_bypassed(db: Database) -> list[str]:
    """Log a warning when the app's database role skips row-level security (a superuser or
    ``BYPASSRLS``), which would leave every tenant table's policies unenforced. Never raises."""
    try:
        async with db.engine.connect() as conn:
            problems = await role_problems(conn)
    except Exception:  # the database may not be up yet; requests will say so
        return []
    if problems:
        log.warning(
            "database role %s, so row-level security is not enforced; connect as the app role "
            "(DB_USER) and migrate as the owner (DB_MIGRATE_USER)",
            " and ".join(problems),
        )
    return problems


def create_app(
    settings: Settings,
    *,
    background: Sequence[Callable[[FastAPI], AbstractAsyncContextManager[None]]] = (),
) -> FastAPI:
    """Build the app. Include your own routers with ``app.include_router(r, prefix=settings.api_prefix)``.

    ``background`` items are async context managers entered after the database, cache and clients
    exist and exited (in reverse order) before they close; use them for in-process workers.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Off unless TSP_TRACING / TSP_ERROR_TRACKER say otherwise (docs/aws/08-observability.md).
        telemetry = setup(settings.telemetry, service_name="tsp-api")
        app.state.db = Database(settings.database_url) if settings.database_url else None
        if app.state.db and settings.env != "dev":
            await warn_if_rls_bypassed(app.state.db)
        app.state.cache = cache_from_url(settings.cache_url)
        app.state.table = (
            Table(
                settings.dynamodb_table,
                region=settings.aws_region,
                endpoint_url=settings.dynamodb_endpoint,
            )
            if settings.dynamodb_table
            else None
        )
        app.state.verifier = (
            CognitoVerifier(settings.auth_issuer, settings.auth_client_ids)
            if settings.auth_issuer and settings.auth_client_ids
            else None
        )
        try:
            async with AsyncExitStack() as stack:
                for factory in background:
                    await stack.enter_async_context(factory(app))
                yield
        finally:
            if app.state.db:
                await app.state.db.dispose()
            await app.state.cache.close()
            if app.state.verifier:
                await app.state.verifier.close()
            telemetry.shutdown()

    app = FastAPI(
        title="tsp api", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    health_path = f"{settings.api_prefix}/health"

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["*"],
            allow_headers=["*"],
            allow_credentials=False,
        )

    # Inside the edge middleware (added before it), so the route reads the body through the cap
    # and a body that passes it is answered by the app's own 413 handler.
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)

    @app.middleware("http")
    async def edge(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        start = time.perf_counter()
        trace_headers = {k: v for k in _TRACE_HEADERS if (v := request.headers.get(k))}
        # Query strings and bodies stay out of spans: they can carry tokens and personal data.
        with span(
            request.method,
            kind="server",
            parent=trace_headers,
            attributes={
                "http.request.method": request.method,
                "url.path": request.url.path,
                "tsp.request_id": request_id,
            },
            tracer="tsp.server",
        ) as sp:
            expected = settings.origin_verify
            if expected and request.url.path != health_path:
                sent = request.headers.get("x-origin-verify", "")
                if not hmac.compare_digest(sent.encode(), expected.encode()):
                    sp.set_attribute("http.response.status_code", 403)
                    return _error(
                        403, "forbidden", "request did not come through the edge", request_id
                    )
            try:
                response = await call_next(request)
            except Exception as exc:
                # Reported here, inside the request's span, so the error carries its trace id.
                request.state.error_reported = True
                report_error(
                    exc, request_id=request_id, method=request.method, path=request.url.path
                )
                raise
            route = request.scope.get("route")
            if route is not None and getattr(route, "path", None):
                sp.set_name(f"{request.method} {route.path}")
                sp.set_attribute("http.route", route.path)
            sp.set_attribute("http.response.status_code", response.status_code)
            if response.status_code >= 500:
                sp.set_error()
            response.headers["x-request-id"] = request_id
            fields: dict[str, object] = {
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": round((time.perf_counter() - start) * 1000, 1),
                "request_id": request_id,
            }
            if sp.trace_id:
                fields["trace_id"] = sp.trace_id
            log.info("request", extra={"fields": fields})
            return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict):  # structured errors: {"type": ..., "message": ..., **extra}
            extra = {k: v for k, v in detail.items() if k not in ("type", "message")}
            resp = _error(
                exc.status_code,
                str(detail.get("type", "http_error")),
                str(detail.get("message", "")),
            )
            if extra:
                resp_body = json.loads(resp.body)
                resp_body["error"].update(extra)
                resp = JSONResponse(resp_body, status_code=exc.status_code)
        else:
            resp = _error(exc.status_code, "http_error", str(detail))
        resp.headers.update(exc.headers or {})
        return resp

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error(
            422,
            "invalid_request",
            "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()),
        )

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        log.exception("unhandled error", extra={"fields": {"request_id": request_id}})
        if not getattr(request.state, "error_reported", False):
            report_error(exc, method=request.method, path=request.url.path)
        resp = _error(500, "internal_error", "internal server error", request_id)
        if request_id:
            resp.headers["x-request-id"] = request_id
        return resp

    router = APIRouter()

    @router.get("/health")
    async def health() -> Health:
        """Liveness: the process is up. Used by the container health check; touches no dependency."""
        return Health(status="ok")

    @router.get(
        "/ready",
        response_model=None,
        responses={
            200: {"model": Readiness},
            503: {"model": Readiness, "description": "A dependency did not answer"},
        },
    )
    async def ready(request: Request) -> JSONResponse:
        """Readiness: every configured dependency answers."""
        st = request.app.state
        checks: dict[str, Awaitable[object]] = {}
        if st.db:
            checks["db"] = st.db.ping()
        checks["cache"] = st.cache.ping()
        if st.table:
            checks["nosql"] = st.table.ping()
        results = await asyncio.gather(
            *(asyncio.wait_for(c, 3) for c in checks.values()), return_exceptions=True
        )
        status = {k: ("ok" if r is True else "fail") for k, r in zip(checks, results, strict=True)}
        ok = all(v == "ok" for v in status.values())
        body = Readiness(status="ok" if ok else "degraded", checks=status)
        return JSONResponse(body.model_dump(), status_code=200 if ok else 503)

    app.include_router(router, prefix=settings.api_prefix)
    # Added last, so it runs first: everything after it sees the viewer's real address.
    app.add_middleware(TrustedProxyMiddleware, hops=settings.trusted_proxy_hops)
    return app
