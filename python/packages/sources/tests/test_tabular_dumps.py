from __future__ import annotations

import gzip
import json

import pytest
from sqlalchemy import select
from tsp.sources import (
    Connector,
    SourceRunner,
    SourcesConfig,
    StrategyFailed,
    TabularStrategy,
    row_cursor,
)
from tsp.sources.connector import ConnectorContext, SourceInfo
from tsp.sources.models import Cursor, Source
from tsp.sources.models import Item as ItemRow

CSV_1 = "id,name,updated\nb1,Bill One,2026-01-03T00:00:00Z\nb2,Bill Two,2026-01-01T00:00:00Z\n,no id,2026-01-02T00:00:00Z\n"
CSV_2 = "id,name,updated\nb3,Bill Three,2026-01-05T00:00:00Z\nb4,Bill Four,not a date\n"


def ctx(http) -> ConnectorContext:
    info = SourceInfo(
        1, "demo", "https://demo.test", None, True, ("research",), ("bulk",), 1000.0, None
    )
    return ConnectorContext(source=info, http=http, fetcher=http, robots=None, limiter=None)


async def collect(strategy, c, since=None):
    return [item async for item in strategy.fetch(c, "bills", since)]


async def test_csv_rows_become_items_oldest_first_and_bad_rows_are_reported(http, site) -> None:
    site.routes["/dump1.csv"] = (200, "text/csv", CSV_1.encode())
    site.routes["/dump2.csv"] = (200, "text/csv", CSV_2.encode())
    c = ctx(http)
    s = TabularStrategy(
        ["https://demo.test/dump1.csv", "https://demo.test/dump2.csv"],
        id_column="id",
        updated_column="updated",
    )
    got = await collect(s, c)
    assert [i.external_id for i in got] == ["b2", "b1", "b3"]
    assert json.loads(got[0].content or b"") == {
        "id": "b2",
        "name": "Bill Two",
        "updated": "2026-01-01T00:00:00Z",
    }
    assert got[0].updated_at is not None and got[0].content_type == "application/json"
    assert any("no id" in m or "row 3: no id" in m for m in c.skipped) and any(
        "row 2: no usable updated" in m for m in c.skipped
    )
    again = await collect(s, ctx(http), since="2026-01-03T00:00:00+00:00")
    assert [i.external_id for i in again] == ["b3"]  # rows at or before the cursor are skipped


async def test_formats_gzip_and_delimiters(http, site) -> None:
    site.routes["/a.jsonl.gz"] = (
        200,
        "application/gzip",
        gzip.compress(b'{"id": 1, "v": "x"}\n\n{"id": 2, "v": "y"}\n'),
    )
    site.routes["/b.tsv"] = (200, "text/plain", b"id\tv\n7\tseven\n")
    site.routes["/c"] = (200, "text/csv; charset=utf-8", b"\xef\xbb\xbfid,v\n9,nine\n")
    c = ctx(http)
    one = await collect(TabularStrategy("https://demo.test/a.jsonl.gz", id_column="id"), c)
    assert [i.external_id for i in one] == ["1", "2"]
    two = await collect(
        TabularStrategy("https://demo.test/b.tsv", id_column="id", format="csv", delimiter="\t"), c
    )
    assert json.loads(two[0].content or b"")["v"] == "seven"
    three = await collect(
        TabularStrategy("https://demo.test/c", id_column="id"), c
    )  # by content type; BOM dropped
    assert three[0].external_id == "9"


async def test_bad_files_fail_the_strategy_and_missing_files_are_skipped(http, site) -> None:
    site.routes["/bad.jsonl"] = (200, "application/json", b'{"id": 1}\nnot json\n')
    site.routes["/x.bin"] = (200, "application/octet-stream", b"\x00")
    c = ctx(http)
    with pytest.raises(StrategyFailed, match="line 2"):
        await collect(TabularStrategy("https://demo.test/bad.jsonl", id_column="id"), c)
    with pytest.raises(StrategyFailed, match="cannot tell the format"):
        await collect(TabularStrategy("https://demo.test/x.bin", id_column="id"), c)
    got = await collect(TabularStrategy(["https://demo.test/missing.csv"], id_column="id"), c)
    assert got == [] and any("missing.csv" in m for m in c.skipped)
    with pytest.raises(ValueError):
        TabularStrategy("u", id_column="id", format="xml")


async def test_without_a_date_column_the_cursor_is_the_position(http, site) -> None:
    site.routes["/p1.csv"] = (200, "text/csv", b"id,v\na,1\nb,2\nc,3\n")
    site.routes["/p2.csv"] = (200, "text/csv", b"id,v\nd,4\ne,5\n")
    s = TabularStrategy(["https://demo.test/p1.csv", "https://demo.test/p2.csv"], id_column="id")
    all_items = await collect(s, ctx(http))
    assert [i.external_id for i in all_items] == list("abcde")
    assert [row_cursor(i, None) for i in all_items] == ["0:1", "0:2", "0:3", "1:1", "1:2"]
    assert [i.external_id for i in await collect(s, ctx(http), since="0:2")] == list("cde")
    assert [i.external_id for i in await collect(s, ctx(http), since="1:1")] == ["e"]
    assert await collect(s, ctx(http), since="1:2") == []
    assert [i.external_id for i in await collect(s, ctx(http), since="garbage")] == list("abcde")


async def test_a_crashed_run_resumes_from_the_last_committed_batch(
    db, owner, store, cache, http, site
) -> None:
    from tsp.sources import registry

    site.routes["/p1.csv"] = (200, "text/csv", b"id,v\na,1\nb,2\nc,3\nd,4\n")
    site.routes["/p2.csv"] = (200, "text/csv", b"id,v\ne,5\nf,6\n")
    strategy = TabularStrategy(
        ["https://demo.test/p1.csv", "https://demo.test/p2.csv"], id_column="id"
    )

    class Dump(Connector):
        key = "demo"
        streams = ["rows"]

        def strategies(self):
            return {"bulk": strategy}

        def next_cursor(self, item, current):
            return row_cursor(item, current)

    registry._CONNECTORS["demo"] = Dump
    async with owner.session() as s:
        s.add(
            Source(
                key="demo",
                name="Demo",
                url="https://demo.test",
                strategies=["bulk"],
                robots_ok=True,
                rate_limit_rps=1000,
            )
        )
    runner = SourceRunner(db, store, cache, http, options=SourcesConfig(batch_size=2))
    site.fail_after = 3  # robots + p1 are read; the second file never is
    first = await runner.sync("demo")
    assert first.streams[0].status != "ok"
    async with owner.session() as s:
        cursor = (await s.execute(select(Cursor))).scalar_one().value
        assert cursor == "0:4"  # every row of p1 was committed in two full batches
    site.fail_after = None
    done = await runner.sync("demo")
    assert done.streams[0].status == "ok"
    async with owner.session() as s:
        ids = sorted((await s.execute(select(ItemRow.external_id))).scalars().all())
        assert (
            ids == list("abcdef") and (await s.execute(select(Cursor))).scalar_one().value == "1:2"
        )
