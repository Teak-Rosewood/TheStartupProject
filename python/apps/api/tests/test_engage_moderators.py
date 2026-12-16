"""A product's own engage moderators, prompt keys and thresholds in the sample API."""

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import tsp_api.main as main
from api_support import ALL_TABLES
from sqlalchemy import text
from tsp.ai.models import ChatCompletionResponse, Choice, ChoiceMessage, Usage
from tsp.db import Database, upgrade
from tsp.engage import EngageConfig, Length, LlmRubric, Submission
from tsp.engage.moderation import body_hash
from tsp.jobs import JobRegistry, Worker
from tsp.pipeline import Price
from tsp_api.engage import (
    MODERATION_MODEL,
    EngageModeration,
    engage_prompt_dirs,
    engage_thresholds,
)

DB = os.environ.get("TSP_TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/test")
MIGRATIONS = Path(__file__).parents[1] / "migrations"
MODULES = [
    "tsp.audit",
    "tsp.accounts",
    "tsp.jobs",
    "tsp.notify",
    "tsp.cms",
    "tsp.pipeline",
    "tsp.engage",
]
ORG = "pub"

TONE_PROMPT = """---
key: acme.tone
params: {"temperature": 0, "max_tokens": 100}
---
Judge only TONE for a debate site. Reply with JSON {"score": 0 to 1, "reason": one sentence}.

Comment:
{{body}}
"""


class FakeLLM:
    """Answers the product's tone rubric: sharp comments score 0.3, the rest 0.9."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.chat = SimpleNamespace(create=self.create)

    async def create(self, model, messages, **params):
        text_ = " ".join(str(m["content"]) for m in messages)
        self.calls.append((model, text_))
        sharp = "sharp" in text_.split("Comment:")[-1]
        score, reason = (0.3, "Too sharp for this site.") if sharp else (0.9, "Fine.")
        return ChatCompletionResponse(
            model=model, routed_via=f"fake/{model}", usage=Usage(prompt_tokens=50, completion_tokens=10, total_tokens=60),
            choices=[Choice(message=ChoiceMessage(content=json.dumps({"score": score, "reason": reason})))],
        )  # fmt: skip


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in (
        "ENGAGE_THRESHOLDS",
        "ENGAGE_PROMPT_DIRS",
        "ENGAGE_MODERATION_MODEL",
        "ENGAGE_BLOCKLIST",
    ):
        monkeypatch.delenv(k, raising=False)


def _rubrics(mod: EngageModeration) -> dict[str, tuple]:
    return {
        m.name: (m.prompt_key, m.fail_below, m.flag_below, m.enforce, m.model)
        for m in mod.moderators
        if isinstance(m, LlmRubric)
    }


def test_left_out_everything_is_as_before():
    mod = EngageModeration(EngageConfig(), None, None, None, None)
    assert [m.name for m in mod.moderators] == [
        "length",
        "blocklist",
        "civility",
        "relevance",
        "substance",
    ]
    assert _rubrics(mod) == {
        "civility": ("engage.civility", 0.4, 0.6, True, MODERATION_MODEL),
        "relevance": ("engage.relevance", 0.4, 0.6, True, MODERATION_MODEL),
        "substance": ("engage.substance", 0.4, 0.6, False, MODERATION_MODEL),
    }
    assert mod.prompt_dirs == []
    assert set(mod.runner.prices) == {MODERATION_MODEL}


def test_thresholds_and_prompt_folders_come_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("ENGAGE_THRESHOLDS", "civility=0.5:0.75, relevance=0.2:0.3")
    monkeypatch.setenv("ENGAGE_PROMPT_DIRS", f"{tmp_path}/a, {tmp_path}/b")
    mod = EngageModeration(EngageConfig(), None, None, None, None)
    rubrics = _rubrics(mod)
    assert rubrics["civility"][1:3] == (0.5, 0.75)
    assert rubrics["relevance"][1:3] == (0.2, 0.3)
    assert rubrics["substance"][1:3] == (0.4, 0.6)
    assert mod.prompt_dirs == [tmp_path / "a", tmp_path / "b"]
    assert engage_prompt_dirs({}) == []
    with pytest.raises(ValueError, match="not dimension=fail:flag"):
        engage_thresholds({"ENGAGE_THRESHOLDS": "civility=0.5"})
    monkeypatch.setenv("ENGAGE_THRESHOLDS", "tone=0.5:0.7")
    with pytest.raises(ValueError, match="no default rubric called tone"):
        EngageModeration(EngageConfig(), None, None, None, None)


def test_a_products_moderators_replace_the_defaults():
    tone = LlmRubric("tone", "acme.tone", fail_below=0.5, flag_below=0.7)
    pricey = LlmRubric("facts", "acme.facts", model="big-model")
    mod = EngageModeration(
        EngageConfig(),
        None,
        None,
        None,
        None,
        moderators=[Length(min_chars=5), tone, pricey],
        prices={"big-model": Price(3.0, 15.0)},
    )
    assert [m.name for m in mod.moderators] == ["length", "tone", "facts"]
    assert _rubrics(mod)["tone"] == ("acme.tone", 0.5, 0.7, True, MODERATION_MODEL)
    assert _rubrics(mod)["facts"][4] == "big-model"
    assert set(mod.runner.prices) == {MODERATION_MODEL, "big-model"}
    assert list(mod.workflow.steps) == ["mod_length", "mod_tone", "mod_facts", "decide"]


def test_build_app_passes_the_rubric_through(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", DB)
    monkeypatch.setattr(main, "build_llm", FakeLLM)
    tone = LlmRubric("tone", "acme.tone")
    app = main.build_app(engage_moderators=[tone], engage_prompt_dirs=[tmp_path])
    mod = app.state.engage_moderation
    assert mod.moderators == [tone] and mod.prompt_dirs == [tmp_path]
    monkeypatch.setattr(main, "build_llm", lambda: None)
    assert main.build_app().state.engage_moderation is None  # no AI provider, no takes


async def _drop() -> None:
    d = Database(DB)
    async with d.session() as s:
        await s.execute(text("ALTER TABLE IF EXISTS audit_log DISABLE TRIGGER USER"))
        for fk in ("fk_cms_items_current", "fk_cms_items_published"):
            await s.execute(text(f"ALTER TABLE IF EXISTS cms_items DROP CONSTRAINT IF EXISTS {fk}"))
        await s.execute(text(f"DROP TABLE IF EXISTS {ALL_TABLES} CASCADE"))
        await s.execute(text("DROP FUNCTION IF EXISTS tsp_audit_log_immutable() CASCADE"))
    await d.dispose()


@pytest.fixture
async def db():
    try:
        await _drop()
    except Exception:
        pytest.skip("local services not running (docker compose up -d)")
    await asyncio.to_thread(upgrade, DB, MIGRATIONS, modules=MODULES)
    d = Database(DB)
    yield d
    await d.dispose()
    await _drop()


async def test_a_custom_moderator_uses_its_own_prompt_and_threshold(db, tmp_path):
    (tmp_path / "acme.tone.md").write_text(TONE_PROMPT)
    llm = FakeLLM()
    mod = EngageModeration(
        EngageConfig(require_subscription=False),
        llm,
        None,
        None,
        None,
        moderators=[Length(min_chars=5), LlmRubric("tone", "acme.tone", fail_below=0.5)],
        prompt_dirs=[tmp_path],
    )
    async with mod.lifespan()(SimpleNamespace(state=SimpleNamespace(db=db))):
        pass
    async with db.session() as s:
        keys = set((await s.execute(text("SELECT DISTINCT key FROM pl_prompts"))).scalars())
    assert {"acme.tone", "engage.civility"} <= keys  # the product's prompt beside the kit's

    reg = JobRegistry()
    mod.runner.register(reg)
    worker = Worker(reg, db, poll_interval=0.01)
    ids = {}
    async with db.session() as s:
        for user, body in (("u1", "A sharp reply to the other side."), ("u2", "A kind reply.")):
            sub = Submission(org_id=ORG, item_id="story", user_id=user, side="for", body=body)
            s.add(sub)
            await s.flush()
            draft = {
                "id": str(sub.id),
                "org_id": ORG,
                "item_id": "story",
                "user_id": user,
                "side": "for",
                "body": body,
                "item_title": "",
            }
            sub.run_id = await mod.runner.start(
                ORG, mod.workflow, {"draft": draft, "body_hash": body_hash(body)}, 0.05, session=s
            )
            ids[user] = sub.id
    for _ in range(30):
        if not await worker.run_once():
            break
    async with db.session() as s:
        sharp, kind = (await s.get(Submission, ids["u1"])), (await s.get(Submission, ids["u2"]))
        assert (sharp.status, sharp.reasons, sharp.scores) == (
            "rejected",
            ["Too sharp for this site."],
            {"tone": 0.3},
        )
        assert (kind.status, kind.scores) == ("accepted", {"tone": 0.9})
        # Each author hears the decision in their in-app notifications.
        notes = (
            await s.execute(
                text("SELECT user_sub, kind, title FROM notifications ORDER BY user_sub")
            )
        ).all()
        assert [tuple(n) for n in notes] == [
            ("u1", "engage.take", "Your take wasn't published"),
            ("u2", "engage.take", "Your take is published"),
        ]
    assert llm.calls and all("Judge only TONE" in t for _, t in llm.calls)
    assert all(model == MODERATION_MODEL for model, _ in llm.calls)


def test_email_notices_follow_the_setting(monkeypatch):
    from tsp.engage.notices import Submission as Sub

    mailed = []

    async def queue(s, to, template, ctx):
        mailed.append((to, template, ctx["title"]))

    async def inapp(*args, **kw):
        return 1

    async def email_of(s, sub):
        return "asha@example.com"

    import tsp_api.engage as eng

    monkeypatch.setattr(eng, "notify_user", inapp)
    monkeypatch.setattr(eng, "user_email", email_of)
    sub = Sub(
        org_id="o", item_id="x", user_id="u1", side="for", body="b", status="accepted",
        reasons=[], points_awarded=3, appeal_complaint_id=None,
    )  # fmt: skip

    class Session:
        def begin_nested(self):
            class Nested:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *exc):
                    return False

            return Nested()

    monkeypatch.delenv("ENGAGE_EMAIL_NOTICES", raising=False)
    off = EngageModeration(EngageConfig(), None, None, None, None, email=queue)
    asyncio.run(off.notices(Session(), sub, "moderation"))
    assert mailed == []
    monkeypatch.setenv("ENGAGE_EMAIL_NOTICES", "1")
    on = EngageModeration(EngageConfig(), None, None, None, None, email=queue)
    asyncio.run(on.notices(Session(), sub, "moderation"))
    assert mailed == [("asha@example.com", "engage_take", "Your take is published")]


def test_push_notices_go_out_when_push_is_configured(monkeypatch):
    from tsp.engage.notices import Submission as Sub

    pushed = []

    async def push(s, user_id, title, body, data):
        pushed.append((user_id, title, data["kind"]))
        return 1

    async def inapp(*args, **kw):
        return 1

    import tsp_api.engage as eng

    monkeypatch.setattr(eng, "notify_user", inapp)
    monkeypatch.delenv("ENGAGE_EMAIL_NOTICES", raising=False)
    sub = Sub(
        org_id="o", item_id="x", user_id="u1", side="for", body="b", status="rejected",
        reasons=["tone"], points_awarded=0, appeal_complaint_id=None,
    )  # fmt: skip

    class Session:
        def begin_nested(self):
            class Nested:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *exc):
                    return False

            return Nested()

    without = EngageModeration(EngageConfig(), None, None, None, None)
    asyncio.run(without.notices(Session(), sub, "moderation"))
    assert pushed == []
    with_push = EngageModeration(EngageConfig(), None, None, None, None, push=push)
    asyncio.run(with_push.notices(Session(), sub, "moderation"))
    assert pushed == [("u1", "Your take wasn't published", "engage.take")]
