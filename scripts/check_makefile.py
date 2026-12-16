"""Fail if a Makefile recipe line changes into python/ twice.

``PY = cd python && uv run``, so a recipe line runs from inside ``python/`` once it has used
``$(PY)`` or ``cd python``. Using either again on the same line looks for ``python/python`` and
fails. Write ``$(PY) a && uv run b`` instead, and paths after it relative to ``python/``.

Usage: python3 scripts/check_makefile.py [Makefile]
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENTER = re.compile(r"\$\(PY\)|\bcd python\b")


def problems(text: str) -> list[str]:
    out, lines = [], text.splitlines()
    n = 0
    while n < len(lines):
        start, line = n + 1, lines[n]
        while line.endswith("\\") and n + 1 < len(lines):  # a continued line is one shell command
            n += 1
            line = line[:-1] + lines[n]
        n += 1
        if line.startswith("\t") and len(ENTER.findall(line)) > 1:  # recipe lines run in the shell
            out.append(f"Makefile:{start}: changes into python/ twice: {line.strip()}")
    return out


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else ROOT / "Makefile"
    found = problems(path.read_text())
    for p in found:
        print(p)
    if not found:
        print("ok: Makefile recipes change into python/ at most once a line")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
