import hashlib
import math
import os
import re

from sqlalchemy import event, text
from tsp.vector import Embedded

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
DIMS = 1024
APP_ROLE = "tsp_vector_app"  # an ordinary role, so row-level security binds
TABLES = (
    "vector_chunks, vector_documents, vector_collections, usage_records, usage_budgets, files, jobs, cron_jobs, "
    "audit_log, alembic_version"
)


def embed_text(t: str) -> list[float]:
    """Deterministic bag-of-words vectors: texts that share words are close, so search is testable."""
    v = [0.0] * DIMS
    for w in re.findall(r"[a-z0-9]+", t.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIMS] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class FakeEmbedder:
    def __init__(self):
        self.calls: list[tuple[int, str, str]] = []

    async def __call__(self, texts, model, kind):
        self.calls.append((len(texts), model, kind))
        # a different "model" gives different vectors, so a re-embed is visible
        salt = "" if model == "m1" else model + " "
        return Embedded(
            [embed_text(salt + t) if salt else embed_text(t) for t in texts],
            tokens=sum(len(t) // 4 for t in texts),
        )


async def run_as_app_role(db):
    """Run every transaction on ``db`` as an ordinary role, as production does. The tests connect
    as a superuser, which skips row-level security, so a missing scope would otherwise pass here
    and fail live. Returns the function that switches it off again."""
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
