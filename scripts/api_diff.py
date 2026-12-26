"""List the routes added, removed and changed between two OpenAPI schema files.

Usage: python3 scripts/api_diff.py <old> [<new>]

`<old>` and `<new>` are schema files, or a git ref (a tag or commit), which is read from
js/packages/api-client/openapi.json at that ref. `<new>` defaults to the file in the working tree.
A route counts as changed when its parameters, request body or the status codes and bodies of its
answers differ; the text of its summary and description does not count.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "js/packages/api-client/openapi.json"
METHODS = {"get", "put", "post", "delete", "patch", "head", "options"}
IGNORED = {"summary", "description", "operationId", "tags"}


def load(spec: str) -> dict[str, Any]:
    path = Path(spec)
    if path.is_file():
        return json.loads(path.read_text())
    out = subprocess.run(
        ["git", "show", f"{spec}:{SCHEMA}"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout
    return json.loads(out)


def operations(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    ops: dict[str, dict[str, Any]] = {}
    for path, item in schema.get("paths", {}).items():
        for method, op in item.items():
            if method in METHODS:
                ops[f"{method.upper()} {path}"] = {k: v for k, v in op.items() if k not in IGNORED}
    return ops


def diff(old: dict[str, Any], new: dict[str, Any]) -> dict[str, list[str]]:
    a, b = operations(old), operations(new)
    changed = []
    for key in sorted(a.keys() & b.keys()):
        if a[key] != b[key]:
            parts = sorted(k for k in a[key].keys() | b[key].keys() if a[key].get(k) != b[key].get(k))
            changed.append(f"{key} ({', '.join(parts)})")
    return {
        "added": sorted(b.keys() - a.keys()),
        "removed": sorted(a.keys() - b.keys()),
        "changed": changed,
    }


def render(result: dict[str, list[str]]) -> str:
    lines: list[str] = []
    for name in ("added", "removed", "changed"):
        lines += [f"### Routes {name} ({len(result[name])})", ""]
        lines += [f"- `{r}`" for r in result[name]] or ["- none"]
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    new = load(sys.argv[2]) if len(sys.argv) > 2 else json.loads((ROOT / SCHEMA).read_text())
    print(render(diff(load(sys.argv[1]), new)), end="")
