import importlib.util
import os
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from tsp.db import normalize_url

BASE = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
NAME = "tsp_example_rag_chat"
URL = BASE.rsplit("/", 1)[0] + "/" + NAME
CHAT = Path(__file__).resolve().parents[1] / "rag_chat" / "chat.py"


async def test_the_answer_quotes_the_right_document():
    engine = create_async_engine(normalize_url(BASE), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as c:
            await c.execute(text(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)"))
            await c.execute(text(f"CREATE DATABASE {NAME} TEMPLATE template0"))
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    finally:
        await engine.dispose()
    spec = importlib.util.spec_from_file_location("rag_chat_example", CHAT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    got = await mod.answer(URL, "can I get a refund on a returned pack")
    assert got["sources"][0] == "Returns" and "seven days" in got["answer"]
