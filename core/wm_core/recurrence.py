"""Recurrence rules of a schedule (spec S.2): validation, the next occurrence, and the words both
fronts show.

Pure: no database, no clock. Times in a rule are wall times in the schedule's zone; every
instant in and out is UTC-aware. A wall time that does not exist (spring forward) runs at the
same wall time plus the gap, and an ambiguous one (fall back) runs once, at its first occurrence:
both are what `fold=0` resolves to. `interval` counts absolute minutes from the anchor, so DST
never moves it.
"""

import calendar
import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import http, scheduler

KINDS = ("once", "daily", "interval", "monthly")
INTERVAL_MIN = 15
INTERVAL_MAX = 10080
_FIELDS = {
    "once": {"kind", "date", "time"},
    "daily": {"kind", "time", "days"},
    "interval": {"kind", "every_minutes"},
    "monthly": {"kind", "day", "time"},
}
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _bad(detail: str):
    raise http.HttpError(400, detail)


def zone(tz) -> ZoneInfo:
    """The zone of an IANA name; 400 for anything else."""
    if not isinstance(tz, str) or not tz or tz != tz.strip():
        _bad("tz must be an IANA time zone name")
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        _bad("tz must be an IANA time zone name")


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _hhmm(rule: dict) -> str:
    value = rule.get("time")
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        _bad("recurrence.time must be HH:MM")
    return value


def validate(rule, tz) -> dict:
    """The rule as stored: its kind's fields only, `daily.days` sorted (`[]` = every day).
    400 with the field's error for a bad rule or zone."""
    zone(tz)
    if not isinstance(rule, dict):
        _bad("recurrence must be an object")
    kind = rule.get("kind")
    if kind not in KINDS:
        _bad(f"recurrence.kind must be one of {', '.join(KINDS)}")
    unknown = sorted(set(rule) - _FIELDS[kind])
    if unknown:
        _bad(f"unknown field recurrence.{unknown[0]}")
    if kind == "once":
        value = rule.get("date")
        try:
            if not isinstance(value, str) or not _DATE.fullmatch(value):
                raise ValueError
            date.fromisoformat(value)
        except ValueError:
            _bad("recurrence.date must be YYYY-MM-DD")
        return {"kind": kind, "date": value, "time": _hhmm(rule)}
    if kind == "daily":
        days = rule.get("days")
        days = [] if days is None else days
        if (not isinstance(days, list) or not all(_is_int(d) and 1 <= d <= 7 for d in days)
                or len(set(days)) != len(days)):
            _bad("recurrence.days must be a list of distinct weekdays 1..7")
        return {"kind": kind, "time": _hhmm(rule), "days": sorted(days)}
    if kind == "interval":
        every = rule.get("every_minutes")
        if not _is_int(every) or not INTERVAL_MIN <= every <= INTERVAL_MAX:
            _bad(f"recurrence.every_minutes must be an integer from {INTERVAL_MIN} "
                 f"to {INTERVAL_MAX}")
        return {"kind": kind, "every_minutes": every}
    day = rule.get("day")
    if not _is_int(day) or not (1 <= day <= 28 or day == -1):
        _bad("recurrence.day must be 1..28, or -1 for the last day")
    return {"kind": kind, "day": day, "time": _hhmm(rule)}


def _at(day: date, hhmm: str, tz: ZoneInfo) -> datetime:
    """The UTC instant of a wall time on a local date (`fold=0`: see the module docstring)."""
    hours, minutes = hhmm.split(":")
    return datetime.combine(day, time(int(hours), int(minutes)), tzinfo=tz).astimezone(UTC)


def _month_day(year: int, month: int, day: int) -> date:
    last = calendar.monthrange(year, month)[1]
    return date(year, month, last if day == -1 else day)


def next_after(rule: dict, tz: str, after: datetime, anchor: datetime) -> datetime | None:
    """The first occurrence strictly after `after` (UTC), or None when there is none (a `once`
    at or before it). `anchor` matters only to `interval`: its occurrences are anchor + k
    intervals, k >= 0."""
    kind = rule["kind"]
    if kind == "interval":
        step = timedelta(minutes=rule["every_minutes"])
        if after < anchor:
            return anchor
        return anchor + ((after - anchor) // step + 1) * step
    local = zone(tz)
    if kind == "once":
        at = _at(date.fromisoformat(rule["date"]), rule["time"], local)
        return at if at > after else None
    # a day before the local date of `after`: a zone ahead of UTC can still have a due there
    start = after.astimezone(local).date() - timedelta(days=1)
    if kind == "daily":
        days = set(rule["days"]) or set(range(1, 8))
        for offset in range(9):
            day = start + timedelta(days=offset)
            if day.isoweekday() in days:
                at = _at(day, rule["time"], local)
                if at > after:
                    return at
        raise AssertionError("a daily rule has a due within nine days")
    year, month = start.year, start.month
    for _ in range(14):
        at = _at(_month_day(year, month, rule["day"]), rule["time"], local)
        if at > after:
            return at
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    raise AssertionError("a monthly rule has a due within fourteen months")


def upcoming(rule: dict, tz: str, after: datetime, anchor: datetime, count: int) -> list:
    """Up to `count` occurrences after `after`, in order."""
    found = []
    at = next_after(rule, tz, after, anchor)
    while at is not None and len(found) < count:
        found.append(at)
        at = next_after(rule, tz, at, anchor)
    return found


def _city(tz: str) -> str:
    return tz.rsplit("/", 1)[-1].replace("_", " ")


def describe(rule: dict, tz: str) -> str:
    """"Every day at 09:00", "Every 2 h", ... and " (<city>)" for a zone other than the
    owner's."""
    kind = rule["kind"]
    if kind == "once":
        day = date.fromisoformat(rule["date"])
        words = f"Once on {_DAY_NAMES[day.weekday()]} {day:%b} {day.day} at {rule['time']}"
    elif kind == "daily":
        days = rule["days"]
        if not days or len(days) == 7:
            words = f"Every day at {rule['time']}"
        elif days == [1, 2, 3, 4, 5]:
            words = f"Weekdays at {rule['time']}"
        else:
            words = f"{', '.join(_DAY_NAMES[d - 1] for d in days)} at {rule['time']}"
    elif kind == "interval":
        hours, minutes = divmod(rule["every_minutes"], 60)
        words = f"Every {hours} h" if not minutes else f"Every {rule['every_minutes']} min"
    elif rule["day"] == -1:
        words = f"Monthly on the last day at {rule['time']}"
    else:
        words = f"Monthly on day {rule['day']} at {rule['time']}"
    if tz != scheduler.OWNER_TZ.key:
        words += f" ({_city(tz)})"
    return words
