"""Recurrence rules (spec S.2): the next occurrence of each kind, DST, bounds and the words."""

from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest

from wm_core import http, recurrence

NY = "America/New_York"


def utc(*parts) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def nxt(rule, after, anchor=None, tz=NY):
    return recurrence.next_after(recurrence.validate(rule, tz), tz, after, anchor or after)


def test_once_next_and_past_none():
    rule = {"kind": "once", "date": "2026-11-23", "time": "09:00"}
    # 09:00 EST is 14:00Z
    assert nxt(rule, utc(2026, 11, 21, 12, 0)) == utc(2026, 11, 23, 14, 0)
    assert nxt(rule, utc(2026, 11, 23, 13, 59, 59)) == utc(2026, 11, 23, 14, 0)
    # strictly after: at its own time and later there is none
    assert nxt(rule, utc(2026, 11, 23, 14, 0)) is None
    assert nxt(rule, utc(2026, 12, 1)) is None


def test_daily_every_day():
    rule = {"kind": "daily", "time": "09:00"}
    assert recurrence.validate(rule, NY) == {"kind": "daily", "time": "09:00", "days": []}
    assert nxt(rule, utc(2026, 11, 21, 12, 0)) == utc(2026, 11, 21, 14, 0)
    assert nxt(rule, utc(2026, 11, 21, 14, 0)) == utc(2026, 11, 22, 14, 0)
    # every day, also when all seven are listed
    seven = {"kind": "daily", "time": "09:00", "days": [7, 1, 2, 3, 4, 5, 6]}
    assert nxt(seven, utc(2026, 11, 21, 14, 0)) == utc(2026, 11, 22, 14, 0)
    # a zone ahead of UTC: 01:00 in Tokyo on Nov 22 is 16:00Z on Nov 21
    tokyo = {"kind": "daily", "time": "01:00"}
    assert nxt(tokyo, utc(2026, 11, 21, 15, 0), tz="Asia/Tokyo") == utc(2026, 11, 21, 16, 0)


def test_daily_weekdays_filter():
    weekdays = {"kind": "daily", "time": "09:00", "days": [5, 4, 3, 2, 1]}
    assert recurrence.validate(weekdays, NY)["days"] == [1, 2, 3, 4, 5]
    # Fri Nov 20 2026 after 09:00 -> Mon Nov 23
    assert nxt(weekdays, utc(2026, 11, 20, 15, 0)) == utc(2026, 11, 23, 14, 0)
    mon_wed_fri = {"kind": "daily", "time": "18:30", "days": [1, 3, 5]}
    assert nxt(mon_wed_fri, utc(2026, 11, 23, 23, 30)) == utc(2026, 11, 25, 23, 30)
    sunday = {"kind": "daily", "time": "09:00", "days": [7]}
    # Sun Nov 22 at 09:00 itself is not after itself -> the next Sunday
    assert nxt(sunday, utc(2026, 11, 22, 14, 0)) == utc(2026, 11, 29, 14, 0)
    for bad in ([0], [8], [1, 1], "1", [True]):
        with pytest.raises(http.HttpError) as err:
            recurrence.validate({"kind": "daily", "time": "09:00", "days": bad}, NY)
        assert err.value.status == 400
        assert err.value.detail == "recurrence.days must be a list of distinct weekdays 1..7"


def test_monthly_last_day_february_and_leap():
    last = {"kind": "monthly", "day": -1, "time": "09:00"}
    # 2027 is not a leap year, 2028 is
    assert nxt(last, utc(2027, 2, 1)) == utc(2027, 2, 28, 14, 0)
    assert nxt(last, utc(2028, 2, 1)) == utc(2028, 2, 29, 14, 0)
    assert nxt(last, utc(2028, 2, 29, 14, 0)) == utc(2028, 3, 31, 13, 0)  # EDT by then
    first = {"kind": "monthly", "day": 1, "time": "09:00"}
    assert nxt(first, utc(2026, 12, 1, 14, 0)) == utc(2027, 1, 1, 14, 0)
    for day in (0, 29, 31, -2, "1"):
        with pytest.raises(http.HttpError) as err:
            recurrence.validate({"kind": "monthly", "day": day, "time": "09:00"}, NY)
        assert err.value.detail == "recurrence.day must be 1..28, or -1 for the last day"


def test_spring_forward_0230_runs_0330():
    # 2026-03-08 in New York: 02:00 EST jumps to 03:00 EDT; 02:30 does not exist
    rule = {"kind": "daily", "time": "02:30"}
    found = nxt(rule, utc(2026, 3, 8, 5, 0))
    assert found == utc(2026, 3, 8, 7, 30)
    assert found.astimezone(recurrence.zone(NY)).strftime("%H:%M %Z") == "03:30 EDT"
    # and the day after is 02:30 EDT again
    assert nxt(rule, found) == utc(2026, 3, 9, 6, 30)


def test_fall_back_0130_runs_once():
    # 2026-11-01 in New York: 01:30 happens at 05:30Z (EDT) and again at 06:30Z (EST)
    rule = {"kind": "daily", "time": "01:30"}
    first = nxt(rule, utc(2026, 11, 1, 4, 0))
    assert first == utc(2026, 11, 1, 5, 30)
    # the second 01:30 is not a due: the next one is the following night
    assert nxt(rule, first) == utc(2026, 11, 2, 6, 30)


def test_interval_absolute_across_dst():
    rule = {"kind": "interval", "every_minutes": 120}
    anchor = utc(2026, 3, 7, 23, 0)
    # strictly after the anchor: k >= 1 from it; before it, the anchor itself
    assert nxt(rule, anchor, anchor) == utc(2026, 3, 8, 1, 0)
    assert nxt(rule, anchor - timedelta(minutes=5), anchor) == anchor
    # across the 2026-03-08 spring forward every due is still exactly 2 h of real time apart
    at, dues = anchor, []
    for _ in range(6):
        at = nxt(rule, at, anchor)
        dues.append(at)
    assert [b - a for a, b in pairwise(dues)] == [timedelta(hours=2)] * 5
    assert nxt(rule, utc(2026, 3, 8, 6, 59), anchor) == utc(2026, 3, 8, 7, 0)
    assert nxt(rule, utc(2026, 3, 8, 7, 0), anchor) == utc(2026, 3, 8, 9, 0)


def test_interval_bounds_15_to_10080():
    for every in (15, 10080):
        assert recurrence.validate({"kind": "interval", "every_minutes": every}, NY) == {
            "kind": "interval", "every_minutes": every}
    for every in (14, 10081, 0, -15, 60.0, "60", True, None):
        with pytest.raises(http.HttpError) as err:
            recurrence.validate({"kind": "interval", "every_minutes": every}, NY)
        assert (err.value.status, err.value.detail) == (
            400, "recurrence.every_minutes must be an integer from 15 to 10080")


def test_invalid_tz_400():
    rule = {"kind": "daily", "time": "09:00"}
    for tz in ("Mars/Olympus", "", " America/New_York", None, 5, "../etc/passwd", "/etc/zone"):
        with pytest.raises(http.HttpError) as err:
            recurrence.validate(rule, tz)
        assert (err.value.status, err.value.detail) == (400, "tz must be an IANA time zone name")
    assert recurrence.validate(rule, "Europe/Berlin")["kind"] == "daily"


def test_a_bad_rule_names_its_field():
    cases = [
        ([], "recurrence must be an object"),
        ({"kind": "weekly"}, "recurrence.kind must be one of once, daily, interval, monthly"),
        ({"kind": "daily", "time": "9:00"}, "recurrence.time must be HH:MM"),
        ({"kind": "daily", "time": "24:00"}, "recurrence.time must be HH:MM"),
        ({"kind": "once", "date": "2026-02-30", "time": "09:00"},
         "recurrence.date must be YYYY-MM-DD"),
        ({"kind": "once", "date": "26-11-23", "time": "09:00"},
         "recurrence.date must be YYYY-MM-DD"),
        ({"kind": "interval", "every_minutes": 60, "time": "09:00"},
         "unknown field recurrence.time"),
    ]
    for rule, detail in cases:
        with pytest.raises(http.HttpError) as err:
            recurrence.validate(rule, NY)
        assert (err.value.status, err.value.detail) == (400, detail), rule


def test_describe_strings():
    def words(rule, tz=NY):
        return recurrence.describe(recurrence.validate(rule, tz), tz)

    assert words({"kind": "once", "date": "2026-11-23", "time": "09:00"}) == (
        "Once on Mon Nov 23 at 09:00")
    assert words({"kind": "daily", "time": "09:00"}) == "Every day at 09:00"
    assert words({"kind": "daily", "time": "09:00", "days": [1, 2, 3, 4, 5]}) == (
        "Weekdays at 09:00")
    assert words({"kind": "daily", "time": "09:00", "days": [5, 1, 3]}) == (
        "Mon, Wed, Fri at 09:00")
    assert words({"kind": "interval", "every_minutes": 120}) == "Every 2 h"
    assert words({"kind": "interval", "every_minutes": 45}) == "Every 45 min"
    assert words({"kind": "monthly", "day": 1, "time": "09:00"}) == "Monthly on day 1 at 09:00"
    assert words({"kind": "monthly", "day": -1, "time": "09:00"}) == (
        "Monthly on the last day at 09:00")
    # the zone's city follows when it is not the owner's default
    assert words({"kind": "daily", "time": "09:00"}, "Europe/Berlin") == (
        "Every day at 09:00 (Berlin)")
    assert words({"kind": "interval", "every_minutes": 45}, "America/Los_Angeles") == (
        "Every 45 min (Los Angeles)")
