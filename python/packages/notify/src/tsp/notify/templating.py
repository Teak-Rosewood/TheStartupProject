from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from typing import Any

from jinja2 import (
    ChoiceLoader,
    Environment,
    FileSystemLoader,
    StrictUndefined,
    TemplateNotFound,
    select_autoescape,
)

_DIR = Path(__file__).parent / "templates"


@dataclass
class Rendered:
    subject: str
    html: str
    text: str


def _to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", "", html)
    html = re.sub(r"(?i)<li[^>]*>", "- ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</tr>|</h\d>|</li>|</table>|<hr[^>]*>", "\n", html)
    html = re.sub(r"(?i)</th>", ": ", html)
    html = re.sub(r"(?is)<a [^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>", r"\2 (\1)", html)
    text = re.sub(r"<[^>]+>", "", html)
    text = unescape(text).replace("\xa0", " ")
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip() + "\n"


class Templates:
    """Jinja templates with a subject block. Missing variables are errors, not blank spots in a customer's inbox."""

    def __init__(self, *extra_dirs: str | Path):
        loaders: list[Any] = [FileSystemLoader(str(d)) for d in extra_dirs] + [
            FileSystemLoader(str(_DIR))
        ]
        self.env = Environment(
            loader=ChoiceLoader(loaders),
            autoescape=select_autoescape(["html"]),
            undefined=StrictUndefined,
        )
        # the plain-text part: same loaders, nothing escaped (a "&" stays a "&")
        self.text_env = Environment(
            loader=ChoiceLoader(loaders), autoescape=False, undefined=StrictUndefined
        )

    def render(self, name: str, ctx: dict[str, Any]) -> Rendered:
        """Subject, HTML and plain text. The text is made from the HTML unless a template called
        ``<name>.txt`` exists in one of the directories: then that is the text part, rendered with
        the same variables and without HTML escaping (use it where the automatic text reads badly)."""
        tpl = self.env.get_template(f"{name}.html")
        context = tpl.new_context(ctx)
        # The subject is plain text: undo the HTML escaping (an apostrophe or "&" in it)
        subject = unescape("".join(tpl.blocks["subject"](context)).strip())
        html = tpl.render(ctx)
        try:
            txt = self.text_env.get_template(f"{name}.txt").render(ctx).strip() + "\n"
        except TemplateNotFound:
            txt = _to_text(html)
        return Rendered(" ".join(subject.split()), html, txt)
