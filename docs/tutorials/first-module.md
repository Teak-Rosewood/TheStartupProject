# Build your first module

A small module, `tsp-notes`, built the way every kit module is: a package under the shared `tsp` namespace, one table that belongs to an organization, a migration that turns on row-level security, a service that scopes every transaction to one organization, and a test that proves another organization cannot see its rows.

Every code block below that starts with a `file=` path is real: `python/examples/tests/test_tutorial_first_module.py` writes them to a scratch folder, migrates a scratch database and runs the final test, so this page cannot drift from the kit. Run the same steps by hand in `python/packages/notes/` to keep the module.

## 1. Layout

```text
python/packages/notes/
  pyproject.toml
  src/tsp/notes/__init__.py      <- no src/tsp/__init__.py: `tsp` is a namespace shared by all modules
  src/tsp/notes/models.py
  src/tsp/notes/service.py
  src/tsp/notes/migrations/versions/notes_0001_notes.py
  tests/test_notes.py
```

`uv sync` picks the package up through the workspace glob in `python/pyproject.toml`; nothing to register.

```toml file=pyproject.toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "tsp-notes"
version = "0.3.0"
description = "Short notes that belong to an organization."
requires-python = ">=3.13"
license = { text = "MIT" }
dependencies = ["sqlalchemy[asyncio]>=2", "tsp-db"]

[tool.uv.sources]
tsp-db = { workspace = true }

[tool.hatch.build.targets.wheel]
packages = ["src/tsp"]
```

Every package in a release shares one version (the number in the repository's `VERSION` file; `make docs-check` fails when they differ), and lists the kit packages it needs as dependencies; `make docs-graph` draws them in [the architecture page](../architecture.md).

## 2. The model

A table of tenant data has an `org_id` column. The kit's rule is that every query filters on it, and Postgres checks it again (step 3).

```python file=src/tsp/notes/models.py
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from tsp.db import Base


class Note(Base):
    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    org_id: Mapped[str] = mapped_column(Text, index=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

## 3. The migration, with row-level security

A module keeps its migrations on a branch of its own, named `<module>_NNNN`, and exposes the folder with `migrations_path()`. A new tenant table must call `org_policy_sql`; the kit's `test_row_security_coverage.py` fails until it does.

```python file=src/tsp/notes/__init__.py
"""Short notes that belong to an organization."""

from pathlib import Path

from .models import Note
from .service import Notes

__all__ = ["Note", "Notes", "migrations_path"]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.notes"])``."""
    return Path(__file__).parent / "migrations" / "versions"
```

```python file=src/tsp/notes/migrations/versions/notes_0001_notes.py
"""notes

Revision ID: notes_0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from tsp.db import drop_org_policy_sql, org_policy_sql

revision = "notes_0001"
down_revision = None
branch_labels = ("notes",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notes",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_notes_org_id", "notes", ["org_id"])
    for statement in org_policy_sql("notes"):
        op.execute(statement)


def downgrade() -> None:
    for statement in drop_org_policy_sql("notes"):
        op.execute(statement)
    op.drop_table("notes")
```

## 4. The service

The service takes a session, says which organization the transaction is for with `scope_org`, and filters on `org_id` as well. The policy is the second lock; the filter is the first.

```python file=src/tsp/notes/service.py
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.db import scope_org

from .models import Note


class Notes:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def add(self, org_id: str, body: str) -> Note:
        await scope_org(self.session, org_id)
        note = Note(org_id=org_id, body=body)
        self.session.add(note)
        await self.session.flush()
        return note

    async def list(self, org_id: str) -> list[Note]:
        await scope_org(self.session, org_id)
        rows = await self.session.execute(
            select(Note).where(Note.org_id == org_id).order_by(Note.id)
        )
        return list(rows.scalars())
```

## 5. The test

Tests connect as a superuser, and Postgres does not apply row-level security to superusers. So the test migrates as the owner, creates an ordinary role with `provision_app_role`, and runs the service as that role. A service that forgets to scope, or a table without a policy, then fails here and not in production.

```python file=tests/test_notes.py
import asyncio
import os
import tempfile
from pathlib import Path

from sqlalchemy import text
from tsp.db import Database, provision_app_role, upgrade, url_as
from tsp.notes import Notes

OWNER = os.environ["DATABASE_URL"]
APP = url_as(OWNER, "notes_app", "notes-app-password")


def migrate() -> None:
    folder = Path(tempfile.mkdtemp()) / "migrations"
    (folder / "versions").mkdir(parents=True)
    (folder / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (folder / "script.py.mako").write_text("")
    upgrade(OWNER, folder, modules=["tsp.notes"])
    provision_app_role(OWNER, APP)


async def test_each_organization_sees_only_its_own_notes():
    await asyncio.to_thread(migrate)
    db = Database(APP)
    async with db.session() as s:
        await Notes(s).add("org-a", "buy milk")
        await Notes(s).add("org-b", "call the bank")
    async with db.session() as s:
        assert [n.body for n in await Notes(s).list("org-a")] == ["buy milk"]
    async with db.session() as s:
        # Ask for org-b's rows while scoped to org-a: the policy hides them even without a filter.
        await Notes(s).list("org-a")
        seen = (await s.execute(text("SELECT count(*) FROM notes"))).scalar_one()
        assert seen == 1
    await db.dispose()
```

Run it with `DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/notes uv run pytest packages/notes` against a fresh database (`docker compose up -d postgres`; create the database first).

## 6. Wire it in

- Add the module to the migration list of the app that uses it (`TSP_MIGRATE_MODULES` in the sample API's Dockerfile) and to its `pyproject.toml` dependencies.
- List the package in the README module table and in `docs/aws/13-library-modules.md` (`make docs-check` fails until you do).
- Add a page `docs/modules/notes.md` and a line to `CHANGELOG.md` and, if it changes what is built, `docs/status.md`.
- Settings you read from the environment go in `docs/settings.md`.
