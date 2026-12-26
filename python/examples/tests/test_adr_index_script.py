import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("adr_index", ROOT / "scripts" / "adr_index.py")
assert spec and spec.loader
adr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adr)

GOOD = "# ADR 0007: Use a queue\n\n- Status: accepted\n- Date: 2026-12-01\n\n## Context\n"


def point_at(tmp_path, monkeypatch, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    monkeypatch.setattr(adr, "ADR", tmp_path)
    monkeypatch.setattr(adr, "PAGE", tmp_path / "README.md")


def test_a_record_becomes_a_row_and_the_template_is_skipped(tmp_path, monkeypatch):
    point_at(
        tmp_path, monkeypatch, {"0000-template.md": "# ADR NNNN: Title\n", "0007-queue.md": GOOD}
    )
    rows, problems = adr.records()
    assert problems == [] and rows == [
        ("0007", "Use a queue", "accepted", "2026-12-01", "0007-queue.md")
    ]
    assert "| [0007](0007-queue.md) | Use a queue | accepted | 2026-12-01 |" in adr.render(rows)


def test_a_record_without_a_status_or_with_the_wrong_number_is_reported(tmp_path, monkeypatch):
    point_at(
        tmp_path,
        monkeypatch,
        {"0008-a.md": "# ADR 0008: A\n\n- Date: 2026-12-01\n", "0009-b.md": GOOD},
    )
    _, problems = adr.records()
    assert any("0008-a.md" in p for p in problems)
    assert any("0009-b.md" in p and "0007" in p for p in problems)


def test_the_real_index_is_current():
    rows, problems = adr.records()
    assert problems == [] and (ROOT / "docs/adr/README.md").read_text() == adr.render(rows)
