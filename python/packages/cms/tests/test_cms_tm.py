"""Translation memory: segments translated once are reused, only glossary-clean ones are kept."""

from cms_support import ORG, OTHER
from tsp.audit import Actor
from tsp.cms import CmsService, TranslationMemory, missing_glossary_terms

ANN = Actor("ann", "editor")


class Counter:
    """A translator that tags what it was asked and remembers the calls."""

    def __init__(self, miss=()):
        self.calls, self.miss = [], set(miss)

    async def __call__(self, text, target, source):
        self.calls.append(text)
        return f"[{target}] {text}", [m for m in self.miss if m in text]


def test_the_glossary_check_is_case_and_unicode_insensitive():
    gl = {"Budget": "बजट", "tax": "कर"}
    assert missing_glossary_terms("The budget and tax.", "बजट और कर", gl) == []
    assert missing_glossary_terms("The budget and tax.", "बजट", gl) == ["tax"]
    assert missing_glossary_terms("Nothing here", "कुछ नहीं", gl) == []
    nfd = "cafe\u0301"
    assert missing_glossary_terms("a café", "un café", {nfd: "café"}) == []


async def test_the_same_text_is_translated_once(session):
    tr = Counter()
    tm = TranslationMemory(session, ORG)
    run = tm.wrap(tr)
    assert await run("Whisk the eggs.", "hi", "en") == ("[hi] Whisk the eggs.", [])
    assert await run("  Whisk   the eggs. ", "hi", "en") == ("[hi] Whisk the eggs.", [])
    assert tr.calls == ["Whisk the eggs."] and (tm.hits, tm.misses) == (1, 1)
    await run("Whisk the eggs.", "fr", "en")  # another target language is a new segment
    assert len(tr.calls) == 2


async def test_known_sentences_are_reused_and_only_new_ones_are_sent(session):
    tr = Counter()
    run = TranslationMemory(session, ORG).wrap(tr)
    await run("Preheat the pan. Add butter.", "hi", "en")  # no sentence known: sent whole
    assert tr.calls == ["Preheat the pan. Add butter."]
    await run("Preheat the pan.", "hi", "en")  # a single sentence, stored on its own
    assert len(tr.calls) == 2
    out, missed = await run("Preheat the pan. Serve warm.", "hi", "en")
    assert tr.calls[2:] == ["Serve warm."]  # only the new sentence
    assert out == "[hi] Preheat the pan. [hi] Serve warm." and missed == []
    assert await run("Preheat the pan. Serve warm.", "hi", "en") == (out, [])  # whole now known
    assert len(tr.calls) == 3


async def test_a_translation_that_missed_a_glossary_term_is_not_kept(session):
    tr = Counter(miss={"Foo"})
    run = TranslationMemory(session, ORG, {"Foo": "फू"}).wrap(tr)
    assert (await run("Mix the Foo.", "hi", "en"))[1] == ["Foo"]
    await run("Mix the Foo.", "hi", "en")
    assert len(tr.calls) == 2  # asked again: nothing was remembered


async def test_a_glossary_change_retires_old_entries(session):
    tr = Counter()
    await TranslationMemory(session, ORG).wrap(tr)("Cut the budget.", "hi", "en")
    gl = {"budget": "बजट"}  # the output [hi] Cut the budget. has no बजट
    run = TranslationMemory(session, ORG, gl).wrap(tr)
    await run("Cut the budget.", "hi", "en")
    assert len(tr.calls) == 2  # the stale entry was not trusted


async def test_memory_is_per_organization_and_can_be_cleared(session):
    tr = Counter()
    await TranslationMemory(session, ORG).wrap(tr)("Hello there.", "hi", "en")
    await TranslationMemory(session, OTHER).wrap(tr)("Hello there.", "hi", "en")
    assert len(tr.calls) == 2
    mem = TranslationMemory(session, ORG)
    assert await mem.lookup("Hello there.", "en", "hi") == "[hi] Hello there."
    assert await mem.forget("en", "hi") == 1
    assert await mem.lookup("Hello there.", "en", "hi") is None
    assert await TranslationMemory(session, OTHER).lookup("Hello there.", "en", "hi")


async def test_a_second_story_reuses_the_first_ones_paragraphs(session, clock):
    tr = Counter()
    svc = CmsService(session, clock=clock, translation_memory=True)
    for slug in ("a", "b"):
        item = await svc.create(ORG, "recipe", slug, "ann")
        await svc.save_version(
            ORG,
            item.id,
            "en",
            title=f"Title {slug}",
            body=[{"type": "paragraph", "text": "Always wash your hands."}],
            created_by="ann",
        )
        await svc.draft_translation(ORG, item.id, "hi", tr, actor=ANN)
    assert tr.calls.count("Always wash your hands.") == 1
    assert {"Title a", "Title b"} <= set(tr.calls)
    plain = CmsService(session, clock=clock)
    item = await plain.create(ORG, "recipe", "c", "ann")
    await plain.save_version(
        ORG,
        item.id,
        "en",
        title="Title c",
        body=[{"type": "paragraph", "text": "Always wash your hands."}],
        created_by="ann",
    )
    await plain.draft_translation(ORG, item.id, "hi", tr, actor=ANN)
    assert tr.calls.count("Always wash your hands.") == 2  # memory is opt-in
