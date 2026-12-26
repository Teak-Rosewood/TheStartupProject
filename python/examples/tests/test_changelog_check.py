"""scripts/check_changelog.py accepts the real CHANGELOG and flags broken ones."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "check_changelog", ROOT / "scripts" / "check_changelog.py"
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

GOOD = """# Changelog

## Unreleased

### Added
- One thing.
  more of it.

## 0.2.0 — 2026-12-14

### Fixed
- A fix.
"""


def test_the_real_changelog_passes() -> None:
    assert mod.check((ROOT / "CHANGELOG.md").read_text()) == []


def test_a_good_file_passes() -> None:
    assert mod.check(GOOD) == []


def test_each_rule_is_enforced() -> None:
    cases = {
        "must come before": GOOD.replace(
            "## Unreleased", "## 0.3.0 — 2026-12-20\n\n### Added\n- x\n\n## Unreleased"
        ),
        "heading must be": GOOD.replace("## 0.2.0 — 2026-12-14", "## 0.2.0"),
        "not older": GOOD + "\n## 0.2.1 — 2026-12-15\n\n### Fixed\n- y\n",
        "unknown section": GOOD.replace("### Fixed", "### Stuff"),
        "appears twice": GOOD.replace("- A fix.", "- A fix.\n\n### Fixed\n- b"),
        "is empty": GOOD.replace("- A fix.", ""),
        "twice in": GOOD.replace("- A fix.", "- A fix.\n- A fix."),
        "unfinished": GOOD.replace("- A fix.", "- A fix. TODO"),
        "expected a '- ' entry": GOOD.replace("- A fix.", "A fix."),
        "missing '## Unreleased'": GOOD.replace("## Unreleased", "## Soon"),
    }
    for expect, text in cases.items():
        problems = mod.check(text)
        assert any(expect in p for p in problems), (expect, problems)
