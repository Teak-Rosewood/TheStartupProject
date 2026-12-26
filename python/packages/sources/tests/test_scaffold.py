import subprocess
import sys

import pytest
from tsp.sources.cli import main
from tsp.sources.scaffold import ScaffoldError, scaffold


def test_scaffold_writes_four_files_and_the_generated_test_passes(tmp_path):
    files = scaffold("city-news", "https://news.example.org/", tmp_path)
    names = sorted(p.relative_to(tmp_path).as_posix() for p in files)
    assert names == [
        "city_news/city_news.py",
        "city_news/fixtures/item.html",
        "city_news/fixtures/listing.html",
        "city_news/test_city_news.py",
    ]
    src = (tmp_path / "city_news" / "city_news.py").read_text()
    assert 'key = "city-news"' in src and "class CityNewsConnector" in src
    # the generated test runs offline and passes as written
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            str(tmp_path / "city_news"),
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path / "city_news",
        env={"PYTHONPATH": str(tmp_path / "city_news"), "PATH": ""},
    )
    assert run.returncode == 0, run.stdout + run.stderr


def test_scaffold_refuses_bad_input_and_overwrites(tmp_path):
    for key, url in [("Bad Key", "https://a.org"), ("x", "https://a.org"), ("fine-key", "a.org")]:
        with pytest.raises(ScaffoldError):
            scaffold(key, url, tmp_path)
    scaffold("fine-key", "https://a.org", tmp_path)
    with pytest.raises(ScaffoldError, match="overwrite"):
        scaffold("fine-key", "https://a.org", tmp_path)


def test_cli_new_needs_no_database(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main(["new", "gov-notices", "--url", "https://gov.example", "--dir", str(tmp_path)]) == 0
    assert "wrote" in capsys.readouterr().out
    assert main(["new", "gov-notices", "--url", "https://gov.example", "--dir", str(tmp_path)]) == 2
