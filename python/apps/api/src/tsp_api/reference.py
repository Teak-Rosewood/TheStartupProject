"""Write the sample API's reference page (``docs/api/reference.md``) from its OpenAPI schema.

The page is generated from the committed ``js/packages/api-client/openapi.json``, the same file the
TypeScript client comes from, so the two never disagree. ``make api-client`` writes both and
``make api-client-check`` fails when either is out of date.

    uv run python -m tsp_api.reference --out ../docs/api/reference.md

A product built on the kit can point ``--schema`` at its own exported schema to get the same page
for its own API.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[5]
DEFAULT_SCHEMA = ROOT / "js" / "packages" / "api-client" / "openapi.json"
DEFAULT_OUT = ROOT / "docs" / "api" / "reference.md"
METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
REF = "#/components/schemas/"

INTRO = """\
Every route the sample API (`python/apps/api`) can serve, with every optional router switched on.
Generated from [`openapi.json`](../../js/packages/api-client/openapi.json) by
`python -m tsp_api.reference`; do not edit by hand. Run `make api-client` after changing a route.

- **Base path**: every route starts with `TSP_API_PREFIX` (`/api` by default).
- **Signing in**: routes for a person take `Authorization: Bearer <ID token>` from the sign-in
  provider. Routes for a customer's server (the AI gateway under `/api/v1`) take an organization
  API key, as `Authorization: Bearer <key>` or `X-Api-Key: <key>`
  ([accounts](../modules/accounts-admin.md)). Routes under `/api/public` need neither.
- **Organization**: routes under `/api/orgs/{org_id}` act for the organization in the path. Routes
  under `/api/cms` and `/api/engage/staff` act for the caller's organization, named in the
  `X-Org-Id` header when they belong to several.
- **Errors**: an error answers `{"error": {"type": ..., "message": ...}}`, and every answer carries
  an `X-Request-Id` header to quote when reporting a problem. A request that fails validation
  answers 422.
- **Optional routes**: payments, the AI gateway, the paywall and the public story routes only exist
  when their settings are present ([settings](../settings.md)).
"""


def slug(text: str) -> str:
    """The anchor GitHub gives a heading with this text."""
    text = re.sub(r"[^\w\- ]", "", text.strip().lower())
    return text.replace(" ", "-")


def ref_name(ref: str) -> str:
    return ref.removeprefix(REF)


def link(name: str) -> str:
    return f"[{name}](#{slug(name)})"


def type_of(s: dict[str, Any]) -> str:
    """A short Markdown description of a JSON schema's type, with links to named schemas."""
    if not s:
        return "any"
    if "$ref" in s:
        return link(ref_name(s["$ref"]))
    for key in ("anyOf", "oneOf"):
        if key in s:
            parts = [type_of(p) for p in s[key]]
            # "null" last reads better: "string or null"
            parts = [p for p in parts if p != "null"] + [p for p in parts if p == "null"]
            return " or ".join(dict.fromkeys(parts))
    if "allOf" in s:
        return " and ".join(type_of(p) for p in s["allOf"])
    if "const" in s:
        return f"`{json.dumps(s['const'])}`"
    if "enum" in s:
        return "one of " + ", ".join(f"`{json.dumps(v)}`" for v in s["enum"])
    t = s.get("type")
    if isinstance(t, list):
        return " or ".join(type_of({**s, "type": one}) for one in t)
    if t == "array":
        items = s.get("items")
        return f"array of {type_of(items)}" if items else "array"
    if t == "object" or "properties" in s or "additionalProperties" in s:
        extra = s.get("additionalProperties")
        if isinstance(extra, dict) and extra:
            return f"object of {type_of(extra)}"
        return "object"
    if t is None:
        return "any"
    fmt = s.get("format")
    return f"{t} ({fmt})" if fmt else str(t)


def notes(s: dict[str, Any]) -> str:
    """Description, default and limits of a field or parameter, for a table cell."""
    out: list[str] = []
    if s.get("description"):
        out.append(cell(s["description"]))
    limits = {
        "minLength": "at least {} characters",
        "maxLength": "at most {} characters",
        "minimum": "at least {}",
        "maximum": "at most {}",
        "exclusiveMinimum": "more than {}",
        "exclusiveMaximum": "less than {}",
        "minItems": "at least {} items",
        "maxItems": "at most {} items",
    }
    # Limits sit on the non-null branch of an optional field.
    branches = [s] + [b for b in s.get("anyOf", []) if isinstance(b, dict)]
    for branch in branches:
        for key, text in limits.items():
            if key in branch:
                out.append(text.format(branch[key]))
        if "pattern" in branch:
            out.append(f"matches `{cell(branch['pattern'])}`")
    if "default" in s and s["default"] is not None:
        out.append(f"default `{cell(json.dumps(s['default']))}`")
    return "; ".join(out)


def cell(text: str) -> str:
    """Text safe inside a Markdown table cell."""
    return " ".join(str(text).split()).replace("|", "\\|")


def body_type(content: dict[str, Any]) -> str:
    parts = []
    for media, spec in sorted(content.items()):
        schema = spec.get("schema") or {}
        parts.append(f"`{media}`: {type_of(schema)}" if schema else f"`{media}`")
    return "; ".join(parts)


def area(path: str) -> str:
    """The section a path belongs in: its first two segments, like ``/api/orgs``."""
    segments = [p for p in path.split("/") if p]
    return "/" + "/".join(segments[:2])


def operation(path: str, method: str, op: dict[str, Any]) -> list[str]:
    lines = [f"### {method.upper()} {path}", ""]
    summary = op.get("summary")
    if summary:
        lines += [f"**{summary}**", ""]
    if op.get("description"):
        lines += [op["description"].strip(), ""]
    params = op.get("parameters") or []
    if params:
        lines += ["| Parameter | In | Type | Required | Notes |", "|---|---|---|---|---|"]
        for p in params:
            schema = p.get("schema") or {}
            note = notes(
                {**schema, "description": p.get("description") or schema.get("description")}
            )
            lines.append(
                f"| `{p['name']}` | {p['in']} | {cell(type_of(schema))} |"
                f" {'yes' if p.get('required') else 'no'} | {note} |"
            )
        lines.append("")
    body = op.get("requestBody")
    if body:
        required = "required" if body.get("required") else "optional"
        lines += [f"Request body ({required}): {body_type(body.get('content') or {})}", ""]
    responses = op.get("responses") or {}
    if responses:
        lines += ["| Status | Meaning | Body |", "|---|---|---|"]
        for status in sorted(responses):
            r = responses[status]
            lines.append(
                f"| {status} | {cell(r.get('description', ''))} |"
                f" {cell(body_type(r.get('content') or {})) or '(none)'} |"
            )
        lines.append("")
    return lines


def schema_section(name: str, s: dict[str, Any]) -> list[str]:
    lines = [f"### {name}", ""]
    if s.get("description"):
        lines += [s["description"].strip(), ""]
    props: dict[str, Any] = s.get("properties") or {}
    if not props:
        lines += [type_of({k: v for k, v in s.items() if k != "title"}), ""]
        return lines
    required = set(s.get("required") or [])
    lines += ["| Field | Type | Required | Notes |", "|---|---|---|---|"]
    for field, fs in props.items():
        lines.append(
            f"| `{field}` | {cell(type_of(fs))} | {'yes' if field in required else 'no'} |"
            f" {notes(fs)} |"
        )
    extra = s.get("additionalProperties")
    if isinstance(extra, dict) and extra:
        lines.append(f"| (any other key) | {cell(type_of(extra))} | no | |")
    lines.append("")
    return lines


def render(schema: dict[str, Any]) -> str:
    info = schema.get("info") or {}
    by_area: dict[str, list[tuple[str, str, dict[str, Any]]]] = defaultdict(list)
    for path in sorted(schema.get("paths") or {}):
        ops = schema["paths"][path]
        for method in METHODS:
            if method in ops:
                by_area[area(path)].append((path, method, ops[method]))
    schemas: dict[str, Any] = (schema.get("components") or {}).get("schemas") or {}
    count = sum(len(v) for v in by_area.values())

    lines = [
        "# API reference",
        "",
        f"{info.get('title', 'API')} {info.get('version', '')}: {count} routes,"
        f" {len(schemas)} schemas.",
        "",
        INTRO,
        "## Contents",
        "",
    ]
    for name in sorted(by_area):
        lines.append(f"- [{name}](#{slug(name)}) ({len(by_area[name])})")
    lines += ["- [Schemas](#schemas)", ""]
    for name in sorted(by_area):
        lines += [f"## {name}", ""]
        for path, method, _op in by_area[name]:
            lines.append(f"- [{method.upper()} {path}](#{slug(f'{method.upper()} {path}')})")
        lines.append("")
        for path, method, op in by_area[name]:
            lines += operation(path, method, op)
    lines += ["## Schemas", ""]
    for name in sorted(schemas):
        lines += schema_section(name, schemas[name])
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA, help="OpenAPI JSON to read")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Markdown file to write")
    parser.add_argument(
        "--check", action="store_true", help="fail if the file differs instead of writing it"
    )
    args = parser.parse_args(argv)
    text = render(json.loads(args.schema.read_text()))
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
