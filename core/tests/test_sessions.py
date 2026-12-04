"""Session rows and their routes: create, stop, resume, register, the lists and read-time offline.

The helpers above the tests are shared by the other session test files (`test_starting`,
`test_reconcile`, `test_events`), which import them from here.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from helpers import PANEL_TOKEN, call, make_machine

from wm_core import commands, http, scheduler, sessions

START_KEYS = {
    "session_id", "generation", "origin", "cwd", "model", "effort", "permission_mode", "prompt",
    "title", "claude_session_id",
}
_DEFAULT = object()


@pytest.fixture(autouse=True)
def fresh_absences():
    """The two-absences counter is process memory; ids restart with every fresh schema."""
    sessions._absences.clear()
    yield
    sessions._absences.clear()


def body(machine_id: int, **over) -> dict:
    base = {
        "machine_id": machine_id, "cwd": "/Users/owner/work", "model": "opus", "effort": "high",
        "permission_mode": "acceptEdits", "prompt": "fix the build", "title": "build",
    }
    base.update(over)
    return base


def machine(conn, name: str = "studio") -> tuple[int, str]:
    """An active machine that beat just now."""
    mid, token = make_machine(conn, name)
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s", (http.utcnow(), mid))
    conn.commit()
    return mid, token


def add_session(
    conn, mid: int, *, state: str = "running", origin: str = "platform", generation: int = 0,
    prompted: bool = True, start_result_at=_DEFAULT, claude_pid: int | None = None,
    claude_pid_start: datetime | None = None, model: str | None = "opus",
) -> int:
    """A session row written directly, for tests whose subject is not the create route."""
    if start_result_at is _DEFAULT:
        start_result_at = None if state == "starting" else http.utcnow() - timedelta(minutes=1)
    if origin == "external" and claude_pid is None:
        claude_pid = 40000 + int(uuid.uuid4().int % 20000)
        claude_pid_start = http.utcnow() - timedelta(minutes=5)
    row = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, model, effort, permission_mode, "
        "claude_session_id, claude_pid, claude_pid_start, generation, state, prompted, "
        "start_result_at, created_by, last_activity_at) "
        "VALUES (%s, %s, '/Users/owner/work', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'test', %s) "
        "RETURNING id",
        (
            mid, origin, model, "high" if model else None, "auto" if model else None,
            str(uuid.uuid4()), claude_pid, claude_pid_start, generation, state, prompted,
            start_result_at, http.utcnow(),
        ),
    ).fetchone()
    sid = row["id"]
    if origin != "external":
        conn.execute("UPDATE sessions SET tmux_name = %s WHERE id = %s", (f"cs-{sid}", sid))
    conn.commit()
    return sid


def start(conn, mid: int, **over) -> tuple[int, str]:
    """A platform session through `POST /api/sessions`: `(session_id, command_id)`."""
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(mid, **over))
    assert status == 201, out
    return out["session_id"], out["command_id"]


def claim(conn, mid: int) -> dict | None:
    command = commands.claim_one(conn, mid, http.utcnow())
    conn.commit()
    return command


def answer(conn, token: str, command_id: str, status: str = "done", *, detail=None, data=None):
    return call(
        conn, "POST", f"/api/machine/commands/{command_id}/result", token,
        {"status": status, "detail": detail, "data": data},
    )


def item(session_id, type_: str, *, generation=0, claude_session_id=None, **fields) -> dict:
    return {
        "event_id": str(uuid.uuid4()), "session_id": session_id, "generation": generation,
        "type": type_, "at": http.utcnow().isoformat(), "claude_session_id": claude_session_id,
        "fields": fields,
    }


def post_events(conn, token: str, *items) -> tuple[int, dict]:
    return call(conn, "POST", "/api/machine/events", token, {"events": list(items)})


def session_row(conn, sid: int) -> dict:
    row = conn.execute("SELECT * FROM sessions WHERE id = %s", (sid,)).fetchone()
    conn.commit()
    return row


def notifications(conn) -> list[dict]:
    """Every row but the remote-action notices a start or resume from a front adds
    (test_remote.py covers those)."""
    rows = conn.execute("SELECT * FROM notifications WHERE kind IS DISTINCT FROM "
                        "'remote_action' ORDER BY id").fetchall()
    conn.commit()
    return rows


def failed_rows(conn) -> list[dict]:
    return [n for n in notifications(conn) if n["kind"] == "failed"]


def commands_for(conn, sid: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM machine_commands WHERE session_id = %s ORDER BY created_at, id", (sid,)
    ).fetchall()
    conn.commit()
    return rows


def events_of(conn, sid: int) -> list[dict]:
    rows = conn.execute(
        "SELECT type, payload FROM session_events WHERE session_id = %s ORDER BY id", (sid,)
    ).fetchall()
    conn.commit()
    return rows


def count(conn, table: str) -> int:
    n = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
    conn.commit()
    return n


# --- create --------------------------------------------------------------------------------


def test_start_inserts_row_and_command_in_one_transaction(conn, monkeypatch):
    mid, _ = machine(conn)
    sid, cid = start(conn, mid, switch_to=2)
    row = session_row(conn, sid)
    assert (row["state"], row["generation"], row["origin"]) == ("starting", 0, "platform")
    assert str(uuid.UUID(row["claude_session_id"])) == row["claude_session_id"]
    assert row["tmux_name"] == f"cs-{sid}"
    assert row["prompted"] is True and row["created_by"] == "panel"
    assert row["last_activity_at"] is not None and row["start_result_at"] is None
    [command] = commands_for(conn, sid)
    assert str(command["id"]) == cid and command["type"] == "start"
    assert command["requested_by"] == "panel" and command["machine_id"] == mid
    args = command["args"]
    assert set(args) == START_KEYS | {"switch_to"}
    assert args == {
        "session_id": sid, "generation": 0, "origin": "platform", "cwd": "/Users/owner/work",
        "model": "opus", "effort": "high", "permission_mode": "acceptEdits",
        "prompt": "fix the build", "title": "build", "claude_session_id": row["claude_session_id"],
        "switch_to": 2,
    }

    def refuse(*args, **kwargs):
        raise RuntimeError("the queue is down")

    monkeypatch.setattr(commands, "insert", refuse)
    status, _ = call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(mid))
    assert status == 500
    assert count(conn, "sessions") == 1


def test_create_validates_effort_mode_switch_to_and_resume_from(conn):
    mid, _ = machine(conn)
    bad = [
        {"effort": "huge"}, {"effort": None}, {"permission_mode": "default"},
        {"permission_mode": "Plan"}, {"switch_to": 0}, {"switch_to": "2"}, {"switch_to": True},
        {"resume_from": "not-a-uuid"}, {"resume_from": 7}, {"cwd": ""}, {"cwd": None},
        {"model": ""}, {"prompt": 5}, {"title": ["x"]}, {"machine_id": "1"},
        {"machine_id": True}, {"prompt": "a\x00b"},
    ]
    for over in bad:
        status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, {**body(mid), **over})
        assert status == 400, (over, status, out)
    for key in ("cwd", "model", "effort", "permission_mode", "machine_id"):
        missing = body(mid)
        del missing[key]
        assert call(conn, "POST", "/api/sessions", PANEL_TOKEN, missing)[0] == 400, key
    pairing = conn.execute(
        "INSERT INTO machines (name, state) VALUES ('new', 'pairing') RETURNING id"
    ).fetchone()["id"]
    conn.commit()
    for machine_id in (mid + 100, pairing, 2**31):
        status, _ = call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(machine_id))
        assert status == 404, machine_id
    assert count(conn, "sessions") == 0
    assert count(conn, "machine_commands") == 0
    for effort in ("low", "medium", "high", "xhigh", "max"):
        start(conn, mid, effort=effort)
    for mode in ("acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan"):
        start(conn, mid, permission_mode=mode)
    assert count(conn, "sessions") == 11


MODEL_COMMAND_400 = ("Change the model with the model chip - /model and /effort would change "
                     "the Mac's default")


def test_create_and_resume_refuse_a_prompt_that_opens_with_model_or_effort(conn):
    mid, _ = machine(conn)
    for text in ("/model haiku", " /EFFORT x", "/model", "\u00a0/Model\u2003haiku"):
        status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(mid, prompt=text))
        assert (status, out) == (400, {"detail": MODEL_COMMAND_400}), text
    assert count(conn, "sessions") == 0
    for text in ("/models", "use /model later"):
        start(conn, mid, prompt=text)
    ended = add_session(conn, mid, state="ended")
    path = f"/api/sessions/{ended}/resume"
    for text in ("/model haiku", " /EFFORT x", "/effort"):
        assert call(conn, "POST", path, PANEL_TOKEN, {"message": text}) == (
            400, {"detail": MODEL_COMMAND_400}), text
    assert call(conn, "POST", path, PANEL_TOKEN, {"message": "/models"})[0] == 201


def test_resume_from_is_the_claude_session_id_and_no_new_uuid_is_minted(conn):
    mid, _ = machine(conn)
    earlier = str(uuid.uuid4())
    sid, _ = start(conn, mid, resume_from=earlier, prompt=None)
    row = session_row(conn, sid)
    assert row["claude_session_id"] == earlier
    assert row["prompted"] is False
    [command] = commands_for(conn, sid)
    assert set(command["args"]) == START_KEYS | {"resume_from"}
    assert command["args"]["resume_from"] == earlier
    assert command["args"]["claude_session_id"] == earlier


# --- stop and resume ------------------------------------------------------------------------


def test_stop_refuses_external_and_ended_sessions(conn):
    mid, _ = machine(conn)
    external = add_session(conn, mid, origin="external")
    ended = add_session(conn, mid, state="ended")
    live = add_session(conn, mid)
    status, out = call(conn, "POST", f"/api/sessions/{external}/stop", PANEL_TOKEN)
    assert (status, out) == (
        409, {"detail": "A session started outside the platform cannot be stopped from here"}
    )
    status, _ = call(conn, "POST", f"/api/sessions/{ended}/stop", PANEL_TOKEN)
    assert status == 409
    assert call(conn, "POST", "/api/sessions/9999/stop", PANEL_TOKEN)[0] == 404
    assert commands_for(conn, external) == [] and commands_for(conn, ended) == []
    status, out = call(conn, "POST", f"/api/sessions/{live}/stop", PANEL_TOKEN)
    assert status == 201
    [command] = commands_for(conn, live)
    assert str(command["id"]) == out["command_id"]
    assert (command["type"], command["args"]) == ("stop", {"session_id": live})


def test_resume_in_platform_converts_an_ended_external_row(conn):
    mid, _ = machine(conn)
    ext = add_session(conn, mid, origin="external", state="ended", model=None)
    latest = str(uuid.uuid4())
    conn.execute(
        "UPDATE sessions SET claude_session_id = %s, end_reason = 'exited', exit_status = 0, "
        "ended_at = now(), last_error = 'x', markers = '[{\"id\": 1}]' WHERE id = %s",
        (latest, ext),
    )
    conn.commit()
    path = f"/api/sessions/{ext}/resume"
    # An external row has no model of its own: the caller must name one.
    assert call(conn, "POST", path, PANEL_TOKEN, {"message": "go on"})[0] == 400
    assert call(conn, "POST", path, PANEL_TOKEN, {"model": "opus", "effort": "huge"})[0] == 400
    status, out = call(conn, "POST", path, PANEL_TOKEN, {
        "model": "sonnet", "effort": "max", "permission_mode": "auto", "message": "go on",
    })
    assert status == 201, out
    assert out["session_id"] == ext
    row = session_row(conn, ext)
    assert (row["origin"], row["tmux_name"], row["generation"]) == ("platform", f"cs-{ext}", 1)
    assert row["claude_pid"] is None and row["claude_pid_start"] is None
    assert (row["state"], row["prompted"], row["markers"]) == ("starting", True, [])
    for column in ("end_reason", "exit_status", "ended_at", "start_result_at", "last_error",
                   "needs_input_kind"):
        assert row[column] is None, column
    assert (row["model"], row["effort"], row["permission_mode"]) == ("sonnet", "max", "auto")
    [command] = commands_for(conn, ext)
    assert str(command["id"]) == out["command_id"]
    assert command["type"] == "resume"
    assert command["args"] == {
        "session_id": ext, "generation": 1, "cwd": "/Users/owner/work", "model": "sonnet",
        "effort": "max", "permission_mode": "auto", "message": "go on",
        "claude_session_id": latest,
    }


def test_resume_refuses_a_live_session(conn):
    mid, _ = machine(conn)
    for state in ("starting", "running", "needs_input", "idle"):
        sid = add_session(conn, mid, state=state)
        status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})
        assert (status, out) == (409, {"detail": "The session is still running"}), state
        assert commands_for(conn, sid) == []
    assert call(conn, "POST", "/api/sessions/9999/resume", PANEL_TOKEN, {})[0] == 404
    ended = add_session(conn, mid, state="ended")
    status, out = call(conn, "POST", f"/api/sessions/{ended}/resume", PANEL_TOKEN, {})
    assert status == 201
    [command] = commands_for(conn, ended)
    assert "message" not in command["args"] and "switch_to" not in command["args"]
    assert (command["args"]["model"], command["args"]["generation"]) == ("opus", 1)
    assert session_row(conn, ended)["prompted"] is False


def test_resume_records_the_transition_and_keeps_the_last_report(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET report = 'done it', report_status = 'done', "
                 "report_attachments = '[]' WHERE id = %s", (sid,))
    conn.commit()
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    row = session_row(conn, sid)
    assert (row["report"], row["report_status"], row["report_attachments"]) == (
        "done it", "done", [])
    assert [(e["type"], e["payload"]) for e in events_of(conn, sid)] == [
        ("core.resumed", {"generation": 1})]


def test_a_resume_after_a_start_that_never_ran_carries_the_first_prompt(conn):
    # the agent starts such a conversation fresh when no transcript was ever written
    mid, token = machine(conn)
    sid, _ = start(conn, mid, prompt="fix the build")
    commands.expire_stale(conn, http.utcnow() + timedelta(seconds=61))
    conn.commit()
    assert session_row(conn, sid)["end_reason"] == "start_failed"
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    resumed = commands_for(conn, sid)[-1]
    assert (resumed["type"], resumed["args"]["prompt"]) == ("resume", "fix the build")
    assert "message" not in resumed["args"]
    # claude works on that prompt from its start, as the agent's `prompted` says
    assert session_row(conn, sid)["prompted"] is True
    # a message wins: the prompt is not sent beside it
    claim(conn, mid)
    assert answer(conn, token, str(resumed["id"]), "failed", detail="x")[0] == 200
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN,
                {"message": "go on"})[0] == 201
    args = commands_for(conn, sid)[-1]["args"]
    assert args["message"] == "go on" and "prompt" not in args
    # a generation that reported its start has a conversation: no prompt
    other, other_token = machine(conn, "book")
    ran, ran_cid = start(conn, other, prompt="ship it")
    claim(conn, other)
    assert session_row(conn, ran)["state"] == "starting"
    answer(conn, other_token, ran_cid, data={"pane_pid": 5})
    assert session_row(conn, ran)["start_result_at"] is not None
    sessions.end_session(conn, ran, "exited", exit_status=0, now=http.utcnow())
    conn.commit()
    assert call(conn, "POST", f"/api/sessions/{ran}/resume", PANEL_TOKEN, {})[0] == 201
    assert "prompt" not in commands_for(conn, ran)[-1]["args"]


# --- registration ---------------------------------------------------------------------------


def test_register_local_creates_a_start_command_with_extra_args(conn):
    mid, token = machine(conn)
    extra = ["--model", "sonnet", "fix it"]
    status, out = call(conn, "POST", "/api/machine/sessions", token,
                       {"origin": "local", "cwd": "/Users/owner/w", "extra_args": extra})
    assert status == 201, out
    sid = out["session_id"]
    row = session_row(conn, sid)
    assert (row["origin"], row["state"], row["generation"]) == ("local", "starting", 0)
    assert row["created_by"] == f"machine:{mid}" and row["tmux_name"] == f"cs-{sid}"
    assert row["model"] is None and row["effort"] is None and row["permission_mode"] is None
    assert str(uuid.UUID(row["claude_session_id"])) == row["claude_session_id"]
    [command] = commands_for(conn, sid)
    assert command["type"] == "start" and command["requested_by"] == f"machine:{mid}"
    assert command["args"] == {
        "session_id": sid, "generation": 0, "origin": "local", "cwd": "/Users/owner/w",
        "claude_session_id": row["claude_session_id"], "extra_args": extra,
    }
    for bad in ({"origin": "local", "cwd": "/w", "extra_args": "fix"},
                {"origin": "local", "cwd": "/w", "extra_args": [1]},
                {"origin": "local", "cwd": ""}, {"origin": "platform", "cwd": "/w"},
                {"cwd": "/w"}):
        assert call(conn, "POST", "/api/machine/sessions", token, bad)[0] == 400, bad
    assert count(conn, "sessions") == 1


def test_register_external_is_idempotent_by_pid_and_start(conn):
    mid, token = machine(conn)
    claude_id = str(uuid.uuid4())
    reg = {
        "origin": "external", "cwd": "/Users/owner/w", "claude_pid": 4242,
        "claude_pid_start": "2026-11-20T09:00:00+00:00", "claude_session_id": claude_id,
        "transcript_path": "/Users/owner/.claude/projects/x/y.jsonl",
    }
    status, out = call(conn, "POST", "/api/machine/sessions", token, reg)
    assert status == 201, out
    first = out["session_id"]
    assert call(conn, "POST", "/api/machine/sessions", token, reg)[1] == {"session_id": first}
    other = call(conn, "POST", "/api/machine/sessions", token,
                 {**reg, "claude_pid_start": "2026-11-20T10:00:00+00:00"})[1]["session_id"]
    assert other != first
    row = session_row(conn, first)
    assert (row["origin"], row["state"], row["claude_session_id"]) == (
        "external", "running", claude_id)
    assert row["tmux_name"] is None and row["created_by"] == f"machine:{mid}"
    assert count(conn, "sessions") == 2 and count(conn, "machine_commands") == 0
    for over in ({"claude_pid": "4242"}, {"claude_pid": None}, {"claude_pid_start": "yesterday"},
                 {"claude_pid_start": "2026-11-20T09:00:00"}, {"claude_session_id": None},
                 {"cwd": 3}):
        assert call(conn, "POST", "/api/machine/sessions", token, {**reg, **over})[0] == 400, over
    status, out = call(conn, "GET", "/api/machine/external-sessions", token)
    assert status == 200
    assert http.to_json(out) == {"sessions": [
        {"session_id": first, "claude_pid": 4242, "claude_pid_start": "2026-11-20T09:00:00+00:00"},
        {"session_id": other, "claude_pid": 4242, "claude_pid_start": "2026-11-20T10:00:00+00:00"},
    ]}
    conn.execute("UPDATE sessions SET state = 'ended' WHERE id = %s", (first,))
    conn.commit()
    assert [s["session_id"] for s in call(
        conn, "GET", "/api/machine/external-sessions", token)[1]["sessions"]] == [other]


def test_session_routes_refuse_another_machine(conn):
    a, _ = machine(conn, "A")
    b, b_token = machine(conn, "B")
    a_live = add_session(conn, a)
    a_ext = add_session(conn, a, origin="external")
    status, out = call(conn, "POST", "/api/machine/sessions", b_token,
                       {"origin": "local", "cwd": "/w", "machine_id": a})
    assert status == 201
    assert session_row(conn, out["session_id"])["machine_id"] == b
    status, out = call(conn, "GET", "/api/machine/external-sessions", b_token)
    assert status == 200 and a_ext not in [s["session_id"] for s in out["sessions"]]
    before = (session_row(conn, a_live), events_of(conn, a_live))
    status, out = post_events(conn, b_token, item(a_live, "PermissionRequest", call_key="k",
                                                  tool_name="Bash"))
    assert (status, out) == (200, {"accepted": 0, "duplicates": 0, "rejected": 1})
    assert (session_row(conn, a_live), events_of(conn, a_live)) == before


# --- reads ----------------------------------------------------------------------------------


def test_silence_moves_nothing_and_offline_is_computed_at_read_time(conn):
    mid, token = machine(conn)
    now = http.utcnow()
    boot = now - timedelta(days=1)
    sid = add_session(conn, mid, start_result_at=now - timedelta(hours=3))
    conn.execute("UPDATE machines SET last_seen_at = %s, boot_time = %s WHERE id = %s",
                 (now - timedelta(hours=2), boot, mid))
    conn.commit()
    state = {}
    for tick in range(120):
        scheduler.run_tick(conn, now + timedelta(seconds=15 * tick), state, log=lambda _m: None)
        conn.commit()
    assert session_row(conn, sid)["state"] == "running"
    rows = notifications(conn)
    assert rows and {r["source"] for r in rows} == {"scheduler"}
    status, out = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)
    assert status == 200
    assert out["session"]["state"] == "running"
    assert out["session"]["display_state"] == "unknown - machine offline"
    assert out["session"]["online"] is False and out["answer"] == {"buttons": [], "reason": None}
    assert session_row(conn, sid)["state"] == "running"
    beat = {"agent_version": "0.1.0", "cswap_version": None, "pid": 1,
            "boot_time": boot.isoformat(), "roots": [], "sessions": None}
    assert call(conn, "POST", "/api/machine/heartbeat", token, beat)[0] == 200
    out = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)[1]
    assert out["session"]["display_state"] == "running" and out["session"]["online"] is True


def test_lists_filter_by_view_machine_state_and_origin(conn):
    a, _ = machine(conn, "Studio")
    b, _ = machine(conn, "Book")
    conn.execute("UPDATE machines SET accounts = %s WHERE id = %s",
                 ('{"active": 3, "accounts": [], "auto_running": false}', a))
    first = add_session(conn, a)
    gone = add_session(conn, a, state="ended")
    ext = add_session(conn, b, origin="external")
    asking = add_session(conn, a, state="needs_input", origin="local")
    base = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    for minutes, sid in enumerate((first, gone, ext, asking)):
        conn.execute("UPDATE sessions SET last_activity_at = %s WHERE id = %s",
                     (base + timedelta(minutes=minutes), sid))
    conn.commit()

    def ids(query=""):
        status, out = call(conn, "GET", f"/api/sessions{query}", PANEL_TOKEN)
        assert status == 200, out
        return [s["id"] for s in out["sessions"]]

    assert ids() == [asking, ext, first]
    assert ids("?view=active") == [asking, ext, first]
    assert ids("?view=ended") == [gone]
    assert ids("?view=all") == [asking, ext, gone, first]
    assert ids(f"?machine_id={b}") == [ext]
    assert ids("?state=needs_input") == [asking]
    assert ids("?origin=external") == [ext]
    assert ids(f"?view=all&machine_id={a}&origin=platform") == [gone, first]
    for bad in ("?view=old", "?machine_id=x", "?state=asleep", "?origin=cloud"):
        assert call(conn, "GET", f"/api/sessions{bad}", PANEL_TOKEN)[0] == 400, bad
    listed = call(conn, "GET", "/api/sessions", PANEL_TOKEN)[1]["sessions"]
    by_id = {s["id"]: s for s in listed}
    assert by_id[asking]["machine_name"] == "Studio" and by_id[asking]["account"] == 3
    assert by_id[ext]["account"] is None and by_id[ext]["online"] is True
    assert by_id[asking]["display_state"] == "needs_input"
    detail = call(conn, "GET", f"/api/sessions/{gone}", PANEL_TOKEN)[1]["session"]
    assert detail["display_state"] == "ended"


def test_the_list_carries_no_report_bodies_and_the_detail_does(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET report = %s, report_status = 'done', "
                 "report_attachments = '[{\"name\": \"a\"}]' WHERE id = %s", ("r" * 1000, sid))
    conn.commit()
    [listed] = call(conn, "GET", "/api/sessions?view=all", PANEL_TOKEN)[1]["sessions"]
    assert "report" not in listed and "report_attachments" not in listed
    assert listed["report_status"] == "done" and listed["markers"] == []
    detail = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)[1]["session"]
    assert detail["report"] == "r" * 1000 and detail["report_attachments"] == [{"name": "a"}]
    assert call(conn, "GET", "/api/sessions/9999", PANEL_TOKEN)[0] == 404
