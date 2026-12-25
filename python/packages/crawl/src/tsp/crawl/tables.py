"""Tables from converted documents as rows you can use.

A PDF converter such as Docling writes tables as Markdown pipe tables. ``markdown_tables`` finds them
and ``Table.records`` turns each into dicts keyed by the header, with numbers read as numbers
(``1,23,456``, ``12.5%``, ``(300)``, ``-``, ``NA``), so a budget table can be loaded into a series
instead of being read as prose.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")
_NUMBER = re.compile(r"^[-+]?\d{1,3}(?:,\d{2,3})*(?:\.\d+)?$|^[-+]?\d+(?:\.\d+)?$")
_EMPTY = {"", "-", "–", "—", "na", "n/a", "nil", "..", "…", "null"}
_CURRENCY = re.compile(r"^(?:rs\.?|inr|usd|us\$|eur|[$₹€£])\s*", re.I)


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    out, cur, i = [], [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if s[i] == "|":
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(s[i])
        i += 1
    out.append("".join(cur).strip())
    return out


def parse_value(cell: str) -> Any:
    """``"1,23,456"`` -> 123456, ``"12.5%"`` -> 12.5, ``"(300)"`` -> -300, ``"NA"`` -> None; other
    text comes back unchanged. A leading currency sign or unit-less symbol is ignored for numbers."""
    text = cell.strip()
    if text.lower() in _EMPTY:
        return None
    s = _CURRENCY.sub("", text).strip()
    negative = s.startswith("(") and s.endswith(")")
    if negative:
        s = s[1:-1].strip()
    if s.endswith("%"):
        s = s[:-1].strip()
    if _NUMBER.match(s):
        n = float(s.replace(",", ""))
        n = -n if negative else n
        return int(n) if n == int(n) and "." not in s else n
    return text


def _keys(header: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for i, h in enumerate(header):
        key = re.sub(r"[^0-9a-z]+", "_", h.lower()).strip("_") or f"column_{i + 1}"
        seen[key] = seen.get(key, 0) + 1
        out.append(key if seen[key] == 1 else f"{key}_{seen[key]}")
    return out


@dataclass(frozen=True)
class Table:
    header: list[str]
    rows: list[list[str]]
    start_line: int = 0  # line of the header in the Markdown, to find the table's neighbourhood
    caption: str | None = None  # the nearest non-empty line above the table, if it is not a table
    keys: list[str] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "keys", _keys(self.header))

    def records(self, *, convert: bool = True) -> list[dict[str, Any]]:
        """One dict per row keyed by the snake_case header; ragged rows are padded or trimmed to the
        header's width. With ``convert=False`` every value stays text."""
        out = []
        for row in self.rows:
            cells = (row + [""] * len(self.keys))[: len(self.keys)]
            out.append(
                {
                    k: (parse_value(c) if convert else c)
                    for k, c in zip(self.keys, cells, strict=True)
                }
            )
        return out


def markdown_tables(markdown: str) -> list[Table]:
    """Every GitHub-style pipe table in ``markdown``, in order."""
    lines = markdown.splitlines()
    tables: list[Table] = []
    i = 0
    while i < len(lines) - 1:
        if "|" in lines[i] and _SEPARATOR.match(lines[i + 1]) and "-" in lines[i + 1]:
            header = _cells(lines[i])
            if len(_cells(lines[i + 1])) == len(header) or len(header) > 1:
                j = i + 2
                rows = []
                while j < len(lines) and "|" in lines[j] and lines[j].strip():
                    rows.append(_cells(lines[j]))
                    j += 1
                caption = next(
                    (
                        ln.strip().lstrip("#").strip()
                        for ln in reversed(lines[max(0, i - 3) : i])
                        if ln.strip() and "|" not in ln
                    ),
                    None,
                )
                tables.append(Table(header, rows, i, caption))
                i = j
                continue
        i += 1
    return tables
