"""Trial extension and winback offers: rules, eligibility with reasons, grants, audit hook."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from tsp.db import scope_all_orgs
from tsp.paywall import OfferError, Offers, Standing, load_offers

T0 = datetime(2026, 6, 1, 12, tzinfo=UTC)
ORG = "org-a"

CONFIG = {
    "offers": [
        {"code": "extend7", "kind": "trial_extension", "days": 7, "before_end_days": 2,
         "after_end_days": 3, "cooldown_days": 30},
        {"code": "back20", "kind": "winback", "discount_percent": 20, "min_lapsed_days": 30,
         "max_lapsed_days": 120, "plans": ["pro"], "cooldown_days": 30},
        {"code": "back50", "kind": "winback", "discount_percent": 50, "min_lapsed_days": 121,
         "max_lapsed_days": 365},
    ]
}  # fmt: skip


class Clock:
    def __init__(self):
        self.at = T0

    def __call__(self):
        return self.at


def make(standing, clock=None, hook=None):
    state = {"s": standing}

    async def facts(s, user, org):
        return state["s"]

    o = Offers(load_offers(CONFIG), facts, on_offer=hook, clock=clock or Clock())
    return o, state


async def codes(o, s, user="u1"):
    return {e.rule.code: e.code for e in await o.check(s, user, ORG) if not e.eligible} | {
        e.rule.code: True for e in await o.check(s, user, ORG) if e.eligible
    }


def test_rules_load_from_a_dict_a_list_or_a_file_and_typos_fail_early(tmp_path):
    assert [r.code for r in load_offers(CONFIG)] == ["extend7", "back20", "back50"]
    assert len(load_offers(CONFIG["offers"])) == 3
    f = tmp_path / "plans.json"
    f.write_text(json.dumps(CONFIG))
    assert load_offers(f)[1].plans == ("pro",)
    bad = [
        ({"code": "a", "kind": "free_lunch"}, "kind"),
        ({"code": "a", "kind": "trial_extension"}, "needs days"),
        ({"code": "a", "kind": "trial_extension", "days": 3, "dayz": 1}, "unknown setting"),
        ({"code": "a", "kind": "winback"}, "discount_percent"),
        ({"code": "a", "kind": "winback", "days": 5, "min_lapsed_days": 9, "max_lapsed_days": 3}, "below"),
        ({"code": "a", "kind": "trial_extension", "days": 3, "max_per_user": 0}, "at least 1"),
        ({"code": "a", "kind": "trial_extension", "days": -3}, "negative"),
    ]  # fmt: skip
    for raw, word in bad:
        with pytest.raises(ValueError, match=word):
            load_offers([raw])
    with pytest.raises(ValueError, match="same code"):
        load_offers([CONFIG["offers"][0], CONFIG["offers"][0]])


async def test_a_trial_can_be_extended_near_its_end_and_not_before_or_long_after(db):
    clock = Clock()
    ends = T0 + timedelta(days=10)
    o, _ = make(Standing("trialing", "pro", trial_ends_at=ends), clock)
    async with db.session() as s:
        assert (await codes(o, s))["extend7"] == "too_early"
        clock.at = ends - timedelta(days=1)
        assert (await codes(o, s))["extend7"] is True
        clock.at = ends + timedelta(days=2)
        o.facts = make(Standing("ended", "pro", trial_ends_at=ends, ended_at=ends))[0].facts
        assert (await codes(o, s))["extend7"] is True  # just ended, inside the after window
        clock.at = ends + timedelta(days=4)
        assert (await codes(o, s))["extend7"] == "too_late"


async def test_there_is_no_extension_without_a_trial(db):
    async with db.session() as s:
        for st in (Standing("none"), Standing("active", "pro")):
            o, _ = make(st)
            assert (await codes(o, s))["extend7"] == "no_trial"
        o, _ = make(Standing("ended", "pro", trial_ends_at=T0 - timedelta(days=1),
                             ended_at=T0 + timedelta(days=60)))  # fmt: skip
        assert (await codes(o, s))["extend7"] == "no_trial"  # paid after the trial


async def test_winback_windows_and_plans(db):
    clock = Clock()
    ended = T0 - timedelta(days=45)
    o, state = make(Standing("ended", "pro", ended_at=ended), clock)
    async with db.session() as s:
        got = await codes(o, s)
        assert got["back20"] is True and got["back50"] == "too_recent"
        state["s"] = Standing("ended", "basic", ended_at=ended)
        assert (await codes(o, s))["back20"] == "plan"
        state["s"] = Standing("ended", "pro", ended_at=T0 - timedelta(days=200))
        got = await codes(o, s)
        assert got["back20"] == "too_old" and got["back50"] is True
        state["s"] = Standing("ended", "pro", ended_at=T0 - timedelta(days=400))
        assert (await codes(o, s))["back50"] == "too_old"
        for st, why in (
            (Standing("active", "pro"), "subscribed"),
            (Standing("none"), "never_subscribed"),
        ):
            state["s"] = st
            assert (await codes(o, s))["back20"] == why


async def test_grant_redeem_and_the_limits(db):
    clock = Clock()
    seen = []

    async def hook(s, event, user, org, rule, grant):
        seen.append((event, user, org, rule.code, grant.state))

    o, _ = make(Standing("ended", "pro", ended_at=T0 - timedelta(days=45)), clock, hook)
    async with db.session() as s:
        g = await o.grant(s, "u1", ORG, "back20")
        assert (g.kind, g.discount_percent, g.state) == ("winback", 20, "granted")
        assert g.expires_at == T0 + timedelta(days=14)
        with pytest.raises(OfferError) as e:
            await o.grant(s, "u1", ORG, "back20")
        assert e.value.reason == "used"
        assert (await codes(o, s))["back50"] == "too_recent"
        with pytest.raises(OfferError) as e:
            await o.grant(s, "u1", ORG, "nope")
        assert e.value.reason == "unknown_offer"
        got = await o.redeem(s, "u1", ORG, g.id)
        assert got.state == "redeemed" and got.redeemed_at == T0
        with pytest.raises(OfferError, match="already redeemed"):
            await o.redeem(s, "u1", ORG, g.id)
        with pytest.raises(OfferError, match="no such offer"):
            await o.redeem(s, "u2", ORG, g.id)  # another reader's offer
        assert await o.counts(s, ORG) == {"back20": 1}
    assert seen == [
        ("granted", "u1", ORG, "back20", "granted"),
        ("redeemed", "u1", ORG, "back20", "redeemed"),
    ]


async def test_cooldown_expiry_and_voiding(db):
    clock = Clock()
    o, state = make(Standing("ended", "pro", ended_at=T0 - timedelta(days=45)), clock)
    async with db.session() as s:
        g = await o.grant(s, "u1", ORG, "back20")
        state["s"] = Standing("trialing", "pro", trial_ends_at=T0 + timedelta(days=1))
        assert (await codes(o, s))["extend7"] == "cooldown"  # had an offer a moment ago
        clock.at = T0 + timedelta(days=15)
        with pytest.raises(OfferError) as e:
            await o.redeem(s, "u1", ORG, g.id)
        assert e.value.reason == "expired"
        # a withdrawn offer stops counting, against the limit and the cooldown
        clock.at = T0
        v = await o.void(s, "u1", ORG, g.id)
        assert v.state == "void"
        assert (await codes(o, s))["extend7"] is True
        with pytest.raises(OfferError, match="already void"):
            await o.void(s, "u1", ORG, g.id)
        assert await o.counts(s, ORG) == {}


async def test_offers_are_per_organization(db):
    o, _ = make(Standing("ended", "pro", ended_at=T0 - timedelta(days=45)))
    async with db.session() as s:
        await o.grant(s, "u1", "org-a", "back20")
        await o.grant(s, "u1", "org-b", "back20")  # a different publisher: its own count
        assert await o.counts(s, "org-a") == {"back20": 1}
        await scope_all_orgs(s)
        n = (await s.execute(text("SELECT count(*) FROM pw_offers"))).scalar_one()
        assert n == 2
