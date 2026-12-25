"""The backup sidecar's schedule (docker/postgres/tsp-pg-due.py): what to take, given what exists."""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

_PATH = Path(__file__).parents[4] / "docker" / "postgres" / "tsp-pg-due.py"
_spec = importlib.util.spec_from_file_location("tsp_pg_due", _PATH)
assert _spec and _spec.loader
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
due = _module.due


def at(day: int, hour: int) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)  # the 27th is a Sunday


def info(*backups: tuple[str, datetime]) -> list:
    return [{"backup": [{"type": t, "timestamp": {"stop": w.timestamp()}} for t, w in backups]}]


def test_a_fresh_repository_gets_a_full_backup_at_once():
    assert due(info(), at(25, 0)) == "full"


def test_nothing_is_taken_while_the_repository_cannot_be_read():
    assert due([], at(25, 3)) == ""


def test_one_backup_a_day_after_two_even_across_restarts():
    old = ("full", at(20, 2))
    assert due(info(old), at(25, 1)) == ""
    assert due(info(old), at(25, 2)) == "diff"
    assert due(info(old, ("diff", at(25, 2))), at(25, 14)) == ""


def test_sunday_takes_exactly_one_full():
    assert due(info(("diff", at(27, 2))), at(27, 3)) == "full"
    assert due(info(("full", at(27, 2))), at(27, 23)) == ""
