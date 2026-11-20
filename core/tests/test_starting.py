"""Leaving `starting` (spec 7, five routes), and what a stop or a switch that never ran says."""

from datetime import timedelta

import pytest
from helpers import PANEL_TOKEN, call
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    answer,
    claim,
    commands_for,
    events_of,
    failed_rows,
    fresh_absences,
    item,
    machine,
    notifications,
    post_events,
    session_row,
    start,
)

from wm_core import commands, http, sessions


def alive(sid: int, generation: int = 0, pane_pid: int = 4321) -> dict:
    return {"session_id": sid, "generation": generation, "pane_dead": False, "exit_status": None,
            "pane_pid": pane_pid}


def reconcile(conn, mid, snapshot, now, boot_time=None):
    sessions.reconcile(conn, mid, snapshot, boot_time, now)
    conn.commit()


@pytest.mark.parametrize("route", ["result", "hook", "end", "snapshot", "absences"])
def test_starting_leaves_by_result_hook_event_end_event_snapshot_or_two_absences(conn, route):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    now = http.utcnow()
    if route == "result":
        claim(conn, mid)
        assert answer(conn, token, cid, data={"pane_pid": 4321})[0] == 200
        row = session_row(conn, sid)
        assert row["state"] == "running" and row["pane_pid"] == 4321
        assert row["start_result_at"] is not None
    elif route == "hook":
        out = post_events(conn, token, item(sid, "PermissionRequest", call_key="k1",
                                            tool_name="Bash"))[1]
        assert out["accepted"] == 1
        row = session_row(conn, sid)
        assert (row["state"], row["needs_input_kind"]) == ("needs_input", "permission")
        assert row["start_result_at"] is not None
    elif route == "end":
        post_events(conn, token, item(sid, "wm.ended", exit_status=1, pane_dead=True))
        row = session_row(conn, sid)
        assert (row["state"], row["end_reason"], row["exit_status"]) == ("ended", "crashed", 1)
        assert len(failed_rows(conn)) == 1
    elif route == "snapshot":
        reconcile(conn, mid, [alive(sid, pane_pid=99)], now)
        row = session_row(conn, sid)
        assert (row["state"], row["pane_pid"], row["start_result_at"]) == ("running", 99, now)
    else:
        claim(conn, mid)
        commands.expire_stale(conn, now + timedelta(seconds=91))
        conn.commit()
        [command] = commands_for(conn, sid)
        assert (command["status"], command["result"]) == ("failed", None)
        assert "core.start_timeout" in [e["type"] for e in events_of(conn, sid)]
        assert session_row(conn, sid)["state"] == "starting"
        reconcile(conn, mid, [], now + timedelta(seconds=95))
        assert session_row(conn, sid)["state"] == "starting"
        reconcile(conn, mid, [], now + timedelta(seconds=110))
        row = session_row(conn, sid)
        assert (row["state"], row["end_reason"]) == ("ended", "start_failed")
        assert len(failed_rows(conn)) == 1


def test_a_dead_pane_in_the_snapshot_ends_and_is_never_promoted(conn):
    mid, _ = machine(conn)
    sid, _ = start(conn, mid)
    dead = {"session_id": sid, "generation": 0, "pane_dead": True, "exit_status": 0,
            "pane_pid": 77}
    reconcile(conn, mid, [dead], http.utcnow())
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"], row["exit_status"]) == ("ended", "exited", 0)
    assert row["start_result_at"] is None
    assert not [e for e in events_of(conn, sid) if "running" in e["type"]]
    assert failed_rows(conn) == []


def test_a_permission_request_before_the_start_result_is_kept(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    post_events(conn, token, item(sid, "PermissionRequest", call_key="k1", tool_name="Bash"))
    assert answer(conn, token, cid, data={"pane_pid": 555})[0] == 200
    row = session_row(conn, sid)
    assert (row["state"], row["needs_input_kind"], row["pane_pid"]) == (
        "needs_input", "permission", 555)
    assert [m["call_key"] for m in row["markers"]] == ["k1"]


def test_a_late_start_result_never_overrides_a_later_state(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    post_events(conn, token, item(sid, "SessionStart", source="startup"),
                item(sid, "Stop", background_tasks=0))
    hooked = session_row(conn, sid)
    assert hooked["state"] == "idle" and hooked["start_result_at"] is not None
    assert answer(conn, token, cid, data={"pane_pid": 9})[0] == 200
    row = session_row(conn, sid)
    assert row["state"] == "idle" and row["start_result_at"] == hooked["start_result_at"]
    # and an ended session stays ended
    other, other_cid = start(conn, mid)
    claim(conn, mid)
    post_events(conn, token, item(other, "wm.ended", exit_status=0, pane_dead=True))
    assert answer(conn, token, other_cid, data={"pane_pid": 10})[0] == 200
    row = session_row(conn, other)
    assert (row["state"], row["end_reason"], row["start_result_at"]) == ("ended", "exited", None)


def test_expired_start_ends_start_failed_with_a_failed_message(conn):
    mid, _ = machine(conn)
    sid, _ = start(conn, mid)
    commands.expire_stale(conn, http.utcnow() + timedelta(seconds=61))
    conn.commit()
    [command] = commands_for(conn, sid)
    assert command["status"] == "expired"
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"]) == ("ended", "start_failed")
    [failed] = failed_rows(conn)
    assert "machine unreachable" in failed["text"]
    assert failed["session_id"] == sid and failed["dedupe_key"] == f"platform:{sid}:g0:end"


def test_a_failed_start_result_ends_start_failed_with_its_detail(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    assert answer(conn, token, cid, "failed", detail="cwd is outside every root")[0] == 200
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"]) == ("ended", "start_failed")
    [failed] = failed_rows(conn)
    assert failed["text"] == "cwd is outside every root"


def test_a_stop_ends_stopped_with_no_failed_message(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    answer(conn, token, cid, data={"pane_pid": 3})
    assert call(conn, "POST", f"/api/sessions/{sid}/stop", PANEL_TOKEN)[0] == 201
    assert claim(conn, mid)["type"] == "stop"
    post_events(conn, token, item(sid, "wm.ended", exit_status=130, pane_dead=True))
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"], row["exit_status"]) == ("ended", "stopped", 130)
    assert failed_rows(conn) == []
    assert notifications(conn) == []


def test_an_expired_stop_does_not_hide_a_later_crash(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    answer(conn, token, cid, data={"pane_pid": 3})
    assert call(conn, "POST", f"/api/sessions/{sid}/stop", PANEL_TOKEN)[0] == 201
    commands.expire_stale(conn, http.utcnow() + timedelta(seconds=61))
    conn.commit()
    assert [c["status"] for c in commands_for(conn, sid)] == ["done", "expired"]
    post_events(conn, token, item(sid, "wm.ended", exit_status=1, pane_dead=True))
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"]) == ("ended", "crashed")
    assert len(failed_rows(conn)) == 1
    titles = [n["title"] for n in notifications(conn)]
    assert titles == [f"Stop of cs-{sid} not done", f"cs-{sid} build failed"]


def test_an_expired_or_failed_stop_and_switch_are_reported(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)

    def stop() -> str:
        status, out = call(conn, "POST", f"/api/sessions/{sid}/stop", PANEL_TOKEN)
        assert status == 201
        return out["command_id"]

    def switch() -> str:
        status, out = call(conn, "POST", f"/api/machines/{mid}/switch-account", PANEL_TOKEN,
                           {"account": 2})
        assert status == 201
        return out["command_id"]

    expired = stop()
    commands.expire_stale(conn, http.utcnow() + timedelta(seconds=61))
    conn.commit()
    [row] = notifications(conn)
    assert row["title"] == f"Stop of cs-{sid} not done"
    assert row["dedupe_key"] == f"command:{expired}:expired" and row["session_id"] == sid
    commands.expire_stale(conn, http.utcnow() + timedelta(seconds=62))
    conn.commit()
    assert len(notifications(conn)) == 1

    switched = switch()
    claim(conn, mid)
    assert answer(conn, token, switched, "failed", detail="cswap timed out after 30s")[0] == 200
    row = notifications(conn)[-1]
    assert "cswap timed out after 30s" in row["text"] and row["session_id"] is None
    assert row["dedupe_key"] == f"command:{switched}:failed"

    silent = stop()
    claim(conn, mid)
    commands.expire_stale(conn, http.utcnow() + timedelta(seconds=91))
    conn.commit()
    rows = notifications(conn)
    assert len(rows) == 3 and rows[-1]["dedupe_key"] == f"command:{silent}:failed"

    for done in (stop(), switch()):
        claim(conn, mid)
        assert answer(conn, token, done)[0] == 200
    assert len(notifications(conn)) == 3
