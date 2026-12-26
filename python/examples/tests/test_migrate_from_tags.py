"""A database at a released version upgrades to today's schema and ends up the same as a new one."""

import asyncio
import importlib
import os
import subprocess
import tarfile
import tempfile
from io import BytesIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tsp.db import normalize_url, upgrade

ROOT = Path(__file__).resolve().parents[3]
PY = ROOT / "python"
BASE = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
TAGS = ["v0.2.0", "v0.3.0"]
API = PY / "apps" / "api" / "migrations"


def current_modules() -> list[str]:
    """Every kit package that keeps migrations. The sample API's own versions come with its script
    location; the sample worker has a database of its own and is left out."""
    names = [
        f"tsp.{p.parent.parent.name}"
        for p in sorted((PY / "packages").glob("*/src/tsp/*/migrations/versions"))
    ]
    return names


async def admin(sql: str) -> None:
    engine = create_async_engine(normalize_url(BASE), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as c:
            await c.execute(text(sql))
    finally:
        await engine.dispose()


async def schema(url: str) -> dict[str, list[tuple[str, str, str]]]:
    engine = create_async_engine(normalize_url(url))
    try:
        async with engine.connect() as c:
            rows = (
                await c.execute(
                    text(
                        "SELECT table_name, column_name, data_type, is_nullable "
                        "FROM information_schema.columns WHERE table_schema='public' "
                        "ORDER BY table_name, column_name"
                    )
                )
            ).all()
    finally:
        await engine.dispose()
    out: dict[str, list[tuple[str, str, str]]] = {}
    for table, column, kind, nullable in rows:
        out.setdefault(table, []).append((column, kind, nullable))
    return out


def old_versions(tag: str, into: Path) -> list[Path]:
    """The migration folders of a released tag, taken from git, not from the working tree."""
    data = subprocess.run(
        ["git", "archive", tag, "python"], cwd=ROOT, check=True, capture_output=True
    ).stdout
    with tarfile.open(fileobj=BytesIO(data)) as tar:
        for m in tar.getmembers():
            if "/migrations/versions/" in m.name and m.name.endswith(".py"):
                tar.extract(m, into, filter="data")
    folders = sorted(into.glob("python/**/migrations/versions"))
    return [f for f in folders if "apps/worker" not in f.as_posix()]


def at_tag(url: str, folders: list[Path]) -> None:
    script = Path(tempfile.mkdtemp()) / "migrations"
    (script / "versions").mkdir(parents=True)
    (script / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (script / "script.py.mako").write_text("")
    cfg = Config()
    cfg.set_main_option("script_location", str(script))
    cfg.set_main_option("path_separator", ";")
    cfg.set_main_option("version_locations", ";".join(map(str, folders)))
    cfg.set_main_option("sqlalchemy.url", normalize_url(url).replace("%", "%%"))
    command.upgrade(cfg, "heads")


@pytest.mark.parametrize("tag", TAGS)
async def test_a_released_schema_upgrades_to_the_same_schema_as_a_new_database(tag, tmp_path):
    if subprocess.run(["git", "rev-parse", "--verify", "-q", tag], cwd=ROOT).returncode:
        pytest.skip(f"tag {tag} is not in this clone (git fetch --tags)")
    for module in current_modules():
        importlib.import_module(module)
    names = {
        "old": f"tsp_mig_{tag.replace('.', '_')}_old",
        "new": f"tsp_mig_{tag.replace('.', '_')}_new",
    }
    try:
        for name in names.values():
            await admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
            await admin(f"CREATE DATABASE {name} TEMPLATE template0")
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    url = {k: BASE.rsplit("/", 1)[0] + "/" + v for k, v in names.items()}
    folders = old_versions(tag, tmp_path)
    assert folders, f"no migrations found in {tag}"
    await asyncio.to_thread(at_tag, url["old"], folders)
    before = await schema(url["old"])
    await asyncio.to_thread(upgrade, url["old"], API, modules=current_modules())
    await asyncio.to_thread(upgrade, url["new"], API, modules=current_modules())
    after = await schema(url["new"])
    if tag == TAGS[0]:  # the oldest tag must differ, or the test proves nothing
        assert before != after
    assert await schema(url["old"]) == after
