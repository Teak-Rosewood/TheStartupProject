"""Live smoke tests: real network, real services, real libraries.

Not part of the normal test run (``testpaths`` leaves this folder out). Run them with
``TSP_LIVE=1 uv run pytest live -v``; the nightly ``live`` workflow does. A test whose service
needs a key or URL that is not set is skipped, not failed, and so is one whose free service is
still rate limiting after a few spaced retries.

Tests marked ``offline`` check the helpers themselves without the network and always run:
``uv run pytest live -m offline``.
"""

import os

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "offline: needs no network; runs without TSP_LIVE")


def pytest_collection_modifyitems(config, items):
    if os.environ.get("TSP_LIVE") == "1":
        return
    skip = pytest.mark.skip(reason="live test: set TSP_LIVE=1 to run")
    for item in items:
        if item.get_closest_marker("offline") is None:
            item.add_marker(skip)
