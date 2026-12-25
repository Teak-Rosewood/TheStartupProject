import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "upgrade_guide", ROOT / "scripts" / "upgrade_guide.py"
)
assert spec and spec.loader
guide = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guide)

NOTES = """Summary.

**Upgrading from 0.2.0**
- Run migrations a and b.
- Set `X`; see [the page](../pages/x.md).
  A second line.

**Highlights**
- Not breaking.
"""


def test_the_bullets_after_the_upgrade_heading_are_taken_with_their_continuation(tmp_path):
    f = tmp_path / "0.3.0.md"
    f.write_text(NOTES)
    since, items = guide.release(f)
    assert since == "0.2.0"
    assert items == [
        "- Run migrations a and b.",
        "- Set `X`; see [the page](../pages/x.md).\n  A second line.",
    ]


def test_a_breaking_heading_has_no_source_version(tmp_path):
    f = tmp_path / "0.2.0.md"
    f.write_text("First.\n\n**Breaking**\n- One.\n")
    assert guide.release(f) == ("", ["- One."])


def test_the_unreleased_breaking_list_and_its_version_are_read():
    log = "## Unreleased\n\n### Breaking\nUpgrading from 0.3.0:\n- Do a.\n\n### Added\n- Not this.\n\n## 0.3.0\n"
    assert guide.unreleased(log) == ("0.3.0", ["- Do a."])


def test_links_are_rewritten_for_a_page_in_docs():
    assert guide.fix_links(
        "[a](" + "docs" + "/x.md) [b](CHANGELOG.md) [c](https://e.com/Z.md)", "root"
    ) == ("[a](x.md) [b](../CHANGELOG.md) [c](https://e.com/Z.md)")


def test_the_committed_page_is_current_and_lists_every_release():
    text = guide.render()
    assert (ROOT / "docs/upgrading.md").read_text() == text
    assert "## Unreleased" in text and "## 0.3.0 (from 0.2.0)" in text and "## 0.2.0" in text
