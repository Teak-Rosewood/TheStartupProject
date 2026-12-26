"""Chunk boundary regressions on legal, news and table-heavy text: no cut inside a citation, an
abbreviation or a table row."""

import re
from pathlib import Path

import pytest
from tsp.vector import chunk
from tsp.vector.chunker import split_sentences

FIX = Path(__file__).parent / "fixtures" / "chunking"
CITATIONS = [
    "Art. 21",
    "Sec. 5(1)",
    "v. Union of India",
    "A.I.R. 1978 S.C. 597",
    "Dr. A. K. Singh",
    "State v. Sharma",
    "para. 14",
    "M/s Acme Pvt. Ltd.",
    "Ss. 12 and 13",
    "Rule 7",
]
NEWS = [
    "Ms. Rao",
    "U.S. dollar",
    "Mr. Patel",
    "Rs. 5.9 lakh crore",
    "Shri V. K. Mehta",
    "Dept. of Finance",
]


def pieces(name, tokens=60, overlap=0):
    return [
        c.content
        for c in chunk((FIX / f"{name}.md").read_text(), target_tokens=tokens, overlap=overlap)
    ]


def test_a_citation_is_never_split_across_chunks():
    cs = pieces("legal")
    assert len(cs) > 4
    for cite in CITATIONS:
        assert any(cite in c for c in cs), cite
    for c in cs:  # no chunk starts in the middle of a citation or ends right after an abbreviation
        body = re.sub(r"^# .*\n\n", "", c)
        assert not re.match(r"^(Sec|Art|No|v|Dr|Ltd|Pvt|para|Ss)\.", body), body[:40]
        assert not re.search(r"\b(Sec|Art|No|Dr|Mr|Ms|Pvt|v|para|Ss|Rule)\.?$", body.rstrip()), (
            body[-40:]
        )


def test_news_abbreviations_stay_in_one_piece():
    cs = pieces("news")
    for term in NEWS:
        assert any(term in c for c in cs), term
    assert all(not c.rstrip().endswith(("Mr.", "Ms.", "Rs.", "Dept.")) for c in cs)


def test_no_text_is_lost_with_overlap_or_without():
    original = (FIX / "legal.md").read_text()
    words = set(re.findall(r"\S+", original))
    for overlap in (0, 20):
        joined = " ".join(pieces("legal", overlap=overlap))
        assert words <= set(re.findall(r"\S+", joined))


def test_a_long_table_is_cut_between_rows_and_keeps_its_header():
    cs = pieces("table", tokens=80)
    assert len(cs) > 3
    for c in cs:
        lines = [ln for ln in c.split("\n") if ln.startswith("|")]
        assert lines[0].startswith("| No | Provision")  # header repeated
        assert lines[1].startswith("| ---")
        assert all(ln.count("|") == 5 for ln in lines)  # every row whole
    rows = {ln for c in cs for ln in c.split("\n") if re.match(r"\| \d+ \|", ln)}
    assert len(rows) == 79


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("See Art. 21. It applies.", 2),
        ("It cost Rs. 5 crore. Next year more.", 2),
        ("Held in v. State, 2019. Appeal allowed.", 2),
        ("S. C. Gupta v. Union. Decided later.", 2),
        ("First point. second point continues.", 1),  # lower case after a full stop: no break
        ("Is it so? Yes! Then go.", 3),
    ],
)
def test_split_sentences(text, count):
    assert len(split_sentences(text)) == count
