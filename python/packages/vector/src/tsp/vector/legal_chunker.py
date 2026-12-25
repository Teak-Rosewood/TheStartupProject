"""Split statutes, bills and constitutions along their own structure.

``chunk_legal`` reads plain text laid out the usual way (``PART``/``CHAPTER``/``SCHEDULE`` headings,
numbered sections as ``21. Title.—text`` or ``Section 21.``, ``Article 14``), gives every section its
own chunk and writes the heading path (``Part III > Chapter II > Section 21 — Title``) at the top of
each chunk, so a hit says where it sits and an answer can cite the section. A section longer than the
target is cut at its numbered sub-sections ``(1)``, ``(2)``..., never inside one when it fits, so a
proviso or explanation stays with the sub-section it qualifies. Each chunk carries ``meta`` with the
``path``, ``unit`` (``section`` or ``article``), ``section`` number and ``section_title``, which the
metadata filters can select on.

Section numbers are accepted in order only (a bare ``3.`` inside section 21 is a list item, not a
new section), so a list in the text is not mistaken for structure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .chunker import CHARS_PER_TOKEN, Chunk, chunk, estimate_tokens

_ROMAN = r"[IVXLCDM]+"
_GROUP = re.compile(
    rf"^(?P<kw>PART|CHAPTER|TITLE|BOOK|SCHEDULE|APPENDIX)\s+(?P<num>{_ROMAN}|\d+[A-Z]{{0,2}}|[A-Z])"
    r"\b\s*[.:—–-]*\s*(?P<title>.*)$",
    re.I,
)
_SCHEDULE = re.compile(
    r"^THE\s+(?P<num>[A-Z]+(?:\s+[A-Z]+)?)\s+SCHEDULE\b\s*[.:—–-]*\s*(?P<title>.*)$", re.I
)
_LEVEL = {"part": 1, "title": 1, "book": 1, "schedule": 1, "appendix": 1, "chapter": 2}
_NAMED = re.compile(
    r"^(?P<kw>Section|Sec\.|§|Article|Art\.)\s*(?P<num>\d+[A-Z]{0,2})\s*[.:—–-]*\s*(?P<title>.*)$",
    re.I,
)
_NUMBERED = re.compile(r"^(?P<num>\d+[A-Z]{0,2})\.\s+(?P<title>\S.*)$")
_SUBSECTION = re.compile(r"^\(\d+[A-Z]?\)\s")
_MAX_JUMP = 25


@dataclass(frozen=True)
class LegalChunk(Chunk):
    path: tuple[str, ...] = ()


def _num_key(num: str) -> tuple[int, str]:
    m = re.match(r"(\d+)(.*)", num)
    assert m
    return int(m.group(1)), m.group(2).upper()


def _split_title(rest: str) -> tuple[str, str]:
    """``"Public servant.—The words..."`` -> (title, remaining text)."""
    for sep in (".—", ".–", ".-", "—", "–"):
        if sep in rest[:160]:
            title, _, body = rest.partition(sep)
            return title.strip(" .:"), body.strip()
    if len(rest) <= 90 and not rest.endswith((",", ";")):
        return rest.strip(" .:"), ""
    return "", rest.strip()


@dataclass
class _Unit:
    path: tuple[str, ...]
    unit: str
    number: str | None
    title: str
    lines: list[str] = field(default_factory=list)


def _units(text: str) -> list[_Unit]:
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n")]
    groups: dict[int, str] = {}
    last_key: tuple[int, str] = (0, "")
    cur = _Unit((), "preamble", None, "")
    out: list[_Unit] = []

    def start(unit: _Unit) -> _Unit:
        if any(ln.strip() for ln in cur.lines):
            out.append(cur)
        return unit

    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line:
            cur.lines.append("")
            continue
        g = _GROUP.match(line)
        sched = None if g else _SCHEDULE.match(line)
        if (g or sched) and len(line) <= 120:
            kw, num = ("Schedule", sched["num"]) if sched else (g["kw"], g["num"])  # type: ignore[index]
            level = _LEVEL[kw.lower()]
            title = (sched or g)["title"].strip()  # type: ignore[index]
            if not title:  # the title often sits on the next line
                j = i
                while j < len(lines) and not lines[j].strip():
                    j += 1
                nxt = lines[j].strip() if j < len(lines) else ""
                if (
                    nxt
                    and len(nxt) <= 90
                    and not nxt.startswith("(")
                    and not _NAMED.match(nxt)
                    and not _NUMBERED.match(nxt)
                ):
                    title, i = nxt, j + 1
            label = f"{kw.title()} {num.upper()}" + (f" — {title}" if title else "")
            groups = {lv: v for lv, v in groups.items() if lv < level}
            groups[level] = label
            cur = start(_Unit(tuple(v for _, v in sorted(groups.items())), "group", None, ""))
            cur.lines.append(line)
            continue
        m = _NAMED.match(line)
        named = m is not None
        if m is None:
            m = _NUMBERED.match(line)
        if m is not None:
            key = _num_key(m["num"])
            plausible = named or (key > last_key and key[0] <= last_key[0] + _MAX_JUMP)
            if plausible and (named or key[0] >= 1):
                kw = m["kw"].lower() if named else "section"
                unit = "article" if kw.startswith("art") else "section"
                title, body = _split_title(m["title"])
                label = f"{unit.title()} {m['num'].upper()}" + (f" — {title}" if title else "")
                path = tuple(v for _, v in sorted(groups.items()))
                cur = start(_Unit((*path, label), unit, m["num"].upper(), title))
                cur.lines.append(line)
                last_key = max(last_key, key)
                continue
        cur.lines.append(raw)
    start(_Unit((), "end", None, ""))
    return out


def _sub_split(body: str, limit: int) -> list[str]:
    """Cut a long section at its ``(n)`` sub-sections, packing consecutive ones up to ``limit``."""
    parts: list[list[str]] = [[]]
    for ln in body.split("\n"):
        if _SUBSECTION.match(ln.strip()) and any(p.strip() for p in parts[-1]):
            parts.append([])
        parts[-1].append(ln)
    packed: list[str] = []
    cur = ""
    for p in ("\n".join(x).strip() for x in parts):
        if cur and len(cur) + len(p) + 2 > limit:
            packed.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        packed.append(cur)
    return packed


def chunk_legal(text: str, *, target_tokens: int = 400, overlap: int = 0) -> list[LegalChunk]:
    """Structure-aware chunks of a law. ``overlap`` applies only inside a section that has no
    sub-sections and has to be cut like plain text."""
    limit = max(1, target_tokens * CHARS_PER_TOKEN)
    out: list[LegalChunk] = []
    for u in _units(text):
        body = "\n".join(u.lines).strip()
        if u.unit == "group" and body.count("\n") == 0:
            continue  # a bare heading line: it already lives in the path of what follows
        path = " > ".join(u.path)
        prefix = f"{path}\n\n" if path else ""
        room = max(1, limit - len(prefix))
        pieces = [body] if len(body) <= room else _sub_split(body, room)
        final: list[str] = []
        for p in pieces:
            if len(p) <= room:
                final.append(p)
            else:  # one sub-section longer than a chunk: plain paragraph and sentence cutting
                final += [
                    c.content
                    for c in chunk(
                        p,
                        target_tokens=room // CHARS_PER_TOKEN or 1,
                        overlap=overlap,
                        headings=False,
                    )
                ]
        meta: dict[str, Any] = {"path": path}
        if u.number:
            meta |= {"unit": u.unit, "section": u.number, "section_title": u.title}
        for p in final:
            content = f"{prefix}{p}".strip()
            out.append(
                LegalChunk(
                    ordinal=len(out),
                    content=content,
                    tokens=estimate_tokens(content),
                    heading=u.path[-1] if u.path else None,
                    meta=dict(meta),
                    path=u.path,
                )
            )
    return out
