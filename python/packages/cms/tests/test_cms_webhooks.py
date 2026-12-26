"""Story webhooks: the event for each change and the payload a receiver gets."""

import pytest
from cms_support import ORG
from tsp.audit import Actor
from tsp.cms import STORY_EVENTS, CmsService, story_event, story_hook, story_payload

ANN, BO = Actor("ann", "editor"), Actor("bo", "reviewer")
BODY = [{"type": "paragraph", "text": "Whisk the eggs."}]
BASE = "https://site.example/"


def test_event_names():
    assert story_event("published", {"version": 1, "correction": None}) == "story.published"
    assert story_event("published", {"version": 2, "correction": "update"}) == "story.updated"
    assert story_event("unpublished", {}) == "story.unpublished"
    assert set(STORY_EVENTS) == {"story.published", "story.updated", "story.unpublished"}
    with pytest.raises(ValueError):
        story_event("deleted", {})


async def test_a_story_goes_live_is_corrected_and_is_taken_down(session, clock):
    sent = []

    async def emit(s, org, event, data):
        sent.append((org, event, data))

    svc = CmsService(session, clock=clock, on_change=story_hook(emit, base_url=BASE))
    item = await svc.create(ORG, "recipe", "pancakes", "ann")
    await svc.save_version(ORG, item.id, "en", title="Pancakes", body=BODY, summary="Fluffy")
    await svc.save_version(ORG, item.id, "hi", title="पैनकेक", body=BODY)
    await svc.set_topics(ORG, item.id, ["Breakfast", "eggs"], ANN)
    await svc.mark_variant_ready(ORG, item.id, "hi")
    await svc.mark_variant_ready(ORG, item.id, "en")
    await svc.submit(ORG, item.id, ANN)
    await svc.approve(ORG, item.id, BO)
    await svc.publish(ORG, item.id, BO)

    ((org, event, first),) = sent
    assert (org, event) == (ORG, "story.published")
    assert first["item_id"] == str(item.id) and first["slug"] == "pancakes"
    assert (first["title"], first["summary"], first["lang"], first["version"]) == (
        "Pancakes",
        "Fluffy",
        "en",
        1,
    )
    assert first["url"] == "https://site.example/en/pancakes"
    assert first["topics"] == ["breakfast", "eggs"] and first["correction"] is None
    assert first["updated_at"] is None and first["published_at"]
    assert [x["lang"] for x in first["langs"]] == ["en", "hi"]
    assert first["langs"][1]["url"] == "https://site.example/hi/pancakes"

    await svc.save_version(
        ORG, item.id, "en", title="Pancakes, corrected", body=BODY, summary="Fluffy"
    )
    await svc.submit(ORG, item.id, ANN)
    await svc.approve(ORG, item.id, BO)
    await svc.publish(ORG, item.id, BO, kind="correction", public_note="Fixed the title.")
    _, event, upd = sent[1]
    assert event == "story.updated" and upd["correction"] == "correction" and upd["version"] == 3
    assert upd["title"] == "Pancakes, corrected" and upd["updated_at"]
    assert upd["published_at"] == first["published_at"]  # a correction keeps its date

    await svc.unpublish(ORG, item.id, "wrong recipe", BO)
    _, event, gone = sent[2]
    assert event == "story.unpublished"
    assert gone == {"item_id": str(item.id), "slug": "pancakes", "type": "recipe", "lang": "en",
                    "url": "https://site.example/en/pancakes"}  # fmt: skip
    assert "wrong recipe" not in str(sent)  # the reason stays internal


async def test_a_failing_receiver_never_undoes_the_publish(session, clock):
    async def emit(*a):
        raise RuntimeError("endpoint registry down")

    svc = CmsService(session, clock=clock, on_change=story_hook(emit, base_url=BASE))
    item = await svc.create(ORG, "recipe", "waffles", "ann")
    await svc.save_version(ORG, item.id, "en", title="Waffles", body=BODY)
    await svc.submit(ORG, item.id, ANN)
    await svc.approve(ORG, item.id, BO)
    assert (await svc.publish(ORG, item.id, BO)).state == "published"
    assert (await story_payload(session, item, "published", {"version": 1}, base_url=BASE))[
        "title"
    ] == "Waffles"
