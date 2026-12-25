from __future__ import annotations

import httpx
import pytest
from tsp.crawl import HttpFetcher, PdfFetcher, markdown_tables, parse_value
from tsp.crawl.fetch_http import RawResponse

BUDGET = """\
# Union Budget 2026-27: expenditure

Table 3: Allocation by ministry (Rs crore)

| Ministry | 2025-26 (RE) | 2026-27 (BE) | Change % |
|:---|---:|---:|---:|
| Health & Family Welfare | 1,05,530 | 1,12,200.5 | 6.3% |
| Rural Development | 1,88,600 | 1,80,233 | (4.4) |
| Space | - | NA | |
| Sports \\| Youth | 3,442 | 3,794 |

Some prose in between.

| a | b |
|---|---|
| 1 | 2 |
"""


def test_tables_are_found_with_headers_rows_and_caption() -> None:
    tables = markdown_tables(BUDGET)
    assert len(tables) == 2
    t = tables[0]
    assert t.header == ["Ministry", "2025-26 (RE)", "2026-27 (BE)", "Change %"]
    assert len(t.rows) == 4 and t.caption == "Table 3: Allocation by ministry (Rs crore)"
    assert t.keys == ["ministry", "2025_26_re", "2026_27_be", "change"]
    assert [r["a"] for r in tables[1].records()] == [1]


def test_records_read_indian_numbers_percentages_blanks_and_escaped_pipes() -> None:
    rows = markdown_tables(BUDGET)[0].records()
    assert rows[0] == {
        "ministry": "Health & Family Welfare",
        "2025_26_re": 105530,
        "2026_27_be": 112200.5,
        "change": 6.3,
    }
    assert rows[1]["change"] == -4.4 and rows[1]["2025_26_re"] == 188600
    assert rows[2] == {"ministry": "Space", "2025_26_re": None, "2026_27_be": None, "change": None}
    assert rows[3]["ministry"] == "Sports | Youth" and rows[3]["change"] is None  # short row padded
    assert markdown_tables(BUDGET)[0].records(convert=False)[0]["2025_26_re"] == "1,05,530"


@pytest.mark.parametrize(
    ("cell", "value"),
    [("1,234", 1234), ("12,34,567.8", 1234567.8), ("₹ 500", 500), ("$1,000", 1000), ("(300)", -300),
     ("-12", -12), ("12.0", 12.0), ("007", 7), ("1.2.3", "1.2.3"), ("2025-26", "2025-26"),
     ("", None), ("—", None), ("n/a", None), ("Nil", None), ("abc", "abc"), ("12 crore", "12 crore")],
)  # fmt: skip
def test_parse_value(cell: str, value: object) -> None:
    assert parse_value(cell) == value


def test_duplicate_and_empty_headers_get_unique_keys() -> None:
    t = markdown_tables("| Year | Year | |\n|---|---|---|\n| 1 | 2 | 3 |\n")[0]
    assert t.keys == ["year", "year_2", "column_3"]
    assert t.records() == [{"year": 1, "year_2": 2, "column_3": 3}]


def test_text_without_tables_and_lookalikes() -> None:
    assert markdown_tables("") == [] and markdown_tables("a | b\nplain text\n") == []
    assert markdown_tables("| only header |\n") == []


async def test_the_pdf_fetcher_returns_the_tables_of_the_converted_document() -> None:
    raw = RawResponse(
        url="https://a.test/b.pdf", final_url="https://a.test/b.pdf", status=200,
        content_type="application/pdf", body=b"%PDF-1.7", headers=httpx.Headers({}),
    )  # fmt: skip
    page = await PdfFetcher(HttpFetcher(), converter=lambda data, name: BUDGET).from_raw(raw)
    assert [len(t.rows) for t in page.tables] == [4, 1]
    assert page.tables[0].records()[1]["ministry"] == "Rural Development"
    plain = await PdfFetcher(HttpFetcher(), converter=lambda data, name: "just text").from_raw(raw)
    assert plain.tables == []
