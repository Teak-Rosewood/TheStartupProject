import importlib.util
import os
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tsp.db import normalize_url

BASE = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
NAME = "tsp_example_content_site"
URL = BASE.rsplit("/", 1)[0] + "/" + NAME
FLOW = Path(__file__).resolve().parents[1] / "content_site" / "flow.py"


async def test_graph_to_pipeline_to_cms_to_paywall():
    engine = create_async_engine(normalize_url(BASE), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as c:
            await c.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
            await c.execute(text(f"CREATE DATABASE {NAME} TEMPLATE template0"))
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    finally:
        await engine.dispose()
    spec = importlib.util.spec_from_file_location("content_site_flow", FLOW)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert await mod.main(URL) == [
        "pipeline: succeeded",
        "cms: published",
        "paywall read 1: allowed=True reason=free_quota",
        "paywall read 2: allowed=False reason=wall",
    ]
