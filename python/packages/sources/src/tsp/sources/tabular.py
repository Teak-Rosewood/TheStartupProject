"""Bulk dumps as tables: CSV, JSON Lines and (with ``pyarrow``) Parquet files, one item per row.

``TabularStrategy`` reads the files of a dump (a list of URLs, one per shard, or a function that
names them) and yields each row as an ``Item``: ``external_id`` from ``id_column``, the row as JSON
in ``content``. Resuming works in one of two ways:

* with ``updated_column`` the rows of a file are sorted oldest first and ``updated_at`` is set, so the
  runner's default cursor (the newest ``updated_at``) is the cursor, and a rerun skips what it has;
* without it the cursor is the position, ``"<file>:<row>"`` (zero-based file, rows already read),
  and the connector must say so: ``def next_cursor(self, item, current): return row_cursor(item, current)``.

An interrupted run starts from the last committed batch either way. Whole files are read into
memory (the ``HttpFetcher`` ``max_bytes`` still applies), so split very large dumps into shards.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

from .connector import (
    ConnectorContext,
    Item,
    PageUnavailable,
    StrategyFailed,
    as_utc,
    instant,
)

MAX_UNZIPPED = 200_000_000  # a guard against a gzip bomb


def row_cursor(item: Item, current: str | None) -> str | None:
    """``next_cursor`` for position-based dumps: the position of the last row read."""
    return str(item.metadata.get("row_cursor", current)) if item.metadata else current


def _position(cursor: str | None) -> tuple[int, int]:
    try:
        f, _, r = (cursor or "").partition(":")
        return int(f), int(r)
    except ValueError:
        return 0, 0


def _gunzip(data: bytes) -> bytes:
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
        out = g.read(MAX_UNZIPPED + 1)
    if len(out) > MAX_UNZIPPED:
        raise StrategyFailed("file is too large once unzipped")
    return out


def _csv_rows(data: bytes, delimiter: str) -> Iterator[dict[str, Any]]:
    text = data.decode("utf-8-sig", errors="replace")
    yield from csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)


def _jsonl_rows(data: bytes) -> Iterator[dict[str, Any]]:
    for n, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as e:
            raise ValueError(f"line {n} is not JSON") from e
        if not isinstance(row, dict):
            raise ValueError(f"line {n} is not an object")
        yield row


def _parquet_rows(data: bytes) -> Iterator[dict[str, Any]]:
    try:
        import pyarrow.parquet as pq  # type: ignore[import-not-found,unused-ignore]
    except ImportError as e:
        raise StrategyFailed("install pyarrow to read Parquet dumps") from e
    yield from pq.read_table(io.BytesIO(data)).to_pylist()


def _format(url: str, content_type: str, given: str) -> tuple[str, bool]:
    """``(format, gzipped)`` from the setting, the file name or the content type."""
    name = url.split("?", 1)[0].lower()
    zipped = name.endswith(".gz")
    if zipped:
        name = name[:-3]
    if given != "auto":
        return given, zipped
    for ext, fmt in ((".csv", "csv"), (".tsv", "csv"), (".jsonl", "jsonl"), (".ndjson", "jsonl"),
                     (".parquet", "parquet")):  # fmt: skip
        if name.endswith(ext):
            return fmt, zipped
    if "csv" in content_type:
        return "csv", zipped
    if "json" in content_type:
        return "jsonl", zipped
    raise StrategyFailed(f"cannot tell the format of {url}; set format=")


class TabularStrategy:
    """Rows of dump files as items (see the module docstring for resuming)."""

    def __init__(
        self,
        files: str | list[str] | Callable[[ConnectorContext, str], list[str]],
        *,
        id_column: str,
        updated_column: str | None = None,
        format: str = "auto",  # csv | jsonl | parquet | auto (by file name, then content type)
        delimiter: str = ",",
    ):
        if format not in ("auto", "csv", "jsonl", "parquet"):
            raise ValueError("format must be auto, csv, jsonl or parquet")
        self._files, self._id, self._updated = files, id_column, updated_column
        self._format, self._delimiter = format, delimiter

    async def available(self, ctx: ConnectorContext) -> bool:
        return True

    def _urls(self, ctx: ConnectorContext, stream: str) -> list[str]:
        f = self._files
        return f(ctx, stream) if callable(f) else [f] if isinstance(f, str) else list(f)

    async def fetch(
        self, ctx: ConnectorContext, stream: str, since: str | None
    ) -> AsyncIterator[Item]:
        start_file, start_row = (0, 0) if self._updated else _position(since)
        reached = instant(since) if self._updated else None
        for index, url in enumerate(self._urls(ctx, stream)):
            if index < start_file:
                continue
            try:
                raw = await ctx.get_raw(url)
            except PageUnavailable as gone:
                ctx.skip(gone)
                continue
            fmt, zipped = _format(url, raw.content_type, self._format)
            body = _gunzip(raw.body) if zipped else raw.body
            try:
                rows = list(
                    _csv_rows(body, self._delimiter) if fmt == "csv"
                    else _jsonl_rows(body) if fmt == "jsonl" else _parquet_rows(body)
                )  # fmt: skip
            except ValueError as e:
                raise StrategyFailed(f"{url}: {e}") from e
            skip = start_row if index == start_file else 0
            numbered = list(enumerate(rows, start=1))
            if self._updated:
                numbered = self._by_date(ctx, numbered)
            for n, row in numbered[skip:] if not self._updated else numbered:
                ident = str(row.get(self._id, "")).strip()
                if not ident:
                    ctx.skip(f"{url} row {n}: no {self._id}")
                    continue
                when = None
                if self._updated:
                    when = instant(str(row.get(self._updated) or "").strip())
                    if when is None:
                        ctx.skip(f"{url} row {n}: no usable {self._updated}")
                        continue
                    if reached is not None and as_utc(when) <= reached:
                        continue
                yield Item(
                    external_id=ident,
                    url=url,
                    content=json.dumps(row, ensure_ascii=False, default=str).encode(),
                    content_type="application/json",
                    metadata={"row_cursor": f"{index}:{n}", "file": index, "row": n},
                    updated_at=when,
                )

    def _by_date(
        self, ctx: ConnectorContext, numbered: list[tuple[int, dict[str, Any]]]
    ) -> list[tuple[int, dict[str, Any]]]:
        def key(pair: tuple[int, dict[str, Any]]) -> tuple[bool, Any]:
            when = instant(str(pair[1].get(self._updated or "") or "").strip())
            return (when is None, as_utc(when) if when else 0)

        return sorted(numbered, key=key)  # stable: equal dates keep file order
