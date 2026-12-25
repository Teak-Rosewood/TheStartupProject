from datetime import UTC, datetime, time

import pytest
from sqlalchemy import select
from tsp.jobs import JobRegistry
from tsp.notify import Delivery, HeldPush, quiet_ends, register_push_flush


def at(h, m=0, day=10):
    return datetime(2026, 12, day, h, m, tzinfo=UTC)


def test_quiet_hours_in_a_time_zone_including_past_midnight():
    night = (time(22, 0), time(7, 0))
    # Kolkata is UTC+5:30: 23:00 there is 17:30 UTC, and quiet ends at 07:00 there = 01:30 UTC next day
    assert quiet_ends(at(17, 30), "Asia/Kolkata", *night) == at(1, 30, day=11)
    assert quiet_ends(at(20, 0), "Asia/Kolkata", *night) == at(1, 30, day=11)  # 01:30 local
    assert quiet_ends(at(0, 30), "Asia/Kolkata", *night) == at(1, 30, day=10)  # 06:00 there
    assert quiet_ends(at(5, 0), "Asia/Kolkata", *night) is None  # 10:30 local
    assert quiet_ends(at(1, 30), "Asia/Kolkata", *night) is None  # exactly 07:00: over
    day = (time(13, 0), time(14, 0))  # a period inside one day
    assert quiet_ends(at(13, 30), "UTC", *day) == at(14, 0)
    assert quiet_ends(at(14, 0), "UTC", *day) is None
    assert quiet_ends(at(13, 30), "UTC", None, None) is None
    assert quiet_ends(at(13, 30), "UTC", time(9), time(9)) is None  # an empty period


class Sent:
    def __init__(self):
        self.calls = []

    async def __call__(self, session, user_sub, title, body, data):
        self.calls.append((user_sub, title, body, dict(data or {})))
        return 1


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


async def test_a_push_in_quiet_hours_is_held_until_they_end_and_batched_after(db):
    sent, clock = Sent(), Clock(at(18, 0))  # 23:30 in Kolkata
    d = Delivery(sent, clock=clock)
    async with db.session() as s:
        with pytest.raises(ValueError, match="time zone"):
            await d.set_settings(s, "u1", timezone="Mars/Base")
        with pytest.raises(ValueError, match="both"):
            await d.set_settings(s, "u1", quiet_start=time(22))
        with pytest.raises(ValueError, match="batch"):
            await d.set_settings(s, "u1", batch_minutes=0)
        await d.set_settings(
            s, "u1", timezone="Asia/Kolkata", quiet_start=time(22), quiet_end=time(7)
        )
        assert await d.push(s, "u1", "Order shipped", "It is on its way") == "held"
        assert await d.push(s, "u1", "New comment") == "held"
        assert await d.push(s, "u1", "Security alert", urgent=True) == "sent"
        assert await d.push(s, "u2", "Hello") == "sent"  # no settings: straight away
        assert [c[1] for c in sent.calls] == ["Security alert", "Hello"]
        assert await d.flush(s) == 0  # nothing is due yet
    clock.now = at(1, 30, day=11)  # quiet hours over
    async with db.session() as s:
        assert await d.flush(s) == 1
        assert sent.calls[-1][:3] == (
            "u1",
            "2 new notifications",
            "Order shipped\nNew comment",
        )
        assert sent.calls[-1][3] == {"batched": "2"}
        assert await d.flush(s) == 0  # sent once
        left = (await s.execute(select(HeldPush.sent_at))).scalars().all()
        assert all(x is not None for x in left)


async def test_pushes_inside_a_window_go_out_together_and_a_single_one_unchanged(db):
    sent, clock = Sent(), Clock(at(12, 0))
    d = Delivery(sent, clock=clock)
    async with db.session() as s:
        await d.set_settings(s, "u1", batch_minutes=15)
        assert await d.push(s, "u1", "First", "a", {"k": "v"}) == "batched"
        clock.now = at(12, 10)
        assert await d.push(s, "u1", "Second") == "batched"  # joins the batch due at 12:15
        clock.now = at(12, 14)
        assert await d.flush(s) == 0
        clock.now = at(12, 15)
        assert await d.flush(s) == 1 and sent.calls[-1][1] == "2 new notifications"
        assert await d.push(s, "u1", "Third", "c", {"k": "w"}) == "batched"  # a new window opens
        clock.now = at(12, 31)
        assert await d.flush(s) == 1
        assert sent.calls[-1] == ("u1", "Third", "c", {"k": "w"})  # alone: sent as it was


async def test_quiet_hours_set_after_a_push_was_held_still_apply_at_flush(db):
    sent, clock = Sent(), Clock(at(12, 0))
    d = Delivery(sent, clock=clock)
    async with db.session() as s:
        await d.set_settings(s, "u1", batch_minutes=5)
        await d.push(s, "u1", "Held")
        await d.set_settings(s, "u1", quiet_start=time(12, 0), quiet_end=time(13, 0))
        clock.now = at(12, 6)
        assert await d.flush(s) == 0 and sent.calls == []
        clock.now = at(13, 1)
        assert await d.flush(s) == 1


def test_the_flush_job_is_scheduled_every_minute():
    reg = JobRegistry()
    register_push_flush(reg, Delivery(Sent()))
    assert reg.schedules["notify-flush-pushes"][0] == "every 1m"
    assert "notify.flush_pushes" in reg.handlers
