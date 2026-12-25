"""Lint docs/modules/*.md against the layout in docs/templates/module-page.md.

A module page must: start with a `# ` title; have a paragraph of text between the title and its first
`## ` heading and a title or introduction that names a `tsp.` module; have at least one `## ` section; and be linked from
docs/README.md and the repository README.

Usage: python3 scripts/check_module_pages.py"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def problems(root: Path = ROOT) -> list[str]:
    out: list[str] = []
    readmes = (root / "docs/README.md").read_text() + (root / "README.md").read_text()
    for page in sorted((root / "docs/modules").glob("*.md")):
        name = f"docs/modules/{page.name}"
        lines = page.read_text().splitlines()
        if not lines or not lines[0].startswith("# "):
            out.append(f"{name}: the first line must be a `# ` title")
            continue
        first = next((i for i, ln in enumerate(lines) if ln.startswith("## ")), None)
        if first is None:
            out.append(f"{name}: needs at least one `## ` section")
            first = len(lines)
        intro = "\n".join(lines[1:first]).strip()
        if not intro:
            out.append(f"{name}: needs an introduction between the title and the first `## ` heading")
        elif not re.search(r"`tsp[.\-_]", lines[0] + "\n" + intro):
            out.append(f"{name}: the title or introduction should name the module, for example `tsp.cms`")
        if f"modules/{page.name}" not in readmes:
            out.append(f"{name}: link it from docs/README.md or README.md")
    return out


if __name__ == "__main__":
    found = problems()
    print("\n".join(found) if found else "ok: every docs/modules page follows the template layout")
    sys.exit(1 if found else 0)
