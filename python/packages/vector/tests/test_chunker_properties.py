"""Properties that hold for any text, found by hypothesis rather than by example."""

import re

from hypothesis import given, settings
from hypothesis import strategies as st
from tsp.vector import chunk

WORDS = st.text(alphabet=st.characters(whitelist_categories=("L", "N")), min_size=1, max_size=12)
PARAS = st.lists(st.lists(WORDS, min_size=1, max_size=40).map(" ".join), min_size=0, max_size=15)
TEXT = PARAS.map("\n\n".join)


def words(s: str) -> list[str]:
    return re.findall(r"\w+", s)


@settings(max_examples=150, deadline=None)
@given(TEXT, st.integers(min_value=5, max_value=100), st.integers(min_value=0, max_value=40))
def test_every_word_lands_in_some_chunk_and_ordinals_run_from_zero(text, target, overlap):
    chunks = chunk(text, target_tokens=target, overlap=overlap)
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert all(c.content.strip() and c.tokens >= 1 for c in chunks)
    kept = set(words(" ".join(c.content for c in chunks)))
    assert set(words(text)) <= kept


@settings(max_examples=150, deadline=None)
@given(TEXT, st.integers(min_value=5, max_value=100))
def test_without_overlap_chunks_do_not_repeat_paragraphs(text, target):
    chunks = chunk(text, target_tokens=target, overlap=0, headings=False)
    joined = "\n\n".join(c.content for c in chunks)
    assert words(joined) == words(text)


@settings(max_examples=100, deadline=None)
@given(TEXT)
def test_chunking_is_deterministic(text):
    assert chunk(text) == chunk(text)
