"""Every recipe on docs/recipes/README.md runs: file blocks are written, run blocks are executed."""

import re
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[3] / "docs" / "recipes" / "README.md"
BLOCK = re.compile(r"^```(\w+) (file=\S+|run)\n(.*?)^```$", re.S | re.M)


def recipes() -> list[tuple[str, list[tuple[str, str, str]]]]:
    out = []
    for part in re.split(r"^## ", PAGE.read_text(), flags=re.M)[1:]:
        title = part.splitlines()[0]
        out.append((title, [(lang, tag, body) for lang, tag, body in BLOCK.findall(part)]))
    return out


@pytest.mark.parametrize("title,blocks", recipes(), ids=[t for t, _ in recipes()])
def test_the_recipe_runs(title, blocks, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ran = 0
    for _lang, tag, body in blocks:
        if tag.startswith("file="):
            target = tmp_path / tag.removeprefix("file=")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
        else:
            exec(compile(body, f"<recipe {title}>", "exec"), {"__name__": "recipe"})
            ran += 1
    assert ran >= 1, f"{title} has no run block"


def test_the_page_has_four_recipes():
    assert len(recipes()) == 4
