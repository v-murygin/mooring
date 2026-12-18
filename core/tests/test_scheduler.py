import os
from datetime import UTC, datetime, timedelta

import psycopg
from helpers import make_machine
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from wm_core import db, scheduler

NOW = datetime(2026, 11, 19, 15, 0, tzinfo=UTC)


def _alerts(conn):
    return conn.execute(
        "SELECT title, text, facts, dedupe_key, source, silent FROM notifications "
        "WHERE dedupe_key LIKE 'machine-%' ORDER BY id"
    ).fetchall()


def _keys(conn):
    return [a["dedupe_key"] for a in _alerts(conn)]


def _watched(now=NOW):
    """A tick state that has watched, gap-free, for 20 minutes - long enough that a stale
    heartbeat is the machine's and not core's own absence."""
    return {"watch_since": now - timedelta(minutes=20), "watch_last": now - timedelta(minutes=1)}


def _machine(conn, name, last_seen_at, state="active"):
    machine_id, _ = make_machine(conn, name)
    conn.execute(
        "UPDATE machines SET last_seen_at = %s, state = %s WHERE id = %s",
        (last_seen_at, state, machine_id),
    )
    conn.commit()
    return machine_id


def _seen(conn, machine_id, at):
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s", (at, machine_id))
    conn.commit()


def _tick(conn, now, state, log=print):
    scheduler.run_tick(conn, now, state, log)
    conn.commit()


def test_never_seen_machines_are_skipped(conn):
    _machine(conn, "Studio", None)
    _tick(conn, NOW, _watched())
    assert _alerts(conn) == []


def test_removed_and_pairing_machines_are_skipped(conn):
    _machine(conn, "Gone", NOW - timedelta(hours=1), state="removed")
    _machine(conn, "New", NOW - timedelta(hours=1), state="pairing")
    _tick(conn, NOW, _watched())
    assert _alerts(conn) == []


def test_a_fresh_heartbeat_raises_no_alert(conn):
    _machine(conn, "Studio", NOW - timedelta(minutes=14))
    _tick(conn, NOW, _watched())
    assert _alerts(conn) == []


def test_down_once_per_outage_and_back_silent(conn):
    m = _machine(conn, "Studio", NOW - timedelta(minutes=20))
    state = _watched()
    for _ in range(3):
        _tick(conn, NOW, state)
    [down] = _alerts(conn)
    assert down["title"] == "🔴 Offline · Studio"
    # the owner's New York wall clock, not UTC: 14:40 UTC is 09:40 there
    assert down["text"] == (
        "No word from its Mooring agent since 09:40 (20 min). "
        "Its sessions show as unknown until it is back."
    )
    assert down["source"] == "scheduler"
    assert down["silent"] is False
    start = (NOW - timedelta(minutes=20)).isoformat()
    assert down["dedupe_key"] == f"machine-down:{m}:{start}"
    assert down["facts"] == []

    _seen(conn, m, NOW)
    for _ in range(3):
        _tick(conn, NOW, state)
    down_again, back = _alerts(conn)
    assert down_again == down
    assert back["title"] == "🟢 Back online · Studio"
    assert back["text"] == "It was offline for 20 min."
    assert back["facts"] == []
    assert back["silent"] is True
    assert back["source"] == "scheduler"
    assert back["dedupe_key"] == f"machine-back:{m}:{start}"


def test_old_notification_rows_keep_their_text(conn):
    m = _machine(conn, "Studio", NOW - timedelta(minutes=20))
    old = "No heartbeat from its agent for over 15 minutes. "
    earlier = f"machine-down:{m}:{(NOW - timedelta(days=1)).isoformat()}"
    db.insert_notification(conn, "Studio is not responding", old, dedupe_key=earlier)
    conn.commit()
    _tick(conn, NOW, _watched())
    texts = [(a["dedupe_key"], a["text"]) for a in _alerts(conn)]
    assert texts[0] == (earlier, old)
    assert len(texts) == 2
    assert texts[1][1].startswith("No word from its Mooring agent since 09:40 (20 min). ")


def test_machine_down_and_back_rows_carry_their_kind(conn):
    m = _machine(conn, "Studio", NOW - timedelta(minutes=20))
    state = _watched()
    _tick(conn, NOW, state)
    _seen(conn, m, NOW)
    _tick(conn, NOW, state)
    rows = conn.execute(
        "SELECT dedupe_key, kind FROM notifications WHERE dedupe_key LIKE 'machine-%' ORDER BY id"
    ).fetchall()
    assert [(r["dedupe_key"].split(":")[0], r["kind"]) for r in rows] == [
        ("machine-down", "machine_down"), ("machine-back", "machine_back")]


def test_each_machine_has_its_own_outage(conn):
    a = _machine(conn, "Studio", NOW - timedelta(minutes=20))
    b = _machine(conn, "Laptop", NOW - timedelta(minutes=1))
    state = _watched()
    _tick(conn, NOW, state)
    [down] = _alerts(conn)
    assert down["title"] == "🔴 Offline · Studio"
    assert down["dedupe_key"].startswith(f"machine-down:{a}:")

    _seen(conn, b, NOW - timedelta(minutes=30))
    _tick(conn, NOW, state)
    alerts = _alerts(conn)
    assert [x["title"] for x in alerts] == ["🔴 Offline · Studio", "🔴 Offline · Laptop"]
    assert alerts[1]["dedupe_key"].startswith(f"machine-down:{b}:")
    assert state["down"][a] != state["down"][b]


def test_a_second_outage_is_its_own_alert(conn):
    m = _machine(conn, "Studio", NOW - timedelta(minutes=20))
    state = _watched()
    _tick(conn, NOW, state)
    _seen(conn, m, NOW)
    _tick(conn, NOW, state)
    _seen(conn, m, NOW - timedelta(hours=2))
    _tick(conn, NOW, state)
    alerts = _alerts(conn)
    assert [a["title"] for a in alerts] == [
        "🔴 Offline · Studio", "🟢 Back online · Studio", "🔴 Offline · Studio",
    ]
    assert alerts[2]["text"].startswith("No word from its Mooring agent since 08:00 (2 h 0 min).")
    assert alerts[2]["dedupe_key"] != alerts[0]["dedupe_key"]


def test_an_open_outage_is_read_back_after_restart(conn):
    m = _machine(conn, "Studio", NOW - timedelta(minutes=30))
    _tick(conn, NOW, _watched())
    # A fresh process, past its own watch: no "down" in its state.
    fresh = _watched()
    _tick(conn, NOW, fresh)
    assert len(_alerts(conn)) == 1
    assert scheduler.open_outages(conn) == {m: (NOW - timedelta(minutes=30)).isoformat()}

    _seen(conn, m, NOW)
    _tick(conn, NOW, {})  # and another, not yet watched: the back needs no watch
    assert [a["title"] for a in _alerts(conn)] == ["🔴 Offline · Studio", "🟢 Back online · Studio"]
    assert scheduler.open_outage(conn, m) is None


def test_machine_1_never_matches_machine_12(conn):
    m1 = _machine(conn, "One", NOW - timedelta(minutes=1))
    conn.execute("SELECT setval('machines_id_seq', 11)")
    m12 = _machine(conn, "Twelve", NOW - timedelta(hours=1))
    assert (m1, m12) == (1, 12)
    conn.execute(
        "INSERT INTO notifications (title, text, dedupe_key, source) VALUES "
        "('t', 'x', %s, 'scheduler')",
        (f"machine-down:{m12}:2026-11-19T10:00:00+00:00",),
    )
    conn.commit()
    assert scheduler.open_outage(conn, m1) is None
    assert scheduler.open_outage(conn, m12) == "2026-11-19T10:00:00+00:00"
    state = _watched()
    _tick(conn, NOW, state)
    assert state["down"].get(m1) is None
    assert not any(k.startswith(f"machine-back:{m1}:") for k in _keys(conn))


def test_an_outage_key_another_source_wrote_is_not_an_outage(conn):
    """Only the scheduler's own rows say an outage is open. A row from another source whose
    key merely looks like one - here an unparseable time - neither breaks the tick nor
    produces a back message."""
    m = _machine(conn, "Studio", NOW - timedelta(minutes=1))
    for key, source in (
        (f"machine-down:{m}:x", "notify"),
        (f"machine-down:{m}:2026-11-18T10:00:00+00:00", "machine"),
    ):
        conn.execute(
            "INSERT INTO notifications (title, text, dedupe_key, source) "
            "VALUES ('t', 'x', %s, %s)",
            (key, source),
        )
    conn.commit()
    state = {}
    logs = []
    _tick(conn, NOW, state, logs.append)
    assert logs == []
    assert state["down"].get(m) is None
    assert [a["source"] for a in _alerts(conn)] == ["notify", "machine"]


def test_a_process_that_just_started_waits_out_the_threshold(conn):
    """A stale heartbeat seen by a core that has only just come up may be core's own outage:
    no beat could land while it was gone. It alerts only once it has ticked for
    MACHINE_ALERT_SECONDS and still seen none."""
    _machine(conn, "Studio", NOW - timedelta(hours=1))
    state = {}
    for minute in range(15):
        _tick(conn, NOW + timedelta(minutes=minute), state)
    assert _alerts(conn) == []
    _tick(conn, NOW + timedelta(minutes=15), state)
    assert [a["title"] for a in _alerts(conn)] == ["🔴 Offline · Studio"]


def test_a_core_outage_is_not_blamed_on_machines(conn):
    """Core (or its database) is gone for 20 minutes, no beat can land, and the first tick back
    finds a stale row. The gap restarts the watch: no down, and so no back either."""
    m = _machine(conn, "Studio", NOW)
    state = _watched()
    _tick(conn, NOW, state)
    after = NOW + timedelta(minutes=20)
    _tick(conn, after, state)
    _seen(conn, m, after)
    _tick(conn, after + timedelta(minutes=1), state)
    assert _alerts(conn) == []


def test_the_tick_writes_nothing_its_caller_rolls_back(conn):
    """The savepoints sit inside the tick's transaction: on an idle connection a
    `transaction()` block is the outer transaction and commits on its own."""
    _machine(conn, "Studio", NOW - timedelta(hours=1))
    with psycopg.connect(os.environ["WM_TEST_DSN"], row_factory=dict_row) as fresh:
        scheduler.run_tick(fresh, NOW, _watched())
        assert len(_alerts(fresh)) == 1
        fresh.rollback()
    assert _alerts(conn) == []


class _Conn:
    """A real connection whose commit raises once: on the first pass that wrote a down row."""

    def __init__(self, real, failed):
        self._real = real
        self._failed = failed

    def __getattr__(self, name):
        return getattr(self._real, name)

    def __enter__(self):
        self._real.__enter__()
        return self

    def __exit__(self, *exc):
        return self._real.__exit__(*exc)

    def commit(self):
        if not self._failed and _alerts(self._real):
            self._failed.append(True)
            raise RuntimeError("the commit failed")
        self._real.commit()


def test_a_rolled_back_tick_writes_the_alert_again(conn, monkeypatch):
    """Through the loop, which owns the commit. The pass that first writes the down row fails
    at its commit, so the row is rolled back; the state must roll back with it, or no later
    pass ever writes the alert."""
    _machine(conn, "Studio", NOW - timedelta(hours=1))
    clock = {"n": 0}

    def now_fn():
        at = NOW + timedelta(minutes=clock["n"])
        clock["n"] += 1
        return at

    real_connect = db.connect
    failed = []
    monkeypatch.setattr(scheduler.db, "connect", lambda: _Conn(real_connect(), failed))
    logs = []
    scheduler.scheduler_loop(
        lambda: clock["n"] >= 20, now_fn=now_fn, sleep_fn=lambda s: None, log=logs.append
    )
    assert failed == [True]
    assert any("the commit failed" in line for line in logs)
    assert [a["title"] for a in _alerts(conn)] == ["🔴 Offline · Studio"]


def test_a_connect_failure_is_logged_without_the_dsn(monkeypatch):
    dsn = os.environ["WM_DATABASE_URL"]

    def connect():
        raise RuntimeError(f"invalid connection string {dsn}")

    monkeypatch.setattr(scheduler.db, "connect", connect)
    passes = []
    logs = []
    scheduler.scheduler_loop(
        lambda: len(passes) >= 1, sleep_fn=lambda s: passes.append(s), log=logs.append
    )
    [line] = logs
    assert "invalid connection string ***" in line
    assert dsn not in line


def test_the_loop_sleeps_a_tick_in_one_second_steps_and_stops(conn, monkeypatch):
    monkeypatch.setattr(scheduler, "run_tick", lambda c, now, state, log: None)
    sleeps = []

    def should_stop():
        return len(sleeps) >= scheduler.TICK_SECONDS + 3

    scheduler.scheduler_loop(should_stop, sleep_fn=sleeps.append, log=print)
    assert sleeps == [1] * (scheduler.TICK_SECONDS + 3)


def test_command_expiry_failure_does_not_lose_the_alert(conn, monkeypatch):
    _machine(conn, "Studio", NOW - timedelta(hours=1))
    ran = []

    def failing(c, now):
        raise RuntimeError("command expiry failed")

    monkeypatch.setattr(scheduler.commands, "expire_stale", failing)
    monkeypatch.setattr(scheduler.watchdog, "expire_stale", lambda c: ran.append(c))
    logs = []
    _tick(conn, NOW, _watched(), logs.append)
    with psycopg.connect(os.environ["WM_TEST_DSN"], row_factory=dict_row) as other:
        assert [a["title"] for a in _alerts(other)] == ["🔴 Offline · Studio"]
    assert any("command expiry failed" in line for line in logs)
    assert ran == [conn]


def test_an_alert_failure_keeps_the_state_and_still_runs_the_expiries(conn, monkeypatch):
    _machine(conn, "Studio", NOW - timedelta(hours=1))
    calls = []

    def failing(c, now, state):
        state["watch_last"] = now
        raise RuntimeError("alerts failed")

    monkeypatch.setattr(scheduler, "machine_alerts", failing)
    monkeypatch.setattr(scheduler.commands, "expire_stale", lambda c, now: calls.append("c"))
    monkeypatch.setattr(scheduler.watchdog, "expire_stale", lambda c: calls.append("w"))
    state = _watched()
    before = dict(state)
    logs = []
    _tick(conn, NOW, state, logs.append)
    assert state == before
    assert any("alerts failed" in line for line in logs)
    assert calls == ["c", "w"]


def test_the_tick_calls_both_expiries(conn, monkeypatch):
    calls = []
    monkeypatch.setattr(
        scheduler.commands, "expire_stale", lambda c, now: calls.append(("commands", c, now))
    )
    monkeypatch.setattr(scheduler.watchdog, "expire_stale", lambda c: calls.append(("watchdog", c)))
    _tick(conn, NOW, {})
    assert calls == [("commands", conn, NOW), ("watchdog", conn)]


def test_the_tick_queues_the_worktree_cleanup_in_its_own_savepoint(conn, monkeypatch):
    calls = []

    def failing(c, now):
        calls.append(("cleanup", c, now))
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr(
        scheduler.commands, "expire_stale", lambda c, now: calls.append(("commands", c, now))
    )
    monkeypatch.setattr(scheduler.sessions, "queue_worktree_cleanup", failing)
    monkeypatch.setattr(scheduler.watchdog, "expire_stale", lambda c: calls.append(("watchdog", c)))
    logs = []
    _tick(conn, NOW, {}, logs.append)
    assert calls == [("commands", conn, NOW), ("cleanup", conn, NOW), ("watchdog", conn)]
    assert any("worktree cleanup error" in line for line in logs)


def test_the_tick_offers_a_day_old_worktree_for_removal(conn):
    from wm_core import http, sessions

    machine_id, _ = make_machine(conn, "Studio")
    now = http.utcnow()
    conn.execute("UPDATE machines SET last_seen_at = %s, agent_version = '0.4.0' WHERE id = %s",
                 (now, machine_id))
    session_id = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, agent_session_id, generation, state, "
        "created_by, ended_at, worktree) VALUES (%s, 'platform', '/r', gen_random_uuid(), 0, "
        "'ended', 'test', %s, %s) RETURNING id",
        (machine_id, now - sessions.WORKTREE_CLEANUP_AFTER - timedelta(minutes=1),
         '{"path": "/r/.claude/worktrees/cs-1", "branch": "wm/cs-1", "repo": "/r"}'),
    ).fetchone()["id"]
    conn.commit()
    logs = []
    _tick(conn, now, {}, logs.append)
    row = conn.execute("SELECT type, args, requested_by FROM machine_commands "
                       "WHERE session_id = %s", (session_id,)).fetchone()
    conn.rollback()
    assert (row["type"], row["args"]["auto"], row["requested_by"], logs) == (
        "worktree_remove", True, "scheduler", [])


def test_the_tick_expires_a_stale_pending_machine_command(conn):
    from wm_core import commands, http

    machine_id, _ = make_machine(conn, "Studio")
    command_id = commands.insert(conn, machine_id, "start", {"session_id": 1}, session_id=None,
                                 requested_by="panel")
    conn.commit()
    logs = []
    _tick(conn, http.utcnow() + timedelta(seconds=61), {}, logs.append)
    row = conn.execute("SELECT status, detail FROM machine_commands WHERE id = %s",
                       (command_id,)).fetchone()
    conn.rollback()
    assert (row["status"], row["detail"], logs) == ("expired", "not claimed within 60 s", [])


def test_the_duration_reads_in_minutes_hours_and_days():
    assert scheduler._duration(59) == "0 min"
    assert scheduler._duration(17 * 60 + 5) == "17 min"
    assert scheduler._duration(3 * 3600 + 4 * 60) == "3 h 4 min"
    assert scheduler._duration(2 * 86400 + 5 * 3600 + 59) == "2 d 5 h"


def test_run_tick_runs_schedules_in_own_savepoint(conn, monkeypatch):
    from wm_core import http

    calls = []

    def failing(c, now):
        calls.append(("schedules", c, now))
        # a write the failing step made must not survive it
        db.insert_notification(c, "half", "x", dedupe_key="schedules-half-written")
        raise RuntimeError("schedules failed")

    monkeypatch.setattr(
        scheduler.commands, "expire_stale", lambda c, now: calls.append(("commands", c, now))
    )
    monkeypatch.setattr(scheduler.schedules, "tick", failing)
    monkeypatch.setattr(
        scheduler.sessions, "queue_worktree_cleanup", lambda c, now: calls.append(("cleanup", c))
    )
    monkeypatch.setattr(scheduler.watchdog, "expire_stale", lambda c: calls.append(("watchdog", c)))
    logs = []
    _tick(conn, NOW, {}, logs.append)
    assert calls == [("commands", conn, NOW), ("schedules", conn, NOW), ("cleanup", conn),
                     ("watchdog", conn)]
    assert logs == ["scheduler schedules error: RuntimeError: schedules failed"]
    assert conn.execute("SELECT count(*) AS n FROM notifications").fetchone()["n"] == 0
    conn.rollback()
    # unpatched, the step starts a due schedule in the tick's transaction
    monkeypatch.undo()
    machine_id, _ = make_machine(conn, "Studio")
    now = http.utcnow()
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s", (now, machine_id))
    schedule_id = conn.execute(
        "INSERT INTO schedules (name, machine_id, cwd, prompt, model, effort, permission_mode, "
        "recurrence, anchor_at, next_run_at, created_by) VALUES ('Nightly', %s, '/r', 'check', "
        "'opus', 'high', 'auto', '{\"kind\": \"interval\", \"every_minutes\": 60}', %s, %s, "
        "'test') RETURNING id",
        (machine_id, now - timedelta(seconds=5), now - timedelta(seconds=5)),
    ).fetchone()["id"]
    conn.commit()
    _tick(conn, now, {}, logs.append)
    [run] = conn.execute("SELECT status, session_id FROM schedule_runs WHERE schedule_id = %s",
                         (schedule_id,)).fetchall()
    conn.rollback()
    assert run["status"] == "started" and run["session_id"] is not None
    assert len(logs) == 1


def _power(conn, machine_id, power):
    conn.execute("UPDATE machines SET power = %s WHERE id = %s",
                 (None if power is None else Jsonb(power), machine_id))
    conn.commit()


LID_CLOSED = {"lid": "closed", "sleep_disabled": False, "dark_wake": False}
DARK_WAKE = {"lid": "closed", "sleep_disabled": False, "dark_wake": True}


def test_a_mac_asleep_with_its_lid_closed_is_never_announced(conn):
    m = _machine(conn, "MacBook", NOW - timedelta(minutes=20))
    _power(conn, m, LID_CLOSED)
    _tick(conn, NOW, _watched())
    assert _alerts(conn) == []


def test_dark_wakes_are_neither_down_nor_back(conn):
    """The lid closed: sleep, a Power Nap beat, sleep again - hours of it, and not one message."""
    m = _machine(conn, "MacBook", NOW - timedelta(minutes=20))
    _power(conn, m, DARK_WAKE)
    state = _watched()
    for step in range(6):
        now = NOW + timedelta(minutes=17 * step)
        _seen(conn, m, now - timedelta(minutes=16))      # the last dark wake's beat
        _tick(conn, now, state)
        _seen(conn, m, now)                               # the next dark wake beats
        _tick(conn, now, state)
    assert _alerts(conn) == []


def test_a_closed_lid_with_sleep_disabled_is_an_outage(conn):
    """Sleep disabled: the Mac should be awake, so its silence is real."""
    m = _machine(conn, "MacBook", NOW - timedelta(minutes=20))
    _power(conn, m, {"lid": "closed", "sleep_disabled": True, "dark_wake": False})
    _tick(conn, NOW, _watched())
    assert [a["title"] for a in _alerts(conn)] == ["🔴 Offline · MacBook"]


def test_an_open_lid_or_no_power_report_is_an_outage(conn):
    open_lid = _machine(conn, "MacBook", NOW - timedelta(minutes=20))
    _power(conn, open_lid, {"lid": "open", "sleep_disabled": False, "dark_wake": False})
    _machine(conn, "Studio", NOW - timedelta(minutes=20))   # an older agent: power NULL
    _tick(conn, NOW, _watched())
    assert [a["title"] for a in _alerts(conn)] == ["🔴 Offline · MacBook", "🔴 Offline · Studio"]


def test_a_dark_wake_beat_leaves_an_announced_outage_open_until_a_full_wake(conn):
    m = _machine(conn, "Studio", NOW - timedelta(minutes=20))
    state = _watched()
    _tick(conn, NOW, state)
    _power(conn, m, DARK_WAKE)
    _seen(conn, m, NOW)
    _tick(conn, NOW, state)
    assert len(_alerts(conn)) == 1                           # no back for a dark wake
    _power(conn, m, {"lid": "open", "sleep_disabled": False, "dark_wake": False})
    _tick(conn, NOW, state)
    assert [a["title"] for a in _alerts(conn)][-1] == "🟢 Back online · Studio"
