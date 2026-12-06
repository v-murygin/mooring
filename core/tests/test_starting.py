"""Leaving `starting` (five routes), and what a stop or a switch that never ran says."""

from datetime import timedelta

import pytest
from helpers import PANEL_TOKEN, account, call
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


def test_a_failed_start_result_ends_a_session_a_heartbeat_already_made_running(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    reconcile(conn, mid, [alive(sid)], http.utcnow())
    row = session_row(conn, sid)
    assert (row["state"], row["start_result_at"] is not None) == ("running", True)
    assert answer(conn, token, cid, "failed", detail="no first line within 20 s")[0] == 200
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"]) == ("ended", "start_failed")
    [failed] = failed_rows(conn)
    assert failed["text"] == "no first line within 20 s"


def test_a_failed_start_result_ends_a_running_session_whose_start_never_answered(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    conn.execute("UPDATE sessions SET state = 'running' WHERE id = %s", (sid,))
    conn.commit()
    assert session_row(conn, sid)["start_result_at"] is None
    assert answer(conn, token, cid, "failed", detail="timed out")[0] == 200
    assert session_row(conn, sid)["end_reason"] == "start_failed"


def test_a_later_or_duplicate_start_result_cannot_end_a_session(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    assert answer(conn, token, cid, data={"pane_pid": 9})[0] == 200
    assert answer(conn, token, cid, "failed", detail="again") == (200, {"outcome": "late"})
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"]) == ("running", None)
    assert failed_rows(conn) == []
    # a failed result for a generation that was resumed since ends nothing either
    other, other_token = machine(conn, "book")
    old, old_cid = start(conn, other)
    claim(conn, other)
    assert answer(conn, other_token, old_cid, "failed", detail="first")[0] == 200
    assert call(conn, "POST", f"/api/sessions/{old}/resume", PANEL_TOKEN, {})[0] == 201
    claim(conn, other)
    assert answer(conn, other_token, old_cid, "failed", detail="dup") == (200, {"outcome": "late"})
    assert session_row(conn, old)["state"] == "starting"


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
    assert titles == ["❌ Not stopped · build", "❌ Crashed · build"]


def test_an_expired_or_failed_stop_and_switch_are_reported(conn):
    mid, token = machine(conn, accounts=[account("claude", 2, label="work", active=True)])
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
    assert row["title"] == f"❌ Not stopped · Session {sid}"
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


def test_a_claimed_stop_with_no_answer_still_counts_as_a_stop(conn):
    # the agent took the stop and most likely ran it; only the answer was lost
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    answer(conn, token, cid, data={"pane_pid": 3})
    assert call(conn, "POST", f"/api/sessions/{sid}/stop", PANEL_TOKEN)[0] == 201
    assert claim(conn, mid)["type"] == "stop"
    commands.expire_stale(conn, http.utcnow() + timedelta(seconds=91))
    conn.commit()
    stop_row = commands_for(conn, sid)[-1]
    assert (stop_row["status"], stop_row["result"]) == ("failed", None)
    post_events(conn, token, item(sid, "wm.ended", exit_status=143, pane_dead=True))
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"]) == ("ended", "stopped")
    assert failed_rows(conn) == []
    assert [n["title"] for n in notifications(conn)] == ["❌ Not stopped · build"]


def test_a_stop_the_agent_answered_failed_does_not_hide_a_later_crash(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    answer(conn, token, cid, data={"pane_pid": 3})
    stop_id = call(conn, "POST", f"/api/sessions/{sid}/stop", PANEL_TOKEN)[1]["command_id"]
    claim(conn, mid)
    assert answer(conn, token, stop_id, "failed", detail="still running")[0] == 200
    post_events(conn, token, item(sid, "wm.ended", exit_status=1, pane_dead=True))
    assert session_row(conn, sid)["end_reason"] == "crashed"
    assert len(failed_rows(conn)) == 1


def test_a_live_row_whose_start_result_was_lost_gets_one_from_its_listing(conn):
    # a startup timeout moved it out of `starting` before any start result or snapshot
    mid, token = machine(conn)
    sid, _ = start(conn, mid)
    claim(conn, mid)
    post_events(conn, token, item(sid, "wm.startup_timeout"))
    row = session_row(conn, sid)
    assert (row["state"], row["needs_input_kind"], row["start_result_at"]) == (
        "needs_input", "startup", None)
    now = http.utcnow()
    reconcile(conn, mid, [alive(sid)], now)
    row = session_row(conn, sid)
    assert (row["state"], row["start_result_at"]) == ("needs_input", now)
    later = now + timedelta(seconds=30)
    reconcile(conn, mid, [], later)
    reconcile(conn, mid, [], later + timedelta(seconds=15))
    assert session_row(conn, sid)["end_reason"] == "vanished"
    other, _ = start(conn, mid)
    claim(conn, mid)
    post_events(conn, token, item(other, "wm.startup_timeout"))
    reconcile(conn, mid, [alive(other)], now)
    reconcile(conn, mid, None, now, boot_time=now + timedelta(seconds=1))
    assert session_row(conn, other)["end_reason"] == "rebooted"


def test_an_older_generations_late_end_or_hook_event_never_touches_the_resumed_one(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="ended")
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    [command] = [c for c in commands_for(conn, sid) if c["type"] == "resume"]
    claim(conn, mid)
    answer(conn, token, str(command["id"]), data={"pane_pid": 9})
    assert session_row(conn, sid)["state"] == "running"
    out = post_events(
        conn, token,
        item(sid, "PermissionRequest", generation=0, call_key="k1", tool_name="Bash"),
        item(sid, "wm.ended", generation=0, exit_status=1, pane_dead=True),
    )[1]
    assert out == {"accepted": 2, "duplicates": 0, "rejected": 0}
    row = session_row(conn, sid)
    assert (row["state"], row["generation"], row["markers"], row["end_reason"]) == (
        "running", 1, [], None)
    assert failed_rows(conn) == []


def test_command_expiry_locks_the_sessions_it_names_in_id_order(conn, monkeypatch):
    # the hooks lock one session per command, in expiry order, and hold it to the end of the
    # tick; a heartbeat locks the same rows in id order - so expiry locks them all first
    mid, _ = machine(conn)
    first, second = add_session(conn, mid), add_session(conn, mid)
    high, low = max(first, second), min(first, second)
    for sid in (high, low):
        assert call(conn, "POST", f"/api/sessions/{sid}/stop", PANEL_TOKEN)[0] == 201
    statements = []
    real_execute = type(conn).execute

    def spy(self, query, params=None, *args, **kwargs):
        statements.append((str(query), params))
        return real_execute(self, query, params, *args, **kwargs)

    monkeypatch.setattr(type(conn), "execute", spy)
    commands.expire_stale(conn, http.utcnow() + timedelta(seconds=61))
    monkeypatch.undo()
    conn.commit()
    session_locks = [(q, p) for q, p in statements if "FROM sessions" in q and "FOR UPDATE" in q]
    query, params = session_locks[0]
    assert "ORDER BY id FOR UPDATE" in query and params == ([low, high],)
    first_update = next(i for i, (q, _) in enumerate(statements)
                        if q.startswith("UPDATE machine_commands"))
    assert statements.index(session_locks[0]) < first_update
    assert [n["title"] for n in notifications(conn)] == [
        f"❌ Not stopped · Session {high}", f"❌ Not stopped · Session {low}"]


def test_a_result_locks_its_session_before_the_command_row(conn, monkeypatch):
    # the expiry tick locks sessions first, then command rows: a result taking the other
    # order could deadlock with a tick that times its command out
    mid, _ = machine(conn)
    sid = add_session(conn, mid)
    cid = commands.insert(conn, mid, "stop", {}, session_id=sid, requested_by="test")
    conn.execute("UPDATE machine_commands SET status = 'claimed', claimed_at = now() "
                 "WHERE id = %s", (cid,))
    conn.commit()
    statements = []
    real_execute = type(conn).execute

    def spy(self, query, params=None, *args, **kwargs):
        statements.append((str(query), params))
        return real_execute(self, query, params, *args, **kwargs)

    monkeypatch.setattr(type(conn), "execute", spy)
    assert commands.record_result(conn, mid, cid, "done", None, None, http.utcnow()) == "applied"
    monkeypatch.undo()
    conn.commit()
    lock = next(i for i, (q, p) in enumerate(statements)
                if "FROM sessions" in q and "FOR UPDATE" in q)
    assert statements[lock][1] == (sid,)
    update = next(i for i, (q, _) in enumerate(statements)
                  if q.startswith("UPDATE machine_commands"))
    assert lock < update
