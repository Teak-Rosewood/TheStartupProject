"""A local web server for the live render checks.

It serves ``python/live/fixtures`` on 127.0.0.1, so a render check asserts text this repository
controls instead of a third-party page whose wording can change (example.com did, in November
2026). No pytest import: the render worker image runs ``render_check.py`` without dev dependencies.
"""

from __future__ import annotations

import contextlib
import functools
import threading
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
RENDER_PAGE = "render.html"
STATIC_TEXT = "TSP render fixture"
SCRIPT_TEXT = "Rendered by script: tsp-live-render-ok"  # written by the page's script, not the HTML


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


@contextlib.contextmanager
def serve_fixtures(directory: Path = FIXTURES) -> Iterator[str]:
    """Serve ``directory`` on a free port of 127.0.0.1 and yield its base URL (ends with ``/``)."""
    handler = functools.partial(_QuietHandler, directory=str(directory))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
