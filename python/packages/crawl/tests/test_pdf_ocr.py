from __future__ import annotations

import httpx
import pytest
from tsp.crawl import (
    FakeOcr,
    HttpFetcher,
    PdfFetcher,
    count_pdf_pages,
    looks_scanned,
    text_density,
)
from tsp.crawl.fetch_http import RawResponse

SCAN = b"%PDF-1.4\n1 0 obj<</Type /Pages /Count 3>>endobj\n" + b"".join(
    f"{i} 0 obj<</Type /Page /Parent 1 0 R>>endobj\n".encode() for i in (2, 3, 4)
)
TEXT_PDF = b"%PDF-1.4\n<</Type /Page>>\n<</Type /Page>>\n"
PAGE_TEXT = "The committee examined the matter in detail and recorded its findings. " * 8


def raw(body: bytes) -> RawResponse:
    return RawResponse(
        url="https://a.test/x.pdf", final_url="https://a.test/x.pdf", status=200,
        content_type="application/pdf", body=body, headers=httpx.Headers({}),
    )  # fmt: skip


def test_page_counting_ignores_the_pages_node_and_reads_the_tree_count() -> None:
    assert count_pdf_pages(SCAN) == 3 and count_pdf_pages(TEXT_PDF) == 2
    assert (
        count_pdf_pages(b"%PDF-1.7 <</Type/Pages/Kids[1 0 R]/Count 40>>") == 40
    )  # compressed objects
    assert count_pdf_pages(b"not a pdf") == 1


def test_density_and_the_scanned_test() -> None:
    assert text_density("", 3) == 0 and text_density("ab cd 12", 2) == 3.0
    assert looks_scanned("Page 1\nPage 2\nPage 3", 3)
    assert not looks_scanned(PAGE_TEXT * 3, 3)
    assert not looks_scanned("a" * 60, 3, min_chars_per_page=20)


async def test_a_scanned_pdf_is_read_by_the_ocr_engine() -> None:
    ocr = FakeOcr({SCAN: PAGE_TEXT * 3})
    fetcher = PdfFetcher(
        HttpFetcher(), converter=lambda d, n: "Page 1", ocr=ocr, ocr_languages=["en", "hi"]
    )
    page = await fetcher.from_raw(raw(SCAN))
    assert page.markdown == PAGE_TEXT * 3 and page.fetcher == "pdf-ocr"
    assert ocr.calls == [(SCAN, ["en", "hi"])]


async def test_a_text_pdf_never_reaches_the_engine() -> None:
    ocr = FakeOcr(default="should not be used")
    fetcher = PdfFetcher(HttpFetcher(), converter=lambda d, n: PAGE_TEXT * 2, ocr=ocr)
    page = await fetcher.from_raw(raw(TEXT_PDF))
    assert page.fetcher == "pdf" and page.markdown == PAGE_TEXT * 2 and ocr.calls == []


async def test_poor_ocr_does_not_replace_the_converter_text_and_no_engine_changes_nothing() -> None:
    ocr = FakeOcr(default="x")
    scant = "Annexure 7 sealed " * 3
    page = await PdfFetcher(HttpFetcher(), converter=lambda d, n: scant, ocr=ocr).from_raw(
        raw(SCAN)
    )
    assert page.markdown == scant and page.fetcher == "pdf" and len(ocr.calls) == 1
    bare = await PdfFetcher(HttpFetcher(), converter=lambda d, n: "Page 1").from_raw(raw(SCAN))
    assert bare.markdown == "Page 1" and bare.fetcher == "pdf"


@pytest.mark.parametrize("threshold", [10, 10_000])
async def test_the_threshold_is_configurable(threshold: int) -> None:
    ocr = FakeOcr(default=PAGE_TEXT * 40)
    text = "Short but real text on this page. " * 3
    page = await PdfFetcher(
        HttpFetcher(), converter=lambda d, n: text, ocr=ocr, min_chars_per_page=threshold
    ).from_raw(raw(TEXT_PDF))
    assert (page.fetcher == "pdf-ocr") == (threshold == 10_000)
