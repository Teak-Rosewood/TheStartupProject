"""Builds the module the tutorial describes from its own code blocks and runs its test."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tsp.db import normalize_url

PAGE = Path(__file__).resolve().parents[3] / "docs" / "tutorials" / "first-module.md"
BASE = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
NAME = "tsp_tutorial_notes"
BLOCK = re.compile(r"^```\w+ file=(\S+)\n(.*?)^```$", re.S | re.M)


def blocks() -> dict[str, str]:
    return {path: body for path, body in BLOCK.findall(PAGE.read_text())}


def test_the_page_has_every_file_of_the_module():
    assert set(blocks()) == {
        "pyproject.toml",
        "src/tsp/notes/__init__.py",
        "src/tsp/notes/models.py",
        "src/tsp/notes/service.py",
        "src/tsp/notes/migrations/versions/notes_0001_notes.py",
        "tests/test_notes.py",
    }


async def test_the_module_in_the_tutorial_migrates_and_isolates_organizations(tmp_path):
    engine = create_async_engine(normalize_url(BASE), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as c:
            await c.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
            await c.execute(text(f"CREATE DATABASE {NAME} TEMPLATE template0"))
            await c.execute(text("DROP ROLE IF EXISTS notes_app"))
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    finally:
        await engine.dispose()
    for path, body in blocks().items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
    env = {
        **os.environ,
        "DATABASE_URL": BASE.rsplit("/", 1)[0] + "/" + NAME,
        "PYTHONPATH": str(tmp_path / "src"),
    }
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_notes.py", "-q", "-p", "no:cacheprovider",
         "-o", "asyncio_mode=auto"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
