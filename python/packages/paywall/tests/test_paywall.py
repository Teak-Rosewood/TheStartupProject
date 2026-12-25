import asyncio

import pytest
from paywall_support import SECRET, FakeDns, MemCache, browser
from sqlalchemy import text
from tsp.db import scope_all_orgs
from tsp.paywall import (
    InsufficientCredits,
    Item,
    Paywall,
    paywall_jsonld,
    register_with_compliance,
    sign,
    verify,
)

ORG = "pub1"


def item(n):
    return Item(f"recipe-{n}", ORG, "recipe")


async def read(pw, db, visitor, it):
    async with db.session() as s:
        d = await pw.check(s, visitor, it)
        await pw.record_read(s, visitor, it, d)
    return d


async def one_free_per_week(pw, db, **kw):
    async with db.session() as s:
        await pw.set_policy(s, ORG, "weekly", free_items=1, window_days=7, **kw)


# -- the shared-network case comes first: it is the one that must not go wrong -----------------


async def test_many_readers_behind_one_ip_are_not_walled(pw, db):
    await one_free_per_week(pw, db)
    walled = 0
    for n in range(50):  # same network, same browser family, same language, every one a new person
        d = await read(pw, db, browser(), item(n % 7))
        walled += not d.allowed
    # a few early arrivals can be mistaken for one person coming back without a cookie; once the
    # network is recognised as shared (more than 3 meters in a day) nobody else is
    assert walled <= pw.shared_after - 1
    late = [await read(pw, db, browser(), item(99)) for _ in range(5)]
    assert all(d.allowed for d in late)


# -- the basic meter ------------------------------------------------------------------------------


async def test_hard_wall_one_item_per_week(pw, db):
    await one_free_per_week(pw, db)
    first = await read(pw, db, browser(), item(1))
    assert (
        first.allowed and first.reason == "free_quota" and first.remaining == 0 and first.set_cookie
    )
    c = first.set_cookie
    again = await read(pw, db, browser(cookie=c), item(1))  # re-reading the same item is free
    assert again.allowed and again.set_cookie is None
    second = await read(pw, db, browser(cookie=c), item(2))
    assert not second.allowed and second.reason == "wall" and second.wall == "hard"
    # the window moves on
    async with db.session() as s:
        await scope_all_orgs(s)  # the suite runs as an ordinary role: look everywhere
        await s.execute(text("update pw_reads set at = now() - interval '8 days'"))
    assert (await read(pw, db, browser(cookie=c), item(2))).allowed


async def test_clearing_the_cookie_does_not_reset_the_meter(pw, db):
    await one_free_per_week(pw, db)
    await read(pw, db, browser(), item(1))
    d = await read(pw, db, browser(), item(2))  # no cookie sent: same device signal
    assert not d.allowed
    # and the new cookie keeps the inherited count on the next request
    d2 = await read(pw, db, browser(cookie=d.set_cookie), item(3))
    assert not d2.allowed


async def test_a_different_device_has_its_own_meter(pw, db):
    await one_free_per_week(pw, db)
    await read(pw, db, browser(), item(1))
    other = await read(
        pw, db, browser(ip="198.51.100.9", ua="Mozilla/5.0 Chrome/129", lang="hi-IN"), item(2)
    )
    assert other.allowed


async def test_tampered_or_foreign_cookies_are_ignored(pw, db):
    await one_free_per_week(pw, db)
    good = (await read(pw, db, browser(), item(1))).set_cookie
    forged = good[:-4] + "0000"
    assert (
        verify(SECRET, forged) is None
        and verify("other-secret-value-0123456789abcdef", good) is None
    )
    assert (
        verify(SECRET, good) is not None and verify(SECRET, sign(SECRET, "m", issued=1)) is None
    )  # expired
    d = await read(pw, db, browser(ip="198.51.100.1", cookie=forged), item(2))
    assert d.set_cookie and d.set_cookie != forged  # a fresh meter was issued


async def test_policies_apply_by_item_type_and_unmetered_content_is_open(pw, db):
    await one_free_per_week(pw, db, applies_to=["recipe"])
    assert (await read(pw, db, browser(), Item("about", ORG, "page"))).reason == "open"
    assert (await read(pw, db, browser(), Item("x", "other-org", "recipe"))).reason == "open"


async def test_require_account_after_n_anonymous_reads(pw, db):
    async with db.session() as s:
        await pw.set_policy(s, ORG, "w", free_items=5, window_days=7, require_account_after=2)
    c = (await read(pw, db, browser(), item(1))).set_cookie
    assert (await read(pw, db, browser(cookie=c), item(2))).allowed
    d = await read(pw, db, browser(cookie=c), item(3))
    assert not d.allowed and d.require_account
    signed_in = await read(pw, db, browser(cookie=c, user="u1"), item(3))
    assert signed_in.allowed  # a free account moves the meter to the user (3 of 5 used)
    assert signed_in.remaining == 5 - 2 - 1


# -- who gets in regardless ---------------------------------------------------------------------


async def test_subscribers_always_pass_and_are_not_counted(db):
    async def entitled(s, user, org):
        return user == "sub1"

    pw = Paywall(SECRET, MemCache(), entitled=entitled, resolver=FakeDns({}))
    await one_free_per_week(pw, db)
    for n in range(5):
        d = await read(pw, db, browser(user="sub1"), item(n))
        assert d.allowed and d.reason == "entitled"
    async with db.session() as s:
        await scope_all_orgs(s)  # the suite runs as an ordinary role: look everywhere
        assert (await s.execute(text("select count(*) from pw_reads"))).scalar_one() == 0


async def test_only_verified_crawlers_get_the_full_text(db):
    googlebot = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
    dns = FakeDns(
        {
            "66.249.66.1": "crawl-66-249-66-1.googlebot.com",
            "crawl-66-249-66-1.googlebot.com": ["66.249.66.1"],
            "6.6.6.6": "evil.example.net",
            "7.7.7.7": "crawl-7.googlebot.com",
            "crawl-7.googlebot.com": ["8.8.8.8"],
        }
    )
    pw = Paywall(SECRET, MemCache(), resolver=dns)
    await one_free_per_week(pw, db)
    await read(pw, db, browser(), item(1))
    real = await read(pw, db, browser(ip="66.249.66.1", ua=googlebot), item(2))
    assert real.allowed and real.reason == "crawler"
    for ip in (
        "6.6.6.6",
        "7.7.7.7",
        "9.9.9.9",
    ):  # wrong host, forward lookup mismatch, no DNS at all
        fake = await read(pw, db, browser(ip=ip, ua=googlebot), item(1))
        second = await read(pw, db, browser(ip=ip, ua=googlebot, cookie=fake.set_cookie), item(2))
        assert fake.reason != "crawler" and not second.allowed


def test_paywall_markup_for_search_engines():
    j = paywall_jsonld("Fluffy pancakes", ".recipe-body")
    assert j["isAccessibleForFree"] is False and j["hasPart"]["cssSelector"] == ".recipe-body"


# -- gifts and credits ----------------------------------------------------------------------------


async def test_gift_links_open_one_item_up_to_max_uses(pw, db):
    await one_free_per_week(pw, db)
    async with db.session() as s:
        token = await pw.create_gift(s, "giver", item(5), max_uses=2, days=7)
        stored = (await s.execute(text("select token_hash from pw_gifts"))).scalar_one()
    assert token not in stored  # only a hash is kept
    results, readers = [], []
    for ua in (
        "Firefox/130",
        "Chrome/129",
        "Safari/17",
    ):  # three different devices, each out of free reads
        v = browser(ua=f"Mozilla/5.0 {ua}")
        c = (await read(pw, db, v, item(1))).set_cookie
        readers.append(c)
        d = await read(pw, db, browser(ua=f"Mozilla/5.0 {ua}", cookie=c, gift=token), item(5))
        results.append(d.reason)
    assert results == ["gift", "gift", "wall"]
    # the first reader comes back to the gifted item without using another use or the link
    back = await read(pw, db, browser(ua="Mozilla/5.0 Firefox/130", cookie=readers[0]), item(5))
    assert back.allowed and back.reason == "unlocked"
    wrong_item = await read(
        pw, db, browser(ip="198.51.100.30", ua="Mozilla/5.0 Opr/1", gift=token), item(6)
    )
    assert wrong_item.reason != "gift"


async def test_expired_gift_does_not_open(pw, db):
    await one_free_per_week(pw, db)
    async with db.session() as s:
        token = await pw.create_gift(s, "giver", item(5), days=7)
        await s.execute(text("update pw_gifts set expires_at = now() - interval '1 minute'"))
    c = (await read(pw, db, browser(), item(1))).set_cookie
    assert (await read(pw, db, browser(cookie=c, gift=token), item(5))).reason == "wall"


async def test_gift_creation_is_rate_limited(pw, db):
    async with db.session() as s:
        for _ in range(3):
            await pw.create_gift(s, "giver", item(1), limit_per_day=3)
        with pytest.raises(ValueError):
            await pw.create_gift(s, "giver", item(1), limit_per_day=3)


async def test_the_gift_limit_is_per_day_not_per_link_lifetime(pw, db):
    async with db.session() as s:
        for _ in range(3):
            await pw.create_gift(s, "giver", item(1), limit_per_day=3, days=30)
    async with db.session() as s:  # two days on, the links still work but no longer count
        await scope_all_orgs(s)
        await s.execute(text("update pw_gifts set created_at = now() - interval '2 days'"))
    async with db.session() as s:
        assert await pw.create_gift(s, "giver", item(1), limit_per_day=3)


async def test_two_unlocks_at_once_charge_once(pw, db):
    async with db.session() as s:
        await pw.add_credits(s, "u1", ORG, 1)

    async def unlock():
        async with db.session() as s:
            new = await pw.unlock(s, "u1", item(9))
            await asyncio.sleep(0.2)  # hold the transaction open while the other one arrives
            return new

    assert sorted(await asyncio.gather(unlock(), unlock())) == [False, True]
    async with db.session() as s:
        assert await pw.balance(s, "u1", ORG) == 0


async def test_credits_unlock_items_for_good(pw, db):
    await one_free_per_week(pw, db)
    async with db.session() as s:
        with pytest.raises(InsufficientCredits):
            await pw.unlock(s, "u1", item(9))
    async with db.session() as s:
        assert await pw.add_credits(s, "u1", ORG, 2) == 2
        assert await pw.unlock(s, "u1", item(9)) is True
        assert await pw.unlock(s, "u1", item(9)) is False  # already open: no second charge
        assert await pw.balance(s, "u1", ORG) == 1
    c = (await read(pw, db, browser(user="u1"), item(1))).set_cookie
    d = await read(pw, db, browser(user="u1", cookie=c), item(9))
    assert d.allowed and d.reason == "unlocked"
    assert not (
        await read(pw, db, browser(user="u1", cookie=c), item(10))
    ).allowed  # other items still walled


async def test_compliance_exports_and_erases_reading_history(pw, db):
    await one_free_per_week(pw, db)
    await read(pw, db, browser(user="u1"), item(1))
    async with db.session() as s:
        await pw.add_credits(s, "u1", ORG, 1)

    class Comp:
        def __init__(self):
            self.ex, self.er = {}, {}

        def register_exporter(self, n, f):
            self.ex[n] = f

        def register_eraser(self, n, f):
            self.er[n] = f

    c = Comp()
    register_with_compliance(c)
    async with db.session() as s:
        out = await c.ex["paywall"](s, "u1")
        assert [r["item"] for r in out["reads"]] == ["recipe-1"] and out["credits"][0][
            "balance"
        ] == 1
        await c.er["paywall"](s, "u1")
    async with db.session() as s:
        await scope_all_orgs(s)  # the suite runs as an ordinary role: look everywhere
        for t in ("pw_reads", "pw_credits"):
            assert (await s.execute(text(f"select count(*) from {t}"))).scalar_one() == 0


async def test_the_ip_is_never_stored(pw, db):
    await one_free_per_week(pw, db)
    await read(pw, db, browser(ip="203.0.113.77"), item(1))
    keys = " ".join(pw.cache.d)
    assert "203.0.113" not in keys and "203.0.113" not in " ".join(map(str, pw.cache.d.values()))
    async with db.session() as s:
        await scope_all_orgs(s)  # the suite runs as an ordinary role: look everywhere
        dump = (
            (await s.execute(text("select row_to_json(r)::text from pw_reads r"))).scalars().all()
        )
    assert not any("203.0.113" in x for x in dump)


async def test_purge_applies_the_retention_schedule(pw, db):
    await one_free_per_week(pw, db)
    await read(pw, db, browser(user="u1"), item(1))
    async with db.session() as s:
        await scope_all_orgs(s)  # the suite runs as an ordinary role: look everywhere
        await s.execute(text("update pw_reads set at = now() - interval '401 days'"))
        assert await pw.purge(s) == 1
        assert (await s.execute(text("select count(*) from pw_reads"))).scalar_one() == 0


# -- which policy applies -------------------------------------------------------------------------


async def _policy(pw, db, name, free, **kw):
    async with db.session() as s:
        return (await pw.set_policy(s, ORG, name, free_items=free, window_days=7, **kw)).id


async def test_the_newest_active_policy_applies(pw, db):
    await _policy(pw, db, "generous", 5)
    await _policy(pw, db, "strict", 0)  # made later, so it wins every time
    for _ in range(3):
        d = await read(pw, db, browser(), item(1))
        assert not d.allowed and d.reason == "wall"


async def test_a_policy_naming_the_type_beats_a_newer_catch_all(pw, db):
    await _policy(pw, db, "recipes", 0, applies_to=["recipe"])
    await _policy(pw, db, "everything", 5)
    assert not (await read(pw, db, browser(), item(1))).allowed
    other = Item("guide-1", ORG, "guide")  # only the catch-all covers this type
    assert (await read(pw, db, browser(), other)).reason == "free_quota"


async def test_switching_and_retiring_policies(pw, db):
    old = await _policy(pw, db, "strict", 0)
    new = await _policy(pw, db, "generous", 5, replace=True)
    async with db.session() as s:
        assert [p.id for p in await pw.policies(s, ORG)] == [new]
        assert [p.id for p in await pw.policies(s, ORG, active_only=False)] == [new, old]
    assert (await read(pw, db, browser(), item(1))).reason == "free_quota"
    async with db.session() as s:
        assert await pw.deactivate_policy(s, ORG, new) is True
        assert await pw.deactivate_policy(s, ORG, new) is False  # already retired
        assert await pw.deactivate_policy(s, "someone-else", old) is False
    assert (await read(pw, db, browser(), item(2))).reason == "open"  # no active policy left


async def test_a_per_topic_policy_counts_each_topic_on_its_own(pw, db):
    await one_free_per_week(pw, db, per_topic=True)
    tax = lambda n: Item(f"tax-{n}", ORG, "article", "tax")  # noqa: E731
    law = lambda n: Item(f"law-{n}", ORG, "article", "law")  # noqa: E731
    first = await read(pw, db, browser(), tax(1))
    assert first.allowed and first.remaining == 0
    c = first.set_cookie
    assert (await read(pw, db, browser(cookie=c), law(1))).allowed  # another topic: its own quota
    assert not (await read(pw, db, browser(cookie=c), tax(2))).allowed  # this topic is used up
    assert not (await read(pw, db, browser(cookie=c), law(2))).allowed
    assert (await read(pw, db, browser(cookie=c), tax(1))).allowed  # reopening is free
    assert (await read(pw, db, browser(cookie=c), Item("any", ORG, "article", "health"))).allowed
    no_topic = lambda n: Item(f"x-{n}", ORG, "article")  # noqa: E731
    assert (await read(pw, db, browser(cookie=c), no_topic(1))).allowed  # a bucket for no topic
    assert not (await read(pw, db, browser(cookie=c), no_topic(2))).allowed


async def test_a_policy_without_per_topic_ignores_topics(pw, db):
    await one_free_per_week(pw, db)
    d = await read(pw, db, browser(), Item("a", ORG, "article", "tax"))
    other = await read(pw, db, browser(cookie=d.set_cookie), Item("b", ORG, "article", "law"))
    assert d.allowed and not other.allowed


async def test_gift_events_reach_the_hook_without_the_token(db):
    from paywall_support import NoDns

    events = []

    async def on_gift(session, event, who, it, link):
        events.append((event, who, it.id, link))

    pw = Paywall(SECRET, MemCache(), resolver=NoDns(), on_gift=on_gift)
    await one_free_per_week(pw, db)
    async with db.session() as s:
        token = await pw.create_gift(s, "giver", item(5), max_uses=2)
    d = await read(pw, db, browser(gift=token), item(5))
    await read(pw, db, browser(cookie=d.set_cookie, gift=token), item(5))  # coming back: not new
    assert [(e[0], e[1] if e[0] == "created" else "reader", e[2]) for e in events] == [
        ("created", "giver", "recipe-5"),
        ("redeemed", "reader", "recipe-5"),
    ]
    assert all(len(e[3]) == 12 and e[3] not in token for e in events)
