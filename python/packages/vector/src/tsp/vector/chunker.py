"""Split text into overlapping chunks that respect headings and paragraphs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

CHARS_PER_TOKEN = 4  # a rough, model-independent estimate; chunk sizes need not be exact
_HEADING = re.compile(r"^#{1,6}\s+(.*)$", re.M)
_BREAK = re.compile(r"(?<=[.!?])\s+")
# Words after which a full stop does not end a sentence: citations, titles, company suffixes.
ABBREVIATIONS = frozenset(
    "sec secs s ss art arts cl cls no nos para paras vol vols pp p ch sch reg regs rule r ex "
    "v vs dr mr mrs ms hon prof sri shri smt st jr sr ltd pvt co inc corp dept govt gen "
    "fig approx est e.g i.e etc cf viz ibid supp rev ed eds cir dist ors anr".split()
)


def split_sentences(text: str) -> list[str]:
    """Sentences, without cutting after an abbreviation (``Sec. 5``, ``Art. 21``, ``v. State``),
    an initial (``S. C. Gupta``, ``A.I.R.``) or before a lower-case or numeric continuation."""
    out: list[str] = []
    start = 0
    for m in _BREAK.finditer(text):
        before = text[start : m.start()]
        word = re.split(r"\s+", before)[-1] if before else ""
        bare = word.rstrip(".!?").lower().lstrip("(\"'")
        after = text[m.end() : m.end() + 1]
        if text[m.start() - 1] == ".":
            if bare in ABBREVIATIONS or len(bare) == 1 or re.fullmatch(r"(?:[a-z]\.)+[a-z]?", bare):
                continue
            if after and (after.islower() or after.isdigit()):
                continue
        out.append(before)
        start = m.end()
    out.append(text[start:])
    return [x for x in out if x.strip()]


def _is_heading(para: str) -> bool:
    return bool(_HEADING.match(para)) and "\n" not in para


def _table_parts(para: str, limit: int) -> list[str] | None:
    """A pipe table too long for one chunk is cut between rows, and each part repeats the header."""
    lines = para.split("\n")
    if len(lines) < 3 or sum(1 for ln in lines if ln.lstrip().startswith("|")) < len(lines) - 1:
        return None
    head = lines[:2] if re.fullmatch(r"[\s|:\-]+", lines[1]) else []
    rows = lines[len(head) :]
    parts: list[str] = []
    cur: list[str] = []
    size = len("\n".join(head))
    for row in rows:
        if cur and size + len(row) + 1 > limit:
            parts.append("\n".join([*head, *cur]))
            cur, size = [], len("\n".join(head))
        cur.append(row)
        size += len(row) + 1
    if cur:
        parts.append("\n".join([*head, *cur]))
    return parts


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    content: str
    tokens: int
    heading: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)  # stored with the chunk, filterable


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // CHARS_PER_TOKEN) if text else 0


def _pieces(text: str, limit: int) -> list[tuple[str, str | None]]:
    """Paragraphs tagged with the heading they sit under; oversize paragraphs are cut at sentences, then at spaces."""
    out: list[tuple[str, str | None]] = []
    heading: str | None = None
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        m = _HEADING.match(para)
        if m:
            heading = m.group(1).strip()
        if len(para) <= limit:
            out.append((para, heading))
            continue
        table = _table_parts(para, limit)
        if table is not None:
            out.extend((part, heading) for part in table)
            continue
        buf = ""
        for sent in _SENTENCE.split(para):
            while len(sent) > limit:  # no sentence boundary: cut at a space, else mid-word


        for sent in split_sentences(para):
            while len(sent) > limit:  # no sentence boundary: cut hard
                if buf:
                    out.append((buf, heading))
                    buf = ""
                cut = sent.rfind(" ", 0, limit + 1)
                cut = cut if cut > 0 else limit
                out.append((sent[:cut].rstrip(), heading))
                sent = sent[cut:].lstrip()
            if buf and len(buf) + 1 + len(sent) > limit:
                out.append((buf, heading))
                buf = sent
            else:
                buf = f"{buf} {sent}".strip()
        if buf:
            out.append((buf, heading))
    return out


def chunk(
    text: str, *, target_tokens: int = 400, overlap: int = 60, headings: bool = True
) -> list[Chunk]:
    """Pack paragraphs up to ``target_tokens``; each chunk repeats the tail of the previous one
    (``overlap`` tokens, at a paragraph boundary) so a fact that straddles a cut is still found.
    With ``headings`` a chunk that does not start with its section heading gets it prepended."""
    limit = max(1, target_tokens * CHARS_PER_TOKEN)
    keep = overlap * CHARS_PER_TOKEN
    chunks: list[Chunk] = []
    cur: list[str] = []
    cur_len = 0
    cur_heading: str | None = None
    fresh = (
        False  # paragraphs added since the last flush (the carried overlap alone is not a chunk)
    )

    def flush() -> None:
        nonlocal cur, cur_len, fresh
        if not cur or not fresh:
            return
        fresh = False
        body = "\n\n".join(cur)
        if headings and cur_heading and not body.lstrip().startswith("#"):
            body = f"# {cur_heading}\n\n{body}"
        chunks.append(Chunk(len(chunks), body, estimate_tokens(body), cur_heading))
        tail: list[str] = []
        size = 0
        for para in reversed(cur):  # carry whole trailing paragraphs that fit the overlap budget
            if size + len(para) > keep:
                break
            tail.insert(0, para)
            size += len(para)
        cur, cur_len = tail, size

    for para, heading in _pieces(text, limit):
        if cur_len and cur_len + len(para) > limit and not all(_is_heading(x) for x in cur):
            flush()  # a heading alone is never a chunk: it stays with what follows
        if not cur:
            cur_heading = heading
        cur.append(para)
        fresh = True
        cur_len += len(para)
        cur_heading = cur_heading or heading
    flush()
    return chunks
