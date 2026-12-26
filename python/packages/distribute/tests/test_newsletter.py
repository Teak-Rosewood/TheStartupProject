import pytest
from distribute_support import PANCAKES, PANEER
from tsp.distribute import Recipient, digest_context, in_segment, send_digest, templates_dir
from tsp.i18n import Catalog
from tsp.notify import Notifier, Outgoing, Templates

CAT = Catalog()
BASE = "https://food.example.com"


class Transport:
    def __init__(self):
        self.sent: list[Outgoing] = []

    async def send(self, mail):
        self.sent.append(mail)
        return f"m{len(self.sent)}"


@pytest.fixture
def notifier():
    t = Transport()
    n = Notifier(
        t,
        Templates(templates_dir()),
        sender="Food <f@example.com>",
        brand="Food Co",
        base_url=BASE,
        secret="s" * 32,
    )
    n.t = t
    return n


def test_digest_context_is_translated_and_falls_back_per_item():
    hi = digest_context([PANCAKES, PANEER], "hi", BASE, CAT)
    assert (
        hi["subject_line"] == "इस सप्ताह: 2 नई रेसिपी"
        and hi["items"][0]["url"] == f"{BASE}/hi/pancakes"
    )
    assert (
        hi["items"][1]["title"].startswith("Paneer")
        and hi["items"][1]["url"] == f"{BASE}/en/paneer-tikka"
    )  # no Hindi: default


def test_segments():
    sub, free = Recipient("a@x.com", subscriber=True), Recipient("b@x.com")
    assert in_segment(sub, "all") and in_segment(free, "all")
    assert in_segment(sub, "subscribers") and not in_segment(free, "subscribers")
    assert in_segment(free, "free") and not in_segment(sub, "free")


async def test_each_reader_gets_their_language_and_only_consenting_readers_get_mail(db, notifier):
    people = [
        Recipient("en@x.com", "en"),
        Recipient("hi@x.com", "hi", subscriber=True),
        Recipient("ta@x.com", "ta"),  # a language we do not publish in: falls back
        Recipient("no@x.com", "en"),  # never opted in
    ]
    async with db.session() as s:
        for e in ("en@x.com", "hi@x.com", "ta@x.com"):
            await notifier.set_marketing(s, e, True)
        counts = await send_digest(s, notifier, CAT, [PANCAKES], people, languages=["en", "hi"])
    assert counts == {"en": 3, "hi": 1}
    from sqlalchemy import select
    from tsp.notify.models import Email

    async with db.session() as s:
        ids = [m.id for m in (await s.execute(select(Email).order_by(Email.to_addr))).scalars()]
        statuses = {}
        for i in ids:
            statuses[i] = await notifier.deliver(s, i)
    assert sorted(statuses.values()) == ["sent", "sent", "sent", "suppressed"]
    by_to = {m.to: m for m in notifier.t.sent}
    assert set(by_to) == {"en@x.com", "hi@x.com", "ta@x.com"}
    hi = by_to["hi@x.com"]
    assert (
        hi.message.subject == "इस सप्ताह: 1 नई रेसिपी"
        and "रेसिपी पढ़ें" in hi.message.html
        and f"{BASE}/hi/pancakes" in hi.message.html
    )
    assert (
        hi.category == "marketing"
        and "List-Unsubscribe" in hi.headers
        and "unsubscribe" in hi.message.html.lower()
    )
    assert (
        "<img" not in hi.message.html and "track" not in hi.message.html.lower()
    )  # no tracking pixels
    assert by_to["ta@x.com"].message.subject.startswith("This week")


async def test_a_segment_limits_who_is_queued(db, notifier):
    people = [Recipient("a@x.com", subscriber=True), Recipient("b@x.com")]
    async with db.session() as s:
        for p in people:
            await notifier.set_marketing(s, p.email, True)
        assert await send_digest(s, notifier, CAT, [PANCAKES], people, segment="subscribers") == {
            "en": 1
        }


# -- topics and the send window ------------------------------------------------------------------

from dataclasses import replace  # noqa: E402
from datetime import UTC, datetime  # noqa: E402

from tsp.distribute import items_for, send_time  # noqa: E402

FOOD = replace(PANCAKES, topics=("breakfast", "eggs & milk"))
GRILL = replace(PANEER, topics=("grilling",))
NOW = datetime(2026, 3, 4, 7, 0, tzinfo=UTC)  # 12:30 in Kolkata, 02:00 in New York


def test_a_reader_gets_only_the_topics_they_chose_and_everything_if_they_chose_none():
    all_, picky = Recipient("a@x.com"), Recipient("b@x.com", topics=frozenset({"Eggs  & MILK"}))
    assert items_for(all_, [FOOD, GRILL]) == [FOOD, GRILL]
    assert items_for(picky, [FOOD, GRILL]) == [FOOD]  # spelling is normalized like the CMS does
    assert items_for(Recipient("c@x.com", topics=frozenset({"sport"})), [FOOD, GRILL]) == []


def test_send_time_is_the_next_local_hour_within_a_day():
    r = Recipient("a@x.com", send_hour=18, tz="Asia/Kolkata")
    assert send_time(r, NOW) == datetime(2026, 3, 4, 12, 30, tzinfo=UTC)  # 18:00 IST today
    late = Recipient("a@x.com", send_hour=9, tz="Asia/Kolkata")  # 09:00 IST has passed
    assert send_time(late, NOW) == datetime(2026, 3, 5, 3, 30, tzinfo=UTC)
    ny = Recipient("a@x.com", send_hour=8, tz="America/New_York")  # 08:00 EST is 13:00 UTC
    assert send_time(ny, NOW) == datetime(2026, 3, 4, 13, 0, tzinfo=UTC)
    assert send_time(Recipient("a@x.com"), NOW) is None
    assert send_time(Recipient("a@x.com", send_hour=10, tz="Nowhere/Land"), NOW) == datetime(
        2026, 3, 4, 10, 0, tzinfo=UTC
    )  # an unknown zone is UTC
    exact = Recipient("a@x.com", send_hour=7, tz="UTC")
    assert send_time(exact, NOW) == NOW  # this very hour: now


def test_send_time_across_a_clock_change_keeps_the_local_hour():
    r = Recipient("a@x.com", send_hour=9, tz="America/New_York")
    before = datetime(2026, 3, 7, 20, 0, tzinfo=UTC)  # the evening before the US clocks go forward
    assert send_time(r, before) == datetime(2026, 3, 8, 13, 0, tzinfo=UTC)  # 09:00 EDT, not EST


async def test_topics_filter_the_items_and_the_hour_holds_the_message(db, notifier):
    from sqlalchemy import select
    from tsp.jobs.models import Job
    from tsp.notify.models import Email

    people = [
        Recipient("all@x.com"),
        Recipient("food@x.com", topics=frozenset({"breakfast"})),
        Recipient("sport@x.com", topics=frozenset({"sport"})),
        Recipient("eve@x.com", send_hour=18, tz="Asia/Kolkata"),
    ]
    skipped: list[str] = []
    async with db.session() as s:
        for p in people:
            await notifier.set_marketing(s, p.email, True)
        counts = await send_digest(
            s, notifier, CAT, [FOOD, GRILL], people, now=NOW, skipped=skipped
        )
    assert counts == {"en": 3} and skipped == ["sport@x.com"]
    async with db.session() as s:
        mails = {m.to_addr: m for m in (await s.execute(select(Email))).scalars()}
        assert [i["title"] for i in mails["all@x.com"].context["items"]] == [
            "Fluffy pancakes in ten minutes",
            "Paneer tikka at home & fast",
        ]
        assert len(mails["food@x.com"].context["items"]) == 1
        assert "sport@x.com" not in mails
        jobs = {j.payload["email_id"]: j for j in (await s.execute(select(Job))).scalars()}
        when = {to: jobs[m.id].run_at for to, m in mails.items()}
    assert when["eve@x.com"] == datetime(2026, 3, 4, 12, 30, tzinfo=UTC)
    assert when["all@x.com"] != when["eve@x.com"]  # the others are due now (the real clock)
