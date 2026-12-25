"""Per-site extraction rules for pages the general extractor gets wrong.

A rule names a host and says which part of the page is the article (``content``), what to cut out
of it first (``remove``) and where the title is (``title``). Selectors are XPath (anything that
starts with ``/``, ``./`` or ``(``) or a small CSS subset: ``tag``, ``.class``, ``#id``, ``[attr]``,
``[attr=value]``, ``[attr^=prefix]``, ``[attr*=part]``, their combinations (``div.post#main``),
descendants (``main article``) and children (``ul > li``); lists of alternatives are tried in order,
and the first ``content`` selector that matches wins. The chosen nodes are cut out into a bare page
and go through the same Markdown extractor as every other page, so tables and links come out alike.

Rules apply by host: ``example.com`` matches that host only, ``*.example.com`` any subdomain of it.
In a TOML file::

    [[rule]]
    host = "news.example.com"
    content = ["article.story-body", "//div[@id='main-text']"]
    remove = [".related", ".newsletter-box"]
    title = "h1.headline"
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import lxml.html
from lxml import etree

from .errors import CrawlError


class RuleError(CrawlError):
    """A rule file or selector is not valid."""


_TOKEN = re.compile(
    r"""\s*(?:
        (?P<comb>>)
      | (?P<tag>[A-Za-z][A-Za-z0-9_-]*|\*)
      | \#(?P<id>[A-Za-z_][\w-]*)
      | \.(?P<cls>[A-Za-z_][\w-]*)
      | \[(?P<attr>[A-Za-z_][\w:-]*)(?:(?P<op>[\^*$~]?=)(?P<val>"[^"]*"|'[^']*'|[^\]\s]+))?\]
    )""",
    re.X,
)


def css_to_xpath(selector: str) -> str:
    """Translate the supported CSS subset to an XPath 1.0 expression (raises ``RuleError``)."""
    sel = selector.strip()
    if not sel or len(sel) > 300:
        raise RuleError(f"bad selector {selector!r}")
    parts: list[str] = []  # alternating combinator, compound
    axis = ".//"
    compound: list[str] = []
    tag = "*"
    pos = 0
    started = False

    def close() -> None:
        nonlocal tag, compound, started
        if started:
            parts.append(f"{axis}{tag}" + "".join(f"[{c}]" for c in compound))
        tag, compound, started = "*", [], False

    while pos < len(sel):
        if sel[pos].isspace():
            j = pos
            while j < len(sel) and sel[j].isspace():
                j += 1
            if j < len(sel) and sel[j] != ">" and started:
                close()
                axis = "//"
            pos = j
            continue
        m = _TOKEN.match(sel, pos)
        if not m or m.end() == pos:
            raise RuleError(f"cannot read selector {selector!r} at {sel[pos : pos + 10]!r}")
        pos = m.end()
        if m["comb"]:
            if not started:
                raise RuleError(f"selector {selector!r} has '>' without a parent")
            close()
            axis = "/"
            continue
        started = True
        if m["tag"]:
            tag = m["tag"].lower() if m["tag"] != "*" else "*"
        elif m["id"]:
            compound.append(f"@id={_lit(m['id'])}")
        elif m["cls"]:
            compound.append(
                f"contains(concat(' ', normalize-space(@class), ' '), {_lit(' ' + m['cls'] + ' ')})"
            )
        else:
            attr, op, val = m["attr"], m["op"], (m["val"] or "").strip("\"'")
            compound.append(
                {
                    None: f"@{attr}",
                    "=": f"@{attr}={_lit(val)}",
                    "^=": f"starts-with(@{attr}, {_lit(val)})",
                    "*=": f"contains(@{attr}, {_lit(val)})",
                    "$=": f"substring(@{attr}, string-length(@{attr}) - {len(val) - 1}) = {_lit(val)}",
                    "~=": f"contains(concat(' ', normalize-space(@{attr}), ' '), {_lit(' ' + val + ' ')})",
                }[op]
            )
    if axis in ("/", ".//") and not started and parts:
        raise RuleError(f"selector {selector!r} ends with '>'")
    close()
    out = "".join(parts)
    return out if out.startswith(".//") or out.startswith("./") else "." + out


def _lit(s: str) -> str:
    if "'" not in s:
        return f"'{s}'"
    if '"' not in s:
        return f'"{s}"'
    return "concat(" + ', "\'", '.join(f"'{p}'" for p in s.split("'")) + ")"


def _xpath(selector: str) -> etree.XPath:
    s = selector.strip()
    expr = s if s.startswith(("/", "./", "(")) else css_to_xpath(s)
    if expr.startswith("//"):
        expr = "." + expr  # relative to the page, not the document
    try:
        return etree.XPath(expr)
    except etree.XPathSyntaxError as e:
        raise RuleError(f"bad selector {selector!r}: {e}") from e


@dataclass(frozen=True)
class SiteRule:
    host: str
    content: tuple[str, ...]
    remove: tuple[str, ...] = ()
    title: str | None = None

    def __post_init__(self) -> None:
        if not self.host or not self.content:
            raise RuleError("a rule needs a host and at least one content selector")
        for s in (*self.content, *self.remove, *([self.title] if self.title else [])):
            _xpath(s)  # fail early on a bad selector

    def matches(self, host: str) -> bool:
        host = host.lower().rstrip(".")
        want = self.host.lower()
        if want.startswith("*."):
            return host.endswith(want[1:]) and host != want[2:]
        return host == want


class SiteRules:
    """The rules of a deployment; ``extract`` returns ``None`` when no rule fits the page, so the
    caller falls back to the general extractor."""

    def __init__(self, rules: Iterable[SiteRule] = ()) -> None:
        self.rules = list(rules)

    @classmethod
    def from_config(cls, items: Iterable[Mapping[str, Any]]) -> SiteRules:
        out = []
        for item in items:
            unknown = set(item) - {"host", "content", "remove", "title"}
            if unknown:
                raise RuleError(f"unknown rule keys: {sorted(unknown)}")

            def many(v: Any) -> tuple[str, ...]:
                return () if v is None else (v,) if isinstance(v, str) else tuple(v)

            out.append(
                SiteRule(
                    str(item.get("host", "")),
                    many(item.get("content")),
                    many(item.get("remove")),
                    item.get("title"),
                )
            )
        return cls(out)

    @classmethod
    def from_toml(cls, path: str | Path) -> SiteRules:
        try:
            data = tomllib.loads(Path(path).read_text())
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise RuleError(f"cannot read rules from {path}: {e}") from e
        return cls.from_config(data.get("rule", []))

    def for_host(self, host: str) -> SiteRule | None:
        # An exact host beats a wildcard; among equals the first one listed wins.
        found = [r for r in self.rules if r.matches(host)]
        found.sort(key=lambda r: r.host.startswith("*."))
        return found[0] if found else None

    def extract(self, html: str, host: str) -> tuple[str, str | None, str] | None:
        """``(bare_html, title, selector_used)`` for the rule's content, or None when there is no
        rule for the host or none of its content selectors match."""
        rule = self.for_host(host)
        if rule is None:
            return None
        try:
            root = lxml.html.fromstring(html)
        except (etree.ParserError, ValueError):
            return None
        for sel in rule.remove:
            for node in _xpath(sel)(root):
                if node is not root and node.getparent() is not None:
                    node.getparent().remove(node)
        for sel in rule.content:
            nodes = [n for n in _xpath(sel)(root) if isinstance(n, lxml.html.HtmlElement)]
            if not nodes:
                continue
            title = None
            if rule.title:
                found = _xpath(rule.title)(root)
                if found:
                    first = found[0]
                    title = (
                        first.text_content()
                        if isinstance(first, lxml.html.HtmlElement)
                        else str(first)
                    ).strip() or None
            body = "".join(lxml.html.tostring(n, encoding="unicode") for n in nodes)
            head = f"<title>{_escape(title)}</title>" if title else ""
            return f"<html><head>{head}</head><body>{body}</body></html>", title, sel
        return None


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
