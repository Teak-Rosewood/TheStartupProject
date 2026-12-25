import unicodedata

import pytest
from tsp.i18n import dedupe, slugify, unique_slug


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("Hello, World!", "hello-world"),
        ("  Café  Münster — Straße ", "cafe-munster-strasse"),
        ("Łódź Øresund Đà Nẵng", "lodz-oresund-da-nang"),
        ("भारत का बजट 2026", "भारत-का-बजट-2026"),
        ("क्षत्रिय और संसद", "क्षत्रिय-और-संसद"),  # conjuncts and vowel signs stay whole
        ("الميزانية العامة للدولة", "الميزانية-العامة-للدولة"),
        ("الْمِيزَانِيَّةُ العَامَّة", "الميزانية-العامة"),  # vowel signs dropped
        ("مـــرحبا", "مرحبا"),  # tatweel dropped
        ("ميزانية ٢٠٢٦", "ميزانية-2026"),  # Arabic-Indic digits
        ("बजट १२३", "बजट-123"),  # Devanagari digits
        ("\u200fمرحبا\u200e بالعالم\u202b", "مرحبا-بالعالم"),  # bidi controls
        ("שָׁלוֹם עולם", "שלום-עולם"),  # niqqud
        ("Budget 2026: बजट क्या है?", "budget-2026-बजट-क्या-है"),
        ("ｆｕｌｌ　ｗｉｄｔｈ", "full-width"),  # NFKC
        ("A -- B___C", "a-b-c"),
    ],
)
def test_slugs_keep_the_script_and_drop_decoration(text, slug):
    assert slugify(text) == slug


def test_nothing_usable_gives_the_fallback():
    assert slugify("!!! ... ???") == ""
    assert slugify("🎉🎉", fallback="story") == "story"


def test_length_cuts_at_a_word_and_never_inside_a_letter():
    assert slugify("alpha beta gamma delta", 12) == "alpha-beta"
    s = slugify("संसदीयलोकतंत्रमेंबजट", 7)
    assert len(s) <= 7 and not s[-1].isspace()
    # the cut never leaves a letter without its vowel sign, or a dangling virama
    for n in range(3, 20):  # a limit under 3 cannot hold one conjunct
        t = slugify("क्षत्रियसंसदीय", n)
        assert t == "" or t[0] != "\u094d"
        assert not t.endswith("\u094d")
        full = slugify("क्षत्रियसंसदीय")
        assert full.startswith(t)
        assert len(t) == len(full) or not unicodedata.category(full[len(t)]).startswith("M")
    assert slugify("x" * 200) == "x" * 80


def test_dedupe_and_unique_slug_add_a_counter_and_keep_within_the_limit():
    assert dedupe("budget", {"budget"}) == "budget-2"
    assert dedupe("budget", {"budget", "budget-2"}) == "budget-3"
    assert dedupe("budget", set()) == "budget"
    assert dedupe("abcdefgh", {"abcdefgh"}, 8) == "abcdef-2"


async def test_unique_slug_asks_until_free():
    seen = []

    async def taken(s):
        seen.append(s)
        return s in {"बजट", "बजट-2"}

    assert await unique_slug("बजट!", taken) == "बजट-3"
    assert seen == ["बजट", "बजट-2", "बजट-3"]

    async def none(s):
        return False

    assert await unique_slug("???", none) == "story"
