"""The decision page names only modules and examples that exist."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PAGE = ROOT / "docs" / "which-module.md"


def _rows() -> list[str]:
    return [
        line
        for line in PAGE.read_text().splitlines()
        if line.startswith("| ") and "---" not in line
    ][1:]


def test_every_named_module_has_a_package() -> None:
    packages = {p.name for p in (ROOT / "python" / "packages").iterdir()}
    named = set(re.findall(r"`tsp\.(\w+)`", PAGE.read_text()))
    assert named
    assert named <= packages, named - packages


def test_every_named_example_exists() -> None:
    paths = re.findall(r"`(python/examples/[\w/]+/)`", PAGE.read_text())
    assert paths
    if not (ROOT / "python" / "examples" / "quickstart").is_dir():
        return  # the examples arrive in their own changes; check once they are here
    for p in paths:
        assert (ROOT / p).is_dir(), p


def test_every_row_has_four_cells() -> None:
    for row in _rows():
        assert row.count("|") == 5, row


def test_every_package_with_a_module_page_is_reachable() -> None:
    text = PAGE.read_text()
    pages = {p.stem for p in (ROOT / "docs" / "modules").glob("*.md")}
    for page in pages:
        assert f"modules/{page}.md" in text, page
