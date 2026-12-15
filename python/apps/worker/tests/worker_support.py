"""Constants shared by the worker tests (a uniquely named module, so it never clashes with
another suite's helpers)."""

import os
from pathlib import Path

from tsp.db import url_as

ADMIN_URL = os.environ.get(
    "TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test"
)
# A database of its own: other suites drop shared tables while they run.
DB_NAME = "tsp_worker_test"
URL = ADMIN_URL.rsplit("/", 1)[0] + "/" + DB_NAME
# The worker runs as an ordinary role, as production should, so row-level security binds: the
# test user owns the schema and migrates, then provisions this role (tsp.db.provision_app_role).
APP_URL = url_as(URL, "tsp_app_test", "app-test")
FIXTURES = Path(__file__).parent / "fixtures"
ORG = "org-sample"
