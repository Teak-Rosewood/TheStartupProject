"""Story templates: skeletons, required blocks checked on submit, and the routes."""

import httpx
import pytest
from cms_support import ORG
from fastapi import FastAPI
from tsp.audit import Actor
from tsp.cms import (
    BlockSpec,
    CmsError,
    CmsService,
    Principal,
    StoryTemplate,
    Templates,
    build_router,
    load_templates,
)
from tsp.cms.templates import filled

ANN = Actor("ann", "editor")
RECIPE = StoryTemplate(
    (
        BlockSpec("paragraph", label="the intro", placeholder={"text": ""}),
        BlockSpec("list", label="the ingredients", max=1, placeholder={"items": [""]}),
        BlockSpec("image", required=False),
    )
)


@pytest.fixture
def templates():
    return Templates({"recipe": RECIPE})


@pytest.fixture
def svc(session, clock, templates):
    return CmsService(session, clock=clock, templates=templates)


def test_a_block_counts_when_it_holds_something():
    assert filled({"type": "paragraph", "text": " hi "})
    assert not filled({"type": "paragraph", "text": "   "})
    assert not filled({"type": "list", "items": ["", " "]}) and filled(
        {"type": "list", "items": ["a"]}
    )
    assert filled({"type": "image", "src": "/x.png"}) and not filled({"type": "image"})
    assert filled({"type": "divider"})


def test_problems_name_missing_empty_and_extra_blocks(templates):
    assert templates.problems("recipe", []) == [
        "the intro is missing",
        "the ingredients is missing",
    ]
    body = [
        {"type": "paragraph", "text": ""},
        {"type": "list", "items": ["a"]},
        {"type": "list", "items": ["b"]},
    ]
    assert templates.problems("recipe", body) == [
        "the intro is required and empty",
        "at most 1 list block(s), found 2",
    ]
    ok = [{"type": "paragraph", "text": "Hi"}, {"type": "list", "items": ["egg"]}]
    assert templates.problems("recipe", ok) == []
    assert templates.problems("news", []) == []  # no template, no rules


def test_the_skeleton_is_a_fresh_copy_each_time(templates):
    a = templates.skeleton("recipe")
    assert [b["type"] for b in a] == ["paragraph", "list", "image"]
    a[1]["items"].append("changed")
    assert templates.skeleton("recipe")[1]["items"] == [""]
    assert templates.skeleton("unknown") == []


def test_templates_load_from_plain_data_and_reject_nonsense():
    t = load_templates(
        {
            "recipe": {
                "blocks": [
                    {"type": "paragraph", "label": "intro"},
                    {"type": "list", "required": False, "max": 2},
                ]
            }
        }
    )
    spec = t.get("recipe").blocks
    assert (spec[0].required, spec[1].required, spec[1].max, spec[0].name) == (
        True,
        False,
        2,
        "intro",
    )
    with pytest.raises(ValueError, match="needs a type"):
        load_templates({"x": {"blocks": [{"label": "oops"}]}})
    with pytest.raises(ValueError, match="no blocks"):
        load_templates({"x": {"blocks": []}})


async def test_submitting_checks_the_template(svc):
    item, v = await svc.start_from_template(ORG, "recipe", "pancakes", "ann", title="Pancakes")
    assert [b["type"] for b in v.body] == ["paragraph", "list", "image"]
    with pytest.raises(
        CmsError, match="recipe template is not met.*the intro is required and empty"
    ):
        await svc.submit(ORG, item.id, ANN)
    await svc.save_version(
        ORG, item.id, "en", title="Pancakes", created_by="ann",
        body=[{"type": "paragraph", "text": "Whisk."}, {"type": "list", "items": ["egg"]}],
    )  # fmt: skip
    assert (await svc.submit(ORG, item.id, ANN)).state == "in_review"


async def test_a_type_without_a_template_submits_as_before(svc):
    item = await svc.create(ORG, "news", "n", "ann")
    await svc.save_version(ORG, item.id, "en", title="N", body=[], created_by="ann")
    assert (await svc.submit(ORG, item.id, ANN)).state == "in_review"
    item2, v = await svc.start_from_template(ORG, "news", "n2", "ann", title="N2")
    assert v.body == []


async def test_the_routes_list_templates_and_start_a_story_from_one(db, templates):
    who = {"p": Principal(ORG, "ann", frozenset({"editor"}))}

    async def sess():
        async with db.session() as s:
            yield s

    app = FastAPI()
    app.include_router(
        build_router(
            lambda: who["p"], sess, service_factory=lambda s: CmsService(s, templates=templates)
        ),
        prefix="/api",
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        listed = (await c.get("/api/cms/templates")).json()
        assert [t["type"] for t in listed] == ["recipe"]
        assert [(b["type"], b["required"], b["max"]) for b in listed[0]["blocks"]] == [
            ("paragraph", True, None), ("list", True, 1), ("image", False, None),
        ]  # fmt: skip
        made = await c.post(
            "/api/cms/items/from-template",
            json={"type": "recipe", "slug": "pancakes", "title": "Pancakes"},
        )
        assert made.status_code == 201 and made.json()["title"] == "Pancakes"
        assert [b["type"] for b in made.json()["body"]] == ["paragraph", "list", "image"]
        again = await c.post(
            "/api/cms/items/from-template", json={"type": "recipe", "slug": "pancakes"}
        )
        assert again.status_code == 409  # the slug is taken
        who["p"] = Principal(ORG, "bo", frozenset({"reviewer"}))
        assert (await c.get("/api/cms/templates")).status_code == 403
