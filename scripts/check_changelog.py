"""Check that CHANGELOG.md keeps its shape.

Rules: `## Unreleased` comes first; released versions follow as
`## X.Y.Z — YYYY-MM-DD`, newest first; sections are among the known names, appear
once per release and are not empty; a line in a section is a bullet, an indented
continuation of one, or a line ending in a colon (such as `Upgrading from 0.3.0:`);
`####` headings are allowed for the same section names inside a section;
no bullet appears twice in a release; no bullet is left as a TODO.

Usage: python3 scripts/check_changelog.py [path]   (exit 1 and a list when it fails)"""

import re
import sys
from pathlib import Path

SECTIONS = {
    "Breaking",
    "Security",
    "Added",
    "Changed",
    "Deprecated",
    "Removed",
    "Fixed",
    "Earlier work",
}
RELEASE = re.compile(r"^## (\d+)\.(\d+)\.(\d+) — (\d{4})-(\d{2})-(\d{2})$")


def check(text: str) -> list[str]:
    problems: list[str] = []
    releases: list[tuple[tuple[int, ...], str]] = []
    section = ""
    seen_sections: set[str] = set()
    seen_bullets: set[str] = set()
    bullets_in_section = 0
    current = ""
    saw_unreleased = False

    def close_section(n: int) -> None:
        if section and bullets_in_section == 0:
            problems.append(f"line {n}: section '{section}' of '{current}' is empty")

    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        if line.startswith("## "):
            close_section(n)
            section, bullets_in_section = "", 0
            seen_sections, seen_bullets = set(), set()
            current = line[3:]
            if line == "## Unreleased":
                saw_unreleased = True
                if releases:
                    problems.append(f"line {n}: '## Unreleased' must come before released versions")
                continue
            m = RELEASE.match(line)
            if not m:
                problems.append(f"line {n}: heading must be '## X.Y.Z — YYYY-MM-DD': {line}")
                continue
            version = tuple(int(g) for g in m.groups()[:3])
            if releases and version >= releases[-1][0]:
                problems.append(f"line {n}: {line[3:]} is not older than the version above it")
            releases.append((version, line))
        elif line.startswith("### "):
            close_section(n)
            bullets_in_section = 0
            section = line[4:].split(" (")[0].strip()
            name = section
            if name not in SECTIONS:
                problems.append(f"line {n}: unknown section '{section}'")
            if name in seen_sections:
                problems.append(f"line {n}: section '{section}' appears twice in '{current}'")
            seen_sections.add(name)
        elif line.startswith("#### "):
            if line[5:].strip() not in SECTIONS:
                problems.append(f"line {n}: unknown section '{line[5:].strip()}'")
            bullets_in_section += 0
        elif section and line.strip():
            if line.startswith("- "):
                bullets_in_section += 1
                if line in seen_bullets:
                    problems.append(f"line {n}: the same entry appears twice in '{current}'")
                seen_bullets.add(line)
                if re.search(r"\b(TODO|FIXME|XXX)\b", line):
                    problems.append(f"line {n}: entry is unfinished")
            elif line[0] in " \t" or line.rstrip().endswith(":"):
                continue
            else:
                problems.append(
                    f"line {n}: expected a '- ' entry or an indented continuation: {line[:60]}"
                )
    close_section(len(lines))
    if not saw_unreleased:
        problems.append("missing '## Unreleased' heading")
    return problems


def main() -> int:
    path = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(__file__).resolve().parent.parent / "CHANGELOG.md"
    )
    problems = check(path.read_text())
    for p in problems:
        print(f"CHANGELOG: {p}")
    if problems:
        return 1
    print("ok: CHANGELOG.md is well formed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
