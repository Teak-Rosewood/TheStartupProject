"""Migrate on start from an installed API (a wheel or a tag install), with no migrations folder
next to the running process."""

import asyncio
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import tsp_api.main as main
from api_support import ALL_TABLES
from sqlalchemy import text
from tsp.db import Database

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP = Path(__file__).parents[1]
WORKSPACE = APP.parents[1]


async def _drop() -> None:
    d = Database(DB)
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        for fk in ("fk_cms_items_current", "fk_cms_items_published"):
            await s.execute(text(f"ALTER TABLE IF EXISTS cms_items DROP CONSTRAINT IF EXISTS {fk}"))
        await s.execute(text(f"DROP TABLE IF EXISTS {ALL_TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


async def _tables() -> set[str]:
    d = Database(DB)
    async with d.session() as s:
        rows = await s.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
        )
        names = {r[0] for r in rows}
    await d.dispose()
    return names


def _alembic(folder: Path) -> Path:
    (folder / "versions").mkdir(parents=True)
    (folder / "env.py").write_text("")
    return folder


def test_a_named_folder_wins_and_a_wrong_one_says_what_is_missing(tmp_path):
    named = _alembic(tmp_path / "mine")
    assert main.migrations_location({"TSP_MIGRATIONS": str(named)}) == named
    with pytest.raises(RuntimeError, match="has no env.py"):
        main.migrations_location({"TSP_MIGRATIONS": str(tmp_path / "missing")})


def test_a_local_folder_comes_before_the_packaged_one(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _alembic(tmp_path / "migrations")
    assert main.migrations_location({}) == Path("migrations")


def test_with_no_folder_anywhere_the_error_names_the_places_it_looked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "files", lambda _pkg: tmp_path / "site" / "tsp_api")
    monkeypatch.setattr(main, "__file__", str(tmp_path / "a" / "src" / "tsp_api" / "main.py"))
    with pytest.raises(RuntimeError, match="set TSP_MIGRATIONS") as err:
        main.migrations_location({})
    assert str(tmp_path / "site" / "tsp_api" / "migrations") in str(err.value)


def test_modules_default_to_the_apis_list():
    assert main.migrate_modules({}) == list(main.MIGRATE_MODULES)
    assert main.migrate_modules({"TSP_MIGRATE_MODULES": "tsp.audit, tsp.jobs,"}) == [
        "tsp.audit",
        "tsp.jobs",
    ]
    assert main.migrate_modules({"TSP_MIGRATE_MODULES": ""}) == []


def test_the_dockerfile_migrates_the_same_modules():
    dockerfile = (APP / "Dockerfile").read_text()
    listed = re.search(r"TSP_MIGRATE_MODULES=(\S+)", dockerfile)
    assert listed and tuple(listed.group(1).split(",")) == main.MIGRATE_MODULES


@pytest.fixture
def empty_db():
    try:
        asyncio.run(_drop())
    except Exception:
        pytest.skip("local services not running (docker compose up -d)")
    yield
    asyncio.run(_drop())


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    """The API's wheel, unpacked where it shadows the workspace's editable copy."""
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv is needed to build the wheel")
    tmp_path = tmp_path_factory.mktemp("wheel")
    dist = tmp_path / "dist"
    subprocess.run(
        [uv, "build", "--wheel", "--package", "tsp-api-app", "--out-dir", str(dist), "--quiet"],
        cwd=WORKSPACE,
        check=True,
    )
    (wheel,) = dist.glob("tsp_api_app-*.whl")
    site = tmp_path / "site"
    with zipfile.ZipFile(wheel) as z:
        z.extractall(site)
    return site


def test_the_wheel_carries_the_apis_migrations(installed):
    packaged = installed / "tsp_api" / "migrations"
    assert (packaged / "env.py").is_file()
    shipped = {p.name for p in (packaged / "versions").glob("*.py")}
    in_checkout = {p.name for p in (APP / "migrations" / "versions").glob("*.py")}
    assert shipped == in_checkout


def test_an_installed_api_migrates_on_start_from_an_empty_folder(installed, empty_db, tmp_path):
    cwd = tmp_path / "run"
    cwd.mkdir()
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("TSP_", "DB_")) and k not in ("DATABASE_URL", "MIGRATION_DATABASE_URL")
    }
    env |= {"PYTHONPATH": str(installed), "DATABASE_URL": DB, "TSP_MIGRATE_ON_START": "1"}
    script = (
        "import tsp_api.main as m\n"
        "from tsp.server import Settings\n"
        f"assert m.__file__.startswith({str(installed)!r}), m.__file__\n"
        "print(m.migrations_location())\n"
        "m.migrate_on_start(Settings.from_env())\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", script], cwd=cwd, env=env, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == str(installed / "tsp_api" / "migrations")
    tables = asyncio.run(_tables())
    # the API's own migrations and every default module's
    assert {"notes", "ai_batches", "orgs", "pw_policies", "cms_items", "en_receipts"} <= tables
