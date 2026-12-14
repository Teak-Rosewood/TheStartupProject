"""Constants shared by the worker tests (a uniquely named module, so it never clashes with
another suite's helpers)."""

import os
from pathlib import Path

ADMIN_URL = os.environ.get(
    "TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test"
)
# A database of its own: other suites drop shared tables while they run.
DB_NAME = "tsp_worker_test"
URL = ADMIN_URL.rsplit("/", 1)[0] + "/" + DB_NAME
FIXTURES = Path(__file__).parent / "fixtures"
ORG = "org-sample"
