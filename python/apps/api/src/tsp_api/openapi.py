"""Export the sample API's OpenAPI schema, the source of the generated TypeScript client.

The schema is built with every optional router switched on (payments, AI, paywall, the public CMS
routes), using placeholder settings that touch no network or database, so the client knows every
route a product can enable. The process environment is ignored, so the output is the same on every
machine. The render worker's routes are left out: they are an internal channel guarded by their own
token, not something a browser calls.

    uv run python -m tsp_api.openapi --out ../js/packages/api-client/openapi.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from fastapi.openapi.utils import get_openapi
from fastapi.routing import RouteContext, iter_route_contexts
from starlette.routing import BaseRoute

# Placeholders only: they turn routers on and are never used to call anything.
SCHEMA_ENV: dict[str, str] = {
    "TSP_ENV": "dev",
    "TSP_API_PREFIX": "/api",
    "TSP_JOBS_INLINE": "0",
    "RAZORPAY_KEY_ID": "schema",
    "RAZORPAY_KEY_SECRET": "schema",
    "RAZORPAY_WEBHOOK_SECRET": "schema",
    "STRIPE_SECRET_KEY": "schema",
    "STRIPE_WEBHOOK_SECRET": "schema",
    "OPENAI_KEY": "schema",
    "PAYWALL_SECRET": "schema-paywall-secret",
    "CMS_PUBLIC_ORG": "schema-org",
}

INTERNAL_PREFIXES = ("/api/internal/",)

DEFAULT_OUT = (
    Path(__file__).resolve().parents[5] / "js" / "packages" / "api-client" / "openapi.json"
)


def build_schema() -> dict[str, Any]:
    """The schema of the app as ``build_app`` wires it with ``SCHEMA_ENV``."""
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TMPDIR")}
    with mock.patch.dict(os.environ, {**keep, **SCHEMA_ENV}, clear=True):
        from .main import build_app

        app = build_app()
        schema = get_openapi(
            title="TheStartupProject sample API",
            version=_version(),
            description="Generated from python/apps/api by tsp_api.openapi. Do not edit by hand.",
            routes=served_routes(app.routes),
        )
    schema = json.loads(json.dumps(schema))  # plain JSON types only
    schema["paths"] = {
        path: ops for path, ops in schema["paths"].items() if not path.startswith(INTERNAL_PREFIXES)
    }
    return schema


def served_routes(routes: Sequence[BaseRoute]) -> list[RouteContext]:
    """Every route, minus the ones an earlier route already answers.

    Starlette serves the first match, while FastAPI's schema keeps the last one, so a shadowed
    route (a demo route behind a module's route at the same path, for example) would otherwise
    describe a response the API never sends.
    """
    seen: set[tuple[str, str]] = set()
    out: list[RouteContext] = []
    for ctx in iter_route_contexts(routes):
        keys = {(ctx.path or "", m) for m in (ctx.methods or ())}
        if keys and keys <= seen:
            continue
        if keys & seen:
            raise ValueError(f"{ctx.path}: some but not all methods are shadowed: {keys & seen}")
        seen |= keys
        out.append(ctx)
    return out


def _version() -> str:
    from importlib.metadata import version

    return version("tsp-api-app")


def render(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="file to write")
    parser.add_argument(
        "--check", action="store_true", help="fail if the file differs instead of writing it"
    )
    args = parser.parse_args(argv)
    text = render(build_schema())
    if args.check:
        current = args.out.read_text() if args.out.exists() else ""
        if current != text:
            print(
                f"{args.out} is out of date; run `make api-client` and commit the result",
                file=sys.stderr,
            )
            return 1
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
