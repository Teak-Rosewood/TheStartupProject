import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "check_module_pages", ROOT / "scripts" / "check_module_pages.py"
)
assert spec and spec.loader
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


def site(tmp_path, page: str):
    (tmp_path / "docs/modules").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "modules" / "x.md").write_text(page)
    (tmp_path / "docs/README.md").write_text("see modules/x.md")
    (tmp_path / "README.md").write_text("")
    return lint.problems(tmp_path)


def test_a_page_with_title_intro_and_section_passes(tmp_path):
    assert site(tmp_path, "# X (`tsp.x`)\n\nWhat it does.\n\n## Part\ntext\n") == []


def test_missing_intro_section_name_and_link_are_each_reported(tmp_path):
    assert any("introduction" in p for p in site(tmp_path, "# X\n\n## Part\n"))
    assert any("at least one" in p for p in site(tmp_path, "# X (`tsp.x`)\n\nIntro.\n"))
    assert any("name the module" in p for p in site(tmp_path, "# X\n\nIntro.\n\n## Part\n"))
    (tmp_path / "docs/README.md").write_text("")
    assert any("link it" in p for p in lint.problems(tmp_path))


def test_the_real_pages_pass():
    assert lint.problems() == []
