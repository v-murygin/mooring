"""The event batch: dedupe, per-item savepoints, markers in the row, reports, meta, lock order."""

import importlib
import threading
import time
import uuid

import psycopg
from conftest import TEST_DSN
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call
from psycopg.rows import dict_row
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    count,
    events_of,
    failed_rows,
    fresh_absences,
    item,
    machine,
    notifications,
    post_events,
    session_row,
)

from wm_core import commands, events, http, notify, sessions, states
from wm_core.redact import MARK

# Fake secrets, built by concatenation so no fixture reads as a real key.
GH_TOKEN = "ghp" + "_" + "A0" * 18
JWT = "eyJ" + "hbGciOiJIUzI1NiJ9" + ".eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0" + ".sig_" + "Q1w2E3r4"


def test_events_are_deduplicated_by_event_id(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    batch = [
        item(sid, "PermissionRequest", call_key="k1", tool_name="Bash"),
        item(sid, "Notification", notification_type="permission_prompt",
             message="Claude needs your permission"),
        item(sid, "wm.ask", text="Deploy now?"),
    ]
    assert post_events(conn, token, *batch) == (
        200, {"accepted": 3, "duplicates": 0, "rejected": 0})
    assert post_events(conn, token, *batch) == (
        200, {"accepted": 0, "duplicates": 3, "rejected": 0})
    assert [n["title"] for n in notifications(conn)] == [f"⏸️ Needs your OK · Session {sid}", f"⏸️ Asks you · Session {sid}"]
    assert len(events_of(conn, sid)) == 3
    row = session_row(conn, sid)
    assert [m["kind"] for m in row["markers"]] == ["permission", "ask"]


def test_a_bad_item_is_rejected_and_the_rest_of_the_batch_applies(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    nul = item(sid, "Notification", notification_type="permission_prompt", message="a\x00b")
    bad_uuid = {**item(sid, "Stop"), "event_id": "nope"}
    bad_session = {**item(sid, "Stop"), "session_id": str(sid)}
    bad_at = {**item(sid, "Stop"), "at": "yesterday"}
    no_fields = {**item(sid, "Stop"), "fields": []}
    status, out = post_events(
        conn, token, item(sid, "PermissionRequest", call_key="k1", tool_name="Bash"), nul,
        bad_uuid, bad_session, bad_at, no_fields, "not an object",
        item(sid, "wm.ask", text="Ready?"),
    )
    assert (status, out) == (200, {"accepted": 2, "duplicates": 0, "rejected": 6})
    assert [e["type"] for e in events_of(conn, sid)] == ["PermissionRequest", "wm.ask"]
    assert [m["kind"] for m in session_row(conn, sid)["markers"]] == ["permission", "ask"]


def test_more_than_100_items_is_400(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    status, out = post_events(conn, token, *[item(sid, "Stop") for _ in range(101)])
    assert status == 400, out
    assert count(conn, "session_events") == 0
    assert post_events(conn, token, *[item(sid, "Stop") for _ in range(100)])[1]["accepted"] == 100
    assert call(conn, "POST", "/api/machine/events", token, {"events": "x"})[0] == 400
    assert call(conn, "POST", "/api/machine/events", token, {})[0] == 400


def test_markers_survive_a_core_restart(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    post_events(conn, token, item(sid, "PermissionRequest", call_key="k1", tool_name="Bash"))
    with psycopg.connect(TEST_DSN, row_factory=dict_row) as other:
        row = other.execute("SELECT markers, marker_seq FROM sessions WHERE id = %s",
                            (sid,)).fetchone()
    [marker] = row["markers"]
    assert (marker["kind"], marker["call_key"], marker["id"]) == ("permission", "k1", 1)
    assert row["marker_seq"] == 1
    for module in (states, sessions, events):
        importlib.reload(module)
    with psycopg.connect(TEST_DSN, row_factory=dict_row) as fresh:
        status, out = post_events(fresh, token, item(sid, "PostToolUse", call_key="k1",
                                                     tool_name="Bash"))
        assert (status, out["accepted"]) == (200, 1)
        row = fresh.execute("SELECT state, markers FROM sessions WHERE id = %s",
                            (sid,)).fetchone()
    assert (row["state"], row["markers"]) == ("running", [])


def test_a_batch_and_a_heartbeat_on_the_same_sessions_never_deadlock_or_reject(conn):
    mid, _ = machine(conn)
    low = add_session(conn, mid)
    high = add_session(conn, mid)
    snapshot = [
        {"session_id": sid, "generation": 0, "pane_dead": False, "exit_status": None,
         "pane_pid": 100 + sid}
        for sid in (low, high)
    ]
    rounds = 20
    barrier = threading.Barrier(2)
    errors: list[str] = []
    outcomes: list[dict] = []

    def ingest_side():
        with psycopg.connect(TEST_DSN, row_factory=dict_row) as c:
            for n in range(rounds):
                batch = [item(high, "PermissionRequest", call_key=f"h{n}", tool_name="Bash"),
                         item(low, "PermissionRequest", call_key=f"l{n}", tool_name="Bash")]
                barrier.wait()
                try:
                    outcomes.append(events.ingest(c, mid, batch, http.utcnow()))
                    c.commit()
                except Exception as err:  # noqa: BLE001 - every failure is the finding
                    c.rollback()
                    errors.append(f"ingest {type(err).__name__}")

    def heartbeat_side():
        with psycopg.connect(TEST_DSN, row_factory=dict_row) as c:
            for n in range(rounds):
                barrier.wait()
                # The batch locks its first row a few ms after the barrier; sweeping the
                # heartbeat's start across that window makes the two lock orders meet.
                time.sleep((n % 10) * 0.001)
                try:
                    sessions.reconcile(c, mid, snapshot, None, http.utcnow())
                    c.commit()
                except Exception as err:  # noqa: BLE001 - every failure is the finding
                    c.rollback()
                    errors.append(f"reconcile {type(err).__name__}")

    threads = [threading.Thread(target=ingest_side), threading.Thread(target=heartbeat_side)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert errors == []
    assert outcomes == [{"accepted": 2, "duplicates": 0, "rejected": 0}] * rounds


def test_a_database_error_fails_the_batch_instead_of_rejecting_the_item(conn, monkeypatch):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    real = states.apply_event

    def deadlocked(view, event):
        if event.type == "wm.ask":
            raise psycopg.errors.DeadlockDetected("deadlock detected")
        return real(view, event)

    monkeypatch.setattr(states, "apply_event", deadlocked)
    status, _ = post_events(conn, token,
                            item(sid, "PermissionRequest", call_key="k1", tool_name="Bash"),
                            item(sid, "wm.ask", text="Ready?"))
    assert status == 500
    assert events_of(conn, sid) == []
    assert session_row(conn, sid)["markers"] == []
    monkeypatch.undo()
    status, out = post_events(
        conn, token, item(sid, "PermissionRequest", call_key="k1", tool_name="Bash"),
        item(sid, "Notification", notification_type="permission_prompt", message="a\x00b"))
    assert (status, out) == (200, {"accepted": 1, "duplicates": 0, "rejected": 1})


def test_external_rekey_on_session_start_from_a_known_pid(conn):
    _, token = machine(conn)
    status, out = call(conn, "POST", "/api/machine/sessions", token, {
        "origin": "external", "cwd": "/w", "claude_pid": 4242,
        "claude_pid_start": "2026-11-20T09:00:00+00:00", "claude_session_id": "first-id",
    })
    assert status == 201
    sid = out["session_id"]
    new_id = str(uuid.uuid4())
    post_events(conn, token, item(sid, "SessionStart", claude_session_id=new_id, source="clear"))
    row = session_row(conn, sid)
    assert (row["claude_session_id"], row["state"]) == (new_id, "idle")
    assert count(conn, "sessions") == 1
    post_events(conn, token, item(sid, "Stop", background_tasks=0))
    assert session_row(conn, sid)["claude_session_id"] == new_id


def test_external_session_end_with_reason_other_ends_without_a_message(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, origin="external")
    post_events(conn, token, item(sid, "SessionEnd", reason="clear"))
    assert session_row(conn, sid)["state"] == "running"
    post_events(conn, token, item(sid, "SessionEnd", reason="resume"))
    assert session_row(conn, sid)["state"] == "running"
    post_events(conn, token, item(sid, "SessionEnd", reason="other"))
    row = session_row(conn, sid)
    assert (row["state"], row["end_reason"]) == ("ended", "exited")
    assert notifications(conn) == []
    assert [e["type"] for e in events_of(conn, sid)][-1] == "core.ended"


def test_a_report_after_end_sends_no_second_state_message(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    post_events(conn, token, item(sid, "wm.ended", exit_status=1, pane_dead=True))
    post_events(conn, token, item(sid, "wm.report", status="done", summary="all good",
                                  attachments=[]))
    row = session_row(conn, sid)
    assert (row["report"], row["report_status"], row["report_attachments"]) == (
        "all good", "done", [])
    assert [n["title"] for n in notifications(conn)] == [f"❌ Crashed · Session {sid}"]


def test_a_second_end_through_another_path_changes_nothing(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    post_events(conn, token, item(sid, "wm.ended", exit_status=1, pane_dead=True))
    ended = session_row(conn, sid)
    post_events(conn, token, item(sid, "wm.ended", exit_status=0, pane_dead=True),
                item(sid, "Stop", background_tasks=0))
    assert sessions.end_session(conn, sid, "vanished", exit_status=None,
                                now=http.utcnow()) is False
    conn.commit()
    row = session_row(conn, sid)
    assert (row["end_reason"], row["exit_status"], row["ended_at"]) == (
        "crashed", 1, ended["ended_at"])
    assert [e["type"] for e in events_of(conn, sid)].count("core.ended") == 1
    assert len(failed_rows(conn)) == 1


def test_report_is_one_per_generation_and_64kb_per_file(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    big = {"name": "big.json", "content": "y" * 70_000}
    small = {"name": "small.json", "content": {"ok": True}}
    post_events(conn, token, item(sid, "wm.report", status="done", summary="x" * 70_000,
                                  attachments=[big, small]))
    row = session_row(conn, sid)
    assert row["report"] == "x" * 65536 + "\n[cut at 64 KB]"
    assert row["report_status"] == "done"
    assert row["report_attachments"] == [{"name": "big.json", "dropped": "over 64 KB"}, small]
    assert len(notifications(conn)) == 1

    post_events(conn, token, item(sid, "wm.report", status="failed", summary="second"))
    after = session_row(conn, sid)
    assert (after["report"], after["report_status"]) == (row["report"], "done")
    assert len(notifications(conn)) == 1

    post_events(conn, token, item(sid, "wm.ended", exit_status=0, pane_dead=True))
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    post_events(conn, token, item(sid, "wm.report", generation=0, status="failed", summary="old"))
    assert session_row(conn, sid)["report"] == row["report"]
    post_events(conn, token, item(sid, "wm.report", generation=1, status="failed",
                                  summary="third"))
    row = session_row(conn, sid)
    assert (row["report"], row["report_status"]) == ("third", "failed")
    assert [n["dedupe_key"] for n in notifications(conn)] == [
        f"platform:{sid}:g0:report", f"platform:{sid}:g1:report"]


def test_meta_merges_bounded_string_keys(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    post_events(conn, token, item(sid, "wm.meta", meta={"label": "api", "n": 5,
                                                        "long": "z" * 600}))
    assert session_row(conn, sid)["meta"] == {"label": "api", "long": "z" * 500}
    post_events(conn, token, item(sid, "wm.meta", meta={"repo": "x", "label": "web"}))
    assert session_row(conn, sid)["meta"] == {"label": "web", "long": "z" * 500, "repo": "x"}
    post_events(conn, token, item(sid, "wm.meta", meta={f"k{n}": "v" for n in range(40)}))
    meta = session_row(conn, sid)["meta"]
    assert len(meta) == 32 and meta["label"] == "web"
    post_events(conn, token, item(sid, "wm.meta", meta={"label": "app", "k39": "late"}))
    meta = session_row(conn, sid)["meta"]
    assert len(meta) == 32 and meta["label"] == "app" and "k39" not in meta
    assert notifications(conn) == []


def test_the_needs_input_notification_is_written_in_the_event_transaction(conn, monkeypatch):
    mid, token = machine(conn)
    refused = add_session(conn, mid)
    kept = add_session(conn, mid)
    real = notify.write

    def write(c, notice, *, session_id, callbacks=()):
        if notice.quote == "boom":
            raise psycopg.errors.DataError("the outbox refused it")
        return real(c, notice, session_id=session_id, callbacks=callbacks)

    monkeypatch.setattr(notify, "write", write)
    status, out = post_events(conn, token, item(refused, "wm.ask", text="boom"),
                              item(kept, "wm.ask", text="fine"))
    assert (status, out) == (200, {"accepted": 1, "duplicates": 0, "rejected": 1})
    row = session_row(conn, refused)
    assert (row["state"], row["markers"]) == ("running", [])
    assert events_of(conn, refused) == []
    assert session_row(conn, kept)["needs_input_kind"] == "ask"
    assert [n["quote"] for n in notifications(conn)] == ["fine"]


def test_a_startup_timeout_after_a_hook_event_adds_no_marker(conn):
    mid, token = machine(conn)
    hooked = add_session(conn, mid, state="starting")
    post_events(conn, token, item(hooked, "SessionStart", source="startup"),
                item(hooked, "wm.startup_timeout"))
    row = session_row(conn, hooked)
    assert (row["state"], row["markers"]) == ("running", [])
    assert notifications(conn) == []

    silent = add_session(conn, mid, state="starting")
    post_events(conn, token, item(silent, "SessionStart", generation=1, source="startup"),
                item(silent, "wm.startup_timeout"))
    row = session_row(conn, silent)
    assert [m["kind"] for m in row["markers"]] == ["startup"]
    [note] = notifications(conn)
    assert note["text"] == "Claude wants an answer in its terminal first. Open it in the panel."
    assert failed_rows(conn) == []


def test_a_report_event_row_keeps_only_its_status(conn):
    # the bounded copy lives in the session row; the event list never carries the body
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    post_events(conn, token, item(sid, "wm.report", status="done", summary="x" * 70_000,
                                  attachments=[{"name": "a.json", "content": "y" * 1000}]))
    [event] = [e for e in events_of(conn, sid) if e["type"] == "wm.report"]
    assert event["payload"] == {"generation": 0, "fields": {"status": "done"},
                                "claude_session_id": None}
    post_events(conn, token, item(sid, "wm.report", status=7, summary="again"))
    assert [e["payload"]["fields"] for e in events_of(conn, sid)
            if e["type"] == "wm.report"] == [{"status": "done"}, {"status": None}]
    detail = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)[1]
    assert detail["session"]["report"].startswith("x" * 100)
    assert all("summary" not in (e["payload"] or {}).get("fields", {}) for e in detail["events"])


def test_unreadable_fields_are_rejected_at_warning_with_type_and_class(conn, monkeypatch,
                                                                       caplog):
    mid, token = machine(conn)
    sid = add_session(conn, mid)

    def broken(view, event):
        raise TypeError("secret text")

    monkeypatch.setattr(states, "apply_event", broken)
    with caplog.at_level("INFO", logger="wm-core"):
        out = post_events(conn, token, item(sid, "PreToolUse", tool_name="AskUserQuestion"),
                          item(sid, "Stop\nforged line"),
                          {**item(sid, "Stop"), "event_id": "nope"})[1]
    assert out == {"accepted": 0, "duplicates": 0, "rejected": 3}
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warnings == [
        "event rejected: PreToolUse fields not readable (TypeError)",
        "event rejected: (unnamed type) fields not readable (TypeError)",
    ]
    infos = [r.getMessage() for r in caplog.records if r.levelname == "INFO"]
    assert infos == ["event rejected: event_id is not a UUID"]
    assert all("secret" not in r.getMessage() for r in caplog.records)


def test_an_idle_reminder_leaves_last_activity_at(conn):
    # the panel's unread dot reads last_activity_at
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="idle")
    before = session_row(conn, sid)["last_activity_at"]
    post_events(conn, token, item(sid, "Notification", notification_type="idle_prompt",
                                  message="Claude is waiting for your input"))
    row = session_row(conn, sid)
    assert (row["state"], row["last_activity_at"]) == ("idle", before)
    post_events(conn, token, item(sid, "UserPromptSubmit"))
    row = session_row(conn, sid)
    assert row["state"] == "running" and row["last_activity_at"] > before


def test_a_report_is_stored_and_quoted_with_its_secrets_hidden(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    summary = f"Pushed with {GH_TOKEN}.\nAll tests pass."
    post_events(conn, token, item(sid, "wm.report", status="done", summary=summary,
                                  attachments=[{"name": "env.json",
                                                "content": {"GITHUB_TOKEN": GH_TOKEN, "n": 2}}]))
    row = session_row(conn, sid)
    assert row["report"] == f"Pushed with {MARK}.\nAll tests pass."
    assert row["report_attachments"] == [
        {"name": "env.json", "content": {"GITHUB_TOKEN": MARK, "n": 2}}]
    [note] = notifications(conn)
    assert note["quote"] == f"Pushed with {MARK}.\nAll tests pass."
    assert GH_TOKEN not in str(note)


def test_needs_input_text_is_hidden_and_the_call_key_kept(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    key = "c0ffee" * 10 + "abcd"
    post_events(conn, token,
                item(sid, "Notification", notification_type="permission_prompt",
                     message=f"curl -H 'Authorization: Bearer {JWT}' failed"),
                item(sid, "PreToolUse", call_key=key, tool_name="AskUserQuestion",
                     questions=[{"question": f"Use token={GH_TOKEN}?",
                                 "options": ["Yes", "No"], "multi_select": False}]),
                item(sid, "Notification", notification_type="permission_prompt",
                     message="Claude needs your permission"),
                item(sid, "wm.ask", text=f"Is {GH_TOKEN} still valid?"))
    stored = str(events_of(conn, sid))
    assert JWT not in stored and GH_TOKEN not in stored
    [notice, question, _, ask] = events_of(conn, sid)[:4]
    assert notice["payload"]["fields"]["message"] == (
        f"curl -H 'Authorization: Bearer {MARK}' failed")
    assert question["payload"]["fields"]["call_key"] == key
    assert question["payload"]["fields"]["questions"][0]["question"] == f"Use token={MARK}?"
    assert ask["payload"]["fields"]["text"] == f"Is {MARK} still valid?"
    row = session_row(conn, sid)
    [marker] = [m for m in row["markers"] if m["kind"] == "question"]
    assert (marker["call_key"], marker["text"]) == (key, f"Use token={MARK}?")
    notes = notifications(conn)
    assert JWT not in str(notes) and GH_TOKEN not in str(notes)
    assert [n["quote"] for n in notes if n["quote"]] == [
        f"Use token={MARK}?", f"Is {MARK} still valid?"]
    post_events(conn, token, item(sid, "PostToolUse", call_key=key, tool_name="AskUserQuestion"))
    assert all(m["kind"] != "question" for m in session_row(conn, sid)["markers"])


def test_a_secret_looking_option_label_still_answers(conn):
    # labels are the text the agent expects on the screen and the button labels: never redacted
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    label = "password=hunter2"
    post_events(conn, token, item(
        sid, "PreToolUse", call_key="q1", tool_name="AskUserQuestion",
        questions=[{"question": "Which one?", "options": ["Keep", label], "multi_select": False}]))
    row = session_row(conn, sid)
    [marker] = row["markers"]
    assert marker["options"] == ["Keep", label]
    status, out = call(conn, "POST", f"/api/sessions/{sid}/answers", TELEGRAM_TOKEN,
                       {"marker_id": marker["id"], "choice": "1",
                        "generation": row["generation"]})
    assert (status, out) == (200, {"keys": "2", "expect": label})


def test_a_failed_start_detail_is_stored_with_its_secrets_hidden(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="starting")
    command_id = commands.insert(conn, mid, "start", {}, session_id=sid, requested_by="panel")
    conn.commit()
    assert commands.claim_one(conn, mid, http.utcnow())["id"] == command_id
    conn.commit()
    status, _ = call(conn, "POST", f"/api/machine/commands/{command_id}/result", token,
                     {"status": "failed", "detail": f"env GITHUB_TOKEN={GH_TOKEN} refused"})
    assert status == 200
    stored = conn.execute("SELECT detail, result FROM machine_commands WHERE id = %s",
                          (command_id,)).fetchone()
    conn.commit()
    assert stored["detail"] == f"env GITHUB_TOKEN={MARK} refused"
    assert stored["result"]["detail"] == stored["detail"]
    assert GH_TOKEN not in str(notifications(conn))


def test_a_meta_value_is_hidden_whole_when_its_key_names_a_secret(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    post_events(conn, token, item(sid, "wm.meta", meta={
        "GITHUB_TOKEN": "short", "db password": "plain words", "note": f"uses {GH_TOKEN}",
        "max_tokens": "1200"}))
    assert session_row(conn, sid)["meta"] == {
        "GITHUB_TOKEN": MARK, "db password": MARK, "note": f"uses {MARK}", "max_tokens": "1200"}
