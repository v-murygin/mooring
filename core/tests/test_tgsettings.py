import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call, free_port, make_machine
from psycopg.types.json import Jsonb

from wm_core import tgsettings

PATH = "/api/telegram/settings"
NEW_YORK = ZoneInfo("America/New_York")


def _put(conn, body, token=TELEGRAM_TOKEN):
    return call(conn, "PUT", PATH, token, body)


def test_settings_default_to_no_quiet_and_sound_only_where_the_owner_must_act(conn):
    status, body = call(conn, "GET", PATH, TELEGRAM_TOKEN)
    assert status == 200
    assert body == {
        "settings": {"quiet": None, "kinds": dict(tgsettings.DEFAULTS), "watching": True},
        "quiet_now": False,
        "tz": "America/New_York",
    }
    assert conn.execute("SELECT count(*) AS n FROM telegram_settings").fetchone()["n"] == 0


def test_put_merges_and_get_reads_it_back(conn):
    status, body = _put(conn, {"quiet": {"start": "22:00", "end": "08:00"}})
    assert status == 200 and body["settings"]["quiet"] == {"start": "22:00", "end": "08:00"}
    status, body = _put(conn, {"kinds": {"report": "silent", "machine_back": "off"}})
    assert status == 200
    status, body = _put(conn, {"kinds": {"paused": "off"}}, token=PANEL_TOKEN)
    assert status == 200
    expected = dict(tgsettings.DEFAULTS)
    expected.update(report="silent", machine_back="off", paused="off")
    status, got = call(conn, "GET", PATH, TELEGRAM_TOKEN)
    assert status == 200 and got["tz"] == "America/New_York"
    assert got["settings"] == {"quiet": {"start": "22:00", "end": "08:00"}, "kinds": expected,
                               "watching": True}
    assert got == body
    status, body = _put(conn, {"quiet": None, "kinds": {"report": "normal"}})
    assert status == 200
    expected["report"] = "normal"
    assert body["settings"] == {"quiet": None, "kinds": expected, "watching": True}
    assert body["quiet_now"] is False
    assert call(conn, "GET", PATH, TELEGRAM_TOKEN)[1] == body
    assert _put(conn, {})[1] == body
    assert conn.execute("SELECT count(*) AS n FROM telegram_settings").fetchone()["n"] == 1


def test_the_defaults_make_a_sound_only_where_the_owner_must_act():
    assert set(tgsettings.DEFAULTS) == set(tgsettings.KINDS)
    audible = {k for k, level in tgsettings.DEFAULTS.items() if level == "normal"}
    assert audible == {"needs_input", "failed", "machine_down", "command_not_done", "watchdog"}
    assert {k for k, level in tgsettings.DEFAULTS.items() if level == "silent"} == {
        "report", "paused", "machine_back", "restarted", "schedule", "schedule_missed",
        "remote_action", "pr"}


def test_a_saved_level_wins_and_an_unset_kind_follows_the_default(conn):
    # a level already stored stays; a kind not stored follows the default
    conn.execute("INSERT INTO telegram_settings (id, settings) VALUES (1, %s)",
                 (Jsonb({"quiet": None, "kinds": {"report": "normal"}}),))
    assert _put(conn, {"quiet": {"start": "22:00", "end": "08:00"}})[0] == 200
    stored = conn.execute("SELECT settings FROM telegram_settings").fetchone()["settings"]
    assert stored["kinds"] == {"report": "normal"}
    kinds = call(conn, "GET", PATH, TELEGRAM_TOKEN)[1]["settings"]["kinds"]
    assert (kinds["report"], kinds["schedule"], kinds["failed"]) == ("normal", "silent", "normal")
    assert _put(conn, {"kinds": {"schedule": "normal"}})[0] == 200
    stored = conn.execute("SELECT settings FROM telegram_settings").fetchone()["settings"]
    assert stored["kinds"] == {"report": "normal", "schedule": "normal"}


def test_off_is_refused_for_needs_input_failed_and_machine_down(conn):
    for kind in ("needs_input", "failed", "machine_down"):
        status, body = _put(conn, {"kinds": {kind: "off"}})
        assert (status, body) == (400, {"detail": f"{kind} cannot be off"})
        assert _put(conn, {"kinds": {kind: "silent"}})[0] == 200
    # one refused kind refuses the whole body
    status, _ = _put(conn, {"quiet": {"start": "23:00", "end": "07:00"},
                            "kinds": {"report": "off", "failed": "off"}})
    assert status == 400
    settings = call(conn, "GET", PATH, TELEGRAM_TOKEN)[1]["settings"]
    assert settings["quiet"] is None and settings["kinds"]["report"] == "silent"
    assert tgsettings.NEVER_OFF == {"needs_input", "failed", "machine_down"}


@pytest.mark.parametrize("body", [
    {"kinds": {"report": "loud"}},
    {"kinds": {"report": None}},
    {"kinds": {"bogus": "silent"}},
    {"kinds": ["report"]},
    {"quiet": {"start": "24:00", "end": "08:00"}},
    {"quiet": {"start": "22:00", "end": "8:00"}},
    {"quiet": {"start": "22:00", "end": "08:60"}},
    {"quiet": {"start": 2200, "end": "08:00"}},
    {"quiet": {"start": "22:00"}},
    {"quiet": {"start": "22:00", "end": "08:00", "days": "all"}},
    {"quiet": {"start": "22:00", "end": "22:00"}},
    {"quiet": "22:00-08:00"},
    {"quiet": {"start": "22:00\x00", "end": "08:00"}},
    {"mute": True},
    {"watching": None},
    {"watching": "off"},
    {"watching": 0},
])
def test_a_bad_level_kind_or_time_is_400(conn, body):
    status, answer = _put(conn, body)
    assert status == 400 and answer["detail"]
    assert conn.execute("SELECT count(*) AS n FROM telegram_settings").fetchone()["n"] == 0


def test_settings_need_owner_scope(conn):
    _, machine_token = make_machine(conn, "m1")
    for method, body in (("GET", None), ("PUT", {"kinds": {"report": "off"}})):
        assert call(conn, method, PATH, None, body)[0] == 401
        assert call(conn, method, PATH, machine_token, body) == (
            403, {"detail": "owner scope required"})
    assert conn.execute("SELECT count(*) AS n FROM telegram_settings").fetchone()["n"] == 0


def _at(date, clock):
    """An aware UTC instant for a New York wall clock, so the zone conversion is under test."""
    hour, minute = map(int, clock.split(":"))
    local = datetime(*date, hour, minute, tzinfo=NEW_YORK)
    return local.astimezone(UTC)


# 2026-01-15 is EST, 2026-07-15 EDT, and 2026-03-08 the day the clocks go forward (02:00-03:00
# does not exist), so one UTC offset read for every date would fail on two of them.
DATES = [(2026, 1, 15), (2026, 3, 8), (2026, 7, 15)]
WINDOWS = {
    ("22:00", "08:00"): {"21:59": False, "22:00": True, "03:00": True, "07:59": True,
                         "08:00": False},
    ("00:00", "08:00"): {"21:59": False, "22:00": False, "03:00": True, "07:59": True,
                         "08:00": False},
}


@pytest.mark.parametrize("date", DATES)
@pytest.mark.parametrize("window", list(WINDOWS))
@pytest.mark.parametrize("clock", ["21:59", "22:00", "03:00", "07:59", "08:00"])
def test_quiet_now_across_midnight_at_fixed_clocks(date, window, clock):
    settings = {"quiet": {"start": window[0], "end": window[1]}, "kinds": {}}
    assert tgsettings.quiet_now(settings, _at(date, clock)) is WINDOWS[window][clock]


def test_quiet_now_without_a_window_is_false():
    settings = {"quiet": None, "kinds": {}}
    for date in DATES:
        for clock in ("00:00", "03:00", "12:00", "23:59"):
            assert tgsettings.quiet_now(settings, _at(date, clock)) is False


def _request(port, method, body=None):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{PATH}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer t", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as r:
        return r.status, json.load(r)


def test_the_real_server_answers_put(conn):
    """`dispatch` routes any method; the stdlib server serves only the methods it defines."""
    port = str(free_port())
    env = {
        "PATH": os.environ["PATH"], "WM_DATABASE_URL": os.environ["WM_TEST_DSN"], "WM_PANEL_TOKEN": "p",
        "WM_TELEGRAM_TOKEN": "t", "WM_CORE_HOST": "127.0.0.1", "WM_CORE_PORT": port,
        "WM_PANEL_PUBLIC_URL": "https://panel.example.test",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "wm_core.main"], cwd=Path(__file__).resolve().parents[1],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                assert _request(port, "GET")[0] == 200
                break
            except OSError:
                assert proc.poll() is None, "core exited during boot"
                assert time.monotonic() < deadline, "core did not answer in 20 s"
                time.sleep(0.3)
        status, body = _request(port, "PUT", {"kinds": {"report": "silent"}})
        assert status == 200 and body["settings"]["kinds"]["report"] == "silent"
        assert _request(port, "GET") == (200, body)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_schedule_kinds_present_and_can_be_off(conn):
    assert {"schedule", "schedule_missed"} <= set(tgsettings.KINDS)
    assert not {"schedule", "schedule_missed"} & tgsettings.NEVER_OFF
    status, body = _put(conn, {"kinds": {"schedule": "off", "schedule_missed": "silent"}})
    assert status == 200
    assert (body["settings"]["kinds"]["schedule"], body["settings"]["kinds"]["schedule_missed"]) \
        == ("off", "silent")
    now = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)
    settings = body["settings"]
    assert tgsettings.effective({"kind": "schedule", "silent": True}, settings, now) == "off"
    assert tgsettings.effective({"kind": "schedule_missed", "silent": False}, settings, now) \
        == "silent"
    assert _put(conn, {"kinds": {"schedule_missed": "off"}})[0] == 200
