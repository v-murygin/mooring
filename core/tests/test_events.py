"""The event batch: dedupe, per-item savepoints, markers in the row, reports, meta, lock order."""

import importlib
import threading
import time
import uuid

import psycopg
from conftest import TEST_DSN
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, account, call
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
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

from wm_core import commands, events, http, machines, notify, sessions, states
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
        "origin": "external", "cwd": "/w", "agent_pid": 4242,
        "agent_pid_start": "2026-11-20T09:00:00+00:00", "agent_session_id": "first-id",
    })
    assert status == 201
    sid = out["session_id"]
    new_id = str(uuid.uuid4())
    post_events(conn, token, item(sid, "SessionStart", agent_session_id=new_id, source="clear"))
    row = session_row(conn, sid)
    assert (row["agent_session_id"], row["state"]) == (new_id, "idle")
    assert count(conn, "sessions") == 1
    post_events(conn, token, item(sid, "Stop", background_tasks=0))
    assert session_row(conn, sid)["agent_session_id"] == new_id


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
    assert note["text"] == "Claude did not start on studio. Check that it is signed in there."
    assert failed_rows(conn) == []


def test_a_report_event_row_keeps_only_its_status(conn):
    # the bounded copy lives in the session row; the event list never carries the body
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    post_events(conn, token, item(sid, "wm.report", status="done", summary="x" * 70_000,
                                  attachments=[{"name": "a.json", "content": "y" * 1000}]))
    [event] = [e for e in events_of(conn, sid) if e["type"] == "wm.report"]
    assert event["payload"] == {"generation": 0, "fields": {"status": "done"},
                                "agent_session_id": None}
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
    # labels are the text the agent's answer carries back and the form's labels: never redacted
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    label = "password=hunter2"
    post_events(conn, token, item(
        sid, "agent.question", request_id="q1",
        questions=[{"question": "Which one?", "options": ["Keep", label], "multi": False}]))
    row = session_row(conn, sid)
    [marker] = row["markers"]
    assert [q["options"] for q in marker["questions"]] == [["Keep", label]]
    status, out = call(conn, "POST", f"/api/sessions/{sid}/answers", TELEGRAM_TOKEN,
                       {"marker_id": marker["id"], "answers": [{"picks": [1]}],
                        "generation": row["generation"]})
    assert (status, out) == (200, {"request_id": "q1", "answers": {"Which one?": label}})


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


AGENT_NS = uuid.UUID("6f1c1c0e-2b1d-4f5e-9a55-3f0c1f3d5a10")


def agent_item(sid, type_, n, **fields):
    return {**item(sid, type_, **fields), "event_id": str(uuid.uuid5(AGENT_NS, f"{sid}-{n}"))}


def test_agent_event_replay_is_duplicate(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="starting", generation=0)
    # Claude reports the id its start gave the row
    known = session_row(conn, sid)["agent_session_id"]
    batch = [
        agent_item(sid, "agent.identified", 1, agent="claude", agent_session_id=known,
                   model="opus", effort="high", mode="auto_edit", capabilities={"chat": True},
                   agent_version="2.1.0"),
        agent_item(sid, "agent.approval", 2, request_id="r1", kind="command", tool_name="Bash",
                   call_key="ck", options=["allow", "deny"]),
    ]
    assert post_events(conn, token, *batch) == (
        200, {"accepted": 2, "duplicates": 0, "rejected": 0})
    assert post_events(conn, token, *batch) == (
        200, {"accepted": 0, "duplicates": 2, "rejected": 0})
    row = session_row(conn, sid)
    assert (row["state"], row["agent"], row["model"], row["effort"], row["permission_mode"],
            row["agent_session_id"], row["capabilities"]) == (
        "needs_input", "claude", "opus", "high", "auto_edit", known, {"chat": True})
    [marker] = row["markers"]
    assert (marker["kind"], marker["request_id"], marker["options"]) == (
        "permission", "r1", ["allow", "deny"])
    assert len(events_of(conn, sid)) == 2
    assert [n["title"] for n in notifications(conn)] == [f"⏸️ Needs your OK · Session {sid}"]


def test_an_identified_with_a_bad_agent_name_or_mode_is_rejected_and_writes_nothing(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="starting", generation=0)
    before = session_row(conn, sid)
    for over in ({"agent": "Codex"}, {"agent": "co dex"}, {"mode": "bypassPermissions"}):
        fields = {"agent": "claude", "agent_session_id": "sess-1", "model": "opus",
                  "effort": "high", "mode": "plan", **over}
        assert post_events(conn, token, agent_item(sid, "agent.identified", 1, **fields)) == (
            200, {"accepted": 0, "duplicates": 0, "rejected": 1})
    after = session_row(conn, sid)
    assert after == before
    assert (after["state"], after["agent"]) == ("starting", "claude")
    assert events_of(conn, sid) == []


def test_a_startup_timeout_after_identified_adds_no_marker(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="starting", generation=0)
    post_events(conn, token, agent_item(sid, "agent.identified", 1, agent="claude",
                                        agent_session_id=str(uuid.uuid4()), model="opus",
                                        mode="plan"))
    post_events(conn, token, item(sid, "wm.startup_timeout"))
    row = session_row(conn, sid)
    assert (row["state"], row["markers"]) == ("running", [])  # add_session is prompted
    assert notifications(conn) == []


def test_agent_events_do_not_end_the_startup_check(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="starting", generation=0)
    post_events(conn, token, agent_item(sid, "agent.turn_started", 1, turn_id="t1"))
    post_events(conn, token, item(sid, "wm.startup_timeout"))
    row = session_row(conn, sid)
    assert [m["kind"] for m in row["markers"]] == ["startup"]


def set_accounts(conn, mid, accounts: list) -> None:
    conn.execute("UPDATE machines SET accounts = %s WHERE id = %s", (Jsonb(accounts), mid))
    conn.commit()


def accounts_of(conn, mid) -> list | None:
    row = conn.execute("SELECT accounts FROM machines WHERE id = %s", (mid,)).fetchone()
    conn.commit()
    return row["accounts"]


def two_accounts(agent: str = "claude", active: int | None = 1) -> list:
    return [
        account(agent, n, label=f"a{n}", active=n == active, usage={
            "fiveHour": {"pct": 10 * n, "resetsAt": "2026-12-01T00:00:00Z"},
            "sevenDay": {"pct": 20 * n, "resetsAt": "2026-12-05T00:00:00Z"}})
        for n in (1, 2)]


def test_usage_updates_the_session_account_only(conn):
    mid, token = machine(conn, "studio")
    other, _ = machine(conn, "laptop")
    set_accounts(conn, mid, two_accounts())
    set_accounts(conn, other, two_accounts())
    sid = add_session(conn, mid, state="running")
    conn.execute("UPDATE sessions SET account = 2 WHERE id = %s", (sid,))
    conn.commit()
    before = session_row(conn, sid)
    untouched = two_accounts()
    windows = [{"kind": "five_hour", "used_percent": 63, "resets_at": 1_796_000_000},
               {"kind": "seven_day", "used_percent": 31, "resets_at": 1_796_400_000}]
    assert post_events(conn, token, agent_item(sid, "agent.usage", 1, windows=windows)) == (
        200, {"accepted": 1, "duplicates": 0, "rejected": 0})
    first, second = accounts_of(conn, mid)
    assert first == untouched[0]
    assert second["usage"] == {
        "fiveHour": {"pct": 63, "resetsAt": "2026-11-30T00:53:20Z"},
        "sevenDay": {"pct": 31, "resetsAt": "2026-12-04T16:00:00Z"}}
    assert {k: v for k, v in second.items() if k != "usage"} == {
        k: v for k, v in untouched[1].items() if k != "usage"}
    assert accounts_of(conn, other) == two_accounts()
    after = session_row(conn, sid)
    assert (after["state"], after["markers"], after["last_activity_at"]) == (
        before["state"], before["markers"], before["last_activity_at"])
    assert notifications(conn) == []
    # a window the event leaves out keeps its stored value
    five_only = [{"kind": "five_hour", "used_percent": 70, "resets_at": None}]
    post_events(conn, token, agent_item(sid, "agent.usage", 2, windows=five_only))
    usage = accounts_of(conn, mid)[1]["usage"]
    assert usage["fiveHour"] == {"pct": 70, "resetsAt": None}
    assert usage["sevenDay"] == {"pct": 31, "resetsAt": "2026-12-04T16:00:00Z"}


def test_usage_lands_on_the_agent_and_account(conn):
    # Claude account 1 and Codex account 1 share an id on one Mac: a reading is the session's
    # agent's, never the other's
    mid, token = machine(conn)
    both = [*two_accounts("claude"), *two_accounts("codex", active=2)]
    set_accounts(conn, mid, both)
    codex = add_session(conn, mid, state="running")
    conn.execute("UPDATE sessions SET agent = 'codex', account = 1 WHERE id = %s", (codex,))
    conn.commit()
    windows = [{"kind": "five_hour", "used_percent": 77, "resets_at": 1_796_000_000}]
    assert post_events(conn, token, agent_item(codex, "agent.usage", 1,
                                               windows=windows))[1]["accepted"] == 1
    expected = two_accounts("claude") + two_accounts("codex", active=2)
    expected[2]["usage"]["fiveHour"] = {"pct": 77, "resetsAt": "2026-11-30T00:53:20Z"}
    assert accounts_of(conn, mid) == expected
    # a Claude session on its account 1 changes only Claude's
    claude = add_session(conn, mid, state="running")
    conn.execute("UPDATE sessions SET account = 1 WHERE id = %s", (claude,))
    conn.commit()
    post_events(conn, token, agent_item(claude, "agent.usage", 2, windows=[
        {"kind": "seven_day", "used_percent": 5, "resets_at": None}]))
    expected[0]["usage"]["sevenDay"] = {"pct": 5, "resetsAt": None}
    assert accounts_of(conn, mid) == expected
    # an unpinned Codex session goes to Codex's active account (2), not Claude's
    unpinned = add_session(conn, mid, state="running")
    conn.execute("UPDATE sessions SET agent = 'codex' WHERE id = %s", (unpinned,))
    conn.commit()
    post_events(conn, token, agent_item(unpinned, "agent.usage", 3, windows=[
        {"kind": "five_hour", "used_percent": 12, "resets_at": None}]))
    expected[3]["usage"]["fiveHour"] = {"pct": 12, "resetsAt": None}
    assert accounts_of(conn, mid) == expected
    # an agent with no account of its own on the Mac changes nothing
    stray = add_session(conn, mid, state="running")
    conn.execute("UPDATE sessions SET agent = 'hermes' WHERE id = %s", (stray,))
    conn.commit()
    post_events(conn, token, agent_item(stray, "agent.usage", 4, windows=windows))
    assert accounts_of(conn, mid) == expected


def test_usage_without_account_goes_to_active(conn):
    # a session that is not pinned runs on the Mac's active account
    mid, token = machine(conn)
    set_accounts(conn, mid, two_accounts())
    sid = add_session(conn, mid, state="running")
    windows = [{"kind": "five_hour", "used_percent": 99, "resets_at": 1_796_000_000}]
    assert post_events(conn, token, agent_item(sid, "agent.usage", 1,
                                               windows=windows))[1]["accepted"] == 1
    expected = two_accounts()
    expected[0]["usage"]["fiveHour"] = {"pct": 99, "resetsAt": "2026-11-30T00:53:20Z"}
    assert accounts_of(conn, mid) == expected
    # with no active account a reading of an unpinned session changes nothing
    idle = two_accounts(active=None)
    set_accounts(conn, mid, idle)
    post_events(conn, token, agent_item(sid, "agent.usage", 2, windows=windows))
    assert accounts_of(conn, mid) == idle


def test_usage_of_an_unlisted_account_changes_nothing(conn):
    mid, token = machine(conn)
    set_accounts(conn, mid, two_accounts())
    unlisted = add_session(conn, mid, state="running")
    conn.execute("UPDATE sessions SET account = 9 WHERE id = %s", (unlisted,))
    conn.commit()
    windows = [{"kind": "five_hour", "used_percent": 99, "resets_at": 1_796_000_000}]
    assert post_events(conn, token, agent_item(unlisted, "agent.usage", 1,
                                               windows=windows))[1]["accepted"] == 1
    assert accounts_of(conn, mid) == two_accounts()
    # a machine that never sent its accounts stays without them
    bare, bare_token = machine(conn, "bare")
    on_bare = add_session(conn, bare, state="running")
    conn.execute("UPDATE sessions SET account = 1 WHERE id = %s", (on_bare,))
    conn.commit()
    post_events(conn, bare_token, agent_item(on_bare, "agent.usage", 1, windows=windows))
    assert accounts_of(conn, bare) is None


def test_usage_on_a_machine_a_heartbeat_holds_is_dropped_not_waited_for(conn):
    # a heartbeat locks the machine row before the sessions; a batch holds the sessions first
    mid, _ = machine(conn)
    set_accounts(conn, mid, two_accounts())
    sid = add_session(conn, mid, state="running")
    conn.execute("UPDATE sessions SET account = 2 WHERE id = %s", (sid,))
    conn.commit()
    windows = [{"kind": "five_hour", "used_percent": 99, "resets_at": 1_796_000_000}]
    with psycopg.connect(TEST_DSN, row_factory=dict_row) as holder:
        holder.execute("SELECT id FROM machines WHERE id = %s FOR UPDATE", (mid,))
        assert machines.apply_usage(conn, mid, "claude", 2, windows) is False
        conn.rollback()
        holder.rollback()
    assert accounts_of(conn, mid) == two_accounts()
    assert machines.apply_usage(conn, mid, "claude", 2, windows) is True
    conn.commit()


def test_usage_is_applied_while_another_transaction_inserts_a_session_on_the_machine(conn):
    # an insert that references the machine holds FOR KEY SHARE on its row, which a reading
    # must not mistake for a heartbeat
    mid, token = machine(conn)
    set_accounts(conn, mid, two_accounts())
    sid = add_session(conn, mid, state="running")
    conn.execute("UPDATE sessions SET account = 2 WHERE id = %s", (sid,))
    conn.commit()
    windows = [{"kind": "five_hour", "used_percent": 88, "resets_at": None}]
    with psycopg.connect(TEST_DSN, row_factory=dict_row) as other:
        other.execute("INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
                      "VALUES (%s, 'platform', '/x', 'starting', 'test')", (mid,))
        out = post_events(conn, token, agent_item(sid, "agent.usage", 1, windows=windows))
        other.rollback()
    assert out[1]["accepted"] == 1
    assert accounts_of(conn, mid)[1]["usage"]["fiveHour"] == {"pct": 88, "resetsAt": None}
