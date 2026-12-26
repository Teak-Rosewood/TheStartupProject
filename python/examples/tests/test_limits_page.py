"""docs/limits.md states the defaults the code really has."""

import inspect
from datetime import timedelta
from pathlib import Path

from tsp.jobs import Worker
from tsp.paywall import Paywall
from tsp.vector import VectorConfig, chunk

PAGE = (Path(__file__).resolve().parents[3] / "docs" / "limits.md").read_text()


def row(module: str, limit: str) -> str:
    (line,) = [ln for ln in PAGE.splitlines() if ln.startswith(f"| `{module}` | {limit} |")]
    return line.split("|")[3].strip()


def test_vector_defaults():
    c = VectorConfig()
    assert row("tsp.vector", "Passage size").startswith(f"{c.chunk_tokens} tokens")
    assert row("tsp.vector", "Passage overlap").startswith(f"{c.chunk_overlap} tokens")
    assert row("tsp.vector", "Passages embedded per call") == str(c.embed_batch)
    assert row("tsp.vector", "Search candidates per ranking").endswith(f"× {c.candidates}")
    assert row("tsp.vector", "Largest document") == f"{c.max_document_bytes // 2**20} MiB"
    assert row("tsp.vector", "Embedding size") == str(c.dims)
    sig = inspect.signature(chunk).parameters
    assert (sig["target_tokens"].default, sig["overlap"].default) == (
        c.chunk_tokens,
        c.chunk_overlap,
    )


def test_job_worker_defaults():
    p = inspect.signature(Worker.__init__).parameters
    assert row("tsp.jobs", "Jobs run at once per worker") == str(p["concurrency"].default)
    assert row("tsp.jobs", "Wait between polls") == f"{p['poll_interval'].default:g} seconds"
    assert p["lease"].default == timedelta(minutes=10)
    assert row("tsp.jobs", "Lease before a crashed job is taken again") == "10 minutes"


def test_paywall_defaults():
    assert row("tsp.paywall", "Readers on one network before it counts as shared").startswith(
        f"{Paywall.shared_after} "
    )
    gift = inspect.signature(Paywall.create_gift).parameters
    assert row("tsp.paywall", "Gift link uses") == str(gift["max_uses"].default)
    assert row("tsp.paywall", "Gift link lifetime") == f"{gift['days'].default} days"
    assert row("tsp.paywall", "Gift links per reader per day") == str(gift["limit_per_day"].default)
