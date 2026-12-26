"""Draft release notes from the pull requests merged since a tag or commit.

Usage: python3 scripts/release_notes.py <since> [<until>]     (until defaults to HEAD)

Reads `git log --first-parent`: a GitHub merge commit ("Merge pull request #12 from ...") is titled
by its body (or, when empty, its branch name), a squash merge ("Fix x (#12)") by its subject. Titles that start with "Word:" are
grouped under that word; the rest go under "Other". Paste the result into CHANGELOG.md and edit it.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections import defaultdict

MERGE = re.compile(r"^Merge pull request #(\d+) from (\S+)")
SQUASH = re.compile(r"^(.*?)\s*\(#(\d+)\)$")
GROUP = re.compile(r"^([A-Z][A-Za-z0-9 /-]{0,24}):\s+(.*)$")


def entries(records: list[tuple[str, str]]) -> list[tuple[str, int | None, str]]:
    """(subject, body) pairs, newest first, to (group, pull request number, title)."""
    out: list[tuple[str, int | None, str]] = []
    for subject, body in records:
        number: int | None = None
        title = subject.strip()
        if m := MERGE.match(title):
            number = int(m.group(1))
            branch = m.group(2).split("/", 1)[-1].replace("-", " ").replace("_", " ")
            title = next((ln.strip() for ln in body.splitlines() if ln.strip()), branch)
        elif m := SQUASH.match(title):
            title, number = m.group(1), int(m.group(2))
        if title.startswith("Merge branch"):
            continue
        group = "Other"
        if g := GROUP.match(title):
            group, title = g.group(1), g.group(2)
        out.append((group, number, title[:1].upper() + title[1:]))
    return out


def render(items: list[tuple[str, int | None, str]]) -> str:
    groups: dict[str, list[str]] = defaultdict(list)
    for group, number, title in items:
        groups[group].append(f"- {title}" + (f" (#{number})" if number else ""))
    lines: list[str] = []
    for group in sorted(groups, key=lambda g: (g == "Other", g)):
        lines += [f"### {group}", *groups[group], ""]
    return "\n".join(lines).rstrip() + "\n"


def git_records(since: str, until: str) -> list[tuple[str, str]]:
    raw = subprocess.run(
        ["git", "log", "--first-parent", "--format=%x1e%s%x1f%b", f"{since}..{until}"],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    records = []
    for chunk in raw.split("\x1e")[1:]:
        subject, _, body = chunk.partition("\x1f")
        records.append((subject, body))
    return records


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    print(
        render(entries(git_records(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "HEAD"))),
        end="",
    )
