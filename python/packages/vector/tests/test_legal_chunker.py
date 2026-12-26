from __future__ import annotations

from pathlib import Path

from tsp.vector import chunk_legal

ACT = (Path(__file__).parent / "legal" / "sample_act.txt").read_text()


def by_section(chunks):
    out: dict[str | None, list[str]] = {}
    for c in chunks:
        out.setdefault(c.meta.get("section"), []).append(c.content)
    return out


def test_every_section_gets_its_own_chunk_with_its_heading_path() -> None:
    chunks = chunk_legal(ACT, target_tokens=400)
    sections = [c.meta["section"] for c in chunks if "section" in c.meta]
    assert sections == ["1", "2", "3", "3A", "4"]  # 3A stays its own section, in order
    four = next(c for c in chunks if c.meta.get("section") == "4")
    assert four.path == ("Chapter II — APPOINTMENTS", "Section 4 — Qualifications")
    assert four.content.startswith("Chapter II — APPOINTMENTS > Section 4 — Qualifications\n\n")
    assert four.meta["section_title"] == "Qualifications" and four.meta["unit"] == "section"
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert chunks[0].meta == {"path": ""} and chunks[0].content.startswith("THE SAMPLE PUBLIC")


def test_a_list_inside_a_section_is_not_mistaken_for_sections() -> None:
    chunks = chunk_legal(ACT)
    assert "1. has been dismissed" in by_section(chunks)["4"][0]
    assert len(by_section(chunks)["4"]) == 1


def test_a_long_section_is_cut_at_subsections_and_keeps_provisos_attached() -> None:
    chunks = [c for c in chunk_legal(ACT, target_tokens=60) if c.meta.get("section") == "4"]
    assert len(chunks) == 3 and all(len(c.content) <= 60 * 4 + 40 for c in chunks)
    assert all(c.content.startswith("Chapter II — APPOINTMENTS > Section 4") for c in chunks)
    assert chunks[1].content.split("\n\n", 1)[1].startswith("(2)")
    last = chunks[2].content
    assert last.split("\n\n", 1)[1].startswith("(3)") and "Provided that no qualification" in last


def test_schedules_and_articles() -> None:
    chunks = chunk_legal(ACT)
    sched = chunks[-1]
    assert sched.path == ("Schedule FIRST",) and "Secretary" in sched.content
    consti = "PART III\nFUNDAMENTAL RIGHTS\n\nArticle 14. Equality before law.—The State shall not deny equality.\n\nArticle 15. Prohibition of discrimination.—No discrimination on grounds of religion.\n"
    got = chunk_legal(consti)
    assert [(c.meta["unit"], c.meta["section"]) for c in got] == [
        ("article", "14"),
        ("article", "15"),
    ]
    assert got[0].path == ("Part III — FUNDAMENTAL RIGHTS", "Article 14 — Equality before law")


def test_new_chapter_resets_the_path_and_text_without_structure_is_one_piece() -> None:
    got = chunk_legal("CHAPTER I\nONE\n\n1. A.—x\n\nCHAPTER II\nTWO\n\n2. B.—y\n")
    assert [c.path[0] for c in got] == ["Chapter I — ONE", "Chapter II — TWO"]
    plain = chunk_legal("Just some prose.\n\nMore prose.")
    assert len(plain) == 1 and plain[0].path == () and plain[0].meta == {"path": ""}
    assert chunk_legal("") == []


def test_an_oversize_subsection_falls_back_to_plain_cutting() -> None:
    body = " ".join(f"Sentence number {i} is here." for i in range(80))
    got = chunk_legal(f"1. Long.—(1) {body}", target_tokens=50)
    assert len(got) > 3 and all(c.meta["section"] == "1" for c in got)
    assert all(c.content.startswith("Section 1 — Long") for c in got)
