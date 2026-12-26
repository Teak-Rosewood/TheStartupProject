from __future__ import annotations

from tsp.vector import LshIndex, signature, similarity

BASE = " ".join(
    f"The committee met on day {i} and reviewed item {i * 7} of the agenda." for i in range(60)
)


def test_signature_is_deterministic_and_case_and_space_insensitive() -> None:
    sig = signature(BASE)
    assert sig == signature(BASE) and len(sig) == 128 * 16
    assert signature("  THE   committee MET on day 0") == signature("the committee met on day 0")
    assert signature("") == "" and signature("!!! ---") == ""


def test_similarity_follows_how_much_text_changed() -> None:
    words = BASE.split()
    footer = BASE + " Updated on 26 December."
    edited = " ".join(words[:200] + ["entirely", "new", "words", "here"] + words[210:])
    other = " ".join(f"Quarterly revenue grew {i} percent in region {i * 3}." for i in range(60))
    a = signature(BASE)
    assert similarity(a, a) == 1.0
    assert similarity(a, signature(footer)) > 0.85
    assert 0.5 < similarity(a, signature(edited)) < 1.0
    assert similarity(a, signature(other)) < 0.1
    assert similarity(a, "") == 0.0


def test_lsh_finds_the_near_copy_and_not_the_stranger() -> None:
    other = " ".join(f"Quarterly revenue grew {i} percent in region {i * 3}." for i in range(60))
    index = LshIndex([("orig", signature(BASE)), ("other", signature(other)), ("empty", "")])
    found = index.query(signature(BASE + " Reprinted."), 0.8)
    assert [k for k, _ in found] == ["orig"] and found[0][1] > 0.8
    assert index.query(signature(BASE), 0.8, exclude="orig") == []
    assert index.query("", 0.8) == []
    assert index.query(signature("a completely unrelated short text of words"), 0.5) == []
