"""Image derivatives: thumbnails and WebP copies of uploaded pictures.

``make_derivative`` is a pure function on bytes. It applies the camera's rotation, shrinks to fit a
box (never enlarges), drops metadata such as GPS position and encodes WebP or JPEG. Pictures that are
too many pixels, or not a picture, are refused before any resizing, so a small file that unpacks to
a huge image cannot use up the worker's memory.

``Uploads.derive`` runs it for a stored file and writes the results next to it; the job
``storage.derive`` does that in the background (:func:`register_derive_job`).
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_INPUT_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 50_000_000  # about 7000 x 7000
FORMATS = {"webp": ("WEBP", "image/webp"), "jpeg": ("JPEG", "image/jpeg")}
DERIVE = "storage.derive"


class ImageRefused(ValueError):
    """The picture cannot be processed (too big, damaged or not an image)."""


@dataclass(frozen=True)
class DerivativeSpec:
    """``name`` becomes part of the object key. The picture is fitted inside ``width`` x ``height``."""

    name: str
    width: int
    height: int
    format: str = "webp"
    quality: int = 80

    def __post_init__(self) -> None:
        if not self.name or not self.name.replace("-", "").replace("_", "").isalnum():
            raise ValueError("a derivative name is letters, digits, - and _")
        if not (1 <= self.width <= 8192 and 1 <= self.height <= 8192):
            raise ValueError("width and height must be between 1 and 8192")
        if self.format not in FORMATS:
            raise ValueError(f"format must be one of {', '.join(FORMATS)}")
        if not 1 <= self.quality <= 100:
            raise ValueError("quality must be between 1 and 100")

    @property
    def content_type(self) -> str:
        return FORMATS[self.format][1]

    @property
    def extension(self) -> str:
        return "jpg" if self.format == "jpeg" else self.format


@dataclass(frozen=True)
class Derivative:
    spec: DerivativeSpec
    data: bytes
    width: int
    height: int


THUMBNAIL = DerivativeSpec("thumb", 256, 256)
MEDIUM = DerivativeSpec("medium", 1024, 1024)


def make_derivative(
    data: bytes,
    spec: DerivativeSpec,
    *,
    max_input_bytes: int = MAX_INPUT_BYTES,
    max_pixels: int = MAX_PIXELS,
) -> Derivative:
    if len(data) > max_input_bytes:
        raise ImageRefused("the picture is too large to process")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            if opened.width * opened.height > max_pixels:
                raise ImageRefused("the picture has too many pixels to process")
            opened.load()
            im: Image.Image = ImageOps.exif_transpose(
                opened
            )  # the camera's rotation; no metadata kept
            im.thumbnail((spec.width, spec.height), Image.Resampling.LANCZOS)  # never enlarges
            fmt, _ = FORMATS[spec.format]
            if fmt == "JPEG" and im.mode not in ("RGB", "L"):
                flat = Image.new("RGB", im.size, (255, 255, 255))  # no transparency in JPEG
                rgba = im.convert("RGBA")
                flat.paste(rgba, mask=rgba.getchannel("A"))
                im = flat
            elif im.mode not in ("RGB", "RGBA", "L", "LA"):
                im = im.convert(
                    "RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB"
                )
            out = io.BytesIO()
            im.save(out, format=fmt, quality=spec.quality)
            return Derivative(spec, out.getvalue(), im.width, im.height)
    except ImageRefused:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError) as e:
        raise ImageRefused("the file is not a picture that can be processed") from e


def derivative_key(file_key: str, spec: DerivativeSpec) -> str:
    return f"{file_key}.d/{spec.name}.{spec.extension}"


def register_derive_job(registry: Any, uploads: Any) -> None:
    """Register ``storage.derive``. After ``Uploads.complete`` of a picture, queue it:
    ``await enqueue(session, DERIVE, {"org_id": org_id, "file_id": file_id})``."""

    @registry.job(DERIVE)
    async def derive(ctx: Any, payload: dict[str, Any]) -> None:
        try:
            await uploads.derive(ctx.session, payload["org_id"], payload["file_id"])
        except (LookupError, ImageRefused):
            return  # deleted meanwhile, or not a picture: retrying cannot help
