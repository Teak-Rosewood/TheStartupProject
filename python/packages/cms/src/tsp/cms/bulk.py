"""Bulk import and export of stories as Markdown with front matter, or as JSON.

A Markdown file looks like this::

    ---
    slug: school-meals
    type: article
    lang: en
    title: Free school meals
    summary: What changes in April.
    topics: [education, budget]
    ---
    ## What changes
    Meals are free for **all** pupils.

    > A quote.
    > - The minister

    - one
    - two

    ![A canteen](https://cdn.example/a.jpg "Lunch time")

Headings, paragraphs, quotes (a last line starting ``- `` is the cite), lists and images become the
CMS blocks the reader package draws. Text inside a paragraph is kept as written. JSON is
``{"items": [{"slug", "type", "lang", "title", "summary", "topics", "body": [blocks]}]}``.

``Bulk.import_docs`` checks everything first and writes nothing when any item is wrong; with
``dry_run`` it checks and reports and never writes. Each item becomes a new draft version (a story
that already exists gets a new version, only if its content changed), so nothing is published by an
import and an editor still reviews it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from tsp.audit import Actor

from .models import Item, Version
from .service import MAX_TOPIC_LENGTH, MAX_TOPICS, CmsError, CmsService, normalize_topic

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAX_ITEMS = 500
_KEYS = {"slug", "type", "lang", "title", "summary", "topics", "author_kind", "change_note"}
_IMG = re.compile(r'^!\[(?P<alt>[^\]]*)\]\((?P<src>\S+?)(?:\s+"(?P<cap>[^"]*)")?\)\s*$')
_HEAD = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_ORDERED = re.compile(r"^\d+[.)]\s+(.*)$")


@dataclass
class Doc:
    slug: str
    title: str
    body: list[dict[str, Any]]
    type: str = "article"
    lang: str = "en"
    summary: str = ""
    topics: list[str] = field(default_factory=list)
    author_kind: str = "human"
    change_note: str = ""


@dataclass
class Row:
    """What an import did, or would do, with one document."""

    slug: str
    action: Literal["create", "update", "unchanged", "error"]
    message: str = ""


@dataclass
class Report:
    dry_run: bool
    rows: list[Row]

    @property
    def ok(self) -> bool:
        return all(r.action != "error" for r in self.rows)

    def count(self, action: str) -> int:
        return sum(1 for r in self.rows if r.action == action)


# -- Markdown ----------------------------------------------------------------------------------


def _scalar(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def _front_matter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("the file must start with a --- front matter block")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValueError("the front matter block is not closed with ---") from None
    meta: dict[str, Any] = {}
    key: str | None = None
    for raw in lines[1:end]:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.lstrip().startswith("- ") and key is not None and isinstance(meta.get(key), list):
            meta[key].append(_scalar(raw.lstrip()[2:]))
            continue
        k, sep, v = raw.partition(":")
        k = k.strip()
        if not sep or not k or " " in k:
            raise ValueError(f"cannot read front matter line {raw.strip()!r}")
        key = k
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            meta[k] = [_scalar(x) for x in v[1:-1].split(",") if x.strip()]
        elif v == "":
            meta[k] = []  # a list follows, or it stays empty
        else:
            meta[k] = _scalar(v)
    return meta, "\n".join(lines[end + 1 :])


def markdown_blocks(text: str) -> list[dict[str, Any]]:
    """Markdown to CMS blocks."""
    blocks: list[dict[str, Any]] = []
    para: list[str] = []
    quote: list[str] = []
    items: list[str] = []
    ordered = False

    def flush() -> None:
        nonlocal ordered
        if para:
            blocks.append({"type": "paragraph", "text": " ".join(para)})
        if quote:
            cite = ""
            if len(quote) > 1 and quote[-1].startswith(("- ", "— ", "-- ")):
                cite = quote.pop().split(" ", 1)[1].strip()
            b: dict[str, Any] = {"type": "quote", "text": " ".join(quote)}
            if cite:
                b["cite"] = cite
            blocks.append(b)
        if items:
            blocks.append({"type": "list", "ordered": ordered, "items": list(items)})
        para.clear()
        quote.clear()
        items.clear()
        ordered = False

    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        s = line.strip()
        if not s:
            flush()
        elif m := _HEAD.match(s):
            flush()
            blocks.append({"type": "heading", "level": min(4, max(2, len(m[1]))), "text": m[2]})
        elif s.startswith("<!-- block:") and s.endswith("-->"):
            flush()
            try:
                raw_block = json.loads(s[len("<!-- block:") : -3])
            except json.JSONDecodeError as e:
                raise ValueError(f"cannot read a block comment: {e.msg}") from e
            if not isinstance(raw_block, dict):
                raise ValueError("a block comment must hold an object")
            blocks.append(raw_block)
        elif m := _IMG.match(s):
            flush()
            b = {"type": "image", "src": m["src"], "alt": m["alt"]}
            if m["cap"]:
                b["caption"] = m["cap"]
            blocks.append(b)
        elif s.startswith(">"):
            if para or items:
                flush()
            quote.append(s[1:].strip())
        elif s.startswith(("- ", "* ")) or _ORDERED.match(s):
            if para or quote or (items and ordered != bool(_ORDERED.match(s))):
                flush()
            m2 = _ORDERED.match(s)
            ordered = bool(m2)
            items.append(m2[1] if m2 else s[2:].strip())
        elif items and raw.startswith((" ", "\t")):
            items[-1] += " " + s  # a wrapped list item
        else:
            if quote or items:
                flush()
            para.append(s)
    flush()
    return blocks


def parse_markdown(text: str) -> Doc:
    """One Markdown file to a :class:`Doc`. Raises ``ValueError`` saying what is wrong."""
    meta, body = _front_matter(text)
    unknown = sorted(set(meta) - _KEYS)
    if unknown:
        raise ValueError(f"unknown front matter key {unknown[0]!r}")
    topics = meta.get("topics", [])
    if not isinstance(topics, list):
        topics = [t for t in str(topics).split(",") if t.strip()]
    for k in ("slug", "title", "type", "lang", "summary", "author_kind", "change_note"):
        if k in meta and not isinstance(meta[k], str):
            raise ValueError(f"{k} must be text")
    return Doc(
        slug=meta.get("slug", ""),
        title=meta.get("title", ""),
        body=markdown_blocks(body),
        type=meta.get("type") or "article",
        lang=meta.get("lang") or "en",
        summary=meta.get("summary", ""),
        topics=topics,
        author_kind=meta.get("author_kind") or "human",
        change_note=meta.get("change_note", ""),
    )


def _inline(s: str) -> str:
    return s.replace("\n", " ")


def to_markdown(doc: Doc) -> str:
    """A :class:`Doc` as a Markdown file ``parse_markdown`` reads back to the same blocks. Block
    types Markdown cannot say (your own) are written as a ``<!-- block: {json} -->`` line and read
    back from it."""
    head = [f"slug: {doc.slug}", f"type: {doc.type}", f"lang: {doc.lang}"]
    head.append("title: " + json.dumps(_inline(doc.title), ensure_ascii=False))
    if doc.summary:
        head.append("summary: " + json.dumps(_inline(doc.summary), ensure_ascii=False))
    if doc.topics:
        head.append("topics: [" + ", ".join(doc.topics) + "]")
    if doc.author_kind != "human":
        head.append(f"author_kind: {doc.author_kind}")
    out: list[str] = []
    for b in doc.body:
        t, text = b.get("type"), str(b.get("text", ""))
        if t == "paragraph" and set(b) <= {"type", "text"} and text and "\n" not in text:
            out.append(text)
        elif t == "heading" and set(b) <= {"type", "text", "level"} and "\n" not in text:
            out.append("#" * min(4, max(2, int(b.get("level", 2)))) + " " + text)
        elif t == "list" and set(b) <= {"type", "items", "ordered"} and b.get("items"):
            its = [str(i) for i in b["items"]]
            out.append(
                "\n".join(
                    f"{n}. {i}" if b.get("ordered") else f"- {i}" for n, i in enumerate(its, 1)
                )
            )
        elif t == "quote" and set(b) <= {"type", "text", "cite"} and "\n" not in text:
            out.append("> " + text + (f"\n> - {b['cite']}" if b.get("cite") else ""))
        elif (
            t == "image"
            and set(b) <= {"type", "src", "alt", "caption"}
            and ")" not in str(b.get("src", ""))
            and '"' not in str(b.get("caption", ""))
            and "]" not in str(b.get("alt", ""))
        ):
            cap = f' "{b["caption"]}"' if b.get("caption") else ""
            out.append(f"![{b.get('alt', '')}]({b['src']}{cap})")
        else:
            out.append(
                "<!-- block: "
                + json.dumps(b, ensure_ascii=False).replace("--", "\\u002d\\u002d")
                + " -->"
            )
    return "---\n" + "\n".join(head) + "\n---\n" + "\n\n".join(out) + ("\n" if out else "")


# -- JSON --------------------------------------------------------------------------------------


def parse_json(text: str) -> list[Doc]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"not valid JSON: {e.msg}") from e
    rows = data.get("items") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError('expected {"items": [...]} or a list')
    docs = []
    for n, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            raise ValueError(f"item {n} is not an object")
        body = r.get("body", [])
        if not isinstance(body, list) or not all(isinstance(b, dict) for b in body):
            raise ValueError(f"item {n}: body must be a list of blocks")
        docs.append(
            Doc(
                slug=str(r.get("slug", "")),
                title=str(r.get("title", "")),
                body=body,
                type=str(r.get("type") or "article"),
                lang=str(r.get("lang") or "en"),
                summary=str(r.get("summary", "")),
                topics=[str(t) for t in r.get("topics", [])],
                author_kind=str(r.get("author_kind") or "human"),
                change_note=str(r.get("change_note", "")),
            )
        )
    return docs


def to_json_item(doc: Doc) -> dict[str, Any]:
    return {
        "slug": doc.slug, "type": doc.type, "lang": doc.lang, "title": doc.title,
        "summary": doc.summary, "topics": doc.topics, "author_kind": doc.author_kind,
        "body": doc.body,
    }  # fmt: skip


# -- the service -------------------------------------------------------------------------------


def problems(doc: Doc) -> list[str]:
    out = []
    if not SLUG.match(doc.slug) or len(doc.slug) > 200:
        out.append("slug must be lowercase letters, digits and hyphens")
    if not doc.title.strip():
        out.append("a title is required")
    if not doc.body:
        out.append("the body is empty")
    if doc.author_kind not in ("human", "ai", "mixed"):
        out.append("author_kind must be human, ai or mixed")
    clean = list(dict.fromkeys(n for t in doc.topics if (n := normalize_topic(t))))
    if len(clean) > MAX_TOPICS:
        out.append(f"at most {MAX_TOPICS} topics")
    if any(len(t) > MAX_TOPIC_LENGTH for t in clean):
        out.append(f"a topic is at most {MAX_TOPIC_LENGTH} characters")
    for i, b in enumerate(doc.body, 1):
        if not isinstance(b.get("type"), str) or not b["type"]:
            out.append(f"block {i} has no type")
    return out


def _same(v: Version, doc: Doc) -> bool:
    return v.title == doc.title and v.summary == doc.summary and v.body == doc.body


class Bulk:
    def __init__(self, cms: CmsService):
        self.cms = cms

    async def _existing(self, org_id: str, doc: Doc) -> tuple[Item, Version | None] | None:
        try:
            item = await self.cms.by_slug(org_id, doc.slug)
        except LookupError:
            return None
        v = None
        if item.current_version_id:
            from sqlalchemy import select

            v = (
                await self.cms.s.execute(
                    select(Version).where(Version.id == item.current_version_id)
                )
            ).scalar_one_or_none()
            if v is not None and v.lang != doc.lang:
                v = None
        return item, v

    async def import_docs(
        self, org_id: str, docs: Sequence[Doc], actor: Actor, *, dry_run: bool = True
    ) -> Report:
        """Check every document and, unless ``dry_run`` or any is wrong, write them all."""
        if len(docs) > MAX_ITEMS:
            raise CmsError(f"an import takes at most {MAX_ITEMS} items")
        rows: list[Row] = []
        plan: list[tuple[Doc, Item | None]] = []
        seen: set[str] = set()
        for d in docs:
            errs = problems(d)
            if d.slug in seen and d.slug:
                errs.append("the slug appears twice in this import")
            seen.add(d.slug)
            if errs:
                rows.append(Row(d.slug, "error", "; ".join(errs)))
                continue
            found = await self._existing(org_id, d)
            if found is None:
                rows.append(Row(d.slug, "create"))
                plan.append((d, None))
            elif found[0].type != d.type:
                rows.append(Row(d.slug, "error", f"the story exists as type {found[0].type!r}"))
            elif found[1] is not None and _same(found[1], d):
                rows.append(Row(d.slug, "unchanged"))
            else:
                rows.append(Row(d.slug, "update", f"a new version of {found[0].state} story"))
                plan.append((d, found[0]))
        report = Report(dry_run, rows)
        if dry_run or not report.ok:
            return report
        for d, item in plan:
            if item is None:
                item = await self.cms.create(org_id, d.type, d.slug, actor.sub, primary_lang=d.lang)
            await self.cms.save_version(
                org_id, item.id, d.lang, title=d.title, body=d.body, summary=d.summary,
                author_kind=d.author_kind, created_by=actor.sub,
                change_note=d.change_note or "Bulk import",
            )  # fmt: skip
            if d.topics:
                await self.cms.set_topics(org_id, item.id, d.topics, actor)
        return report

    async def export_docs(
        self, org_id: str, *, states: Sequence[str] = ("published",), limit: int = 500
    ) -> list[Doc]:
        """The organization's stories in the given states, oldest first (then by slug), as their current version
        in the story's own language (published stories as what is published)."""
        from sqlalchemy import select

        rows, _ = await self.cms.list_items(org_id, states=states, limit=min(limit, MAX_ITEMS))
        docs = []
        for item, cur in sorted(rows, key=lambda r: (r[0].created_at, r[0].slug)):
            v = cur
            if item.state == "published" and item.published_version_id:
                v = (
                    await self.cms.s.execute(
                        select(Version).where(Version.id == item.published_version_id)
                    )
                ).scalar_one_or_none() or cur
            if v is None:
                continue
            docs.append(
                Doc(
                    slug=item.slug, type=item.type, lang=v.lang, title=v.title, body=list(v.body),
                    summary=v.summary, topics=list(item.topics), author_kind=v.author_kind,
                )
            )  # fmt: skip
        return docs
