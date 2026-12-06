"""Reconciliation against heartbeat snapshots: two absences, the boot rule, generations."""

from datetime import timedelta

from helpers import PANEL_TOKEN, call
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    answer,
    claim,
    failed_rows,
    fresh_absences,
    item,
    machine,
    notifications,
    post_events,
    session_row,
    start,
)

from wm_core import http, notify, sessions


def alive(sid: int, generation: int = 0) -> dict:
    return {"session_id": sid, "generation": generation, "pane_dead": False, "exit_status": None,
            "pane_pid": 4321}


def reconcile(conn, mid, snapshot, now, boot_time=None):
    sessions.reconcile(conn, mid, snapshot, boot_time, now)
    conn.commit()


def test_one_absence_does_nothing_two_do_null_does_nothing(conn):
    mid, _ = machine(conn)
    t0 = http.utcnow()
    sid = add_session(conn, mid, start_result_at=t0)
    reconcile(conn, mid, [], t0 + timedelta(seconds=15))
    assert session_row(conn, sid)["state"] == "running"
    reconcile(conn, mid, None, t0 + timedelta(seconds=30))
    assert session_row(conn, sid)["state"] == "running"
    reconcile(conn, mid, [], t0 + timedelta(seconds=45))
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"]) == ("ended", "vanished")
    [failed] = failed_rows(conn)
    assert failed["text"] == "Its terminal closed unexpectedly."

    listed = add_session(conn, mid, state="idle", start_result_at=t0)
    reconcile(conn, mid, [], t0 + timedelta(seconds=60))
    reconcile(conn, mid, [alive(listed)], t0 + timedelta(seconds=75))
    reconcile(conn, mid, [], t0 + timedelta(seconds=90))
    assert session_row(conn, listed)["state"] == "idle"
    reconcile(conn, mid, [], t0 + timedelta(seconds=105))
    assert session_row(conn, listed)["end_reason"] == "vanished"
    assert len(failed_rows(conn)) == 2


def test_a_snapshot_older_than_start_result_never_counts_as_an_absence(conn):
    mid, _ = machine(conn)
    t = http.utcnow()
    sid = add_session(conn, mid, start_result_at=t)
    reconcile(conn, mid, [], t - timedelta(seconds=1))
    reconcile(conn, mid, [], t - timedelta(seconds=1))
    reconcile(conn, mid, [], t)
    assert session_row(conn, sid)["state"] == "running"
    assert failed_rows(conn) == []


def test_a_promoted_session_later_ends_vanished_and_rebooted(conn):
    mid, _ = machine(conn)
    t = http.utcnow()
    first, _ = start(conn, mid)
    reconcile(conn, mid, [alive(first)], t + timedelta(seconds=1))
    assert session_row(conn, first)["state"] == "running"
    reconcile(conn, mid, [], t + timedelta(seconds=16))
    reconcile(conn, mid, [], t + timedelta(seconds=31))
    assert session_row(conn, first)["end_reason"] == "vanished"

    second, _ = start(conn, mid)
    promoted_at = t + timedelta(seconds=46)
    reconcile(conn, mid, [alive(second)], promoted_at)
    assert session_row(conn, second)["start_result_at"] == promoted_at
    boot = promoted_at + timedelta(seconds=5)
    reconcile(conn, mid, None, boot + timedelta(minutes=2), boot_time=boot)
    row = session_row(conn, second)
    assert (row["state"], row["end_reason"]) == ("ended", "rebooted")
    assert notifications(conn)[-1]["dedupe_key"] == notify.key_boot(mid, boot)


def test_boot_time_ends_platform_and_external_rows_with_one_message_per_boot(conn):
    mid, _ = machine(conn)
    now = http.utcnow()
    boot = now - timedelta(minutes=10)
    before = add_session(conn, mid, start_result_at=boot - timedelta(hours=1))
    external = add_session(conn, mid, origin="external", agent_pid=4242,
                           agent_pid_start=boot - timedelta(hours=2))
    resumed = add_session(conn, mid, generation=1, start_result_at=boot + timedelta(minutes=5))
    reconcile(conn, mid, None, now, boot_time=boot)
    for sid in (before, external):
        row = session_row(conn, sid)
        assert (row["state"], row["end_reason"]) == ("ended", "rebooted"), sid
    assert session_row(conn, resumed)["state"] == "running"
    [row] = notifications(conn)
    assert row["dedupe_key"] == f"machine:{mid}:boot:{boot.isoformat()}"
    assert row["title"] == "⚠️ Restarted · studio"
    assert row["text"] == "2 sessions ended. Resume them from the panel."
    assert row["session_id"] is None
    reconcile(conn, mid, [alive(resumed, generation=1)], now + timedelta(seconds=15),
              boot_time=boot)
    assert len(notifications(conn)) == 1


def test_a_resumed_generation_is_not_ended_by_the_old_generations_snapshot_item(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    claim(conn, mid)
    answer(conn, token, cid, data={"pane_pid": 3})
    post_events(conn, token, item(sid, "wm.ended", exit_status=0, pane_dead=True))
    assert session_row(conn, sid)["end_reason"] == "exited"
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})
    assert status == 201
    old_dead = {"session_id": sid, "generation": 0, "pane_dead": True, "exit_status": 0,
                "pane_pid": 3}
    t = http.utcnow()
    reconcile(conn, mid, [old_dead], t + timedelta(seconds=1))
    reconcile(conn, mid, [old_dead], t + timedelta(seconds=16))
    row = session_row(conn, sid)
    assert (row["state"], row["generation"]) == ("starting", 1)
    claim(conn, mid)
    answer(conn, token, out["command_id"], data={"pane_pid": 8})
    resumed_at = session_row(conn, sid)["start_result_at"]
    reconcile(conn, mid, [old_dead], resumed_at + timedelta(seconds=1))
    assert session_row(conn, sid)["state"] == "running"
    reconcile(conn, mid, [alive(sid, generation=1)], resumed_at + timedelta(seconds=16))
    reconcile(conn, mid, [old_dead], resumed_at + timedelta(seconds=31))
    assert session_row(conn, sid)["state"] == "running"
    assert failed_rows(conn) == []


def test_absence_counts_do_not_leak_across_generations(conn):
    mid, token = machine(conn)
    t0 = http.utcnow() - timedelta(minutes=5)
    sid = add_session(conn, mid, start_result_at=t0)
    reconcile(conn, mid, [], t0 + timedelta(seconds=15))
    assert sessions._absences == {(sid, 0): 1}
    post_events(conn, token, item(sid, "wm.ended", exit_status=0, pane_dead=True))
    assert sessions._absences == {}
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})
    assert status == 201
    claim(conn, mid)
    answer(conn, token, out["command_id"], data={"pane_pid": 8})
    resumed_at = session_row(conn, sid)["start_result_at"]
    reconcile(conn, mid, [], resumed_at + timedelta(seconds=1))
    assert session_row(conn, sid)["state"] == "running"
    assert sessions._absences == {(sid, 1): 1}
    reconcile(conn, mid, [], resumed_at + timedelta(seconds=16))
    assert session_row(conn, sid)["end_reason"] == "vanished"
    assert sessions._absences == {}


def test_listed_dead_pane_after_handoff_is_handed_off(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="idle")
    conn.execute("UPDATE sessions SET capabilities = '{\"continue_on_mac\": true}' WHERE id = %s",
                 (sid,))
    conn.commit()
    assert call(conn, "POST", f"/api/sessions/{sid}/handoff", PANEL_TOKEN, {})[0] == 200
    claim(conn, mid)
    dead = {"session_id": sid, "generation": 0, "pane_dead": True, "exit_status": 1,
            "pane_pid": 3}
    reconcile(conn, mid, [dead], http.utcnow())
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"], row["exit_status"]) == ("ended", "handed_off", 1)
    assert notifications(conn) == []
