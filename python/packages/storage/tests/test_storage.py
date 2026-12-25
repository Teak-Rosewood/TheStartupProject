import asyncio
import base64
import json
import os
import struct
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from tsp.db import Database, scope_all_orgs, scope_org, upgrade
from tsp.storage import (
    LocalObjectStore,
    QuotaExceeded,
    S3ObjectStore,
    StoredFile,
    UploadPolicy,
    UploadRejected,
    Uploads,
    safe_filename,
)

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
APP_ROLE = "tsp_storage_app"  # an ordinary role, so row-level security binds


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


@pytest.fixture
async def db(tmp_path):
    d = Database(URL)
    try:
        await d.ping()
    except Exception:
        pytest.skip("no Postgres at TSP_TEST_DATABASE_URL")
    drop = "DROP TABLE IF EXISTS files, audit_log, alembic_version CASCADE"
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        await s.execute(text(drop))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    app = tmp_path / "migrations"
    (app / "versions").mkdir(parents=True)
    (app / "env.py").write_text("from tsp.db import run_alembic_env\nrun_alembic_env(None)\n")
    (app / "script.py.mako").write_text("")
    await asyncio.to_thread(upgrade, URL, app, modules=["tsp.audit", "tsp.storage"])
    stop = await run_as_app_role(d)
    yield d
    stop()
    async with d.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await s.execute(text(drop))
    await d.dispose()


@pytest.fixture
def store(tmp_path):
    return LocalObjectStore(tmp_path / "bucket")


def png(n: int) -> bytes:
    """``n`` bytes that start like a PNG file."""
    return (b"\x89PNG\r\n\x1a\n" + b"x" * n)[:n]


def uploads(store, **policy):
    return Uploads(store, UploadPolicy(**{"max_bytes": 1000, "org_quota_bytes": 2500, **policy}))


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\a b.png", "a_b.png"),
        (".htaccess", "htaccess"),
        ("", "file"),
        ("   ", "file"),
        ("naïve résumé.pdf", "na_ve_r_sum_.pdf"),
        ("a" * 300 + ".txt", ("a" * 96) + ".txt"),
    ],
)
def test_safe_filename(raw, expected):
    assert safe_filename(raw) == expected


async def test_policy_blocks_bad_types_and_sizes(db, store):
    up = uploads(store)
    async with db.session() as s:
        for ctype, size, msg in (
            ("application/x-msdownload", 10, "not accepted"),
            ("image/png", 5000, "between 1 byte"),
            ("image/png", 0, "between 1 byte"),
        ):
            with pytest.raises(UploadRejected, match=msg):
                await up.request_upload(s, "org1", "u1", "a.png", ctype, size)


async def test_keys_are_scoped_to_the_organization_and_unguessable(db, store):
    up = uploads(store)
    async with db.session() as s:
        a = await up.request_upload(s, "org1", "u1", "../../x/photo.png", "image/png", 100)
        b = await up.request_upload(s, "org1", "u1", "photo.png", "image/png", 100)
    ka, kb = a["upload"]["fields"]["key"], b["upload"]["fields"]["key"]
    assert ka.startswith("uploads/org1/") and ka.endswith("/photo.png") and ".." not in ka
    assert ka != kb  # same filename, different object


async def test_quota_counts_pending_and_ready_but_not_deleted(db, store):
    up = uploads(store)
    async with db.session() as s:
        first = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 1000)
        await up.request_upload(s, "org1", "u1", "b.png", "image/png", 1000)
        with pytest.raises(QuotaExceeded):
            await up.request_upload(s, "org1", "u1", "c.png", "image/png", 1000)  # 3000 > 2500
        await up.request_upload(
            s, "org2", "u9", "c.png", "image/png", 1000
        )  # another organization has its own allowance
        store.put(first["upload"]["fields"]["key"], png(10))
        await up.complete(s, "org1", first["file_id"])
        await up.delete(s, "org1", first["file_id"], "u1")
        await up.request_upload(
            s, "org1", "u1", "d.png", "image/png", 1000
        )  # deleting freed the space


async def test_complete_checks_what_actually_arrived(db, store):
    up = uploads(store)
    async with db.session() as s:
        r = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 100)
        fid = r["file_id"]
        key = r["upload"]["fields"]["key"]
        with pytest.raises(UploadRejected, match="not arrived"):
            await up.complete(s, "org1", fid)
        store.put(key, png(150))  # bigger than declared
        with pytest.raises(UploadRejected, match="does not match"):
            await up.complete(s, "org1", fid)
        assert (await s.get(StoredFile, fid)).status == "rejected"
        assert await store.head(key) is None  # the offending object was removed
        r2 = await up.request_upload(s, "org1", "u1", "b.png", "image/png", 100)
        store.put(r2["upload"]["fields"]["key"], png(100))
        done = await up.complete(s, "org1", r2["file_id"])
        assert (done.status, done.size) == ("ready", 100)
        assert (await up.complete(s, "org1", r2["file_id"])).status == "ready"  # idempotent


async def test_a_finished_upload_cannot_be_brought_back(db, store):
    """The signed upload link outlives a delete or a rejection, so the client can send the object
    again; ``complete`` must not turn such a file ready."""
    up = uploads(store)
    async with db.session() as s:
        gone = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 100)
        key = gone["upload"]["fields"]["key"]
        store.put(key, png(100))
        await up.complete(s, "org1", gone["file_id"])
        await up.delete(s, "org1", gone["file_id"], "admin")
        store.put(key, png(100))
        with pytest.raises(LookupError):
            await up.complete(s, "org1", gone["file_id"])
        assert (await s.get(StoredFile, gone["file_id"])).status == "deleted"

        bad = await up.request_upload(s, "org1", "u1", "b.png", "image/png", 100)
        key = bad["upload"]["fields"]["key"]
        store.put(key, png(150))
        with pytest.raises(UploadRejected):
            await up.complete(s, "org1", bad["file_id"])
        store.put(key, png(100))  # its share of the quota has been given back
        with pytest.raises(UploadRejected, match="request a new upload"):
            await up.complete(s, "org1", bad["file_id"])
        assert (await s.get(StoredFile, bad["file_id"])).status == "rejected"


async def test_other_organizations_cannot_touch_a_file(db, store):
    up = uploads(store)
    async with db.session() as s:
        r = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 10)
        store.put(r["upload"]["fields"]["key"], png(10))
        await up.complete(s, "org1", r["file_id"])
        for op in (
            up.complete(s, "org2", r["file_id"]),
            up.download_url(s, "org2", r["file_id"]),
            up.delete(s, "org2", r["file_id"], "u2"),
        ):
            with pytest.raises(LookupError):
                await op
        assert (await up.download_url(s, "org1", r["file_id"])).startswith("file://")


async def test_files_are_isolated_by_organization_in_the_database(db, store):
    up = uploads(store)
    async with db.session() as s:
        await up.request_upload(s, "org1", "u1", "a.png", "image/png", 10)
        await up.request_upload(s, "org2", "u2", "b.png", "image/png", 10)
    async with db.session() as s:
        names = select(StoredFile.filename).order_by(StoredFile.filename)
        assert (await s.execute(names)).scalars().all() == []  # no scope: nothing
        await scope_org(s, "org1")
        assert (await s.execute(names)).scalars().all() == ["a.png"]
        await scope_all_orgs(s)
        assert (await s.execute(names)).scalars().all() == ["a.png", "b.png"]
    async with db.session() as s:
        await scope_org(s, "org1")
        s.add(
            StoredFile(org_id="org2", user_sub="u", key="k", filename="x", content_type="t", size=1)
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.flush()
        await s.rollback()


async def test_scanner_can_reject_files(db, store):
    async def scan(f):
        return False

    up = Uploads(store, UploadPolicy(max_bytes=1000), scan=scan)
    async with db.session() as s:
        r = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 10)
        store.put(r["upload"]["fields"]["key"], png(10))
        with pytest.raises(UploadRejected, match="content check"):
            await up.complete(s, "org1", r["file_id"])
        assert await store.head(r["upload"]["fields"]["key"]) is None


async def test_compliance_export_and_erasure(db, store):
    up = uploads(store)
    reg = SimpleNamespace(ex={}, er={})
    reg.register_exporter = lambda n, f: reg.ex.__setitem__(n, f)
    reg.register_eraser = lambda n, f: reg.er.__setitem__(n, f)
    up.register_with_compliance(reg)
    async with db.session() as s:
        r = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 10)
        store.put(r["upload"]["fields"]["key"], png(10))
        await up.complete(s, "org1", r["file_id"])
        assert (await reg.ex["files"](s, "u1"))[0]["filename"] == "a.png"
        await reg.er["files"](s, "u1")
        assert await store.head(r["upload"]["fields"]["key"]) is None
        assert (await s.get(StoredFile, r["file_id"])).status == "deleted"


async def test_s3_signed_post_carries_the_limits_s3_will_enforce(monkeypatch):
    """Signing is offline, so the real policy document can be inspected without AWS."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIATESTTESTTESTTEST")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    post = await S3ObjectStore("my-bucket", "ap-south-1").presign_post(
        "uploads/org1/abc/a.png", "image/png", 5000, 300
    )
    assert post["url"].startswith("https://") and "my-bucket" in post["url"]
    policy = json.loads(base64.b64decode(post["fields"]["policy"]))
    conds = policy["conditions"]
    assert ["content-length-range", 1, 5000] in conds
    assert {"Content-Type": "image/png"} in conds and {"key": "uploads/org1/abc/a.png"} in conds
    assert {"x-amz-server-side-encryption": "AES256"} in conds
    assert post["fields"]["key"] == "uploads/org1/abc/a.png"
    url = await S3ObjectStore("my-bucket", "ap-south-1").presign_get(
        "uploads/org1/abc/a.png", 300, "../evil name.png"
    )
    assert (
        "X-Amz-Signature" in url
        and "attachment" in url
        and "evil_name.png" in url
        and ".." not in url.split("?")[1]
    )


def router_client(db, up):
    """The storage routes in a small app, with sign-in and membership stubbed out."""
    import httpx
    from fastapi import FastAPI
    from tsp.storage import build_router

    async def session():
        async with db.session() as s:
            yield s

    def account():
        return SimpleNamespace(sub="u1")

    def org_member(_role):
        return lambda: None

    app = FastAPI()
    app.include_router(build_router(up, account, org_member, session))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_a_rejected_upload_stays_rejected_through_the_api(db, store):
    up = uploads(store, org_quota_bytes=1000)
    async with router_client(db, up) as c:
        r = await c.post(
            "/orgs/org1/files", json={"filename": "a.png", "content_type": "image/png", "size": 900}
        )
        assert r.status_code == 201
        fid, key = r.json()["file_id"], r.json()["upload"]["fields"]["key"]
        store.put(key, png(950))  # bigger than declared
        r = await c.post(f"/orgs/org1/files/{fid}/complete")
        assert r.status_code == 422 and r.json()["detail"]["type"] == "upload_rejected"
        async with db.session() as s:
            await scope_org(s, "org1")
            assert (await s.get(StoredFile, fid)).status == "rejected"
        r = await c.post(  # the rejected file no longer holds the quota
            "/orgs/org1/files", json={"filename": "b.png", "content_type": "image/png", "size": 900}
        )
        assert r.status_code == 201


async def test_the_sweep_frees_the_quota_of_uploads_nobody_completed(db, store):
    from datetime import UTC, datetime, timedelta

    up = uploads(store, org_quota_bytes=2000)
    async with db.session() as s:
        old = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 1000)
        other_org = await up.request_upload(s, "org2", "u2", "a.png", "image/png", 1000)
        done = await up.request_upload(s, "org1", "u1", "b.png", "image/png", 500)
        store.put(done["upload"]["fields"]["key"], png(500))
        await up.complete(s, "org1", done["file_id"])
        store.put(old["upload"]["fields"]["key"], png(10))  # arrived, never completed
        with pytest.raises(QuotaExceeded):
            await up.request_upload(s, "org1", "u1", "c.png", "image/png", 1000)
    async with db.session() as s:
        await scope_all_orgs(s)
        await s.execute(
            text("UPDATE files SET created_at = now() - interval '2 hours' WHERE status <> 'ready'")
        )
    later = datetime.now(UTC) + timedelta(hours=1)
    async with db.session() as s:
        assert await up.sweep_abandoned(s, now=datetime.now(UTC) - timedelta(hours=2)) == 0
        assert await up.sweep_abandoned(s) == 2  # both organizations, ready files untouched
        assert await up.sweep_abandoned(s, now=later) == 0  # nothing pending is left
    async with db.session() as s:
        await scope_all_orgs(s)
        status = dict((await s.execute(select(StoredFile.id, StoredFile.status))).tuples().all())
    assert status == {
        old["file_id"]: "abandoned",
        other_org["file_id"]: "abandoned",
        done["file_id"]: "ready",
    }
    assert await store.head(old["upload"]["fields"]["key"]) is None
    assert await store.head(done["upload"]["fields"]["key"]) is not None
    async with db.session() as s:
        await up.request_upload(s, "org1", "u1", "c.png", "image/png", 1000)  # quota freed


async def test_a_pending_upload_is_never_swept_before_its_link_expires(db, store):
    up = uploads(store, abandon_after_seconds=0, url_ttl_seconds=600)
    async with db.session() as s:
        await up.request_upload(s, "org1", "u1", "a.png", "image/png", 10)
    async with db.session() as s:
        assert await up.sweep_abandoned(s) == 0


def test_the_sweep_job_is_registered_hourly(store):
    from tsp.storage import SWEEP, register_jobs

    jobs, schedules = {}, {}
    registry = SimpleNamespace(
        job=lambda name: lambda fn: jobs.setdefault(name, fn),
        schedule=lambda name, spec, job: schedules.setdefault(name, (spec, job)),
    )
    register_jobs(registry, uploads(store))
    assert SWEEP in jobs and schedules == {"storage-sweep": ("every 1h", SWEEP)}


EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


class FakeClamd:
    """Speaks enough of clamd's protocol (zINSTREAM, zPING) to test the scanner: it finds the
    EICAR test string, and can be told to answer with an error."""

    def __init__(self):
        self.answer_error = False
        self.chunks: list[int] = []
        self.server = None

    async def handle(self, reader, writer):
        command = await reader.readuntil(b"\0")
        if command == b"zPING\0":
            writer.write(b"PONG\0")
        else:
            data = b""
            while True:
                (n,) = struct.unpack(">I", await reader.readexactly(4))
                if n == 0:
                    break
                self.chunks.append(n)
                data += await reader.readexactly(n)
            if self.answer_error:
                writer.write(b"INSTREAM size limit exceeded. ERROR\0")
            elif EICAR in data:
                writer.write(b"stream: Eicar-Test-Signature FOUND\0")
            else:
                writer.write(b"stream: OK\0")
        await writer.drain()
        writer.close()

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()


async def upload(up, s, store, body: bytes, name="a.pdf"):
    r = await up.request_upload(s, "org1", "u1", name, "application/pdf", len(body))
    store.put(r["upload"]["fields"]["key"], body)
    return r["file_id"], r["upload"]["fields"]["key"]


async def test_clamd_passes_clean_files_and_rejects_infected_ones(db, store):
    from tsp.storage import ClamdScanner

    async with FakeClamd() as clamd:
        scanner = ClamdScanner(store, "127.0.0.1", clamd.port)
        up = Uploads(store, UploadPolicy(max_bytes=500_000), scan=scanner)
        async with db.session() as s:
            clean, _ = await upload(up, s, store, b"%PDF-" + b"x" * 200_000)
            assert (await up.complete(s, "org1", clean)).status == "ready"
            assert clamd.chunks == [65536, 65536, 65536, 200_005 - 3 * 65536]  # streamed in chunks
            bad, key = await upload(up, s, store, b"%PDF-" + EICAR)
            with pytest.raises(UploadRejected, match="content check"):
                await up.complete(s, "org1", bad)
            assert (await s.get(StoredFile, bad)).status == "rejected"
            assert await store.head(key) is None
        assert await scanner.ping()


async def test_clamd_trouble_leaves_the_upload_pending_for_a_retry(db, store):
    from tsp.storage import ClamdScanner, ScanUnavailable

    async with FakeClamd() as clamd:
        port = clamd.port
        up = Uploads(
            store, UploadPolicy(max_bytes=1000), scan=ClamdScanner(store, "127.0.0.1", port)
        )
        async with db.session() as s:
            fid, key = await upload(up, s, store, b"%PDF-fine")
            clamd.answer_error = True
            with pytest.raises(ScanUnavailable, match="ERROR"):
                await up.complete(s, "org1", fid)
            assert (await s.get(StoredFile, fid)).status == "pending"
            assert await store.head(key) is not None
    down = ClamdScanner(store, "127.0.0.1", port, timeout=2)  # the daemon is gone now
    assert not await down.ping()
    up = Uploads(store, UploadPolicy(max_bytes=1000), scan=down)
    async with router_client(db, up) as c:
        r = await c.post(f"/orgs/org1/files/{fid}/complete")
        assert r.status_code == 503 and r.json()["detail"]["type"] == "scan_unavailable"
    async with FakeClamd() as clamd:  # back up: the same upload completes
        up = Uploads(
            store,
            UploadPolicy(max_bytes=1000),
            scan=ClamdScanner(store, "127.0.0.1", clamd.port),
        )
        async with db.session() as s:
            assert (await up.complete(s, "org1", fid)).status == "ready"


@pytest.mark.parametrize(
    ("ctype", "body", "ok"),
    [
        ("image/png", b"\x89PNG\r\n\x1a\n...", True),
        ("image/png", b"<html><script>alert(1)</script>", False),
        ("image/jpeg", b"\xff\xd8\xff\xe0...", True),
        ("image/jpeg", b"\x89PNG\r\n\x1a\n...", False),
        ("image/webp", b"RIFF\x10\x00\x00\x00WEBPVP8 ", True),
        ("image/webp", b"RIFF\x10\x00\x00\x00WAVEfmt ", False),
        ("image/gif", b"GIF89a...", True),
        ("application/pdf", b"%PDF-1.7\n...", True),
        ("application/pdf", b"\xef\xbb\xbf junk %PDF-1.4\n", True),
        ("application/pdf", b"MZ\x90\x00 not a pdf", False),
        ("text/plain", "na\u00efve caf\u00e9\n".encode(), True),
        ("text/plain", b"\xff\xfe\x00h\x00i", False),
        ("text/csv", b"a,b\n1,2\n", True),
        ("text/csv", b"a,b\n\x00\x01", False),
        ("text/csv; charset=utf-8", b"a,b\n", True),
        ("application/zip", b"anything", True),  # no check for this type
    ],
)
def test_content_matches(ctype, body, ok):
    from tsp.storage import content_matches

    assert content_matches(ctype, body) is ok


async def test_a_file_that_is_not_its_declared_type_is_rejected(db, store):
    up = uploads(store)
    async with db.session() as s:
        r = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 100)
        key = r["upload"]["fields"]["key"]
        store.put(key, b"<svg onload=alert(1)>" + b" " * 50)
        with pytest.raises(UploadRejected, match="not a image/png file"):
            await up.complete(s, "org1", r["file_id"])
        assert (await s.get(StoredFile, r["file_id"])).status == "rejected"
        assert await store.head(key) is None
        r = await up.request_upload(s, "org1", "u1", "b.png", "image/png", 100)
        store.put(r["upload"]["fields"]["key"], png(80))
        assert (await up.complete(s, "org1", r["file_id"])).status == "ready"


async def test_the_content_check_can_be_turned_off(db, store):
    up = uploads(store, check_content=False)
    async with db.session() as s:
        r = await up.request_upload(s, "org1", "u1", "a.png", "image/png", 100)
        store.put(r["upload"]["fields"]["key"], b"not really a png")
        assert (await up.complete(s, "org1", r["file_id"])).status == "ready"


async def test_members_can_list_their_organizations_ready_files(db, store):
    up = uploads(store)
    async with router_client(db, up) as c:
        ids = []
        for name in ("a.png", "b.png", "c.png"):
            r = await c.post(
                "/orgs/org1/files",
                json={"filename": name, "content_type": "image/png", "size": 100},
            )
            ids.append((r.json()["file_id"], r.json()["upload"]["fields"]["key"]))
        for fid, key in ids[:2]:
            store.put(key, png(80))
            assert (await c.post(f"/orgs/org1/files/{fid}/complete")).status_code == 200
        r = await c.post(
            "/orgs/org2/files", json={"filename": "z.png", "content_type": "image/png", "size": 50}
        )
        store.put(r.json()["upload"]["fields"]["key"], png(50))
        await c.post(f"/orgs/org2/files/{r.json()['file_id']}/complete")
        assert (await c.delete(f"/orgs/org1/files/{ids[1][0]}")).status_code == 204

        r = await c.get("/orgs/org1/files")
        assert r.status_code == 200
        body = r.json()
        # Only the ready file: the pending upload, the deleted file and org2's file are left out.
        assert [(f["id"], f["filename"], f["size"]) for f in body["files"]] == [
            (ids[0][0], "a.png", 80)
        ]
        assert body["used_bytes"] == 80 + 100  # the pending upload still holds its quota
        assert body["quota_bytes"] == 2500 and body["max_bytes"] == 1000
        assert "image/png" in body["allowed_types"]
        assert body["allowed_types"] == sorted(body["allowed_types"])
        assert (await c.get("/orgs/org1/files?limit=0")).status_code == 422


async def test_quota_report_and_download_link_lifetime(db, store):
    seen: list[int] = []
    real = store.presign_get

    async def spy(key, ttl, filename=None):
        seen.append(ttl)
        return await real(key, ttl, filename)

    store.presign_get = spy  # type: ignore[method-assign]
    up = uploads(store)
    async with router_client(db, up) as c:
        made = []
        for name, size in (("a.png", 100), ("b.png", 300)):
            r = await c.post(
                "/orgs/org1/files",
                json={"filename": name, "content_type": "image/png", "size": size},
            )
            made.append((r.json()["file_id"], r.json()["upload"]["fields"]["key"], size))
        for fid, key, size in made:
            store.put(key, png(size))
            await c.post(f"/orgs/org1/files/{fid}/complete")
        await c.post(
            "/orgs/org1/files",
            json={"filename": "c.pdf", "content_type": "application/pdf", "size": 50},
        )  # still pending
        r = await c.get("/orgs/org1/storage/quota")
        assert r.status_code == 200
        body = r.json()
        assert body["used_bytes"] == 450 and body["quota_bytes"] == 2500
        assert body["percent_used"] == 18.0 and body["free_bytes"] == 2050
        assert body["ready"] == {"files": 2, "bytes": 400}
        assert body["pending"] == {"files": 1, "bytes": 50}
        assert [t["content_type"] for t in body["by_type"]] == ["image/png", "application/pdf"]
        assert [f["filename"] for f in body["largest"]] == ["b.png", "a.png"]
        other = await c.get("/orgs/org2/storage/quota")
        assert other.json()["used_bytes"] == 0 and other.json()["largest"] == []

        fid = made[0][0]
        await c.get(f"/orgs/org1/files/{fid}/download")
        await c.get(f"/orgs/org1/files/{fid}/download?ttl=30")
        await c.get(f"/orgs/org1/files/{fid}/download?ttl=999999")
        assert seen[0] == up.policy.url_ttl_seconds
        assert seen[1] == 30
        assert seen[2] == up.policy.url_ttl_seconds  # a caller cannot lengthen the link
        assert (await c.get(f"/orgs/org1/files/{fid}/download?ttl=0")).status_code == 422
