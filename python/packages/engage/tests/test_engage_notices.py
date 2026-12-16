"""Readers hear what moderation, a reviewer or an appeal decided about their take."""

import uuid
from pathlib import Path

from engage_support import ORG
from sqlalchemy import text
from test_engage_submissions import STAFF, Env, make_eligible, send
from tsp.engage import (
    Submission,
    all_notices,
    email_notices,
    inapp_notices,
    push_notices,
    push_prompts,
    take_notice,
    templates_dir,
)
from tsp.notify import Templates

UNCIVIL = "Only an idiot would bake this, I made it twice and it was awful."


class Inbox:
    """Stands in for ``tsp.notify.notify_user`` and checks it runs inside the caller's session."""

    def __init__(self):
        self.sent = []

    async def __call__(self, s, user_sub, kind, title, body="", url=None):
        assert (await s.execute(text("SELECT 1"))).scalar() == 1
        self.sent.append((user_sub, kind, title, body, url))
        return len(self.sent)


async def env_with(db, hook):
    e = Env(db, on_decided=hook)
    async with db.session() as s:
        await push_prompts(s)
    return e


async def test_moderation_tells_the_author_it_was_published_or_why_not(db, clock):
    inbox = Inbox()

    async def title(org, item):
        return "Butter pancakes" if item == "pancakes" else None

    async def url(org, item):
        return f"/stories/{item}"

    env = await env_with(db, inapp_notices(inbox, item_title=title, item_url=url))
    await make_eligible(db, clock)
    ok = await send(env, clock)
    assert ok.status == "accepted"
    rej = await send(env, clock, side="against", body=UNCIVIL)
    assert rej.status == "rejected"

    assert inbox.sent[0] == (
        "u1",
        "engage.take",
        "Your take is published",
        f"Your take on “Butter pancakes” is now public. You earned {ok.points_awarded} points.",
        "/stories/pancakes",
    )
    user, kind, head, body, link = inbox.sent[1]
    assert (user, kind, head) == ("u1", "engage.take", "Your take wasn't published")
    assert "Please keep it civil: no insults." in body and "appeal the decision" in body


async def test_a_flagged_take_waits_quietly_then_the_reviewers_decision_is_told(db, clock):
    inbox = Inbox()
    env = await env_with(db, inapp_notices(inbox))
    await make_eligible(db, clock)
    border = await send(
        env, clock, body="Honestly borderline harsh but I cooked it twice and it was dry."
    )
    assert border.status == "pending" and inbox.sent == []  # nobody has decided yet
    async with db.session() as s:
        await env.subs(s, clock).review(ORG, border.id, STAFF, accept=False, note="Too sharp.")
    assert inbox.sent[-1][2:4] == (
        "Your take wasn't published",
        "Your take on the story wasn't published. The reason given: Too sharp. You can edit it "
        "and send it again, or appeal the decision.",
    )


async def test_appeal_decisions_are_told_both_ways(db, clock):
    inbox = Inbox()
    env = await env_with(db, inapp_notices(inbox))
    await make_eligible(db, clock)
    for side, upheld in (("for", True), ("against", False)):
        rej = await send(env, clock, side=side, body=UNCIVIL)
        async with db.session() as s:
            await env.subs(s, clock).appeal(
                "u1", rej.id, name="Asha", email="asha@example.com", message="please"
            )
        async with db.session() as s:
            await env.subs(s, clock).resolve_appeal(
                ORG, rej.id, STAFF, upheld=upheld, resolution="Decided."
            )
    heads = [m[2] for m in inbox.sent]
    assert heads.count("Your take wasn't published") == 2
    assert "Your appeal was upheld" in heads and "Your appeal was not upheld" in heads
    denied = next(m for m in inbox.sent if m[2] == "Your appeal was not upheld")
    assert "appeal" not in denied[3].split(".", 1)[1]  # no offer to appeal again


async def test_a_failing_notice_never_undoes_the_decision(db, clock):
    async def broken(s, sub, how):
        await s.execute(text("SELECT 1/0"))

    env = await env_with(db, broken)
    await make_eligible(db, clock)
    ok = await send(env, clock)
    assert ok.status == "accepted" and ok.points_awarded > 0


def test_notice_wording_follows_the_decision():
    sub = Submission(
        id=uuid.uuid4(), org_id=ORG, item_id="x", user_id="u", side="for", body="b",
        status="rejected", reasons=["Off topic."], points_awarded=0, appeal_complaint_id=None,
    )  # fmt: skip
    n = take_notice(sub, "moderation", appealable=False)
    assert n is not None and n.body.endswith("You can edit it and send it again.")
    sub.status = "pending"
    assert take_notice(sub, "moderation") is None


class Outbox:
    """Stands in for ``Notifier.queue`` and checks the template renders with what it was given."""

    def __init__(self):
        self.sent, self.templates = [], Templates(templates_dir())

    async def __call__(self, s, to, template, ctx):
        r = self.templates.render(
            template, {"brand": "Acme", "footer": "", "unsubscribe_url": None, **ctx}
        )
        self.sent.append((to, r.subject, r.text))
        return "mail-1"


async def test_email_and_push_carry_the_same_words_and_one_failure_stops_neither(db, clock):
    inbox, outbox, pushed = Inbox(), Outbox(), []

    async def email_of(s, user):
        return {"u1": "asha@example.com"}.get(user)

    async def push(s, user, title, body, data):
        pushed.append((user, title, body, data))

    async def url(org, item):
        return f"https://news.example/stories/{item}"

    async def broken(s, sub, how):
        await s.execute(text("SELECT 1/0"))

    hook = all_notices(
        broken,
        inapp_notices(inbox),
        email_notices(outbox, email_of, item_url=url),
        push_notices(push),
    )
    env = await env_with(db, hook)
    await make_eligible(db, clock)
    ok = await send(env, clock)
    assert ok.status == "accepted"
    head, body = inbox.sent[0][2:4]
    to, subject, mail = outbox.sent[0]
    assert (to, subject) == ("asha@example.com", head) and body in mail
    assert "https://news.example/stories/pancakes" in mail
    assert pushed == [("u1", head, body, {"kind": "engage.take"})]


async def test_an_author_without_an_email_gets_none(db, clock):
    outbox = Outbox()

    async def no_email(s, user):
        return None

    env = await env_with(db, email_notices(outbox, no_email))
    await make_eligible(db, clock)
    assert (await send(env, clock)).status == "accepted" and outbox.sent == []


def test_the_take_email_renders_without_a_link():
    r = Templates(templates_dir()).render(
        "engage_take",
        {
            "brand": "Acme",
            "unsubscribe_url": None,
            "footer": "",
            "title": "Your take wasn't published",
            "body": "It's <b>off</b> & late.",
            "url": None,
        },
    )
    assert r.subject == "Your take wasn't published"  # plain text, not HTML-escaped
    assert "&lt;b&gt;off&lt;/b&gt; &amp; late" in r.html and "It's <b>off</b> & late." in r.text
    assert "Open the story" not in r.text and Path(templates_dir(), "engage_take.html").exists()
