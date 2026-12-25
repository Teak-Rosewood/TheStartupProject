"""Evidence for a SOC 2 or ISO 27001 audit, collected each month and kept.

A *collector* is an async function ``(session, period) -> JSON``. Other modules register their own
with :meth:`tsp.compliance.Compliance.register_evidence`, so this module never imports them.

* A ``snapshot`` collector records how things stand now (members, keys, database settings) and
  runs once in each month.
* An ``activity`` collector records what happened in a month (staff actions, scan results) and
  runs once after that month has ended.

Rows go to the append-only ``evidence`` table with the SHA-256 of their content. Evidence holds
pseudonymous user ids, never names or email addresses, so that erasing a person does not have to
rewrite it. :func:`export_zip` packs one month for an auditor.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
import zipfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import AuditLog
from tsp.db.rls import all_orgs_scope

from .controls import CONTROLS
from .models import Consent, DataRequest, Evidence

log = logging.getLogger(__name__)

SNAPSHOT = "snapshot"
ACTIVITY = "activity"
STAFF_ROLES = ("support", "finance", "superadmin", "staff")
_PERIOD = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_ACCESS_PREFIXES = ("org.", "api_key.", "user.", "webhook.")
# Spreadsheet programs run a cell that starts with one of these as a formula.
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True, order=True)
class Period:
    """A calendar month in UTC, written ``2026-12``."""

    year: int
    month: int

    @classmethod
    def of(cls, when: datetime) -> Period:
        when = when.astimezone(UTC)
        return cls(when.year, when.month)

    @classmethod
    def parse(cls, value: str) -> Period:
        m = _PERIOD.match(value)
        if not m or int(m.group(1)) < 1:
            raise ValueError("a period looks like 2026-12")
        return cls(int(m.group(1)), int(m.group(2)))

    @property
    def name(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    @property
    def start(self) -> datetime:
        return datetime(self.year, self.month, 1, tzinfo=UTC)

    @property
    def end(self) -> datetime:
        """The first moment after the month."""
        if self.month == 12:
            return datetime(self.year + 1, 1, 1, tzinfo=UTC)
        return datetime(self.year, self.month + 1, 1, tzinfo=UTC)

    def previous(self) -> Period:
        return Period.of(self.start - timedelta(days=1))


Collector = Callable[[AsyncSession, Period], Awaitable[Any]]


@dataclass(frozen=True)
class Registered:
    fn: Collector
    kind: str


@dataclass
class CollectResult:
    saved: list[str]  # "collector 2026-12"
    failed: dict[str, str]  # collector name -> error type


def register(collectors: dict[str, Registered], name: str, fn: Collector, kind: str) -> None:
    if not _NAME.match(name):
        raise ValueError(f"evidence collector name {name!r} must be lower case letters and -")
    if kind not in (SNAPSHOT, ACTIVITY):
        raise ValueError(f"evidence collector kind must be {SNAPSHOT!r} or {ACTIVITY!r}")
    collectors[name] = Registered(fn, kind)


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"evidence must be JSON: cannot store {type(value).__name__}")


def canonical(data: Any) -> bytes:
    """The bytes that are hashed and exported: sorted keys, so the same data reads the same."""
    return json.dumps(
        data, default=_plain, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()


async def _have(session: AsyncSession, name: str, period: Period, kind: str) -> bool:
    q = select(Evidence.id).where(Evidence.collector == name, Evidence.period == period.name)
    if kind == ACTIVITY:
        # A collection made while the month was still running does not count.
        q = q.where(Evidence.collected_at >= period.end)
    return (await session.execute(q.limit(1))).first() is not None


async def collect(
    session: AsyncSession,
    collectors: Mapping[str, Registered],
    *,
    now: datetime | None = None,
    everything: bool = False,
) -> CollectResult:
    """Run the collectors that are due and add their rows. The caller commits.

    Due means: a snapshot not yet taken this month, or an activity collector with no complete
    record of last month. With ``everything``, every collector runs for the current month whether
    or not it has run before (an auditor asking for today's state). One collector failing does not
    stop the others."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    current = Period.of(now)
    result = CollectResult([], {})
    async with all_orgs_scope(session):
        for name, reg in sorted(collectors.items()):
            period = current if everything or reg.kind == SNAPSHOT else current.previous()
            if not everything and await _have(session, name, period, reg.kind):
                continue
            try:
                async with session.begin_nested():
                    body = canonical(await reg.fn(session, period))
                    session.add(
                        Evidence(
                            period=period.name,
                            collector=name,
                            collected_at=now,
                            data=json.loads(body),
                            sha256=hashlib.sha256(body).hexdigest(),
                        )
                    )
            except Exception as e:
                log.exception("evidence collector %s failed", name)
                result.failed[name] = type(e).__name__
            else:
                result.saved.append(f"{name} {period.name}")
    return result


async def rows_for(session: AsyncSession, period: Period) -> list[Evidence]:
    q = (
        select(Evidence)
        .where(Evidence.period == period.name)
        .order_by(Evidence.collector, Evidence.collected_at, Evidence.id)
    )
    return list((await session.execute(q)).scalars())


async def periods(session: AsyncSession, limit: int = 36) -> list[tuple[str, int]]:
    """Months that have evidence, newest first, with the number of records."""
    q = (
        select(Evidence.period, func.count())
        .group_by(Evidence.period)
        .order_by(Evidence.period.desc())
        .limit(limit)
    )
    return [(p, int(n)) for p, n in (await session.execute(q)).all()]


def control_status(collected: set[str]) -> list[dict[str, Any]]:
    """Each control with what the month holds for it: ``collected``, ``partial``, ``missing``, or
    ``manual`` when only a person can show it."""
    out = []
    for c in CONTROLS:
        have = [n for n in c.collectors if n in collected]
        if not c.collectors:
            status = "manual"
        elif len(have) == len(c.collectors):
            status = "collected"
        else:
            status = "partial" if have else "missing"
        out.append(
            {
                "id": c.id,
                "title": c.title,
                "soc2": list(c.soc2),
                "iso27001": list(c.iso27001),
                "how": c.how,
                "status": status,
                "collectors": list(c.collectors),
                "missing": [n for n in c.collectors if n not in collected],
                "manual": c.manual,
            }
        )
    return out


def _cell(value: Any) -> str:
    s = "; ".join(value) if isinstance(value, list) else str(value)
    return "'" + s if s.startswith(_FORMULA) else s


_README = """Evidence for {period} (UTC), written {generated}.

controls.csv / controls.json  the controls, what covers each and what is still manual
evidence/                     one JSON file per collection
manifest.json                 the SHA-256 of every file here, as recorded when it was collected

A status of "collected" means a record exists, not that the control passed: read the record.
User ids are pseudonymous; the staff console shows who an id belongs to.
"""


async def export_zip(
    session: AsyncSession, period: Period, *, now: datetime | None = None
) -> bytes:
    """One month as a zip file for an auditor."""
    generated = (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")
    rows = await rows_for(session, period)
    controls = control_status({r.collector for r in rows})
    files: list[dict[str, Any]] = []
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:

        def add(path: str, content: bytes, **extra: Any) -> None:
            z.writestr(path, content)
            files.append({"path": path, "sha256": hashlib.sha256(content).hexdigest(), **extra})

        for r in rows:
            stamp = r.collected_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
            body = canonical(r.data)
            add(
                f"evidence/{r.collector}-{stamp}-{r.id}.json",
                body,
                collector=r.collector,
                collected_at=r.collected_at,
                recorded_sha256=r.sha256,
                unchanged=hashlib.sha256(body).hexdigest() == r.sha256,
            )
        add("controls.json", canonical(controls))
        table = io.StringIO()
        columns = ("id", "title", "soc2", "iso27001", "status", "how", "missing", "manual")
        writer = csv.writer(table)
        writer.writerow(columns)
        for c in controls:
            writer.writerow([_cell(c[k]) for k in columns])
        add("controls.csv", table.getvalue().encode())
        add("README.txt", _README.format(period=period.name, generated=generated).encode())
        z.writestr(
            "manifest.json",
            canonical({"period": period.name, "generated_at": generated, "files": files}),
        )
    return buffer.getvalue()


# -- built-in collectors ---------------------------------------------------------------------


def _in(column: Any, period: Period) -> Any:
    return (column >= period.start) & (column < period.end)


def _audit_entry(row: AuditLog) -> dict[str, Any]:
    meta = row.meta or {}
    return {
        "at": row.ts,
        "actor": row.actor_sub,
        "actor_role": row.actor_role,
        "action": row.action,
        "target_type": row.target_type,
        "target_id": row.target_id,
        # Only these two keys: other details can hold personal data.
        "reason": meta.get("reason"),
        "role": meta.get("role"),
    }


async def admin_actions(session: AsyncSession, period: Period) -> Any:
    q = (
        select(AuditLog)
        .where(
            _in(AuditLog.ts, period),
            or_(AuditLog.actor_role.in_(STAFF_ROLES), AuditLog.action.startswith("admin.")),
        )
        .order_by(AuditLog.id)
    )
    return {"entries": [_audit_entry(r) for r in (await session.execute(q)).scalars()]}


async def access_changes(session: AsyncSession, period: Period) -> Any:
    q = (
        select(AuditLog)
        .where(
            _in(AuditLog.ts, period),
            or_(*(AuditLog.action.startswith(p, autoescape=True) for p in _ACCESS_PREFIXES)),
        )
        .order_by(AuditLog.id)
    )
    return {"entries": [_audit_entry(r) for r in (await session.execute(q)).scalars()]}


async def audit_summary(session: AsyncSession, period: Period) -> Any:
    q = (
        select(AuditLog.action, AuditLog.actor_role, func.count())
        .where(_in(AuditLog.ts, period))
        .group_by(AuditLog.action, AuditLog.actor_role)
        .order_by(AuditLog.action, AuditLog.actor_role)
    )
    counts = [
        {"action": a, "actor_role": role, "count": int(n)}
        for a, role, n in (await session.execute(q)).all()
    ]
    return {"total": sum(c["count"] for c in counts), "counts": counts}


async def data_requests(session: AsyncSession, period: Period) -> Any:
    q = (
        select(DataRequest)
        .where(
            or_(
                _in(DataRequest.requested_at, period),
                _in(DataRequest.completed_at, period),
                DataRequest.status == "pending",  # still open when collected
                and_(DataRequest.kind == "delete", DataRequest.status == "failed"),
            )
        )
        .order_by(DataRequest.requested_at, DataRequest.id)
    )
    return {
        "requests": [
            {
                "id": r.id,
                "kind": r.kind,
                "status": r.status,
                "requested_at": r.requested_at,
                "scheduled_for": r.scheduled_for,
                "completed_at": r.completed_at,
            }
            for r in (await session.execute(q)).scalars()
        ]
    }


async def consents(session: AsyncSession, period: Period) -> Any:
    q = (
        select(Consent.document, Consent.version, func.count())
        .where(_in(Consent.accepted_at, period))
        .group_by(Consent.document, Consent.version)
        .order_by(Consent.document, Consent.version)
    )
    return {
        "accepted": [
            {"document": d, "version": v, "count": int(n)}
            for d, v, n in (await session.execute(q)).all()
        ]
    }


async def database_controls(session: AsyncSession, period: Period) -> Any:
    """What Postgres itself says about the role the app connects as, row-level security and the
    triggers that make the audit and evidence tables append-only."""
    role = (
        await session.execute(
            text(
                "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb"
                " FROM pg_roles WHERE rolname = current_user"
            )
        )
    ).one()
    secured = await session.execute(
        text(
            "SELECT c.relname, c.relforcerowsecurity,"
            " (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid)"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relrowsecurity"
            " ORDER BY c.relname"
        )
    )
    open_tables = await session.execute(
        text(
            "SELECT c.relname FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'org_id'"
            " AND NOT a.attisdropped"
            " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relrowsecurity"
            " ORDER BY c.relname"
        )
    )
    triggers = await session.execute(
        text(
            "SELECT c.relname, t.tgname, t.tgenabled <> 'D' FROM pg_trigger t"
            " JOIN pg_class c ON c.oid = t.tgrelid"
            " WHERE NOT t.tgisinternal AND c.relname IN ('audit_log', 'evidence')"
            " ORDER BY c.relname, t.tgname"
        )
    )
    return {
        "role": {
            "name": role[0],
            "superuser": role[1],
            "bypasses_row_level_security": role[2],
            "can_create_roles": role[3],
            "can_create_databases": role[4],
        },
        "row_level_security": [
            {"table": t, "forced": forced, "policies": int(n)} for t, forced, n in secured.all()
        ],
        "tables_with_org_id_without_row_level_security": [t for (t,) in open_tables.all()],
        "append_only_triggers": [
            {"table": t, "trigger": name, "enabled": on} for t, name, on in triggers.all()
        ],
    }


BUILT_IN: tuple[tuple[str, Collector, str], ...] = (
    ("access-changes", access_changes, ACTIVITY),
    ("admin-actions", admin_actions, ACTIVITY),
    ("audit-summary", audit_summary, ACTIVITY),
    ("consents", consents, ACTIVITY),
    ("data-requests", data_requests, ACTIVITY),
    ("database-controls", database_controls, SNAPSHOT),
)


def github_runs(
    repo: str,
    workflow: str,
    *,
    token: str | None = None,
    http: httpx.AsyncClient | None = None,
    api: str = "https://api.github.com",
) -> Collector:
    """A collector for the month's runs of one GitHub Actions workflow. ``repo`` is
    ``owner/name``; a private repository needs a ``token`` that may read Actions."""
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
        raise ValueError("the evidence repository is written owner/name")
    url = f"{api}/repos/{repo}/actions/workflows/{workflow}/runs"
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    async def runs(client: httpx.AsyncClient, period: Period) -> Any:
        last = period.end - timedelta(days=1)
        params = {"created": f"{period.start:%Y-%m-%d}..{last:%Y-%m-%d}", "per_page": "100"}
        found: list[dict[str, Any]] = []
        total = 0
        for page in range(1, 11):  # GitHub answers at most 1000 runs for a filtered list
            r = await client.get(url, params={**params, "page": str(page)}, headers=headers)
            r.raise_for_status()
            body = r.json()
            total = int(body.get("total_count", 0))
            batch = body.get("workflow_runs", [])
            found += [
                {
                    k: run.get(k)
                    for k in (
                        "id",
                        "event",
                        "head_branch",
                        "head_sha",
                        "status",
                        "conclusion",
                        "created_at",
                        "html_url",
                    )
                }
                for run in batch
            ]
            if len(batch) < 100:
                break
        return {
            "repository": repo,
            "workflow": workflow,
            "total": total,
            "truncated": total > len(found),
            "runs": found,
        }

    async def collector(session: AsyncSession, period: Period) -> Any:
        if http is not None:
            return await runs(http, period)
        async with httpx.AsyncClient(timeout=20) as client:
            return await runs(client, period)

    return collector
