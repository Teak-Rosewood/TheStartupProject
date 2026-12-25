"""Fail when the sample apps or the packages read an environment variable that docs/settings.md does not list, or
when the page lists one that nothing reads any more.
Usage: python docs/check_settings.py"""

import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
SOURCES = [
    root / "python/apps/api/src",
    root / "python/apps/worker/src",
    root / "python/packages/server/src/tsp/server",
    *sorted((root / "python/packages").glob("*/src")),  # the packages' own commands
]
# A read: os.environ.get("X"), os.getenv("X"), environ["X"], env.get("X"), env["X"], e.get("X"), e["X"].
READ = re.compile(
    r"""(?:environ\.get|getenv|environ\[|\benv\.get|\benv\[|\be\.get|\be\[)\(?\s*["']([A-Z][A-Z0-9_]{2,})["']"""
)
# Names the code builds at run time, so they never appear whole in the source.
IGNORED = {"USER"}  # the login name, not a setting
BUILT = {"DB_USER", "DB_PASSWORD", "DB_MIGRATE_USER", "DB_MIGRATE_PASSWORD"}

page = (root / "docs/settings.md").read_text()
listed = {
    name
    for row in page.splitlines()
    if row.startswith("| `")
    for name in re.findall(r"`([A-Z][A-Z0-9_]{2,})`", row.split("|")[1])
}
code = "\n".join(p.read_text() for src in SOURCES for p in sorted(src.rglob("*.py")))
read = set(READ.findall(code)) - IGNORED

failed = False
for name in sorted(read - listed):
    print(f"MISSING {name}: the code reads it; add it to docs/settings.md")
    failed = True
for name in sorted(listed - read - BUILT):
    if name not in code:
        print(f"STALE {name}: docs/settings.md lists it but nothing reads it")
        failed = True
if failed:
    sys.exit(1)
print(f"ok: docs/settings.md lists all {len(read)} environment variables the apps and packages read")
