"""Page pairs saved from a fee schedule: a new date, view count and footer is not a change; a new
fee is."""

from pathlib import Path

import pytest
from tsp.crawl.fetch_http import _extract
from tsp.crawl.page import content_hash, stable_text

FIX = Path(__file__).parent / "fixtures" / "changes"


def digest(name: str) -> str:
    return content_hash(_extract((FIX / name).read_text(), "https://x.test/fees")[0])


def test_a_new_date_counter_and_footer_do_not_change_the_hash():
    assert digest("v1.html") == digest("v2_cosmetic.html")


def test_a_changed_fee_changes_the_hash():
    assert digest("v2_cosmetic.html") != digest("v3_real.html")


def test_a_sentence_that_mentions_a_date_stays_in_the_text():
    md = "The act came into force on 1 April 2020 and applies to all firms.\n\nLast updated: 3 June 2026"
    assert stable_text(md) == "The act came into force on 1 April 2020 and applies to all firms."


@pytest.mark.parametrize(
    "line",
    [
        "Last updated: 12 March 2026",
        "Updated on March 3, 2026, 10:41 AM",
        "Published 2026-03-12",
        "12/03/2026",
        "1,204 views",
        "Views: 2,301",
        "© 2026 Example Registry",
        "Copyright 2026 Example",
        "All rights reserved.",
        "Printed on 12/03/2026 10:41",
    ],
)
def test_volatile_lines_are_dropped(line):
    assert stable_text(f"Real content.\n\n{line}") == "Real content."


def test_whitespace_and_blank_lines_do_not_matter():
    assert content_hash("a  b\n\n\nc") == content_hash("a b\nc")
    assert content_hash("a b") != content_hash("a c")
