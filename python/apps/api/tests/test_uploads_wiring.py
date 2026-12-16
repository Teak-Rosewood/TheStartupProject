"""How the sample API builds uploads from its environment."""

import pytest
from tsp.server import Settings
from tsp.storage import ClamdScanner
from tsp_api.main import build_uploads


def test_uploads_are_not_scanned_unless_clamd_is_set(monkeypatch):
    monkeypatch.delenv("UPLOAD_CLAMD", raising=False)
    monkeypatch.delenv("UPLOAD_BUCKET", raising=False)
    assert build_uploads(Settings(database_url="postgresql://x/y")).scan is None


@pytest.mark.parametrize(
    "value,host,port", [("clamd:3311", "clamd", 3311), ("clamd", "clamd", 3310)]
)
def test_upload_clamd_turns_on_the_clamav_scanner(monkeypatch, value, host, port):
    monkeypatch.setenv("UPLOAD_CLAMD", value)
    monkeypatch.delenv("UPLOAD_BUCKET", raising=False)
    scan = build_uploads(Settings(database_url="postgresql://x/y")).scan
    assert isinstance(scan, ClamdScanner)
    assert (scan._host, scan._port) == (host, port)
