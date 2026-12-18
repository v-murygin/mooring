"""Scheduled tasks: the routes, and the scheduler step at fixed clocks.

The step tests run `schedules.tick` at NOW, a fixed time years ahead, with the machine's last
beat set against that clock; the route tests run on the real clock, as the dispatcher does.
"""

import logging
import os
import time
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import psycopg
import pytest
from helpers import BOTH_AGENTS, CLAUDE_AGENTS, PANEL_TOKEN, TELEGRAM_TOKEN, account, call
from psycopg.types.json import Jsonb
from test_fork import current_agent
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    fresh_absences,
    machine,
    notifications,
    session_row,
    start,
)

from wm_core import http, recurrence, schedules

# Tue Jan 8 2030, 09:00 in New York (EST)
NOW = datetime(2030, 1, 8, 14, 0, tzinfo=UTC)
PATH = "/api/schedules"


def sbody(mid: int, **over) -> dict:
    base = {
        "name": "Nightly", "machine_id": mid, "cwd": "/Users/owner/work",
        "prompt": "run the checks", "agent": "claude", "model": "opus", "effort": "high",
        "permission_mode": "auto_edit", "recurrence": {"kind": "daily", "time": "09:00"},
    }
    base.update(over)
    return base


def create(conn, mid: int, **over) -> dict:
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, **over))
    assert status == 201, out
    return out["schedule"]


def scheduled(conn, mid: int, *, next_run_at=NOW, anchor_at=None, **over) -> int:
    """A schedule made through the route, then set due at `next_run_at` on the fixed clock."""
    sid = create(conn, mid, **over)["id"]
    conn.execute(
        "UPDATE schedules SET next_run_at = %s, anchor_at = COALESCE(%s, anchor_at) "
        "WHERE id = %s",
        (next_run_at, anchor_at, sid),
    )
    conn.commit()
    return sid


def beat(conn, mid: int, at: datetime) -> None:
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s", (at, mid))
    conn.commit()


def tick(conn, now: datetime) -> None:
    schedules.tick(conn, now)
    conn.commit()


def runs(conn, sid: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM schedule_runs WHERE schedule_id = %s ORDER BY due_at, id", (sid,)
    ).fetchall()
    conn.commit()
    return rows


def schedule_row(conn, sid: int) -> dict:
    row = conn.execute("SELECT * FROM schedules WHERE id = %s", (sid,)).fetchone()
    conn.commit()
    return row


def sessions_of(conn, sid: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM sessions WHERE schedule_id = %s ORDER BY id", (sid,)
    ).fetchall()
    conn.commit()
    return rows


def notices(conn, kind: str | None = None) -> list[dict]:
    return [n for n in notifications(conn) if kind is None or n["kind"] == kind]


def start_args(conn, session_id: int) -> dict:
    row = conn.execute(
        "SELECT args FROM machine_commands WHERE session_id = %s AND type = 'start'",
        (session_id,),
    ).fetchone()
    conn.commit()
    return row["args"]


# --- create and validation --------------------------------------------------------------------


def test_create_and_validation(conn):
    mid, token = machine(conn)
    before = http.utcnow()
    schedule = create(conn, mid)
    after = http.utcnow()
    assert "deleted_at" not in schedule
    assert {k: schedule[k] for k in (
        "name", "machine_id", "machine_name", "cwd", "prompt", "title", "model", "effort",
        "permission_mode", "account", "worktree", "recurrence", "tz", "overlap",
        "catch_up_minutes", "enabled", "created_by", "describe", "last_run")} == {
        "name": "Nightly", "machine_id": mid, "machine_name": "studio",
        "cwd": "/Users/owner/work", "prompt": "run the checks", "title": None, "model": "opus",
        "effort": "high", "permission_mode": "auto_edit", "account": None,
        "worktree": False, "recurrence": {"kind": "daily", "time": "09:00", "days": []},
        "tz": "America/New_York", "overlap": "skip", "catch_up_minutes": 720, "enabled": True,
        "created_by": "panel", "describe": "Every day at 09:00", "last_run": None,
    }
    rule = schedule["recurrence"]
    row = schedule_row(conn, schedule["id"])
    assert before <= row["anchor_at"] <= after
    assert row["next_run_at"] == recurrence.next_after(rule, row["tz"], row["anchor_at"],
                                                       row["anchor_at"])
    # the Telegram front may create too; a machine may not
    status, out = call(conn, "POST", PATH, TELEGRAM_TOKEN, sbody(mid, name="From the bot"))
    assert (status, out["schedule"]["created_by"]) == (201, "telegram")
    assert call(conn, "POST", PATH, token, sbody(mid))[0] == 403
    # the list, by name, and one schedule with its upcoming times
    status, out = call(conn, "GET", PATH, TELEGRAM_TOKEN)
    assert status == 200
    assert [s["name"] for s in out["schedules"]] == ["From the bot", "Nightly"]
    status, out = call(conn, "GET", f"{PATH}/{schedule['id']}", PANEL_TOKEN)
    assert status == 200 and out["runs"] == []
    assert out["schedule"]["id"] == schedule["id"]
    assert len(out["upcoming"]) == 5
    assert out["upcoming"][0] == row["next_run_at"]
    assert call(conn, "GET", f"{PATH}/99999", PANEL_TOKEN)[0] == 404
    assert call(conn, "GET", f"{PATH}/99999999999", PANEL_TOKEN)[0] == 404
    cases = [
        ({"name": ""}, "name must be 1 to 80 characters"),
        ({"name": "x" * 81}, "name must be 1 to 80 characters"),
        ({"prompt": ""}, "prompt must be 1 to 8192 characters"),
        ({"prompt": "x" * 8193}, "prompt must be 1 to 8192 characters"),
        ({"prompt": "a\x00b"}, "prompt must not contain a NUL byte"),
        ({"title": "t" * 121}, "title must be null or a string of at most 120 characters"),
        ({"effort": "two words"},
         "effort must be a short token (A-Z, a-z, 0-9, ., _, -; at most 32)"),
        ({"overlap": "queue"}, "overlap must be one of skip, wait, parallel"),
        ({"catch_up_minutes": 2881}, "catch_up_minutes must be an integer from 0 to 2880"),
        ({"account": 0}, "account must be null or an integer >= 1"),
        ({"account": "2"}, "account must be null or an integer >= 1"),
        ({"account": True}, "account must be null or an integer >= 1"),
        ({"account": 2**31}, "account must be null or an integer >= 1"),
        ({"switch_to": 2}, "unknown field 'switch_to'"),
        ({"switch_to": None}, "unknown field 'switch_to'"),
        ({"worktree": "yes"}, "worktree must be true or false"),
        ({"tz": "Mars/Base"}, "tz must be an IANA time zone name"),
        ({"recurrence": {"kind": "interval", "every_minutes": 10}},
         "recurrence.every_minutes must be an integer from 15 to 10080"),
        ({"model": None}, "model must be a non-empty string of at most 200 characters"),
        ({"bogus": 1}, "unknown field 'bogus'"),
    ]
    for over, detail in cases:
        status, out = call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, **over))
        assert (status, out["detail"]) == (400, detail), over
    missing = sbody(mid)
    del missing["recurrence"]
    assert call(conn, "POST", PATH, PANEL_TOKEN, missing) == (
        400, {"detail": "recurrence is required"})
    assert call(conn, "POST", PATH, PANEL_TOKEN, sbody(99999))[0] == 404
    # every field a body may carry is stored as given
    full = create(conn, mid, title="checks", account=2, tz="Europe/Berlin", overlap="wait",
                  catch_up_minutes=0, enabled=False,
                  recurrence={"kind": "monthly", "day": -1, "time": "07:15"})
    assert (full["title"], full["account"], full["tz"], full["overlap"],
            full["catch_up_minutes"], full["enabled"], full["next_run_at"]) == (
        "checks", 2, "Europe/Berlin", "wait", 0, False, None)
    assert full["describe"] == "Monthly on the last day at 07:15 (Berlin)"
    count = conn.execute("SELECT count(*) AS n FROM schedules").fetchone()["n"]
    conn.commit()
    assert count == 3


def test_schedule_takes_mooring_mode_names_and_a_reported_agent(conn):
    mid, _ = machine(conn)
    modes = "permission_mode must be one of ask, auto_edit, plan, auto, allowed_only, full"
    agent = "agent must be an agent name (a-z, 0-9, -, from a letter)"
    for over, detail in (
        ({"permission_mode": "manual"}, modes),
        ({"permission_mode": "bypassPermissions"}, modes),
        ({"agent": "Claude"}, agent), ({"agent": ""}, agent), ({"agent": None}, agent),
        ({"agent": 3}, agent),
    ):
        status, out = call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, **over))
        assert (status, out["detail"]) == (400, detail), over
    # a well-formed name the Mac does not report is the report's 409, not a list of core's own
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, agent="codex"))
    assert status == 409 and out["detail"].startswith("agent_not_reported")
    # the agent is required, as is each of the others
    nameless = {k: v for k, v in sbody(mid).items() if k != "agent"}
    assert call(conn, "POST", PATH, PANEL_TOKEN, nameless) == (400, {"detail": "agent is required"})
    assert create(conn, mid)["agent"] == "claude"
    assert create(conn, mid, permission_mode="full", agent="claude")["permission_mode"] == "full"
    sid = scheduled(conn, mid, agent="claude")
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=10))
    [session] = sessions_of(conn, sid)
    args = start_args(conn, session["id"])
    assert (args["agent"], session["agent"]) == ("claude", "claude")


def test_create_from_session_copies_settings(conn):
    mid, _ = machine(conn)
    sid, _ = start(conn, mid, title="build", prompt="fix the build", model="sonnet",
                   effort="low", permission_mode="plan")
    daily = {"kind": "daily", "time": "09:00", "days": [1, 2, 3, 4, 5]}
    status, out = call(conn, "POST", PATH, TELEGRAM_TOKEN,
                       {"from_session": sid, "recurrence": daily})
    assert status == 201, out
    got = out["schedule"]
    assert {k: got[k] for k in ("name", "machine_id", "cwd", "prompt", "model", "effort",
                                "permission_mode", "worktree", "describe")} == {
        "name": "build", "machine_id": mid, "cwd": "/Users/owner/work",
        "prompt": "fix the build", "model": "sonnet", "effort": "low",
        "permission_mode": "plan", "worktree": False, "describe": "Weekdays at 09:00",
    }
    # every body field overrides; without a title the name is the prompt's first 40 characters
    prompt = "refactor   the payment\nmodule and then run every test in the suite"
    untitled, _ = start(conn, mid, title=None, prompt=prompt)
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, {
        "from_session": untitled, "recurrence": daily, "model": "opus", "overlap": "parallel"})
    assert status == 201, out
    assert out["schedule"]["name"] == "refactor the payment module and then run"
    assert (out["schedule"]["model"], out["schedule"]["overlap"]) == ("opus", "parallel")
    # a worktree session: its repo (and the same subfolder) with a fresh worktree per run
    current_agent(conn, mid, "0.4.0")
    tree, _ = start(conn, mid, worktree=True, title="tree")
    conn.execute(
        "UPDATE sessions SET cwd = %s, worktree = %s WHERE id = %s",
        (f"/r/.claude/worktrees/cs-{tree}/web",
         f'{{"path": "/r/.claude/worktrees/cs-{tree}", "branch": "wm/cs-{tree}", "repo": "/r"}}',
         tree),
    )
    conn.commit()
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, {"from_session": tree, "recurrence": daily})
    assert status == 201, out
    assert (out["schedule"]["cwd"], out["schedule"]["worktree"]) == ("/r/web", True)
    for bad, expected in (("7", (400, "from_session must be an integer")),
                          (99999, (404, "not found"))):
        status, out = call(conn, "POST", PATH, PANEL_TOKEN,
                           {"from_session": bad, "recurrence": daily})
        assert (status, out["detail"]) == expected
    status, out = call(conn, "POST", PATH, PANEL_TOKEN,
                       {"from_session": sid, "recurrence": daily, "nope": 1})
    assert (status, out["detail"]) == (400, "unknown field 'nope'")


def test_a_schedule_from_a_fork_in_a_worktree_makes_its_own_worktree(conn):
    # a fork keeps its source's folder and has no worktree of its own: its schedule takes the
    # source worktree's repo like the source's schedule would, removed or not, and never runs
    # in another session's folder; a folder that only shares the prefix is a plain folder
    mid, _ = machine(conn)
    current_agent(conn, mid, "0.4.0")
    daily = {"kind": "daily", "time": "09:00", "days": []}
    tree, _ = start(conn, mid, worktree=True, title="tree")
    path = f"/r/.claude/worktrees/cs-{tree}"
    conn.execute("UPDATE sessions SET cwd = %s, worktree = %s WHERE id = %s",
                 (path, Jsonb({"path": path, "branch": f"wm/cs-{tree}", "repo": "/r"}), tree))
    fork, _ = start(conn, mid, title="fork")
    beside, _ = start(conn, mid, title="beside")
    conn.execute("UPDATE sessions SET cwd = %s WHERE id = %s", (path + "/web", fork))
    conn.execute("UPDATE sessions SET cwd = %s WHERE id = %s", (path + "x", beside))
    conn.commit()

    def made_from(sid):
        status, out = call(conn, "POST", PATH, PANEL_TOKEN,
                           {"from_session": sid, "recurrence": daily})
        assert status == 201, out
        return out["schedule"]["cwd"], out["schedule"]["worktree"]

    def in_worktree(sid):
        # the session detail's field the panel's "Repeat on a schedule" form maps the same way
        status, out = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)
        assert status == 200, out
        return out["session"]["in_worktree"]

    assert made_from(fork) == ("/r/web", True)
    assert made_from(beside) == (path + "x", False)
    assert in_worktree(fork) == {"path": path, "repo": "/r"}
    assert in_worktree(beside) is None and in_worktree(tree) is None
    conn.execute("UPDATE sessions SET worktree = worktree || %s WHERE id = %s",
                 (Jsonb({"removed_at": "2026-01-01T00:00:00+00:00"}), tree))
    conn.commit()
    assert made_from(fork) == ("/r/web", True)
    assert made_from(tree) == ("/r", True)
    assert in_worktree(fork) == {"path": path, "repo": "/r"}


def test_from_session_without_prompt_400(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    daily = {"kind": "daily", "time": "09:00"}
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, {"from_session": sid, "recurrence": daily})
    assert (status, out["detail"]) == (
        400, "This session has no first prompt - create the schedule in the panel")
    # a prompt in the body is what the schedule runs, so the session need not have one
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, {
        "from_session": sid, "recurrence": daily, "prompt": "check the logs", "name": "Logs"})
    assert status == 201, out
    assert (out["schedule"]["prompt"], out["schedule"]["cwd"]) == (
        "check the logs", "/Users/owner/work")


def test_once_in_the_past_400(conn):
    mid, _ = machine(conn)
    yesterday = (http.utcnow() - timedelta(days=1)).date().isoformat()
    past = {"kind": "once", "date": yesterday, "time": "09:00"}
    assert call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, recurrence=past)) == (
        400, {"detail": "That time has passed"})
    assert call(conn, "POST", f"{PATH}/preview", PANEL_TOKEN, {"recurrence": past}) == (
        400, {"detail": "That time has passed"})
    sid = create(conn, mid)["id"]
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"recurrence": past}) == (
        400, {"detail": "That time has passed"})
    # a once ahead is fine, and is paused once it ran
    ahead = {"kind": "once", "date": "2030-01-08", "time": "09:00"}
    once = scheduled(conn, mid, recurrence=ahead)
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    row = schedule_row(conn, once)
    assert (row["enabled"], row["next_run_at"]) == (False, None)
    assert [r["status"] for r in runs(conn, once)] == ["started"]
    # enabling a once whose time has passed is refused too
    conn.execute("UPDATE schedules SET recurrence = %s WHERE id = %s",
                 (f'{{"kind": "once", "date": "{yesterday}", "time": "09:00"}}', once))
    conn.commit()
    assert call(conn, "PATCH", f"{PATH}/{once}", PANEL_TOKEN, {"enabled": True}) == (
        400, {"detail": "That time has passed"})


def test_prompt_starting_with_dash_400(conn):
    mid, _ = machine(conn)
    for prompt in ("-p evil", "--dangerously-skip-permissions"):
        assert call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, prompt=prompt)) == (
            400, {"detail": "prompt must not start with -"})
    sid = create(conn, mid)["id"]
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"prompt": "-x"}) == (
        400, {"detail": "prompt must not start with -"})
    assert create(conn, mid, prompt="fix - then test")["prompt"] == "fix - then test"


def test_prompt_opening_with_model_or_effort_400(conn):
    mid, _ = machine(conn)
    detail = {"detail": "Change the model with the model chip - /model and /effort would "
                        "change the Mac's default"}
    for prompt in ("/model haiku", " /EFFORT low", "/model"):
        assert call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, prompt=prompt)) == (400, detail)
    sid = create(conn, mid)["id"]
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"prompt": "/effort high"}) == (
        400, detail)
    assert create(conn, mid, prompt="/models")["prompt"] == "/models"


# --- the scheduler step -----------------------------------------------------------------------


def test_tick_starts_due_schedule(conn):
    mid, _ = machine(conn, accounts=[account("claude", 2, active=True)])
    sid = scheduled(conn, mid, account=2)
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=10))
    [session] = sessions_of(conn, sid)
    assert (session["schedule_id"], session["created_by"], session["origin"], session["state"],
            session["title"], session["cwd"]) == (
        sid, f"schedule:{sid}", "platform", "starting", "Nightly - Tue Jan 8 09:00",
        "/Users/owner/work")
    args = start_args(conn, session["id"])
    assert {k: args[k] for k in ("cwd", "model", "effort", "permission_mode", "prompt",
                                 "account")} == {
        "cwd": "/Users/owner/work", "model": "opus", "effort": "high",
        "permission_mode": "auto_edit", "prompt": "run the checks", "account": 2}
    assert "worktree" not in args
    [run] = runs(conn, sid)
    assert (run["status"], run["session_id"], run["due_at"], run["manual"], run["reason"]) == (
        "started", session["id"], NOW, False, None)
    [notice] = notices(conn)
    assert (notice["kind"], notice["silent"], notice["title"], notice["text"],
            notice["dedupe_key"], notice["session_id"]) == (
        "schedule", True, "▶️ Started · Nightly", "",
        f"schedule:{sid}:run:{run['id']}:started", session["id"])
    row = schedule_row(conn, sid)
    assert (row["next_run_at"], row["enabled"]) == (NOW + timedelta(days=1), True)
    # the views carry the run; the route reads the machine on the real clock, before NOW
    status, out = call(conn, "GET", f"{PATH}/{sid}", PANEL_TOKEN)
    assert status == 200
    assert out["schedule"]["last_run"] == {
        "status": "started", "due_at": NOW, "session_id": session["id"],
        "reason": None}
    [shown] = out["runs"]
    assert (shown["id"], shown["status"], shown["display_state"]) == (
        run["id"], "started", "starting")


def test_offline_waits_then_starts_after_heartbeat(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    # the Mac went to sleep before the due
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"], run["session_id"]) == ("waiting", "offline", None)
    assert sessions_of(conn, sid) == [] and notices(conn) == []
    # no start command is queued for a sleeping Mac
    queued = conn.execute("SELECT count(*) AS n FROM machine_commands").fetchone()["n"]
    conn.commit()
    assert queued == 0
    tick(conn, NOW + timedelta(hours=1))
    assert [r["status"] for r in runs(conn, sid)] == ["waiting"]
    # it wakes two hours late: the first tick after its heartbeat starts the run
    beat(conn, mid, NOW + timedelta(hours=2))
    tick(conn, NOW + timedelta(hours=2, seconds=15))
    [run] = runs(conn, sid)
    [session] = sessions_of(conn, sid)
    assert (run["status"], run["session_id"], run["due_at"]) == ("started", session["id"], NOW)
    assert [n["kind"] for n in notices(conn)] == ["schedule"]
    # and only once
    tick(conn, NOW + timedelta(hours=2, seconds=30))
    assert len(sessions_of(conn, sid)) == 1 and len(runs(conn, sid)) == 1


def test_a_power_nap_beat_starts_no_run(conn):
    """A dark wake's beat reads online, but the Mac falls asleep again within a minute."""
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    beat(conn, mid, NOW)
    conn.execute("UPDATE machines SET power = %s WHERE id = %s",
                 ('{"lid": "closed", "sleep_disabled": false, "dark_wake": true}', mid))
    conn.commit()
    tick(conn, NOW + timedelta(seconds=5))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"], run["session_id"]) == ("waiting", "offline", None)
    assert sessions_of(conn, sid) == []


def test_offline_past_window_is_missed_once(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    tick(conn, NOW + timedelta(hours=12))
    assert [r["status"] for r in runs(conn, sid)] == ["waiting"]
    tick(conn, NOW + timedelta(hours=12, minutes=1))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("missed", "studio stayed offline")
    [notice] = notices(conn)
    assert (notice["kind"], notice["silent"], notice["title"], notice["text"],
            notice["facts"], notice["dedupe_key"]) == (
        "schedule_missed", False, "❌ Did not run · Nightly", "studio was offline at 09:00.",
        [], f"schedule:{sid}:run:{run['id']}:missed")
    # the Mac wakes after the window: nothing starts, nothing more is said
    tick(conn, NOW + timedelta(hours=12, minutes=2))
    beat(conn, mid, NOW + timedelta(hours=13))
    tick(conn, NOW + timedelta(hours=13, seconds=5))
    assert sessions_of(conn, sid) == [] and len(notices(conn)) == 1
    assert len(runs(conn, sid)) == 1


def test_core_down_three_days_folds_missed_and_starts_once(conn):
    mid, _ = machine(conn)
    hourly = {"kind": "interval", "every_minutes": 60}
    sid = scheduled(conn, mid, recurrence=hourly, anchor_at=NOW - timedelta(days=1))
    back = NOW + timedelta(days=3, minutes=10)
    beat(conn, mid, back)
    tick(conn, back)
    folded, started = runs(conn, sid)
    assert (folded["status"], folded["due_at"], folded["reason"]) == (
        "missed", NOW, "72 runs missed while core was down")
    assert (started["status"], started["due_at"]) == ("started", NOW + timedelta(days=3))
    assert len(sessions_of(conn, sid)) == 1
    assert [n["kind"] for n in notices(conn)] == ["schedule"]
    assert schedule_row(conn, sid)["next_run_at"] == NOW + timedelta(days=3, hours=1)


def test_core_down_past_the_window_is_one_missed_notice(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    back = NOW + timedelta(days=2, hours=13)
    beat(conn, mid, back)
    tick(conn, back)
    folded, late = runs(conn, sid)
    assert (folded["status"], folded["reason"]) == ("missed", "2 runs missed while core was down")
    assert (late["status"], late["due_at"], late["reason"]) == (
        "missed", NOW + timedelta(days=2), "core was down at Thu Jan 10 09:00")
    assert [n["kind"] for n in notices(conn)] == ["schedule_missed"]
    assert sessions_of(conn, sid) == []


def test_overlap_skip_wait_parallel(conn):
    mid, _ = machine(conn)
    ids = {policy: scheduled(conn, mid, name=policy, overlap=policy)
           for policy in ("skip", "wait", "parallel")}
    live = {}
    for policy, sid in ids.items():
        live[policy] = add_session(conn, mid)
        conn.execute("UPDATE sessions SET schedule_id = %s WHERE id = %s", (sid, live[policy]))
    conn.commit()
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    [skipped] = runs(conn, ids["skip"])
    assert (skipped["status"], skipped["reason"]) == (
        "skipped", f"previous run cs-{live['skip']} still running")
    [waiting] = runs(conn, ids["wait"])
    assert (waiting["status"], waiting["reason"]) == ("waiting", "overlap")
    [parallel] = runs(conn, ids["parallel"])
    assert parallel["status"] == "started"
    assert [s["id"] for s in sessions_of(conn, ids["parallel"])] == [
        live["parallel"], parallel["session_id"]]
    assert [s["id"] for s in sessions_of(conn, ids["wait"])] == [live["wait"]]
    skip_notice = [n for n in notices(conn) if n["title"] == "⏭️ Skipped · skip"]
    assert [(n["kind"], n["silent"], n["session_id"]) for n in skip_notice] == [
        ("schedule", True, live["skip"])]
    # the previous run of `wait` ends: the waiting run starts on the next tick
    conn.execute("UPDATE sessions SET state = 'ended' WHERE id = %s", (live["wait"],))
    conn.commit()
    beat(conn, mid, NOW + timedelta(minutes=10))
    tick(conn, NOW + timedelta(minutes=10))
    [waited] = runs(conn, ids["wait"])
    assert waited["status"] == "started" and waited["id"] == waiting["id"]
    assert len(sessions_of(conn, ids["wait"])) == 2


def test_overlap_wait_past_window_is_missed(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, overlap="wait", catch_up_minutes=60)
    live = add_session(conn, mid)
    conn.execute("UPDATE sessions SET schedule_id = %s WHERE id = %s", (sid, live))
    conn.commit()
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    beat(conn, mid, NOW + timedelta(minutes=61))
    tick(conn, NOW + timedelta(minutes=61))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("missed", "previous run still running")
    assert [n["kind"] for n in notices(conn)] == ["schedule_missed"]


def _with_previous_run(conn, overlap: str, state: str) -> tuple[int, int, int]:
    """A due schedule whose previous run (a session of it) is in `state`."""
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, overlap=overlap)
    previous = add_session(conn, mid, state=state)
    conn.execute("UPDATE sessions SET schedule_id = %s WHERE id = %s", (sid, previous))
    conn.commit()
    beat(conn, mid, NOW)
    return mid, sid, previous


def test_skip_starts_the_next_due_when_the_previous_run_is_idle(conn):
    # an idle session sits at the prompt: its turn is done, so it is no overlap
    _, sid, previous = _with_previous_run(conn, "skip", "idle")
    tick(conn, NOW + timedelta(seconds=5))
    [run] = runs(conn, sid)
    assert run["status"] == "started"
    assert [s["id"] for s in sessions_of(conn, sid)] == [previous, run["session_id"]]
    assert [n["title"] for n in notices(conn, "schedule")] == ["▶️ Started · Nightly"]


def test_skip_still_skips_behind_a_previous_run_that_needs_input(conn):
    # the owner owes that run an answer: a new run on top of it would be wrong
    _, sid, previous = _with_previous_run(conn, "skip", "needs_input")
    tick(conn, NOW + timedelta(seconds=5))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("skipped", f"previous run cs-{previous} still running")
    assert [s["id"] for s in sessions_of(conn, sid)] == [previous]
    assert [(n["title"], n["silent"]) for n in notices(conn, "schedule")] == [
        ("⏭️ Skipped · Nightly", True)]


def test_wait_releases_when_the_previous_run_goes_idle(conn):
    mid, sid, previous = _with_previous_run(conn, "wait", "running")
    tick(conn, NOW + timedelta(seconds=5))
    [waiting] = runs(conn, sid)
    assert (waiting["status"], waiting["reason"]) == ("waiting", "overlap")
    conn.execute("UPDATE sessions SET state = 'idle' WHERE id = %s", (previous,))
    conn.commit()
    beat(conn, mid, NOW + timedelta(minutes=5))
    tick(conn, NOW + timedelta(minutes=5))
    [run] = runs(conn, sid)
    assert run["id"] == waiting["id"] and run["status"] == "started"
    assert [s["id"] for s in sessions_of(conn, sid)] == [previous, run["session_id"]]


def test_disable_cancels_waiting(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    assert [r["status"] for r in runs(conn, sid)] == ["waiting"]
    status, out = call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"enabled": False})
    assert status == 200, out
    assert (out["schedule"]["enabled"], out["schedule"]["next_run_at"]) == (False, None)
    assert out["schedule"]["last_run"]["status"] == "cancelled"
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("cancelled", "schedule paused")
    beat(conn, mid, NOW + timedelta(hours=1))
    tick(conn, NOW + timedelta(hours=1))
    assert sessions_of(conn, sid) == [] and len(runs(conn, sid)) == 1
    status, out = call(conn, "GET", f"{PATH}/{sid}", PANEL_TOKEN)
    assert out["upcoming"] == []


def test_enable_does_not_catch_up(conn):
    mid, _ = machine(conn)
    sid = create(conn, mid)["id"]
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"enabled": False})[0] == 200
    # while paused, its old due time has long passed
    conn.execute("UPDATE schedules SET next_run_at = %s WHERE id = %s",
                 (http.utcnow() - timedelta(days=2), sid))
    conn.commit()
    before = http.utcnow()
    status, out = call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"enabled": True})
    assert status == 200, out
    row = schedule_row(conn, sid)
    assert row["enabled"] is True
    assert before < row["next_run_at"] <= before + timedelta(days=1)
    tick(conn, http.utcnow())
    assert runs(conn, sid) == [] and sessions_of(conn, sid) == []
    # enabling an enabled schedule keeps its due
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"enabled": True})[0] == 200
    assert schedule_row(conn, sid)["next_run_at"] == row["next_run_at"]


def test_edit_reanchors_and_cancels_waiting(conn):
    mid, _ = machine(conn)
    hourly = {"kind": "interval", "every_minutes": 60}
    sid = scheduled(conn, mid, recurrence=hourly, anchor_at=NOW - timedelta(hours=5))
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    assert [r["status"] for r in runs(conn, sid)] == ["waiting"]
    # a field other than the timing changes neither the anchor nor the due, nor the waiting run
    kept = schedule_row(conn, sid)
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"name": "Hourly"})[0] == 200
    row = schedule_row(conn, sid)
    assert (row["name"], row["anchor_at"], row["next_run_at"]) == (
        "Hourly", kept["anchor_at"], kept["next_run_at"])
    assert [r["status"] for r in runs(conn, sid)] == ["waiting"]
    # the same rule again is not a change either
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"recurrence": hourly})[0] == 200
    assert schedule_row(conn, sid)["anchor_at"] == kept["anchor_at"]
    before = http.utcnow()
    status, out = call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN,
                       {"recurrence": {"kind": "interval", "every_minutes": 120}})
    assert status == 200, out
    row = schedule_row(conn, sid)
    assert before <= row["anchor_at"] <= http.utcnow()
    assert row["next_run_at"] == row["anchor_at"] + timedelta(minutes=120)
    assert out["schedule"]["describe"] == "Every 2 h"
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("cancelled", "schedule changed")
    # a zone change re-anchors too
    status, out = call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"tz": "Europe/Berlin"})
    assert status == 200 and schedule_row(conn, sid)["anchor_at"] > row["anchor_at"]
    assert out["schedule"]["describe"] == "Every 2 h (Berlin)"
    for body, detail in (({"overlap": "x"}, "overlap must be one of skip, wait, parallel"),
                         ({"from_session": 1}, "unknown field 'from_session'")):
        assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, body) == (400, {"detail": detail})
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"machine_id": 99999})[0] == 404


def test_delete_is_soft_and_runs_stay(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    [session] = sessions_of(conn, sid)
    assert call(conn, "DELETE", f"{PATH}/{sid}", PANEL_TOKEN) == (204, {})
    row = schedule_row(conn, sid)
    assert row["deleted_at"] is not None
    assert (row["enabled"], row["next_run_at"]) == (False, None)
    assert call(conn, "GET", PATH, PANEL_TOKEN) == (200, {"schedules": []})
    for method in ("GET", "DELETE", "PATCH"):
        assert call(conn, method, f"{PATH}/{sid}", PANEL_TOKEN, {})[0] == 404
    assert call(conn, "POST", f"{PATH}/{sid}/run", PANEL_TOKEN)[0] == 404
    assert [r["status"] for r in runs(conn, sid)] == ["started"]
    assert session_row(conn, session["id"])["schedule_id"] == sid
    tick(conn, NOW + timedelta(days=1, seconds=5))
    assert len(runs(conn, sid)) == 1


def test_delete_cancels_waiting(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    assert call(conn, "DELETE", f"{PATH}/{sid}", PANEL_TOKEN)[0] == 204
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("cancelled", "schedule deleted")


def test_run_now_offline_409(conn):
    mid, _ = machine(conn)
    sid = create(conn, mid)["id"]
    beat(conn, mid, http.utcnow() - timedelta(minutes=5))
    assert call(conn, "POST", f"{PATH}/{sid}/run", PANEL_TOKEN) == (
        409, {"detail": "studio is offline"})
    # a removed machine is offline for good, whatever its last beat
    conn.execute("UPDATE machines SET state = 'removed', last_seen_at = %s WHERE id = %s",
                 (http.utcnow(), mid))
    conn.commit()
    assert call(conn, "POST", f"{PATH}/{sid}/run", PANEL_TOKEN) == (
        409, {"detail": "studio is offline"})
    assert runs(conn, sid) == [] and sessions_of(conn, sid) == []


def test_run_now_on_a_mac_asleep_says_so(conn):
    mid, _ = machine(conn)
    sid = create(conn, mid)["id"]
    beat(conn, mid, http.utcnow() - timedelta(minutes=5))
    conn.execute("UPDATE machines SET power = %s WHERE id = %s",
                 ('{"lid": "closed", "sleep_disabled": false, "dark_wake": false}', mid))
    conn.commit()
    assert call(conn, "POST", f"{PATH}/{sid}/run", PANEL_TOKEN) == (
        409, {"detail": "studio is asleep - wake it first"})
    assert runs(conn, sid) == []


def test_run_now_ignores_overlap(conn):
    mid, _ = machine(conn)
    sid = create(conn, mid)["id"]
    due = schedule_row(conn, sid)["next_run_at"]
    live = add_session(conn, mid)
    conn.execute("UPDATE sessions SET schedule_id = %s WHERE id = %s", (sid, live))
    conn.commit()
    status, out = call(conn, "POST", f"{PATH}/{sid}/run", TELEGRAM_TOKEN)
    assert status == 201, out
    assert set(out) == {"run_id", "session_id"}
    [run] = runs(conn, sid)
    assert (run["id"], run["manual"], run["status"], run["session_id"]) == (
        out["run_id"], True, "started", out["session_id"])
    assert [s["id"] for s in sessions_of(conn, sid)] == [live, out["session_id"]]
    assert session_row(conn, out["session_id"])["created_by"] == f"schedule:{sid}"
    assert schedule_row(conn, sid)["next_run_at"] == due
    # a paused schedule can be run by hand; a machine token cannot
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"enabled": False})[0] == 200
    assert call(conn, "POST", f"{PATH}/{sid}/run", PANEL_TOKEN)[0] == 201
    _, token = machine(conn, "other")
    assert call(conn, "POST", f"{PATH}/{sid}/run", token)[0] == 403


def test_tick_twice_never_starts_a_due_twice(conn):
    mid, _ = machine(conn)
    # `parallel`, so no overlap check stops the re-read due: the run row is the only guard
    sid = scheduled(conn, mid, overlap="parallel")
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    tick(conn, NOW + timedelta(seconds=20))
    # a tick that read the old due again (core restarted mid-tick): the run row is the record
    conn.execute("UPDATE schedules SET next_run_at = %s WHERE id = %s", (NOW, sid))
    conn.commit()
    tick(conn, NOW + timedelta(seconds=35))
    assert len(sessions_of(conn, sid)) == 1
    assert [r["status"] for r in runs(conn, sid)] == ["started"]
    assert len(notices(conn)) == 1
    assert schedule_row(conn, sid)["next_run_at"] == NOW + timedelta(days=1)


def test_one_bad_schedule_does_not_block_another(conn, caplog):
    mid, _ = machine(conn)
    bad = scheduled(conn, mid, name="bad")
    good = scheduled(conn, mid, name="good")
    conn.execute("UPDATE schedules SET recurrence = '{\"kind\": \"weekly\"}' WHERE id = %s",
                 (bad,))
    conn.commit()
    beat(conn, mid, NOW)
    with caplog.at_level(logging.ERROR, logger="wm-core"):
        tick(conn, NOW + timedelta(seconds=5))
    assert [r["status"] for r in runs(conn, good)] == ["started"]
    assert runs(conn, bad) == [] and sessions_of(conn, bad) == []
    assert schedule_row(conn, bad)["next_run_at"] == NOW
    assert [r.getMessage() for r in caplog.records] == [f"schedule {bad} tick failed: KeyError"]


def test_machine_removed_disables_with_notice(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    conn.execute("UPDATE machines SET state = 'removed', last_seen_at = %s WHERE id = %s",
                 (NOW, mid))
    conn.commit()
    tick(conn, NOW + timedelta(seconds=5))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("failed", "machine removed")
    row = schedule_row(conn, sid)
    assert (row["enabled"], row["next_run_at"]) == (False, None)
    [notice] = notices(conn)
    assert (notice["kind"], notice["text"], notice["dedupe_key"]) == (
        "schedule_missed", "Its machine was removed.",
        f"schedule:{sid}:run:{run['id']}:failed")
    tick(conn, NOW + timedelta(days=1, seconds=5))
    assert len(runs(conn, sid)) == 1 and len(notices(conn)) == 1


def test_machine_removed_while_waiting_fails_the_waiting_run(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid)
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    conn.execute("UPDATE machines SET state = 'removed' WHERE id = %s", (mid,))
    conn.commit()
    tick(conn, NOW + timedelta(minutes=1))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("failed", "machine removed")
    assert schedule_row(conn, sid)["enabled"] is False


def test_worktree_schedule_passes_version_gate(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid, "0.3.1")
    refused = "studio runs agent 0.3.1; update it to 0.4.0 first"
    assert call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, worktree=True)) == (
        409, {"detail": refused})
    plain = create(conn, mid)["id"]
    assert call(conn, "PATCH", f"{PATH}/{plain}", PANEL_TOKEN, {"worktree": True}) == (
        409, {"detail": refused})
    assert call(conn, "DELETE", f"{PATH}/{plain}", PANEL_TOKEN)[0] == 204
    current_agent(conn, mid, "0.4.0")
    sid = scheduled(conn, mid, worktree=True)
    # the agent went back to an old version before the due: the run fails, the owner hears
    current_agent(conn, mid, "0.3.1")
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"], run["session_id"]) == ("failed", refused, None)
    [notice] = notices(conn)
    assert (notice["kind"], notice["text"]) == ("schedule_missed", refused)
    assert sessions_of(conn, sid) == []
    # pausing a worktree schedule on an old agent still works
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"enabled": False})[0] == 200
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"enabled": True})[0] == 200
    # with 0.4.0 again the next due starts in a worktree
    current_agent(conn, mid, "0.4.0")
    conn.execute("UPDATE schedules SET next_run_at = %s WHERE id = %s",
                 (NOW + timedelta(days=1), sid))
    conn.commit()
    beat(conn, mid, NOW + timedelta(days=1))
    tick(conn, NOW + timedelta(days=1, seconds=5))
    [session] = sessions_of(conn, sid)
    assert start_args(conn, session["id"])["worktree"] is True


def test_preview_lists_five(conn):
    before = http.utcnow()
    weekdays = {"kind": "daily", "time": "09:00", "days": [1, 2, 3, 4, 5]}
    status, out = call(conn, "POST", f"{PATH}/preview", TELEGRAM_TOKEN, {"recurrence": weekdays})
    assert status == 200, out
    assert out["describe"] == "Weekdays at 09:00"
    times = out["upcoming"]
    assert len(times) == 5 and times == sorted(times) and times[0] > before
    zone = recurrence.zone("America/New_York")
    for at in times:
        local = at.astimezone(zone)
        assert (local.isoweekday() <= 5, local.strftime("%H:%M")) == (True, "09:00")
    status, out = call(conn, "POST", f"{PATH}/preview", PANEL_TOKEN, {
        "recurrence": {"kind": "interval", "every_minutes": 45}, "tz": "Europe/Berlin"})
    assert status == 200 and out["describe"] == "Every 45 min (Berlin)"
    assert len(out["upcoming"]) == 5
    steps = out["upcoming"]
    assert {b - a for a, b in pairwise(steps)} == {timedelta(minutes=45)}
    once = {"kind": "once", "date": "2030-01-08", "time": "09:00"}
    status, out = call(conn, "POST", f"{PATH}/preview", PANEL_TOKEN, {"recurrence": once})
    assert (status, out["upcoming"]) == (200, [NOW])
    for body, detail in (
        ({"recurrence": {"kind": "daily", "time": "25:00"}}, "recurrence.time must be HH:MM"),
        ({"recurrence": weekdays, "tz": "Nowhere"}, "tz must be an IANA time zone name"),
        ({"recurrence": weekdays, "x": 1}, "unknown field 'x'"),
    ):
        assert call(conn, "POST", f"{PATH}/preview", PANEL_TOKEN, body) == (
            400, {"detail": detail})


def test_a_route_needs_a_front_token(conn):
    mid, token = machine(conn)
    sid = create(conn, mid)["id"]
    for method, path in (("GET", PATH), ("GET", f"{PATH}/{sid}"), ("POST", f"{PATH}/preview"),
                         ("PATCH", f"{PATH}/{sid}"), ("DELETE", f"{PATH}/{sid}")):
        assert call(conn, method, path, token, {})[0] == 403
        assert call(conn, method, path, None, {})[0] == 401


@pytest.mark.parametrize("status", ["skipped", "missed", "failed", "cancelled", "waiting"])
def test_last_run_shows_the_newest_run(conn, status):
    mid, _ = machine(conn)
    sid = create(conn, mid)["id"]
    conn.execute(
        "INSERT INTO schedule_runs (schedule_id, due_at, status, reason) VALUES "
        "(%s, %s, 'started', NULL), (%s, %s, %s, 'why')",
        (sid, NOW - timedelta(days=1), sid, NOW, status),
    )
    conn.commit()
    [listed] = call(conn, "GET", PATH, PANEL_TOKEN)[1]["schedules"]
    assert listed["last_run"] == {"status": status, "due_at": NOW,
                                  "session_id": None, "reason": "why"}


def test_scheduled_worktree_runs_follow_the_cleanup_rule(conn):
    from wm_core import sessions

    mid, _ = machine(conn)
    current_agent(conn, mid, "0.4.0")
    sid = scheduled(conn, mid, worktree=True)
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    [session] = sessions_of(conn, sid)
    tree = f"/Users/owner/work/.claude/worktrees/cs-{session['id']}"
    ended = NOW - sessions.WORKTREE_CLEANUP_AFTER - timedelta(minutes=1)
    worktree = Jsonb({"path": tree, "branch": f"wm/cs-{session['id']}",
                      "repo": "/Users/owner/work", "base": "abc123"})
    conn.execute(
        "UPDATE sessions SET state = 'ended', ended_at = %s, cwd = %s, worktree = %s WHERE id = %s",
        (ended, tree, worktree, session["id"]),
    )
    conn.commit()
    assert sessions.queue_worktree_cleanup(conn, NOW) == 1
    row = conn.execute("SELECT args FROM machine_commands WHERE session_id = %s "
                       "AND type = 'worktree_remove'", (session["id"],)).fetchone()
    conn.commit()
    assert (row["args"]["auto"], row["args"]["base"]) == (True, "abc123")


ONCE = {"kind": "once", "date": "2030-01-08", "time": "09:00"}


def test_offline_once_starts_after_heartbeat_inside_the_window(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, recurrence=ONCE)
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    assert [(r["status"], r["reason"]) for r in runs(conn, sid)] == [("waiting", "offline")]
    # a once has no further due: the schedule is done, its waiting run is not
    assert schedule_row(conn, sid)["next_run_at"] is None
    beat(conn, mid, NOW + timedelta(hours=3))
    tick(conn, NOW + timedelta(hours=3, seconds=5))
    [run] = runs(conn, sid)
    [session] = sessions_of(conn, sid)
    assert (run["status"], run["session_id"], run["due_at"]) == ("started", session["id"], NOW)
    assert [n["kind"] for n in notices(conn)] == ["schedule"]
    assert schedule_row(conn, sid)["enabled"] is False


def test_offline_once_past_the_window_is_one_missed_notice(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, recurrence=ONCE)
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    tick(conn, NOW + timedelta(hours=12, minutes=1))
    tick(conn, NOW + timedelta(days=2))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("missed", "studio stayed offline")
    assert [(n["kind"], n["dedupe_key"]) for n in notices(conn)] == [
        ("schedule_missed", f"schedule:{sid}:run:{run['id']}:missed")]
    assert sessions_of(conn, sid) == []


def test_once_with_wait_starts_after_the_live_run_ends(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, recurrence=ONCE, overlap="wait")
    live = add_session(conn, mid)
    conn.execute("UPDATE sessions SET schedule_id = %s WHERE id = %s", (sid, live))
    conn.commit()
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    assert [(r["status"], r["reason"]) for r in runs(conn, sid)] == [("waiting", "overlap")]
    conn.execute("UPDATE sessions SET state = 'ended' WHERE id = %s", (live,))
    conn.commit()
    beat(conn, mid, NOW + timedelta(minutes=30))
    tick(conn, NOW + timedelta(minutes=30))
    [run] = runs(conn, sid)
    assert run["status"] == "started"
    assert [s["id"] for s in sessions_of(conn, sid)] == [live, run["session_id"]]


def test_pausing_a_done_once_cancels_its_waiting_run(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, recurrence=ONCE)
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    assert call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN, {"enabled": False})[0] == 200
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"]) == ("cancelled", "schedule paused")
    beat(conn, mid, NOW + timedelta(hours=1))
    tick(conn, NOW + timedelta(hours=1))
    assert sessions_of(conn, sid) == []


def test_tick_skips_a_schedule_another_transaction_holds(conn):
    mid, _ = machine(conn)
    held = scheduled(conn, mid, name="held")
    free = scheduled(conn, mid, name="free")
    beat(conn, mid, NOW)
    with psycopg.connect(os.environ["WM_TEST_DSN"]) as other:
        other.execute("SELECT 1 FROM schedules WHERE id = %s FOR UPDATE", (held,))
        # a tick that waited on the lock would block here until the timeout
        conn.execute("SET lock_timeout = '2s'")
        started = time.monotonic()
        tick(conn, NOW + timedelta(seconds=5))
        assert time.monotonic() - started < 1.5
        assert runs(conn, held) == []
        assert [r["status"] for r in runs(conn, free)] == ["started"]
    # once released, the next tick takes it
    tick(conn, NOW + timedelta(seconds=20))
    assert [r["status"] for r in runs(conn, held)] == ["started"]


def test_catch_up_zero_still_starts_a_tick_15_s_late(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, catch_up_minutes=0)
    beat(conn, mid, NOW + timedelta(seconds=15))
    tick(conn, NOW + timedelta(seconds=15))
    assert [r["status"] for r in runs(conn, sid)] == ["started"]
    # past the 60 s floor it is missed
    late = scheduled(conn, mid, name="late", catch_up_minutes=0)
    beat(conn, mid, NOW + timedelta(seconds=61))
    tick(conn, NOW + timedelta(seconds=61))
    assert [(r["status"], r["reason"]) for r in runs(conn, late)] == [
        ("missed", "core was down at Tue Jan 8 09:00")]


def test_from_session_names_from_the_body_prompt(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET title = NULL WHERE id = %s", (sid,))
    conn.commit()
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, {
        "from_session": sid, "recurrence": {"kind": "daily", "time": "09:00"},
        "prompt": "check   the nightly\nbackups and report any failure at all"})
    assert status == 201, out
    assert out["schedule"]["name"] == "check the nightly backups and report any"


def report(conn, mid: int, *models) -> None:
    """The Mac's report: Claude with these `(value, efforts)` models; none at all for `None`."""
    agents = None if models == (None,) else Jsonb([{
        **CLAUDE_AGENTS[0], "version": None, "default_model": None,
        "models": [{"value": v, "label": v, "efforts": e} for v, e in models]}])
    conn.execute("UPDATE machines SET agents = %s WHERE id = %s", (agents, mid))
    conn.commit()


def test_saving_a_schedule_checks_the_model_against_the_macs_report(conn):
    mid, _ = machine(conn)
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, model="gpt-5"))
    assert status == 400 and out["detail"].startswith("unknown_model")
    create(conn, mid, model="haiku")
    report(conn, mid, ("opus", ["low"]))
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, effort="max"))
    assert status == 400 and out["detail"].startswith("bad_effort")
    # nothing listed for the agent
    conn.execute("UPDATE machines SET agents = '[]' WHERE id = %s", (mid,))
    conn.commit()
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid))
    assert status == 409 and out["detail"].startswith("agent_not_reported")
    # a Mac that has not reported at all: nothing to check against, the run refuses later
    report(conn, mid, None)
    create(conn, mid, model="anything")
    n = conn.execute("SELECT count(*) AS n FROM schedules").fetchone()["n"]
    conn.commit()
    assert n == 2


def test_a_schedule_takes_an_effort_the_model_lists(conn):
    mid, _ = machine(conn)
    report(conn, mid, ("opus", ["minimal", "default"]), ("haiku", []))
    sid = scheduled(conn, mid, effort="minimal")
    for model, effort in (("opus", "high"), ("haiku", "default")):
        status, out = call(conn, "POST", PATH, PANEL_TOKEN,
                           sbody(mid, model=model, effort=effort))
        assert status == 400 and out["detail"].startswith("bad_effort"), (model, effort)
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=10))
    [session] = sessions_of(conn, sid)
    assert (session["effort"], start_args(conn, session["id"])["effort"]) == ("minimal", "minimal")


def test_saving_from_a_session_checks_the_model(conn):
    mid, _ = machine(conn)
    sid, _ = start(conn, mid, model="sonnet")
    report(conn, mid, ("opus", []))
    daily = {"kind": "daily", "time": "09:00"}
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, {"from_session": sid, "recurrence": daily})
    assert status == 400 and out["detail"].startswith("unknown_model")
    status, out = call(conn, "POST", PATH, PANEL_TOKEN,
                       {"from_session": sid, "recurrence": daily, "model": "opus"})
    assert status == 201, out


def test_patch_checks_the_catalog_only_when_it_touches_what_the_catalog_decides(conn):
    mid, _ = machine(conn)
    other, _ = machine(conn, "book")
    sid = create(conn, mid)["id"]
    url = f"{PATH}/{sid}"
    # the Mac drops opus after the schedule was saved
    report(conn, mid, ("sonnet", []))
    for body in ({"enabled": False}, {"enabled": True}, {"name": "Renamed"},
                 {"recurrence": {"kind": "daily", "time": "10:00"}}, {"account": 2}):
        assert call(conn, "PATCH", url, PANEL_TOKEN, body)[0] == 200, body
    # the stored model is checked when the model, effort, agent or machine is touched
    for body in ({"effort": "low"}, {"agent": "claude"}, {"model": "gpt-5"}):
        status, out = call(conn, "PATCH", url, PANEL_TOKEN, body)
        assert status == 400 and out["detail"].startswith("unknown_model"), body
    assert call(conn, "PATCH", url, PANEL_TOKEN, {"model": "sonnet"})[0] == 200
    # a new machine is checked with the stored model against that machine's report
    report(conn, other, ("opus", []))
    status, out = call(conn, "PATCH", url, PANEL_TOKEN, {"machine_id": other})
    assert status == 400 and out["detail"].startswith("unknown_model")
    assert call(conn, "PATCH", url, PANEL_TOKEN, {"machine_id": other, "model": "opus"})[0] == 200
    # a Mac that has not reported: the save passes
    report(conn, other, None)
    assert call(conn, "PATCH", url, PANEL_TOKEN, {"model": "whatever"})[0] == 200
    assert schedule_row(conn, sid)["model"] == "whatever"


def test_tick_fails_the_run_when_the_mac_no_longer_offers_the_model(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, account=2)
    conn.execute("UPDATE machines SET agents = '[]' WHERE id = %s", (mid,))
    conn.commit()
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=5))
    [run] = runs(conn, sid)
    assert (run["status"], run["session_id"]) == ("failed", None)
    assert run["reason"].startswith("agent_not_reported")
    assert sessions_of(conn, sid) == []


def test_schedule_agent_must_be_reported_at_fire_time(conn):
    mid, _ = machine(conn)
    conn.execute("UPDATE machines SET agents = %s WHERE id = %s", (Jsonb(BOTH_AGENTS), mid))
    conn.commit()
    over = {"agent": "codex", "model": "gpt-5.5-codex", "effort": "medium",
            "permission_mode": "ask", "overlap": "parallel"}
    sid = scheduled(conn, mid, **over)
    # saved while the Mac reports codex; a mode codex lacks is refused at save
    status, out = call(conn, "POST", PATH, PANEL_TOKEN,
                       sbody(mid, **{**over, "permission_mode": "plan"}))
    assert status == 400 and out["detail"].startswith("bad_mode")
    beat(conn, mid, NOW)
    # a run started while it is reported carries the Codex start: no chosen session id
    tick(conn, NOW + timedelta(seconds=5))
    [session] = sessions_of(conn, sid)
    args = start_args(conn, session["id"])
    assert (args["agent"], "agent_session_id" in args) == ("codex", False)
    # the Mac stops reporting codex: the next run writes the failed notice and starts nothing
    conn.execute("UPDATE machines SET agents = %s WHERE id = %s", (Jsonb(CLAUDE_AGENTS), mid))
    conn.execute("UPDATE schedules SET next_run_at = %s WHERE id = %s",
                 (NOW + timedelta(days=1), sid))
    conn.commit()
    beat(conn, mid, NOW + timedelta(days=1))
    tick(conn, NOW + timedelta(days=1, seconds=5))
    [first, second] = runs(conn, sid)
    assert (first["status"], second["status"], second["session_id"]) == ("started", "failed", None)
    assert second["reason"].startswith("agent_not_reported")
    assert len(sessions_of(conn, sid)) == 1
    [missed] = [n for n in notices(conn, "schedule_missed") if "agent_not_reported" in n["text"]]
    assert missed["title"].startswith("❌ Did not run")


def test_patch_null_clears_account_and_title(conn):
    mid, _ = machine(conn)
    sid = create(conn, mid, account=2, title="checks")["id"]
    status, out = call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN,
                       {"account": None, "title": None})
    assert status == 200, out
    assert (out["schedule"]["account"], out["schedule"]["title"]) == (None, None)
    row = schedule_row(conn, sid)
    assert (row["account"], row["title"]) == (None, None)


def test_editing_a_done_once_keeps_its_waiting_run(conn):
    mid, _ = machine(conn)
    sid = scheduled(conn, mid, recurrence=ONCE)
    beat(conn, mid, NOW - timedelta(minutes=10))
    tick(conn, NOW + timedelta(seconds=5))
    # the owner fixes the name, prompt and title while the Mac sleeps: the run still waits
    status, out = call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN,
                       {"name": "Renamed", "prompt": "run the checks twice", "title": "checks"})
    assert status == 200, out
    assert [(r["status"], r["reason"]) for r in runs(conn, sid)] == [("waiting", "offline")]
    beat(conn, mid, NOW + timedelta(hours=1))
    tick(conn, NOW + timedelta(hours=1))
    [run] = runs(conn, sid)
    [session] = sessions_of(conn, sid)
    assert (run["status"], run["session_id"]) == ("started", session["id"])
    assert start_args(conn, session["id"])["prompt"] == "run the checks twice"
