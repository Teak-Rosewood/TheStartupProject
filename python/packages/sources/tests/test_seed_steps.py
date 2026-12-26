from __future__ import annotations

import json
from pathlib import Path

import pytest
import seedsteps
from tsp.sources import SeedContext, run_step, verify_counts
from tsp.sources.seed import counts, load_steps, main, read_manifest


@pytest.fixture(autouse=True)
def fresh():
    seedsteps.LOG.clear()
    seedsteps.WORK.clear()
    seedsteps.WORK.update({"a": "1", "b": "1", "c": "1"})
    step = seedsteps.Upper
    step.fail_on, step.break_after = set(), None
    yield
    step.fail_on, step.break_after = set(), None


def ctx(tmp_path: Path) -> SeedContext:
    return SeedContext(tmp_path)


async def test_a_second_run_does_nothing_and_writes_a_manifest(tmp_path: Path) -> None:
    step = seedsteps.Upper()
    first = await run_step(step, ctx(tmp_path), "src")
    assert (first.planned, first.done, first.skipped, first.failed) == (3, 3, 0, 0)
    second = await run_step(step, ctx(tmp_path), "src")
    assert (second.planned, second.done, second.skipped) == (3, 0, 3)
    assert seedsteps.LOG == ["a", "b", "c"]  # processed once
    lines = (tmp_path / "manifests/parse/src.jsonl").read_text().splitlines()
    assert [json.loads(x)["id"] for x in lines] == ["a", "b", "c"] and json.loads(lines[0])[
        "detail"
    ] == {"chars": 1}
    assert json.loads((tmp_path / "manifests/parse/src.summary.json").read_text())["skipped"] == 3


async def test_a_changed_checksum_is_done_again(tmp_path: Path) -> None:
    step = seedsteps.Upper()
    await run_step(step, ctx(tmp_path), "src")
    seedsteps.WORK["b"] = "2"
    again = await run_step(step, ctx(tmp_path), "src")
    assert (again.done, again.skipped) == (1, 2) and seedsteps.LOG[-1] == "b"
    assert read_manifest(tmp_path / "manifests/parse/src.jsonl")["b"].checksum == "2"


async def test_failures_are_recorded_skipped_and_retried_on_request(tmp_path: Path) -> None:
    step = seedsteps.Upper
    step.fail_on = {"b"}
    s = await run_step(step(), ctx(tmp_path), "src")
    assert (s.done, s.failed) == (2, 1) and counts(ctx(tmp_path), "parse", "src") == {
        "done": 2,
        "failed": 1,
    }
    assert verify_counts(ctx(tmp_path), "src", "parse", "parse") == [
        "parse: 1 units failed",
        "parse: 1 units failed",
    ]
    plain = await run_step(step(), ctx(tmp_path), "src")
    assert (plain.done, plain.failed, plain.skipped) == (
        0,
        0,
        3,
    )  # the failure is not retried by itself
    step.fail_on = set()
    retried = await run_step(step(), ctx(tmp_path), "src", retry_failed=True)
    assert (retried.done, retried.skipped) == (1, 2) and counts(ctx(tmp_path), "parse", "src")[
        "failed"
    ] == 0


async def test_max_failures_stops_the_run(tmp_path: Path) -> None:
    step = seedsteps.Upper
    step.fail_on = {"a", "b", "c"}
    s = await run_step(step(), ctx(tmp_path), "src", max_failures=2)
    assert s.failed == 2 and s.aborted == "stopped after 2 failures"


async def test_a_broken_listing_keeps_what_was_done_and_resumes(tmp_path: Path) -> None:
    step = seedsteps.Upper
    step.break_after = 2
    s = await run_step(step(), ctx(tmp_path), "src")
    assert s.done == 2 and s.aborted is not None and "listing broke" in s.aborted
    step.break_after = None
    resumed = await run_step(step(), ctx(tmp_path), "src")
    assert (resumed.done, resumed.skipped, resumed.aborted) == (1, 2, None)


async def test_dry_run_and_limit_and_torn_manifest_lines(tmp_path: Path) -> None:
    step = seedsteps.Upper()
    dry = await run_step(step, ctx(tmp_path), "src", dry_run=True)
    assert (
        dry.done == 3
        and dry.dry_run
        and not (tmp_path / "manifests").exists()
        and seedsteps.LOG == []
    )
    limited = await run_step(step, ctx(tmp_path), "src", limit=1)
    assert limited.done == 1 and limited.planned == 3
    path = tmp_path / "manifests/parse/src.jsonl"
    path.write_text(path.read_text() + '{"id": "b", "chec')  # a crash mid-write
    assert list(read_manifest(path)) == ["a"]
    rest = await run_step(step, ctx(tmp_path), "src")
    assert (rest.done, rest.skipped) == (2, 1)


def test_verify_counts_between_steps_and_unsafe_source_names(tmp_path: Path) -> None:
    c = ctx(tmp_path)
    for step, ids in (("fetch", "abc"), ("parse", "ab")):
        p = c.manifest_path(step, "src")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            "".join(
                json.dumps({"id": i, "checksum": "1", "status": "done", "at": "t"}) + "\n"
                for i in ids
            )
        )
    assert verify_counts(c, "src", "fetch", "parse") == ["parse has 2 units but fetch has 3"]
    assert verify_counts(c, "src", "parse", "fetch") == []
    with pytest.raises(ValueError):
        c.manifest_path("parse", "../x")


def test_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["--steps", "seedsteps:steps", "--root", str(tmp_path)]
    with pytest.raises(SystemExit) as e:
        main([*args, "run", "parse", "--source", "wb"])
    assert e.value.code == 0 and json.loads(capsys.readouterr().out)["done"] == 3
    with pytest.raises(SystemExit) as e:
        main([*args, "run", "parse", "--source", "wb"])
    assert json.loads(capsys.readouterr().out)["skipped"] == 3
    with pytest.raises(SystemExit) as e:
        main([*args, "run", "nope", "--source", "wb"])
    assert e.value.code == 2
    with pytest.raises(SystemExit):
        main([*args, "status"])
    assert "parse" in capsys.readouterr().out
    assert set(load_steps("seedsteps:steps")) == {"parse"}
    with pytest.raises(ValueError):
        load_steps("nocolon")
