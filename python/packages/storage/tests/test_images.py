import asyncio
import io
import os

import pytest
from PIL import Image
from sqlalchemy import text
from tsp.db import Database, upgrade
from tsp.jobs import JobRegistry
from tsp.storage import (
    DERIVE,
    MEDIUM,
    THUMBNAIL,
    DerivativeSpec,
    ImageRefused,
    LocalObjectStore,
    UploadPolicy,
    Uploads,
    make_derivative,
    register_derive_job,
)
from tsp.storage.images import derivative_key

URL = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")


def picture(w=800, h=400, mode="RGB", fmt="PNG", exif_orientation=None) -> bytes:
    im = Image.new(mode, (w, h), (200, 30, 30, 255) if mode == "RGBA" else (200, 30, 30))
    out = io.BytesIO()
    kw = {}
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        exif[0x010F] = "CameraMaker"
        kw["exif"] = exif
    im.save(out, format=fmt, **kw)
    return out.getvalue()


def open_image(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_a_picture_is_fitted_inside_the_box_and_never_enlarged():
    d = make_derivative(picture(800, 400), THUMBNAIL)
    assert (d.width, d.height) == (256, 128) and open_image(d.data).format == "WEBP"
    small = make_derivative(picture(100, 50), THUMBNAIL)
    assert (small.width, small.height) == (100, 50)  # not enlarged
    assert make_derivative(picture(2000, 3000), MEDIUM).height == 1024


def test_rotation_is_applied_and_metadata_is_dropped():
    raw = picture(400, 200, fmt="JPEG", exif_orientation=6)  # stored sideways: shown rotated
    assert open_image(raw).getexif().get(0x010F) == "CameraMaker"
    d = make_derivative(raw, DerivativeSpec("t", 1000, 1000, "jpeg"))
    assert (d.width, d.height) == (200, 400)
    assert not open_image(d.data).getexif()  # no camera or position data left


def test_transparency_survives_in_webp_and_is_flattened_for_jpeg():
    im = Image.new("RGBA", (50, 50), (200, 30, 30, 255))
    im.putpixel((0, 0), (0, 0, 0, 0))  # one see-through pixel
    out = io.BytesIO()
    im.save(out, format="PNG")
    raw = out.getvalue()
    assert open_image(make_derivative(raw, THUMBNAIL).data).mode == "RGBA"
    jpeg = make_derivative(raw, DerivativeSpec("j", 64, 64, "jpeg"))
    assert open_image(jpeg.data).mode == "RGB" and jpeg.spec.extension == "jpg"


def test_pictures_that_cannot_be_processed_are_refused_early():
    for bad in (b"not an image", b"", b"\x89PNG\r\n\x1a\ntruncated"):
        with pytest.raises(ImageRefused):
            make_derivative(bad, THUMBNAIL)
    with pytest.raises(ImageRefused, match="too many pixels"):
        make_derivative(picture(400, 400), THUMBNAIL, max_pixels=1000)
    with pytest.raises(ImageRefused, match="too large"):
        make_derivative(picture(400, 400), THUMBNAIL, max_input_bytes=10)


def test_specs_are_validated():
    for kw in (
        {"name": "bad name"},
        {"name": "a", "width": 0},
        {"name": "a", "height": 9000},
        {"name": "a", "format": "gif"},
        {"name": "a", "quality": 0},
    ):
        with pytest.raises(ValueError):
            DerivativeSpec(**{"width": 10, "height": 10, **kw})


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
    yield d
    async with d.session() as s:
        await s.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await s.execute(text(drop))
    await d.dispose()


async def ready_file(up, s, store, data, ctype="image/png"):
    made = await up.request_upload(s, "org1", "u1", "a.png", ctype, len(data))
    store.put(made["upload"]["fields"]["key"], data)
    f = await up.complete(s, "org1", made["file_id"])
    return f


async def test_derive_stores_copies_next_to_the_file_and_delete_removes_them(db, tmp_path):
    store = LocalObjectStore(tmp_path / "bucket")
    up = Uploads(store, UploadPolicy(), derivatives=(THUMBNAIL, MEDIUM))
    raw = picture(1500, 1000)
    async with db.session() as s:
        f = await ready_file(up, s, store, raw)
        made = await up.derive(s, "org1", f.id)
        assert [(d.spec.name, d.width) for d in made] == [("thumb", 256), ("medium", 1024)]
        assert await store.head(derivative_key(f.key, THUMBNAIL)) is not None
        assert "thumb.webp" in await up.derivative_url(s, "org1", f.id, "thumb")
        with pytest.raises(LookupError):
            await up.derivative_url(s, "org1", f.id, "huge")  # not a configured size
        with pytest.raises(LookupError):
            await up.derive(s, "org2", f.id)  # another organization's file
        await up.delete(s, "org1", f.id, "u1")
        assert await store.head(derivative_key(f.key, THUMBNAIL)) is None
        assert await store.head(derivative_key(f.key, MEDIUM)) is None


async def test_non_pictures_are_skipped_and_the_job_ignores_unusable_files(db, tmp_path):
    store = LocalObjectStore(tmp_path / "bucket")
    up = Uploads(store, UploadPolicy(check_content=False))
    async with db.session() as s:
        pdf = await ready_file(up, s, store, b"%PDF-1.4 hi", "application/pdf")
        assert await up.derive(s, "org1", pdf.id) == []
        fake = await ready_file(up, s, store, b"definitely not a png")
        with pytest.raises(ImageRefused):
            await up.derive(s, "org1", fake.id)
    reg = JobRegistry()
    register_derive_job(reg, up)

    class Ctx:
        session = None

    async with db.session() as s:
        ctx = Ctx()
        ctx.session = s
        await reg.handlers[DERIVE](
            ctx, {"org_id": "org1", "file_id": fake.id}
        )  # no error: no retry
        await reg.handlers[DERIVE](ctx, {"org_id": "org1", "file_id": "missing"})
