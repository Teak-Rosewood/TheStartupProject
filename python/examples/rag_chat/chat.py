"""Answer a question from your own documents: index text, search it, and ground a chat reply in the
passages found. The embedding and chat models are stand-ins, so nothing leaves your machine.

Needs Postgres with the pgvector extension (the repository's docker compose file has one):
    docker compose up -d postgres
    docker exec <postgres container> psql -U postgres -c "create database rag template template0"
    cd python && DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/rag uv run python examples/rag_chat/chat.py "can I get a refund on a returned pack"

The AI gateway does the same search-then-ground step for customers' API keys: add
`retrieval: {collection, k}` to a chat completion request (docs/modules/vector.md).
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from tsp.db import Database, upgrade
from tsp.vector import Embedded, PgVectorStore, VectorConfig, VectorService

ORG = "demo-shop"
DIMS = 1024
MODULES = ["tsp.audit", "tsp.jobs", "tsp.metering", "tsp.storage", "tsp.vector"]
STOP = {"a", "an", "the", "is", "are", "of", "to", "how", "for", "on", "in", "can", "i"}
DOCS = {
    "Returns": "Unopened packs can be returned within seven days of delivery for a full refund.",
    "Shipping": "Delivery is free above 500 rupees. Orders ship within two working days.",
    "Support": "Write to the support desk on weekdays; replies arrive within one working day.",
}


async def embed(texts: list[str], model: str, input_type: str) -> Embedded:
    """Stand-in embedder: words hash into a vector, so texts that share words are close."""
    out = []
    for t in texts:
        v = [0.0] * DIMS
        for w in re.findall(r"[a-z0-9]+", t.lower()):
            if w in STOP:
                continue
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIMS] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append([x / n for x in v])
    return Embedded(out, tokens=sum(len(t) // 4 for t in texts))


async def stand_in_chat(messages: list[dict[str, str]]) -> str:
    """Stand-in chat model: quotes the first numbered source it was given."""
    sources = [ln for ln in messages[0]["content"].splitlines() if ln.startswith("[1]")]
    return f"According to {sources[0]}" if sources else "I could not find that."


async def migrate(url: str) -> None:
    app = Path(tempfile.mkdtemp()) / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, url, app, modules=MODULES)


async def answer(url: str, question: str) -> dict[str, Any]:
    await migrate(url)
    db = Database(url)
    svc = VectorService(
        PgVectorStore(db), embed, db, VectorConfig(dims=DIMS, embed_model="stand-in")
    )
    async with db.session() as s:
        await svc.create_collection(s, ORG, "help")
        ids = [
            (await svc.add_document(s, ORG, "help", text_=t, title=n, user_sub="demo")).id
            for n, t in DOCS.items()
        ]
    for doc_id in ids:  # the transaction above has committed, so the ingest job can see the rows
        await svc.ingest(doc_id)
    async with db.session() as s:
        hits = await svc.search(s, ORG, "help", question, k=2)
    context = "\n".join(f"[{n}] {h['title']}: {h['content']}" for n, h in enumerate(hits, start=1))
    prompt = f"Answer only from these sources:\n{context}\n\nQuestion: {question}"
    reply = await stand_in_chat([{"role": "system", "content": prompt}])
    await db.dispose()
    return {"answer": reply, "sources": [h["title"] for h in hits]}


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "can I get a refund on a returned pack"
    print(asyncio.run(answer(os.environ["DATABASE_URL"], q)))
