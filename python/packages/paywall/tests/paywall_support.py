import os
from collections.abc import Callable
from types import SimpleNamespace

from sqlalchemy import event, text

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
TABLES = "pw_policies, pw_reads, pw_gifts, pw_credits, pw_unlocks, pw_offers, alembic_version"
SECRET = "test-secret-with-enough-length-0123456789"
APP_ROLE = "tsp_paywall_app"  # an ordinary role, so row-level security binds


class MemCache:
    """The slice of tsp.cache.Cache the paywall uses."""

    def __init__(self):
        self.d = {}

    async def get_json(self, key):
        return self.d.get(key)

    async def set_json(self, key, value, ttl=None):
        self.d[key] = value


class NoDns:
    async def reverse(self, ip):
        return None

    async def forward(self, host):
        return []


class FakeDns:
    def __init__(self, table):
        self.t = table  # ip -> host; host -> [ips]

    async def reverse(self, ip):
        return self.t.get(ip)

    async def forward(self, host):
        return self.t.get(host, [])


def browser(
    ip="203.0.113.7",
    ua="Mozilla/5.0 Firefox/130",
    lang="en-IN,en;q=0.9",
    cookie=None,
    user=None,
    gift=None,
):
    from tsp.paywall import Visitor

    return Visitor(
        ip=ip, user_agent=ua, accept_language=lang, meter_cookie=cookie, user_id=user, gift=gift
    )


def cookie_of(decision):
    return decision.set_cookie


Namespace = SimpleNamespace


async def run_as_app_role(db) -> Callable[[], None]:
    """Make every transaction on ``db`` run as ``tsp_paywall_app``, an ordinary role, as production should:
    superusers (which the tests connect as) skip row-level security, so a missing scope call would
    otherwise pass here and fail live. Returns the function that switches it off again."""
    async with db.session() as s:
        await s.execute(
            text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{APP_ROLE}') "
                f"THEN CREATE ROLE {APP_ROLE} NOLOGIN; END IF; END $$"
            )
        )
        for kind in ("TABLES", "SEQUENCES"):
            await s.execute(text(f"GRANT ALL ON ALL {kind} IN SCHEMA public TO {APP_ROLE}"))

    def as_app_role(conn) -> None:
        conn.exec_driver_sql(f"SET LOCAL ROLE {APP_ROLE}")

    event.listen(db.engine.sync_engine, "begin", as_app_role)
    return lambda: event.remove(db.engine.sync_engine, "begin", as_app_role)
