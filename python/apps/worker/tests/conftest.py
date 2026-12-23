import asyncio

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tsp.cache import NullCache
from tsp.crawl import HttpFetcher
from tsp.db import Database, normalize_url, upgrade
from tsp.i18n import Catalog
from tsp.notify import Notifier, Outgoing, Templates
from tsp.sources import LocalRawStore
from tsp.storage import LocalObjectStore
from tsp_worker.cli import MODULES, migrations_dir
from tsp_worker.composition import build
from tsp_worker.settings import Settings
from worker_support import ADMIN_URL, APP_URL, DB_NAME, FIXTURES, ORG, URL


async def _ensure_database() -> bool:
    engine = create_async_engine(normalize_url(ADMIN_URL), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as c:
            if not (
                await c.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": DB_NAME}
                )
            ).first():
                await c.execute(text(f'CREATE DATABASE "{DB_NAME}" TEMPLATE template0'))
        return True
    except Exception:
        return False
    finally:
        await engine.dispose()


@pytest.fixture
async def db():
    if not await _ensure_database():
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    owner = Database(URL)
    async with owner.session() as s:
        await s.execute(text("DROP SCHEMA public CASCADE"))
        await s.execute(text("CREATE SCHEMA public"))
    await owner.dispose()
    # The worker's own migrate command: its (empty) app folder plus every library it uses, run as
    # the owner, then the jobs run as the ordinary app role it provisions (as in production).
    await asyncio.to_thread(upgrade, URL, migrations_dir(), modules=MODULES, app_url=APP_URL)
    d = Database(APP_URL, pool_size=10)
    yield d
    await d.dispose()


@pytest.fixture
async def owner(db):
    """The table owner, for seeding and checking: it sees every organization's rows."""
    d = Database(URL)
    yield d
    await d.dispose()


class RecipeSite:
    """The invented recipe site, served from saved pages; anything else is a 404."""

    def __init__(self):
        self.routes: dict[str, tuple[int, str, bytes]] = {
            "/robots.txt": (200, "text/plain", b"User-agent: *\nAllow: /\n"),
            "/recipes": (200, "text/html", (FIXTURES / "list_1.html").read_bytes()),
            "/recipes?page=2": (200, "text/html", (FIXTURES / "list_2.html").read_bytes()),
        }
        for n in (101, 102, 103):
            self.routes[f"/recipes/{n}"] = (
                200,
                "text/html",
                (FIXTURES / f"recipe_{n}.html").read_bytes(),
            )
        self.hosts: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.hosts.append(request.headers.get("host", ""))
        key = request.url.path + (f"?{request.url.query.decode()}" if request.url.query else "")
        status, ctype, body = self.routes.get(key, (404, "text/plain", b""))
        return httpx.Response(status, headers={"content-type": ctype}, content=body)


@pytest.fixture
def site():
    return RecipeSite()


@pytest.fixture
def http(site):
    async def resolve(host):
        return ["93.184.216.34"]  # nothing leaves the machine: the transport answers every request

    return HttpFetcher(
        httpx.AsyncClient(transport=httpx.MockTransport(site.handler)), resolver=resolve
    )


class Outbox:
    def __init__(self):
        self.sent: list[Outgoing] = []

    async def send(self, mail: Outgoing) -> str:
        self.sent.append(mail)
        return f"msg-{len(self.sent)}"


@pytest.fixture
def outbox():
    return Outbox()


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=URL,
        org_id=ORG,
        site_url="https://site.test",
        site_name="Sample Kitchen",
        languages=("en", "hi"),
        default_lang="en",
        data_dir=str(tmp_path / "data"),
    )


@pytest.fixture
def files(tmp_path):
    return LocalObjectStore(tmp_path / "files")


@pytest.fixture
def parts(settings, db, http, files, outbox, tmp_path):
    from tsp.distribute import templates_dir

    notifier = Notifier(
        outbox,
        Templates(templates_dir()),
        sender="Sample <news@site.test>",
        brand="Sample Kitchen",
        base_url="https://site.test",
        secret="s" * 32,
    )
    return build(
        settings,
        db,
        http=http,
        cache=NullCache(),
        raw_store=LocalRawStore(tmp_path / "raw"),
        store=files,
        notifier=notifier,
        catalog=Catalog(default="en"),
        secrets={},
    )
