"""Start the sample API for the browser tests, against a fresh database and the stand-ins in server.mjs.

Run from the repository's ``python`` directory (Playwright's config does this):
``uv run python ../js/packages/e2e/stub/api.py``. Needs the Postgres from ``docker compose up -d``
(or CI's service container) on E2E_PG_URL, default postgresql://postgres:test@127.0.0.1:55432.
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
API = ROOT / "python" / "apps" / "api"
PG = os.environ.get("E2E_PG_URL", "postgresql://postgres:test@127.0.0.1:55432")
DB = os.environ.get("E2E_DB_NAME", "tsp_e2e")
PROVIDER = f"http://127.0.0.1:{os.environ.get('E2E_PROVIDER_PORT', '4180')}"


def migrate_modules() -> str:
    """The same module list the API image migrates, read from its Dockerfile so the two cannot drift."""
    m = re.search(r"TSP_MIGRATE_MODULES=(\S+)", (API / "Dockerfile").read_text())
    if not m:
        raise SystemExit("TSP_MIGRATE_MODULES not found in python/apps/api/Dockerfile")
    return m.group(1)


async def fresh_database() -> None:
    import asyncpg

    conn = await asyncpg.connect(f"{PG}/postgres")
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{DB}" TEMPLATE template0')
    finally:
        await conn.close()


def main() -> None:
    asyncio.run(fresh_database())
    os.environ.update(
        {
            "TSP_ENV": "dev",
            "TSP_HOST": "127.0.0.1",
            "TSP_PORT": os.environ.get("E2E_API_PORT", "8000"),
            "DATABASE_URL": f"{PG}/{DB}",
            "TSP_MIGRATE_ON_START": "1",
            "TSP_MIGRATIONS": str(API / "migrations"),
            "TSP_MIGRATE_MODULES": migrate_modules(),
            "TSP_PLANS_FILE": str(API / "plans.toml"),
            "TSP_JOBS_INLINE": "1",
            # Sign-in and payments go to the stand-ins in server.mjs.
            "AUTH_ISSUER": PROVIDER,
            "AUTH_CLIENT_IDS": os.environ.get("E2E_CLIENT_ID", "e2e-web"),
            "RAZORPAY_KEY_ID": os.environ.get("RAZORPAY_KEY_ID", "rzp_test_e2e"),
            "RAZORPAY_KEY_SECRET": os.environ.get("RAZORPAY_KEY_SECRET", "e2e-key-secret"),
            "RAZORPAY_WEBHOOK_SECRET": os.environ.get(
                "RAZORPAY_WEBHOOK_SECRET", "e2e-webhook-secret"
            ),
            "RAZORPAY_API_BASE": f"{PROVIDER}/v1",
        }
    )
    for unset in ("STRIPE_SECRET_KEY", "TSP_ORIGIN_VERIFY"):  # Razorpay only, no edge header
        os.environ.pop(unset, None)

    from tsp_api.main import main as serve

    serve()


if __name__ == "__main__":
    main()
