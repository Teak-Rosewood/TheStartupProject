import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "release_notes", ROOT / "scripts" / "release_notes.py"
)
assert spec and spec.loader
rn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rn)

HISTORY = [
    ("Merge pull request #12 from acme/week-one", "Payments: refund a charge\n\nmore text"),
    ("Merge pull request #11 from acme/fix-live-gdelt-query", ""),
    ("Vector: cut long text at spaces (#10)", ""),
    ("Add a thing (#9)", ""),
    ("Merge branch 'master' into feature", ""),
    ("Payments: coupon codes (#8)", ""),
    ("Direct push without a number", ""),
]


def test_entries_group_and_number_each_pull_request():
    got = rn.entries(HISTORY)
    assert got == [
        ("Payments", 12, "Refund a charge"),
        ("Other", 11, "Fix live gdelt query"),
        ("Vector", 10, "Cut long text at spaces"),
        ("Other", 9, "Add a thing"),
        ("Payments", 8, "Coupon codes"),
        ("Other", None, "Direct push without a number"),
    ]


def test_render_puts_named_groups_first_and_other_last():
    text = rn.render(rn.entries(HISTORY))
    assert text.index("### Payments") < text.index("### Vector") < text.index("### Other")
    assert "- Refund a charge (#12)\n- Coupon codes (#8)" in text
    assert text.endswith("- Direct push without a number\n")


def test_it_reads_a_real_git_history(tmp_path):
    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@e", *args],
            cwd=tmp_path, check=True, capture_output=True,
        )  # fmt: skip

    git("init", "-q")
    for n, subject in enumerate(["first", "Vector: second (#2)", "Payments: third (#3)"]):
        (tmp_path / "f").write_text(str(n))
        git("add", "f")
        git("commit", "-q", "-m", subject)
    out = subprocess.run(
        ["git", "log", "--first-parent", "--format=%x1e%s%x1f%b", "HEAD~2..HEAD"],
        cwd=tmp_path, check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    records = [tuple(c.split("\x1f", 1)) for c in out.split("\x1e")[1:]]
    assert [e[2] for e in rn.entries(records)] == ["Third", "Second"]
