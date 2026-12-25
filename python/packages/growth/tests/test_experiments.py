from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from tsp.growth import events, experiments
from tsp.growth.experiments import Experiment, exposure_event, readout


def test_assignment_is_stable_and_follows_the_weights():
    exp = Experiment("pricing_page", {"control": 1, "short": 1})
    assert exp.control == "control"
    assert all(exp.assign("visitor-abc") == exp.assign("visitor-abc") for _ in range(5))
    counts = {"control": 0, "short": 0}
    for i in range(4000):
        counts[exp.assign(f"visitor-{i:06d}")] += 1
    assert abs(counts["control"] - 2000) < 150
    skewed = Experiment("pricing_page", {"a": 9, "b": 1})
    share_b = sum(skewed.assign(f"v-{i:06d}") == "b" for i in range(4000)) / 4000
    assert 0.07 < share_b < 0.13
    other = Experiment("other_test", {"control": 1, "short": 1})
    assert any(exp.assign(f"v-{i:06d}") != other.assign(f"v-{i:06d}") for i in range(50))


def test_bad_experiments_are_refused():
    for key, variants in (
        ("Bad Key", {"a": 1, "b": 1}),
        ("ok_key", {"a": 1}),
        ("ok_key", {"a": 1, "b": 0}),
    ):
        with pytest.raises(ValueError):
            Experiment(key, variants)
    assert experiments.parse("ok_key", ["a", "b"]).variants == {"a": 1.0, "b": 1.0}


def test_the_exposure_event_is_a_valid_event():
    exp = Experiment("pricing_page", {"control": 1, "short": 1})
    e = exposure_event(exp, "visitor-abc123")
    assert events.validate(e)["properties"] == {
        "experiment": "pricing_page",
        "variant": exp.assign("visitor-abc123"),
    }


async def seed(s, exp, variant_of, n_per, rates):
    """``n_per`` visitors per variant; the first ``rates[v]`` of them convert after exposure."""
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    for v, converts in rates.items():
        for i in range(n_per):
            who = f"{v}-visitor-{i:04d}"
            await s.execute(
                text(
                    "INSERT INTO events (ts, name, anonymous_id, properties) VALUES (:t, :n, :a, CAST(:p AS jsonb))"
                ),
                {
                    "t": t0,
                    "n": "experiment_exposed",
                    "a": who,
                    "p": f'{{"experiment": "{exp.key}", "variant": "{v}"}}',
                },
            )
            if i < converts:
                await s.execute(
                    text(
                        "INSERT INTO events (ts, name, anonymous_id, properties) VALUES (:t, 'signup_completed', :a, '{}')"
                    ),
                    {"t": t0 + timedelta(hours=1), "a": who},
                )


async def test_readout_finds_a_winner_and_ignores_conversions_before_exposure(db):
    exp = Experiment("pricing_page", {"control": 1, "short": 1})
    async with db.session() as s:
        await seed(s, exp, None, 200, {"control": 20, "short": 50})
        # a conversion before the exposure, and a repeat exposure that changes nothing
        await s.execute(
            text(
                "INSERT INTO events (ts, name, anonymous_id, properties) VALUES (:t, 'signup_completed', 'control-visitor-0199', '{}')"
            ),
            {"t": datetime(2026, 11, 30, tzinfo=UTC)},
        )
        await s.execute(
            text(
                "INSERT INTO events (ts, name, anonymous_id, properties) VALUES (:t, 'experiment_exposed', 'control-visitor-0000', CAST(:p AS jsonb))"
            ),
            {
                "t": datetime(2026, 12, 2, tzinfo=UTC),
                "p": '{"experiment": "pricing_page", "variant": "control"}',
            },
        )
    async with db.session() as s:
        r = await readout(s, exp, "signup_completed")
    control, short = r["variants"]
    assert (control["visitors"], control["conversions"], control["rate"]) == (200, 20, 0.1)
    assert (short["visitors"], short["conversions"], short["rate"]) == (200, 50, 0.25)
    assert short["lift"] == 1.5 and short["p_value"] < 0.001
    assert r["verdict"] == "winner"
    async with db.session() as s:
        late = await readout(s, exp, "signup_completed", since=datetime(2026, 12, 3, tzinfo=UTC))
    assert late["verdict"] == "waiting" and late["variants"][0]["visitors"] == 0


async def test_readout_waits_for_enough_visitors_and_can_see_no_difference(db):
    exp = Experiment("pricing_page", {"control": 1, "short": 1})
    async with db.session() as s:
        await seed(s, exp, None, 20, {"control": 5, "short": 15})
    async with db.session() as s:
        assert (await readout(s, exp, "signup_completed"))["verdict"] == "waiting"
    async with db.session() as s:
        await s.execute(text("DELETE FROM events"))
        await seed(s, exp, None, 300, {"control": 60, "short": 63})
    async with db.session() as s:
        r = await readout(s, exp, "signup_completed")
    assert r["verdict"] == "no difference"
    with pytest.raises(ValueError):
        await readout(s, exp, "Not A Name")
