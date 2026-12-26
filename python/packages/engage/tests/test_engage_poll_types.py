"""Poll question types: single choice, multiple choice and the two scales, each validated on its own."""

import pytest
from engage_support import ORG
from tsp.engage import Engage, PollError, Polls

OPTS = {"options": ["pasta", "curry", "salad", "soup"]}


async def test_choice_polls_check_their_options(session, clock):
    polls = Polls(session, clock=clock)
    for bad in (
        {},
        {"options": ["only"]},
        {"options": ["a", "a"]},
        {"options": ["a", " "]},
        {"options": ["a", 3]},
        {"options": [str(i) for i in range(21)]},
    ):
        with pytest.raises(PollError, match="options"):
            await polls.create(ORG, "x", "single", bad)
    with pytest.raises(PollError, match="max_picks"):
        await polls.create(ORG, "x", "multi", {**OPTS, "max_picks": 5})
    with pytest.raises(PollError, match="max_picks"):
        await polls.create(ORG, "x", "multi", {**OPTS, "max_picks": True})
    with pytest.raises(PollError, match="kind"):
        await polls.create(ORG, "x", "ranking", OPTS)
    s = await polls.create(ORG, "x", "single", {**OPTS, "max_picks": 3})
    assert s.axes["max_picks"] == 1  # a single choice is one pick whatever was asked
    m = await polls.create(ORG, "x", "multi", OPTS)
    assert m.axes["max_picks"] == 4


async def test_single_choice_takes_exactly_one_valid_pick(session, clock):
    polls = Polls(session, clock=clock)
    p = await polls.create(ORG, "a", "single", OPTS)
    for bad, why in (
        ([], "at least one"),
        (None, "at least one"),
        ([4], "0 to 3"),
        ([-1], "0 to 3"),
        ([1, 2], "pick one"),
    ):
        with pytest.raises(PollError, match=why):
            await polls.respond("u", p.id, "before", picks=bad)
    with pytest.raises(PollError, match="picks"):
        await polls.respond("u", p.id, "before", 1)  # a position is for scales
    r = await polls.respond("u", p.id, "before", picks=[2])
    assert r.picks == [2]
    with pytest.raises(PollError, match="already"):
        await polls.respond("u", p.id, "before", picks=[1])  # final, like a scale


async def test_multi_choice_caps_dedupes_and_sorts(session, clock):
    polls = Polls(session, clock=clock)
    p = await polls.create(ORG, "a", "multi", {**OPTS, "max_picks": 2})
    with pytest.raises(PollError, match="at most 2"):
        await polls.respond("u", p.id, "before", picks=[0, 1, 2])
    with pytest.raises(PollError, match="once"):
        await polls.respond("u", p.id, "before", picks=[1, 1])
    r = await polls.respond("u", p.id, "before", picks=[3, 1])
    assert r.picks == [1, 3]


async def test_scales_reject_picks_and_choices_reject_positions(session, clock):
    polls = Polls(session, clock=clock)
    scale = await polls.create(ORG, "a", "scale1d", {"x": {"min": 0, "max": 10}})
    with pytest.raises(PollError, match="position"):
        await polls.respond("u", scale.id, "before", 3, picks=[0])
    with pytest.raises(PollError, match="needs x"):
        await polls.respond("u", scale.id, "before")
    choice = await polls.create(ORG, "a", "single", OPTS)
    with pytest.raises(PollError, match="choice poll"):
        await polls.respond("u", choice.id, "before", 1, picks=[0])
    with pytest.raises(PollError, match="choice poll"):
        await polls.respond("u", choice.id, "before", y=1, picks=[0])


async def test_choice_results_are_counted_per_option_and_withheld_below_k(session, clock):
    polls = Polls(session, clock=clock, min_k=3)
    p = await polls.create(ORG, "a", "multi", OPTS)
    await polls.respond("u0", p.id, "before", picks=[0, 1])
    await polls.respond("u1", p.id, "before", picks=[1])
    agg = await polls.aggregate(p.id)
    assert (agg["n_before"], agg["before"], agg["mean_shift"]) == (2, None, None)
    await polls.respond("u2", p.id, "before", picks=[1, 3])
    agg = await polls.aggregate(p.id)
    assert agg["before"] == [1, 3, 0, 1] and agg["after"] is None
    # after reading: u0 keeps their picks, u1 and u2 change
    await polls.respond("u0", p.id, "after", picks=[0, 1])
    await polls.respond("u1", p.id, "after", picks=[2])
    assert (await polls.aggregate(p.id))["mean_shift"] is None
    await polls.respond("u2", p.id, "after", picks=[3, 1])  # same set, other order: not a change
    agg = await polls.aggregate(p.id)
    assert agg["after"] == [1, 2, 1, 1]
    assert agg["mean_shift"] == {"n": 3, "dx": round(1 / 3, 3), "dy": None}


async def test_a_reader_sees_their_own_picks_and_both_answers_pay_the_poll(session, clock):
    e = Engage(session)
    p = await e.polls.create(ORG, "a", "single", OPTS)
    assert await e.respond_to_poll("u", p.id, "before", picks=[0]) == 0
    first = await e.polls.answers("u", p.id)
    assert first["after"] is None and first["before"]["picks"] == [0]
    assert first["before"]["x"] == 0.0 and first["before"]["y"] is None
    assert await e.respond_to_poll("u", p.id, "after", picks=[2]) > 0
    mine = await e.polls.answers("u", p.id)
    assert mine["after"]["picks"] == [2]
    hist = await e.polls.history("u")
    assert hist[0]["before"]["picks"] == [0] and hist[0]["after"]["picks"] == [2]
    assert await e.polls.answers("someone-else", p.id) == {"before": None, "after": None}
