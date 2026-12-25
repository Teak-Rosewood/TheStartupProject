"""Direct-to-S3 uploads with limits, per-tenant prefixes and quotas."""

from pathlib import Path

from .api import build_router
from .content import content_matches
from .images import (
    DERIVE,
    MEDIUM,
    THUMBNAIL,
    Derivative,
    DerivativeSpec,
    ImageRefused,
    make_derivative,
    register_derive_job,
)
from .jobs import SWEEP, register_jobs
from .models import StoredFile
from .scan import ClamdScanner
from .service import (
    LocalObjectStore,
    ObjectStore,
    QuotaExceeded,
    S3ObjectStore,
    ScanUnavailable,
    UploadPolicy,
    UploadRejected,
    Uploads,
    safe_filename,
)

__all__ = [
    "DERIVE",
    "MEDIUM",
    "THUMBNAIL",
    "Derivative",
    "DerivativeSpec",
    "ImageRefused",
    "make_derivative",
    "register_derive_job",
    "ClamdScanner",
    "LocalObjectStore",
    "ObjectStore",
    "QuotaExceeded",
    "S3ObjectStore",
    "SWEEP",
    "ScanUnavailable",
    "StoredFile",
    "UploadPolicy",
    "UploadRejected",
    "Uploads",
    "build_router",
    "content_matches",
    "migrations_path",
    "register_jobs",
    "safe_filename",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.storage"])``."""
    return Path(__file__).parent / "migrations" / "versions"
