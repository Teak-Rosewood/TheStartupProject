"""Schedules for recurring jobs.

- ``every 15m`` (units s, m, h, d)
- ``daily 02:30``, in UTC or in a time zone: ``daily 09:00 @Asia/Kolkata``
- ``cron 30 2 * * mon-fri``: five fields (minute hour day-of-month month day-of-week) with ``*``,
  lists, ranges, ``/step`` and month and weekday names, in UTC or ``@Zone``. As in Vixie cron, when
  both day-of-month and day-of-week are restricted a day matching either runs.

A schedule in a time zone follows its wall clock through daylight saving: ``daily 02:30`` skips the
day when 02:30 does not exist and runs once when it happens twice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_EVERY = re.compile(r"^every (\d+)([smhd])$")
_DAILY = re.compile(r"^daily ([01]\d|2[0-3]):([0-5]\d)$")
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_DAYS = "sun mon tue wed thu fri sat".split()
_HELP = (
    "use 'every 15m', 'daily 02:30' or 'cron 30 2 * * mon-fri', optionally followed by "
    "' @Area/City' for a time zone (UTC otherwise)"
)


@dataclass(frozen=True)
class _Cron:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 = Sunday
    any_day: bool  # day-of-month is *
    any_weekday: bool


def _field(text: str, lo: int, hi: int, names: list[str] | None, offset: int = 0) -> frozenset[int]:
    def num(tok: str) -> int:
        if names and tok in names:
            return names.index(tok) + offset
        if not tok.isdigit():
            raise ValueError(f"bad cron field {text!r}")
        return int(tok)

    out: set[int] = set()
    for part in text.split(","):
        base, _, step_s = part.partition("/")
        if step_s and (not step_s.isdigit() or int(step_s) < 1):
            raise ValueError(f"bad step in cron field {text!r}")
        step = int(step_s) if step_s else 1
        if base == "*":
            a, b = lo, hi
        elif "-" in base:
            x, _, y = base.partition("-")
            a, b = num(x), num(y)
        else:
            a = num(base)
            b = hi if step_s else a
        if a > b or a < lo or b > hi:
            raise ValueError(f"cron field {text!r} is outside {lo}-{hi}")
        out.update(range(a, b + 1, step))
    return frozenset(out)


def _split_zone(spec: str) -> tuple[str, ZoneInfo | None, str | None]:
    body, at, zone = spec.strip().partition("@")
    if not at:
        return body.strip().lower(), None, None
    zone = zone.strip()
    try:
        return body.strip().lower(), ZoneInfo(zone), zone
    except (ZoneInfoNotFoundError, ValueError, OSError) as e:
        raise ValueError(f"unknown time zone {zone!r}") from e


def _cron(body: str) -> _Cron:
    f = body.removeprefix("cron").split()
    if len(f) != 5:
        raise ValueError("a cron schedule has five fields: minute hour day month weekday")
    weekdays = {
        d % 7 for d in _field(f[4].replace("7", "0") if f[4].isdigit() else f[4], 0, 7, _DAYS)
    }
    return _Cron(
        _field(f[0], 0, 59, None),
        _field(f[1], 0, 23, None),
        _field(f[2], 1, 31, None),
        _field(f[3], 1, 12, _MONTHS, 1),
        frozenset(weekdays),
        f[2].startswith("*"),
        f[4].startswith("*"),
    )


def parse_schedule(spec: str) -> str:
    """Return the normalized schedule or raise ValueError."""
    body, _, zone = _split_zone(spec)
    suffix = f" @{zone}" if zone else ""
    m = _EVERY.match(body)
    if m and int(m.group(1)) > 0 and not zone:
        return body
    if _DAILY.match(body):
        return body + suffix
    if body.startswith("cron "):
        _cron(body)
        return " ".join(body.split()) + suffix
    raise ValueError(f"unsupported schedule {spec!r}; {_HELP}")


def _day_matches(c: _Cron, d: datetime) -> bool:
    in_month, in_week = d.day in c.days, (d.isoweekday() % 7) in c.weekdays
    if c.any_day and c.any_weekday:
        return True
    if c.any_day:
        return in_week
    if c.any_weekday:
        return in_month
    return in_month or in_week


def _next_cron(c: _Cron, after: datetime, tz: tzinfo) -> datetime:
    local = after.astimezone(tz).replace(tzinfo=None, second=0, microsecond=0) + timedelta(
        minutes=1
    )
    limit = local.year + 6
    while local.year <= limit:
        if local.month not in c.months:
            local = (local.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
        elif not _day_matches(c, local):
            local = local.replace(hour=0, minute=0) + timedelta(days=1)
        elif local.hour not in c.hours:
            local = local.replace(minute=0) + timedelta(hours=1)
        elif local.minute not in c.minutes:
            local += timedelta(minutes=1)
        else:
            found = local.replace(tzinfo=tz).astimezone(UTC)
            # a wall time that does not exist (clocks jump forward) comes back changed: skip it
            if found.astimezone(tz).replace(tzinfo=None) == local and found > after:
                return found
            local += timedelta(minutes=1)
    raise ValueError("this cron schedule never runs")


def next_run(spec: str, after: datetime) -> datetime:
    """The first run strictly after ``after``."""
    s = parse_schedule(spec)
    body, tz, _ = _split_zone(s)
    after = after.astimezone(UTC)
    m = _EVERY.match(body)
    if m:
        return after + timedelta(seconds=int(m.group(1)) * _UNIT[m.group(2)])
    if body.startswith("daily "):
        hh, mm = (int(x) for x in body.removeprefix("daily ").split(":"))
        every_day = _Cron(
            frozenset({mm}),
            frozenset({hh}),
            frozenset(),
            frozenset(range(1, 13)),
            frozenset(),
            True,
            True,
        )
        return _next_cron(every_day, after, tz or UTC)
    return _next_cron(_cron(body), after, tz or UTC)
