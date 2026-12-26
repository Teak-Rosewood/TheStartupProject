"""Story templates: a reusable skeleton of blocks per story type, and the blocks a story of that
type must have before it can be submitted for review."""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class BlockSpec:
    """One block a story of this type has. ``required`` blocks must be present and filled in before
    the story is submitted; ``max`` caps how many of that type there may be (``None`` for no cap).
    ``placeholder`` is what the editor starts from."""

    type: str
    required: bool = True
    max: int | None = None
    placeholder: Mapping[str, Any] = field(default_factory=dict)
    label: str = ""  # what to call it in a message, for example "the ingredients list"

    @property
    def name(self) -> str:
        return self.label or f"a {self.type} block"


@dataclass(frozen=True)
class StoryTemplate:
    blocks: tuple[BlockSpec, ...]


_CONTENT = ("text", "caption", "alt", "src", "items", "url", "html")


def filled(block: Mapping[str, Any]) -> bool:
    """A block counts when it holds something: text, a caption, an image source, list items. A
    divider has nothing to fill, so it counts as being there."""
    if block.get("type") == "divider":
        return True
    for key in _CONTENT:
        v = block.get(key)
        if isinstance(v, str) and v.strip():
            return True
        if isinstance(v, list) and any(str(x).strip() for x in v):
            return True
    return False


class Templates:
    """The templates of a publication, by story type. A type with no template has no rules."""

    def __init__(self, templates: Mapping[str, StoryTemplate] | None = None):
        self._by_type: dict[str, StoryTemplate] = dict(templates or {})

    def register(self, story_type: str, template: StoryTemplate) -> None:
        self._by_type[story_type] = template

    def get(self, story_type: str) -> StoryTemplate | None:
        return self._by_type.get(story_type)

    def types(self) -> list[str]:
        return sorted(self._by_type)

    def skeleton(self, story_type: str) -> list[dict[str, Any]]:
        """A fresh list of blocks to start a story from: one per spec, with its placeholder."""
        t = self._by_type.get(story_type)
        if t is None:
            return []
        return [{"type": b.type, **copy.deepcopy(dict(b.placeholder))} for b in t.blocks]

    def problems(self, story_type: str, body: Sequence[Mapping[str, Any]]) -> list[str]:
        """What stops a story of this type from being submitted: each required block that is
        missing or empty (and each type that appears more than its cap), in words an editor can read.
        An empty list means the story fits its template."""
        t = self._by_type.get(story_type)
        if t is None:
            return []
        out: list[str] = []
        for spec in t.blocks:
            mine = [b for b in body if b.get("type") == spec.type]
            if spec.required and not any(filled(b) for b in mine):
                out.append(
                    f"{spec.name} is required and empty" if mine else f"{spec.name} is missing"
                )
            if spec.max is not None and len(mine) > spec.max:
                out.append(f"at most {spec.max} {spec.type} block(s), found {len(mine)}")
        return out


def load_templates(data: Mapping[str, Any]) -> Templates:
    """Build templates from plain data, for example a JSON file::

    {"recipe": {"blocks": [
        {"type": "paragraph", "label": "the intro", "placeholder": {"text": ""}},
        {"type": "list", "label": "the ingredients", "required": true, "max": 1},
        {"type": "image", "required": false}]}}
    """
    out = Templates()
    for story_type, spec in data.items():
        blocks = []
        for b in spec.get("blocks", []):
            if "type" not in b:
                raise ValueError(f"template {story_type!r}: every block needs a type")
            blocks.append(
                BlockSpec(
                    type=str(b["type"]),
                    required=bool(b.get("required", True)),
                    max=None if b.get("max") is None else int(b["max"]),
                    placeholder=dict(b.get("placeholder", {})),
                    label=str(b.get("label", "")),
                )
            )
        if not blocks:
            raise ValueError(f"template {story_type!r} has no blocks")
        out.register(story_type, StoryTemplate(tuple(blocks)))
    return out
