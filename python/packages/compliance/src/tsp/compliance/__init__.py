"""Consent by document version, data export and deletion, legal document rendering, audit evidence."""

from pathlib import Path

from . import retention
from .api import build_router, make_guards
from .controls import CONTROLS, Control
from .documents import Document, Manifest
from .evidence import ACTIVITY, SNAPSHOT, CollectResult, Period, export_zip, github_runs
from .identity import CognitoIdentity, IdentityProvider
from .models import Consent, DataRequest, Evidence, RetentionPolicy
from .service import OPEN_DELETION, Compliance, ConsentError
from .storage import ExportStore, LocalExportStore, S3ExportStore

__all__ = [
    "ACTIVITY",
    "CONTROLS",
    "OPEN_DELETION",
    "SNAPSHOT",
    "CognitoIdentity",
    "CollectResult",
    "Compliance",
    "Consent",
    "ConsentError",
    "Control",
    "DataRequest",
    "Document",
    "Evidence",
    "ExportStore",
    "IdentityProvider",
    "LocalExportStore",
    "Manifest",
    "Period",
    "RetentionPolicy",
    "S3ExportStore",
    "build_router",
    "export_zip",
    "github_runs",
    "make_guards",
    "migrations_path",
    "retention",
]


def migrations_path() -> Path:
    """Alembic version folder; pass this module to ``tsp.db.upgrade(modules=["tsp.compliance"])``."""
    return Path(__file__).parent / "migrations" / "versions"
