"""Session rows and their routes: create, stop, resume, register, the lists and read-time offline.

The helpers above the tests are shared by the other session test files (`test_starting`,
`test_reconcile`, `test_events`), which import them from here.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from helpers import (
    BOTH_AGENTS,
    CLAUDE_AGENTS,
    CODEX_ENTRY,
    PANEL_TOKEN,
    account,
    call,
    make_machine,
)
from psycopg.types.json import Jsonb

from wm_core import commands, http, scheduler, sessions

START_KEYS = {
    "session_id", "generation", "origin", "cwd", "agent", "model", "effort", "permission_mode",
    "prompt", "title", "agent_session_id",
}
_DEFAULT = object()
CLAUDE_ENTRY = CLAUDE_AGENTS[0]


@pytest.fixture(autouse=True)
def fresh_absences():
    """The two-absences counter is process memory; ids restart with every fresh schema."""
    sessions._absences.clear()
    yield
    sessions._absences.clear()


def body(machine_id: int, **over) -> dict:
    base = {
        "machine_id": machine_id, "cwd": "/Users/owner/work", "agent": "claude", "model": "opus",
        "effort": "high", "permission_mode": "auto_edit", "prompt": "fix the build",
        "title": "build",
    }
    base.update(over)
    return base


def machine(conn, name: str = "studio", *, accounts: list | None = None) -> tuple[int, str]:
    """An active machine that beat just now, with the heartbeat's `accounts` when given."""
    mid, token = make_machine(conn, name, accounts=accounts)
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s", (http.utcnow(), mid))
    conn.commit()
    return mid, token


def add_session(
    conn, mid: int, *, state: str = "running", origin: str = "platform", generation: int = 0,
    prompted: bool = True, start_result_at=_DEFAULT, agent_pid: int | None = None,
    agent_pid_start: datetime | None = None, model: str | None = "opus",
) -> int:
    """A session row written directly, for tests whose subject is not the create route."""
    if start_result_at is _DEFAULT:
        start_result_at = None if state == "starting" else http.utcnow() - timedelta(minutes=1)
    if origin == "external" and agent_pid is None:
        agent_pid = 40000 + int(uuid.uuid4().int % 20000)
        agent_pid_start = http.utcnow() - timedelta(minutes=5)
    row = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, model, effort, permission_mode, "
        "agent_session_id, agent_pid, agent_pid_start, generation, state, prompted, "
        "start_result_at, created_by, last_activity_at) "
        "VALUES (%s, %s, '/Users/owner/work', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'test', %s) "
        "RETURNING id",
        (
            mid, origin, model, "high" if model else None, "auto" if model else None,
            str(uuid.uuid4()), agent_pid, agent_pid_start, generation, state, prompted,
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


def item(session_id, type_: str, *, generation=0, agent_session_id=None, **fields) -> dict:
    return {
        "event_id": str(uuid.uuid4()), "session_id": session_id, "generation": generation,
        "type": type_, "at": http.utcnow().isoformat(), "agent_session_id": agent_session_id,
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
    mid, _ = machine(conn, accounts=[account("claude", 2, active=True)])
    sid, cid = start(conn, mid, account=2)
    row = session_row(conn, sid)
    assert (row["state"], row["generation"], row["origin"]) == ("starting", 0, "platform")
    assert str(uuid.UUID(row["agent_session_id"])) == row["agent_session_id"]
    assert row["tmux_name"] == f"cs-{sid}"
    assert row["prompted"] is True and row["created_by"] == "panel"
    assert row["last_activity_at"] is not None and row["start_result_at"] is None
    [command] = commands_for(conn, sid)
    assert str(command["id"]) == cid and command["type"] == "start"
    assert command["requested_by"] == "panel" and command["machine_id"] == mid
    args = command["args"]
    assert set(args) == START_KEYS | {"account"}
    assert args == {
        "session_id": sid, "generation": 0, "origin": "platform", "cwd": "/Users/owner/work",
        "agent": "claude", "model": "opus", "effort": "high", "permission_mode": "auto_edit",
        "prompt": "fix the build", "title": "build", "agent_session_id": row["agent_session_id"],
        "account": 2,
    }

    def refuse(*args, **kwargs):
        raise RuntimeError("the queue is down")

    monkeypatch.setattr(commands, "insert", refuse)
    status, _ = call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(mid))
    assert status == 500
    assert count(conn, "sessions") == 1


def test_create_validates_effort_mode_account_and_resume_from(conn):
    mid, _ = machine(conn)
    bad = [
        {"effort": "huge"}, {"effort": None}, {"permission_mode": "default"},
        {"permission_mode": "Plan"}, {"account": 0}, {"account": "2"}, {"account": True},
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
    for mode in ("ask", "auto_edit", "plan", "auto", "allowed_only", "full"):
        start(conn, mid, permission_mode=mode)
    assert count(conn, "sessions") == 11


def set_agents(conn, mid: int, agents) -> None:
    conn.execute("UPDATE machines SET agents = %s WHERE id = %s",
                 (None if agents is None else Jsonb(agents), mid))
    conn.commit()


def refused(conn, mid: int, **over) -> tuple[int, str]:
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(mid, **over))
    assert status != 201, out
    assert count(conn, "sessions") == 0 and count(conn, "machine_commands") == 0
    return status, out["detail"]


def test_create_refuses_model_the_mac_does_not_report(conn):
    mid, _ = machine(conn)
    status, detail = refused(conn, mid, model="gpt-5")
    assert status == 400 and detail.startswith("unknown_model")
    # the catalog's value, not a resolved id
    assert refused(conn, mid, model="claude-opus-5-5")[0] == 400
    # what the Mac reports is the whole list: a model it dropped is refused
    set_agents(conn, mid, [{**CLAUDE_ENTRY, "models": [CLAUDE_ENTRY["models"][1]]}])
    assert refused(conn, mid, model="opus")[1].startswith("unknown_model")
    start(conn, mid, model="sonnet")


def test_create_refuses_effort_the_model_lacks(conn):
    mid, _ = machine(conn)
    set_agents(conn, mid, [{**CLAUDE_ENTRY, "models": [
        {"value": "opus", "label": "Opus", "efforts": ["low", "high"]},
        {"value": "haiku", "label": "Haiku", "efforts": []}]}])
    status, detail = refused(conn, mid, model="opus", effort="max")
    assert status == 400 and detail.startswith("bad_effort")
    start(conn, mid, model="opus", effort="low")
    # a model with no efforts of its own takes any of Mooring's
    start(conn, mid, model="haiku", effort="xhigh")
    status, _ = call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                     body(mid, model="haiku", effort="huge"))
    assert status == 400


EFFORT_SHAPE_400 = "effort must be a short token (A-Z, a-z, 0-9, ., _, -; at most 32)"


def test_an_effort_is_checked_against_the_models_own_list(conn):
    mid, _ = machine(conn)
    set_agents(conn, mid, [{**CLAUDE_ENTRY, "models": [
        {"value": "opus", "label": "Opus", "efforts": ["minimal", "default"]},
        {"value": "haiku", "label": "Haiku", "efforts": []}]}])
    # an effort outside Mooring's levels that the model lists starts
    sid, _ = start(conn, mid, model="opus", effort="minimal")
    for model, effort in (("opus", "high"), ("haiku", "default")):
        status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                           body(mid, model=model, effort=effort))
        assert status == 400 and out["detail"].startswith("bad_effort"), (model, effort)
    for bad in ("two words", "x" * 33, "", 7, "a/b"):
        status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(mid, effort=bad))
        assert (status, out["detail"]) == (400, EFFORT_SHAPE_400), bad
    # resume takes the model's own effort too, and refuses the rest the same way
    conn.execute("UPDATE sessions SET state = 'ended' WHERE id = %s", (sid,))
    conn.commit()
    path = f"/api/sessions/{sid}/resume"
    status, out = call(conn, "POST", path, PANEL_TOKEN, {"effort": "low"})
    assert status == 400 and out["detail"].startswith("bad_effort")
    assert call(conn, "POST", path, PANEL_TOKEN, {"effort": "two words"}) == (
        400, {"detail": EFFORT_SHAPE_400})
    status, out = call(conn, "POST", path, PANEL_TOKEN, {"effort": "default"})
    assert status == 201, out
    assert session_row(conn, sid)["effort"] == "default"


def test_create_without_agents_is_409(conn):
    mid, _ = make_machine(conn, "silent", agents=None)
    status, detail = refused(conn, mid)
    assert status == 409 and detail.startswith("agent_not_reported")
    set_agents(conn, mid, [])
    assert refused(conn, mid)[0] == 409
    # Claude is reported, Codex is not
    set_agents(conn, mid, [CLAUDE_ENTRY])
    assert refused(conn, mid, agent="codex")[1].startswith("agent_not_reported")
    start(conn, mid)


def test_create_with_account_passes_it_in_args(conn):
    mid, _ = machine(conn, accounts=[account("claude", 2, active=True)])
    sid, _ = start(conn, mid, account=2)
    assert commands_for(conn, sid)[0]["args"]["account"] == 2
    sid, _ = start(conn, mid, account=None)
    assert "account" not in commands_for(conn, sid)[0]["args"]
    sid, _ = start(conn, mid)
    assert "account" not in commands_for(conn, sid)[0]["args"]


def test_switch_to_is_refused(conn):
    mid, _ = machine(conn)
    status, detail = refused(conn, mid, switch_to=2)
    assert status == 400 and "switch_to" in detail
    assert refused(conn, mid, switch_to=None)[0] == 400
    ended = add_session(conn, mid, state="ended")
    status, out = call(conn, "POST", f"/api/sessions/{ended}/resume", PANEL_TOKEN,
                       {"switch_to": 2})
    assert status == 400 and "switch_to" in out["detail"]
    assert commands_for(conn, ended) == []


def test_start_result_account_is_stored(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    assert session_row(conn, sid)["account"] is None
    claim(conn, mid)
    assert answer(conn, token, cid, data={"pane_pid": 7, "account": 2})[0] == 200
    assert session_row(conn, sid)["account"] == 2
    # not an account number: ignored
    for bad in (0, "2", True, 2**31, None):
        other, other_cid = start(conn, mid)
        claim(conn, mid)
        assert answer(conn, token, other_cid, data={"pane_pid": 7, "account": bad})[0] == 200
        assert session_row(conn, other)["account"] is None, bad


def test_resume_with_account_writes_it_at_once(conn):
    mid, _ = machine(conn, accounts=[account("claude", 3, active=True)])
    sid = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET account = 1 WHERE id = %s", (sid,))
    conn.commit()
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {"account": 3})
    assert status == 201, out
    assert session_row(conn, sid)["account"] == 3
    assert commands_for(conn, sid)[-1]["args"]["account"] == 3
    for bad in (0, "2", True):
        conn.execute("UPDATE sessions SET state = 'ended' WHERE id = %s", (sid,))
        conn.commit()
        assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN,
                    {"account": bad})[0] == 400


def test_resume_without_account_keeps_the_pin(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET account = 2 WHERE id = %s", (sid,))
    conn.commit()
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    command = commands_for(conn, sid)[-1]
    assert command["args"]["account"] == 2
    assert session_row(conn, sid)["account"] == 2
    claim(conn, mid)
    assert answer(conn, token, str(command["id"]), data={"pane_pid": 7, "account": 2})[0] == 200
    assert session_row(conn, sid)["account"] == 2


def test_resume_with_explicit_null_unpins(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET account = 2 WHERE id = %s", (sid,))
    conn.commit()
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN,
                       {"account": None})
    assert status == 201, out
    command = commands_for(conn, sid)[-1]
    assert "account" not in command["args"]
    claim(conn, mid)
    assert answer(conn, token, str(command["id"]), data={"pane_pid": 7, "account": None})[0] == 200
    assert session_row(conn, sid)["account"] is None


def test_an_unpinned_resume_of_an_unpinned_session_carries_no_account(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    assert "account" not in commands_for(conn, sid)[-1]["args"]
    assert session_row(conn, sid)["account"] is None


def test_a_start_or_resume_result_without_account_clears_the_row(conn):
    mid, token = machine(conn)
    sid, cid = start(conn, mid)
    conn.execute("UPDATE sessions SET account = 2 WHERE id = %s", (sid,))
    conn.commit()
    claim(conn, mid)
    assert answer(conn, token, cid, data={"pane_pid": 7, "account": None})[0] == 200
    assert session_row(conn, sid)["account"] is None
    # a resume the agent ran on the active account: the row follows it
    ended = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET account = 3 WHERE id = %s", (ended,))
    conn.commit()
    assert call(conn, "POST", f"/api/sessions/{ended}/resume", PANEL_TOKEN, {})[0] == 201
    command = commands_for(conn, ended)[-1]
    claim(conn, mid)
    assert answer(conn, token, str(command["id"]), data={"pane_pid": 8})[0] == 200
    assert session_row(conn, ended)["account"] is None


def test_resume_falls_back_to_the_default_model_when_the_stored_one_is_unknown(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET model = 'claude-mystery-9' WHERE id = %s", (sid,))
    conn.commit()
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})
    assert status == 201, out
    assert commands_for(conn, sid)[-1]["args"]["model"] == "opus"
    assert session_row(conn, sid)["model"] == "opus"
    # a model named in the body is still checked strictly
    conn.execute("UPDATE sessions SET state = 'ended', model = 'claude-mystery-9' "
                 "WHERE id = %s", (sid,))
    conn.commit()
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN,
                       {"model": "claude-mystery-9"})
    assert status == 400 and out["detail"].startswith("unknown_model")


def test_resume_checks_model_and_effort_against_the_report(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    path = f"/api/sessions/{sid}/resume"
    status, out = call(conn, "POST", path, PANEL_TOKEN, {"model": "gpt-5"})
    assert status == 400 and out["detail"].startswith("unknown_model")
    set_agents(conn, mid, [{**CLAUDE_ENTRY, "models": [
        {"value": "opus", "label": "Opus", "efforts": ["low"]}]}])
    status, out = call(conn, "POST", path, PANEL_TOKEN, {"effort": "max"})
    assert status == 400 and out["detail"].startswith("bad_effort")
    # the stored effort is checked too
    status, out = call(conn, "POST", path, PANEL_TOKEN, {})
    assert status == 400 and out["detail"].startswith("bad_effort")
    set_agents(conn, mid, None)
    status, out = call(conn, "POST", path, PANEL_TOKEN, {})
    assert status == 409 and out["detail"].startswith("agent_not_reported")
    assert commands_for(conn, sid) == []
    assert session_row(conn, sid)["state"] == "ended"


def test_session_json_account_is_the_sessions_own(conn):
    mid, _ = machine(conn)
    conn.execute("UPDATE machines SET accounts = %s WHERE id = %s",
                 ('{"active": 3, "accounts": [], "auto_running": false}', mid))
    mine = add_session(conn, mid)
    plain = add_session(conn, mid)
    conn.execute("UPDATE sessions SET account = 2 WHERE id = %s", (mine,))
    conn.commit()
    one = call(conn, "GET", f"/api/sessions/{mine}", PANEL_TOKEN)[1]["session"]
    two = call(conn, "GET", f"/api/sessions/{plain}", PANEL_TOKEN)[1]["session"]
    assert (one["account"], two["account"]) == (2, None)
    listed = {s["id"]: s["account"]
              for s in call(conn, "GET", "/api/sessions", PANEL_TOKEN)[1]["sessions"]}
    assert listed == {mine: 2, plain: None}


def test_create_takes_mooring_mode_names_and_agent_names_only(conn):
    mid, _ = machine(conn)
    for mode in ("manual", "acceptEdits", "dontAsk", "bypassPermissions", "default"):
        assert call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                    body(mid, permission_mode=mode))[0] == 400, mode
    for agent in ("Claude", "", None, 3, "1x", "a b", "a" * 33):
        assert call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                    body(mid, agent=agent))[0] == 400, agent
    # the agent is required: core names no agent of its own
    nameless = {k: v for k, v in body(mid).items() if k != "agent"}
    assert call(conn, "POST", "/api/sessions", PANEL_TOKEN, nameless)[0] == 400
    assert count(conn, "sessions") == 0
    sid, _ = start(conn, mid, permission_mode="full", agent="claude")
    assert session_row(conn, sid)["agent"] == "claude"
    [command] = commands_for(conn, sid)
    assert command["args"]["agent"] == "claude"


def codex_machine(conn, name: str = "studio") -> tuple[int, str]:
    """A Mac that reports Claude and Codex, with a Claude and two Codex accounts."""
    accounts = [account("claude", 1, active=True), account("codex", 1, active=True),
                account("codex", 2)]
    mid, token = machine(conn, name, accounts=accounts)
    set_agents(conn, mid, BOTH_AGENTS)
    return mid, token


def codex_body(mid: int, **over) -> dict:
    return body(mid, **{"agent": "codex", "model": "gpt-5.5-codex", "effort": "medium",
                        "permission_mode": "ask", **over})


def test_start_refuses_an_unreported_agent(conn):
    mid, _ = machine(conn)
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid))
    assert status == 409 and out["detail"].startswith("agent_not_reported")
    assert count(conn, "sessions") == 0 and count(conn, "machine_commands") == 0
    # a name of the right shape that no Mac reports is the same refusal: core has no list
    assert refused(conn, mid, agent="hermes")[0] == 409
    # reported, it starts
    set_agents(conn, mid, BOTH_AGENTS)
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid))
    assert status == 201, out
    assert session_row(conn, out["session_id"])["agent"] == "codex"
    # a resume of a session whose agent the Mac stopped reporting is refused too
    ended = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET agent = 'codex', model = 'gpt-5.5-codex', "
                 "effort = 'medium', permission_mode = 'ask' WHERE id = %s", (ended,))
    conn.commit()
    set_agents(conn, mid, CLAUDE_AGENTS)
    status, out = call(conn, "POST", f"/api/sessions/{ended}/resume", PANEL_TOKEN, {})
    assert status == 409 and out["detail"].startswith("agent_not_reported")


def test_start_refuses_a_mode_the_agent_lacks(conn):
    mid, _ = codex_machine(conn)
    for mode in ("plan", "auto"):
        status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                           codex_body(mid, permission_mode=mode))
        assert status == 400 and out["detail"].startswith("bad_mode"), mode
    assert count(conn, "sessions") == 0
    for mode in ("ask", "auto_edit", "allowed_only", "full"):
        status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                           codex_body(mid, permission_mode=mode))
        assert status == 201, (mode, out)
    # Claude keeps plan
    assert call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                body(mid, permission_mode="plan"))[0] == 201
    # a resume that asks for a mode the session's agent lacks is refused, the row untouched
    ended = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET agent = 'codex', model = 'gpt-5.5-codex', "
                 "effort = 'medium', permission_mode = 'ask' WHERE id = %s", (ended,))
    conn.commit()
    status, out = call(conn, "POST", f"/api/sessions/{ended}/resume", PANEL_TOKEN,
                       {"permission_mode": "plan"})
    assert status == 400 and out["detail"].startswith("bad_mode")
    assert session_row(conn, ended)["state"] == "ended"
    assert call(conn, "POST", f"/api/sessions/{ended}/resume", PANEL_TOKEN,
                {"permission_mode": "full"})[0] == 201


def test_codex_start_carries_no_agent_session_id(conn):
    mid, _ = codex_machine(conn)
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid))
    assert status == 201, out
    sid = out["session_id"]
    assert session_row(conn, sid)["agent_session_id"] is None
    [command] = commands_for(conn, sid)
    assert set(command["args"]) == START_KEYS - {"agent_session_id"}
    assert command["args"]["agent"] == "codex"
    # a resume names the conversation by `resume_from`; the id is the agent's own, not a UUID
    for bad in ("", "a b", "x;y", "a" * 129, 7, "../x", "-x", "--help"):
        assert call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                    codex_body(mid, resume_from=bad))[0] == 400, bad
    thread = "019a-thread_1.x:y"
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                       codex_body(mid, resume_from=thread))
    assert status == 201, out
    assert session_row(conn, out["session_id"])["agent_session_id"] == thread
    [command] = commands_for(conn, out["session_id"])
    assert command["args"]["resume_from"] == thread and "agent_session_id" not in command["args"]
    # Claude's stay UUIDs, and a UUID start still carries its own id
    assert call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                body(mid, resume_from=thread))[0] == 400
    sid, _ = start(conn, mid)
    assert "agent_session_id" in commands_for(conn, sid)[0]["args"]


def test_codex_resume_sends_the_id_it_has(conn):
    mid, _ = codex_machine(conn)
    _, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid))
    sid = out["session_id"]
    conn.execute("UPDATE sessions SET state = 'ended' WHERE id = %s", (sid,))
    conn.commit()
    # a Codex row that never named a conversation resumes without one
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    assert "agent_session_id" not in commands_for(conn, sid)[-1]["args"]
    conn.execute("UPDATE sessions SET state = 'ended', agent_session_id = 'thr_1' WHERE id = %s",
                 (sid,))
    conn.commit()
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    assert commands_for(conn, sid)[-1]["args"]["agent_session_id"] == "thr_1"


def test_identified_sets_agent_session_id(conn):
    mid, token = codex_machine(conn)
    _, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid))
    sid = out["session_id"]
    assert session_row(conn, sid)["agent_session_id"] is None
    identified = item(sid, "agent.identified", agent="codex", agent_session_id="thr_9",
                      model="gpt-5.5-codex", effort="medium", mode="ask",
                      capabilities=CODEX_ENTRY["capabilities"], agent_version="0.151.0")
    assert post_events(conn, token, identified) == (
        200, {"accepted": 1, "duplicates": 0, "rejected": 0})
    row = session_row(conn, sid)
    assert (row["agent"], row["agent_session_id"], row["state"]) == ("codex", "thr_9", "running")
    assert row["capabilities"]["continue_on_mac"] is True
    # an agent no Mac of core's knowledge reports is still an agent: only the name's shape counts
    other = item(sid, "agent.identified", agent="hermes", agent_session_id="thr_9")
    assert post_events(conn, token, other)[1]["accepted"] == 1
    assert session_row(conn, sid)["agent"] == "hermes"
    bad = item(sid, "agent.identified", agent="Hermes!", agent_session_id="h2")
    assert post_events(conn, token, bad)[1] == {"accepted": 0, "duplicates": 0, "rejected": 1}
    assert session_row(conn, sid)["agent_session_id"] == "thr_9"


def test_identified_fills_a_blank_agent_session_id(conn):
    mid, token = codex_machine(conn)
    _, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid))
    sid = out["session_id"]
    assert session_row(conn, sid)["agent_session_id"] is None
    first = item(sid, "agent.identified", agent="codex", agent_session_id="thr_1")
    assert post_events(conn, token, first)[1]["accepted"] == 1
    assert session_row(conn, sid)["agent_session_id"] == "thr_1"


def test_a_misshapen_agent_session_id_makes_the_event_unreadable(conn):
    mid, token = codex_machine(conn)
    _, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid))
    sid = out["session_id"]
    before = session_row(conn, sid)
    events_before = count(conn, "session_events")
    for bad in ("-x", "a b", "x" * 129):
        identified = item(sid, "agent.identified", agent="codex", agent_session_id=bad)
        assert post_events(conn, token, identified)[1] == {
            "accepted": 0, "duplicates": 0, "rejected": 1}
        turn = item(sid, "agent.turn_started", agent_session_id=bad, turn_id="t1")
        assert post_events(conn, token, turn)[1]["rejected"] == 1
    after = session_row(conn, sid)
    assert (after["agent_session_id"], after["state"]) == (None, before["state"])
    assert count(conn, "session_events") == events_before


def test_account_must_belong_to_the_agent(conn):
    mid, _ = codex_machine(conn)
    # Codex account 2 exists, Claude account 2 does not; account 1 exists for both
    for account_id in (1, 2):
        status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                           codex_body(mid, account=account_id))
        assert status == 201, (account_id, out)
        assert commands_for(conn, out["session_id"])[0]["args"]["account"] == account_id
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(mid, account=2))
    assert status == 400 and out["detail"].startswith("unknown_account")
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid, account=3))
    assert status == 400 and out["detail"].startswith("unknown_account")
    # null is the Mac's own pick, and needs no account list
    assert call(conn, "POST", "/api/sessions", PANEL_TOKEN, codex_body(mid, account=None))[0] == 201
    bare, _ = machine(conn, "bare")
    assert call(conn, "POST", "/api/sessions", PANEL_TOKEN, body(bare, account=1))[0] == 400
    # a resume checks an account named in its body against the session's agent
    ended = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET agent = 'codex', model = 'gpt-5.5-codex', "
                 "effort = 'medium', permission_mode = 'ask' WHERE id = %s", (ended,))
    conn.commit()
    path = f"/api/sessions/{ended}/resume"
    status, out = call(conn, "POST", path, PANEL_TOKEN, {"account": 3})
    assert status == 400 and out["detail"].startswith("unknown_account")
    assert session_row(conn, ended)["state"] == "ended"
    assert call(conn, "POST", path, PANEL_TOKEN, {"account": 2})[0] == 201
    assert session_row(conn, ended)["account"] == 2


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


def test_resume_from_is_the_agent_session_id_and_no_new_uuid_is_minted(conn):
    mid, _ = machine(conn)
    earlier = str(uuid.uuid4())
    sid, _ = start(conn, mid, resume_from=earlier, prompt=None)
    row = session_row(conn, sid)
    assert row["agent_session_id"] == earlier
    assert row["prompted"] is False
    [command] = commands_for(conn, sid)
    assert set(command["args"]) == START_KEYS | {"resume_from"}
    assert command["args"]["resume_from"] == earlier
    assert command["args"]["agent_session_id"] == earlier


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


def test_a_resume_keeps_the_agent_of_its_session(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET agent = 'codex' WHERE id = %s", (sid,))
    conn.commit()
    path = f"/api/sessions/{sid}/resume"
    status, out = call(conn, "POST", path, PANEL_TOKEN, {"agent": "claude"})
    assert (status, out["detail"]) == (400, "A session keeps its agent")
    assert session_row(conn, sid)["state"] == "ended"
    set_agents(conn, mid, [CLAUDE_ENTRY, {**CLAUDE_ENTRY, "agent": "codex"}])
    assert call(conn, "POST", path, PANEL_TOKEN, {"agent": "codex"})[0] == 201
    assert commands_for(conn, sid)[-1]["args"]["agent"] == "codex"


def test_resume_in_platform_converts_an_ended_external_row(conn):
    mid, _ = machine(conn)
    ext = add_session(conn, mid, origin="external", state="ended", model=None)
    latest = str(uuid.uuid4())
    conn.execute(
        "UPDATE sessions SET agent_session_id = %s, end_reason = 'exited', exit_status = 0, "
        "ended_at = now(), last_error = 'x', markers = '[{\"id\": 1}]' WHERE id = %s",
        (latest, ext),
    )
    conn.commit()
    path = f"/api/sessions/{ext}/resume"
    # An external row has no model of its own: the caller must name one.
    assert call(conn, "POST", path, PANEL_TOKEN, {"message": "go on"})[0] == 400
    assert call(conn, "POST", path, PANEL_TOKEN, {"model": "opus", "effort": "huge"})[0] == 400
    for over in ({"agent": "codex"}, {"permission_mode": "bypassPermissions"}):
        assert call(conn, "POST", path, PANEL_TOKEN,
                    {"model": "opus", "effort": "high", "permission_mode": "auto", **over})[0] == 400
    status, out = call(conn, "POST", path, PANEL_TOKEN, {
        "model": "sonnet", "effort": "max", "permission_mode": "auto", "message": "go on",
    })
    assert status == 201, out
    assert out["session_id"] == ext
    row = session_row(conn, ext)
    assert (row["origin"], row["tmux_name"], row["generation"]) == ("platform", f"cs-{ext}", 1)
    assert row["agent_pid"] is None and row["agent_pid_start"] is None
    assert (row["state"], row["prompted"], row["markers"]) == ("starting", True, [])
    for column in ("end_reason", "exit_status", "ended_at", "start_result_at", "last_error",
                   "needs_input_kind"):
        assert row[column] is None, column
    assert (row["model"], row["effort"], row["permission_mode"]) == ("sonnet", "max", "auto")
    [command] = commands_for(conn, ext)
    assert str(command["id"]) == out["command_id"]
    assert command["type"] == "resume"
    assert command["args"] == {
        "session_id": ext, "generation": 1, "cwd": "/Users/owner/work", "agent": "claude",
        "model": "sonnet", "effort": "max", "permission_mode": "auto", "message": "go on",
        "agent_session_id": latest,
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
    assert "message" not in command["args"] and "account" not in command["args"]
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


def test_register_refuses_the_local_origin_and_any_but_external(conn):
    _, token = machine(conn)
    for bad in ({"origin": "local", "cwd": "/Users/owner/w", "extra_args": ["fix"]},
                {"origin": "platform", "cwd": "/w"}, {"cwd": "/w"}):
        assert call(conn, "POST", "/api/machine/sessions", token, bad)[0] == 400, bad
    assert count(conn, "sessions") == 0 and count(conn, "machine_commands") == 0


def test_register_external_is_idempotent_by_pid_and_start(conn):
    mid, token = machine(conn)
    claude_id = str(uuid.uuid4())
    reg = {
        "origin": "external", "cwd": "/Users/owner/w", "agent_pid": 4242,
        "agent_pid_start": "2026-11-20T09:00:00+00:00", "agent_session_id": claude_id,
        "transcript_path": "/Users/owner/.claude/projects/x/y.jsonl",
    }
    status, out = call(conn, "POST", "/api/machine/sessions", token, reg)
    assert status == 201, out
    first = out["session_id"]
    assert out == {"session_id": first, "generation": 0, "attached": False}
    assert call(conn, "POST", "/api/machine/sessions", token, reg)[1] == out
    other = call(conn, "POST", "/api/machine/sessions", token,
                 {**reg, "agent_pid_start": "2026-11-20T10:00:00+00:00"})[1]["session_id"]
    assert other != first
    row = session_row(conn, first)
    assert (row["origin"], row["state"], row["agent_session_id"]) == (
        "external", "running", claude_id)
    assert row["tmux_name"] is None and row["created_by"] == f"machine:{mid}"
    assert count(conn, "sessions") == 2 and count(conn, "machine_commands") == 0
    for over in ({"agent_pid": "4242"}, {"agent_pid": None}, {"agent_pid_start": "yesterday"},
                 {"agent_pid_start": "2026-11-20T09:00:00"}, {"agent_session_id": None},
                 {"cwd": 3}):
        assert call(conn, "POST", "/api/machine/sessions", token, {**reg, **over})[0] == 400, over
    status, out = call(conn, "GET", "/api/machine/external-sessions", token)
    assert status == 200
    assert http.to_json(out) == {"sessions": [
        {"session_id": first, "generation": 0, "agent_pid": 4242,
         "agent_pid_start": "2026-11-20T09:00:00+00:00"},
        {"session_id": other, "generation": 0, "agent_pid": 4242,
         "agent_pid_start": "2026-11-20T10:00:00+00:00"},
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
                       {"origin": "external", "cwd": "/w", "machine_id": a, "agent_pid": 77,
                        "agent_pid_start": "2026-11-20T09:00:00+00:00",
                        "agent_session_id": str(uuid.uuid4())})
    assert status == 201
    assert session_row(conn, out["session_id"])["machine_id"] == b
    status, out = call(conn, "GET", "/api/machine/external-sessions", b_token)
    assert status == 200 and a_ext not in [s["session_id"] for s in out["sessions"]]
    before = (session_row(conn, a_live), events_of(conn, a_live))
    status, out = post_events(conn, b_token, item(a_live, "PermissionRequest", call_key="k",
                                                  tool_name="Bash"))
    assert (status, out) == (200, {"accepted": 0, "duplicates": 0, "rejected": 1})
    assert (session_row(conn, a_live), events_of(conn, a_live)) == before


def handed_off(conn, mid: int, *, generation: int = 2) -> tuple[int, str]:
    """An ended platform row that Continue on the Mac handed over: `(id, agent_session_id)`."""
    sid = add_session(conn, mid, state="ended", generation=generation)
    claude_id = str(uuid.uuid4())
    conn.execute(
        "UPDATE sessions SET agent_session_id = %s, end_reason = 'handed_off', exit_status = 0, "
        "ended_at = now(), archived_at = now(), pane_pid = 5, prompted = true, "
        "last_error = 'x', markers = %s WHERE id = %s",
        (claude_id, Jsonb([{"id": 1, "kind": "notify"}]), sid),
    )
    conn.commit()
    return sid, claude_id


def registration(claude_id: str, *, pid: int = 5151) -> dict:
    return {
        "origin": "external", "cwd": "/Users/owner/other", "agent_pid": pid,
        "agent_pid_start": "2026-11-20T09:00:00+00:00", "agent_session_id": claude_id,
    }


def test_register_attaches_to_handed_off_row(conn):
    mid, token = machine(conn)
    sid, claude_id = handed_off(conn, mid)
    status, out = call(conn, "POST", "/api/machine/sessions", token, registration(claude_id))
    assert (status, out) == (201, {"session_id": sid, "generation": 3, "attached": True})
    row = session_row(conn, sid)
    assert (row["origin"], row["state"], row["generation"]) == ("external", "running", 3)
    assert (row["agent_pid"], row["agent_pid_start"].isoformat(), row["cwd"]) == (
        5151, "2026-11-20T09:00:00+00:00", "/Users/owner/other")
    for column in ("end_reason", "exit_status", "ended_at", "archived_at", "tmux_name",
                   "pane_pid", "needs_input_kind", "last_error"):
        assert row[column] is None, column
    assert (row["markers"], row["prompted"], row["agent_session_id"]) == ([], False, claude_id)
    assert ("core.attached", {"generation": 3}) in [
        (e["type"], e["payload"]) for e in events_of(conn, sid)]
    assert count(conn, "sessions") == 1


def test_register_does_not_attach_other_rows(conn):
    mid, token = machine(conn)
    other, _ = machine(conn, "book")
    elsewhere, elsewhere_id = handed_off(conn, other)
    stopped, stopped_id = handed_off(conn, mid)
    conn.execute("UPDATE sessions SET end_reason = 'stopped' WHERE id = %s", (stopped,))
    conn.commit()
    live = add_session(conn, mid, state="idle")
    live_id = session_row(conn, live)["agent_session_id"]
    cases = ((elsewhere, elsewhere_id), (stopped, stopped_id), (live, live_id))
    for pid, (kept, claude_id) in enumerate(cases, start=600):
        status, out = call(conn, "POST", "/api/machine/sessions", token,
                           registration(claude_id, pid=pid))
        assert status == 201
        assert out["session_id"] != kept
        assert (out["generation"], out["attached"]) == (0, False)
        assert session_row(conn, kept)["origin"] == "platform"
    assert count(conn, "sessions") == 6


def test_register_twice_after_attach_is_idempotent(conn):
    mid, token = machine(conn)
    sid, claude_id = handed_off(conn, mid)
    first = call(conn, "POST", "/api/machine/sessions", token, registration(claude_id))
    second = call(conn, "POST", "/api/machine/sessions", token, registration(claude_id))
    assert first == second == (201, {"session_id": sid, "generation": 3, "attached": True})
    assert count(conn, "sessions") == 1
    assert [e["type"] for e in events_of(conn, sid)].count("core.attached") == 1


def resume_external(conn, sid: int) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN,
                {"model": "opus", "effort": "high", "permission_mode": "auto"})


def test_resume_live_external_idle_carries_stop_external(conn):
    mid, _ = machine(conn)
    started = http.utcnow() - timedelta(minutes=5)
    ext = add_session(conn, mid, origin="external", state="idle", model=None, agent_pid=4321,
                      agent_pid_start=started)
    status, out = resume_external(conn, ext)
    assert status == 201, out
    [command] = commands_for(conn, ext)
    assert command["args"]["stop_external"] == {
        "agent_pid": 4321, "agent_pid_start": started.isoformat()}
    row = session_row(conn, ext)
    assert (row["origin"], row["state"], row["generation"]) == ("platform", "starting", 1)
    assert row["agent_pid"] is None and row["agent_pid_start"] is None
    # an ended external row has no process to stop
    ended = add_session(conn, mid, origin="external", state="ended", model=None)
    assert resume_external(conn, ended)[0] == 201
    assert "stop_external" not in commands_for(conn, ended)[0]["args"]


def test_resume_live_external_in_turn_refused(conn):
    mid, _ = machine(conn)
    for state in ("running", "needs_input"):
        ext = add_session(conn, mid, origin="external", state=state, model=None)
        assert resume_external(conn, ext) == (
            409, {"detail": "It is in a turn on studio - continue once it ends"}), state
        assert commands_for(conn, ext) == []
    # an open dialog settles the row as needs_input with its marker
    ext = add_session(conn, mid, origin="external", state="needs_input", model=None)
    conn.execute("UPDATE sessions SET markers = %s, needs_input_kind = 'permission' "
                 "WHERE id = %s", (Jsonb([{"id": 1, "kind": "permission"}]), ext))
    conn.commit()
    assert resume_external(conn, ext) == (
        409, {"detail": "A dialog is open in the terminal on studio"})
    assert commands_for(conn, ext) == []
    assert session_row(conn, ext)["generation"] == 0


def test_old_generation_events_ignored_after_continue_in_panel(conn):
    mid, token = machine(conn)
    ext = add_session(conn, mid, origin="external", state="idle", model=None)
    assert resume_external(conn, ext)[0] == 201
    post_events(conn, token, item(ext, "SessionEnd", reason="prompt_input_exit"),
                item(ext, "wm.ended", pid_gone=True))
    row = session_row(conn, ext)
    assert (row["state"], row["generation"], row["end_reason"]) == ("starting", 1, None)


def test_register_of_stopped_external_pid_after_continue_in_panel_makes_no_new_row(conn):
    mid, token = machine(conn)
    started = http.utcnow() - timedelta(minutes=5)
    ext = add_session(conn, mid, origin="external", state="idle", model=None, agent_pid=4321,
                      agent_pid_start=started)
    assert resume_external(conn, ext)[0] == 201
    reg = {"origin": "external", "cwd": "/Users/owner/work", "agent_pid": 4321,
           "agent_pid_start": started.isoformat(),
           "agent_session_id": session_row(conn, ext)["agent_session_id"]}
    status, out = call(conn, "POST", "/api/machine/sessions", token, reg)
    assert (status, out) == (201, {"session_id": ext, "generation": 0, "attached": False})
    assert count(conn, "sessions") == 1
    post_events(conn, token, item(ext, "SessionEnd", generation=0, reason="prompt_input_exit"))
    row = session_row(conn, ext)
    assert (row["origin"], row["state"], row["generation"]) == ("platform", "starting", 1)
    assert call(conn, "GET", "/api/machine/external-sessions", token)[1]["sessions"] == []


def continued_in_panel(conn, mid: int) -> tuple[int, datetime, dict]:
    """A live idle external row whose Continue in panel was just queued:
    `(id, the process's start, the resume command)`."""
    started = http.utcnow() - timedelta(minutes=5)
    ext = add_session(conn, mid, origin="external", state="idle", model=None, agent_pid=4321,
                      agent_pid_start=started)
    assert resume_external(conn, ext)[0] == 201
    [command] = commands_for(conn, ext)
    return ext, started, command


def assert_back_to_external(conn, ext: int, started: datetime, command: dict) -> None:
    row = session_row(conn, ext)
    assert (row["origin"], row["state"], row["generation"]) == ("external", "idle", 1)
    assert (row["agent_pid"], row["agent_pid_start"]) == (4321, started)
    for column in ("end_reason", "ended_at", "tmux_name", "pane_pid", "needs_input_kind",
                   "last_error"):
        assert row[column] is None, column
    assert (row["markers"], row["prompted"]) == ([], False)
    assert ("core.continue_failed", {"generation": 1, "command_id": str(command["id"])}) in [
        (e["type"], e["payload"]) for e in events_of(conn, ext)]
    assert "core.ended" not in [e["type"] for e in events_of(conn, ext)]
    [notice] = notifications(conn)
    assert notice["kind"] == "command_not_done"
    assert "Not continued in panel" in notice["title"]


@pytest.mark.parametrize("data", [{"external_stopped": False}, None, {"pane_pid": 5}])
def test_continue_in_panel_failed_without_stopping_leaves_external(conn, data):
    mid, token = machine(conn)
    ext, started, command = continued_in_panel(conn, mid)
    claim(conn, mid)
    assert answer(conn, token, str(command["id"]), "failed", detail="no", data=data)[0] == 200
    assert_back_to_external(conn, ext, started, command)


def test_continue_in_panel_expired_unclaimed_leaves_external(conn):
    mid, _ = machine(conn)
    ext, started, command = continued_in_panel(conn, mid)
    commands.expire_stale(conn, command["created_at"] + timedelta(seconds=61))
    conn.commit()
    assert commands_for(conn, ext)[0]["status"] == "expired"
    assert_back_to_external(conn, ext, started, command)


def beat_listing(conn, token: str, listed: list[dict]) -> None:
    beat = {"agent_version": "0.1.0", "cswap_version": None, "pid": 1,
            "boot_time": (http.utcnow() - timedelta(days=1)).isoformat(), "roots": [],
            "sessions": listed}
    assert call(conn, "POST", "/api/machine/heartbeat", token, beat)[0] == 200


def time_out_resume(conn, ext: int) -> None:
    claimed_at = commands_for(conn, ext)[0]["claimed_at"]
    commands.expire_stale(conn, claimed_at + timedelta(seconds=91))
    conn.commit()
    assert commands_for(conn, ext)[0]["status"] == "failed"


def test_continue_in_panel_unanswered_waits_for_the_heartbeats(conn):
    # a core outage past the timeout: the resume may have run, so the timeout decides nothing
    mid, token = machine(conn)
    ext, started, command = continued_in_panel(conn, mid)
    claim(conn, mid)
    time_out_resume(conn, ext)
    row = session_row(conn, ext)
    assert (row["origin"], row["state"], row["generation"]) == ("platform", "starting", 1)
    assert notifications(conn) == []
    # two beats without the pane: the process was not taken over
    beat_listing(conn, token, [])
    assert session_row(conn, ext)["origin"] == "platform"
    beat_listing(conn, token, [])
    assert_back_to_external(conn, ext, started, command)
    beat_listing(conn, token, [])
    assert len(notifications(conn)) == 1


@pytest.mark.parametrize("early", [True, False])
def test_continue_in_panel_unanswered_whose_pane_a_heartbeat_listed_stays_platform(conn, early):
    # the resume ran: a heartbeat lists its pane at the new generation, before or after the
    # timeout
    mid, token = machine(conn)
    ext, _, _ = continued_in_panel(conn, mid)
    claim(conn, mid)
    listed = [{"session_id": ext, "generation": 1, "pane_dead": False}]
    if early:
        beat_listing(conn, token, listed)
    time_out_resume(conn, ext)
    if not early:
        beat_listing(conn, token, [])
        beat_listing(conn, token, listed)
    row = session_row(conn, ext)
    assert (row["origin"], row["state"], row["generation"]) == ("platform", "running", 1)
    assert row["agent_pid"] is None
    assert "core.continue_failed" not in [e["type"] for e in events_of(conn, ext)]
    assert notifications(conn) == []


def test_a_retry_after_a_continue_that_did_not_stop_the_process_is_taken(conn):
    mid, token = machine(conn)
    ext, _, command = continued_in_panel(conn, mid)
    claim(conn, mid)
    answer(conn, token, str(command["id"]), "failed", data={"external_stopped": False})
    status, out = resume_external(conn, ext)
    assert status == 201, out
    assert session_row(conn, ext)["generation"] == 2


def test_continue_in_panel_failed_after_stopping_ends_start_failed(conn):
    mid, token = machine(conn)
    ext, _, command = continued_in_panel(conn, mid)
    claim(conn, mid)
    answer(conn, token, str(command["id"]), "failed", detail="no",
           data={"external_stopped": True})
    row = session_row(conn, ext)
    assert (row["origin"], row["state"], row["end_reason"]) == (
        "platform", "ended", "start_failed")
    assert "core.continue_failed" not in [e["type"] for e in events_of(conn, ext)]


def test_register_after_failed_continue_answers_the_external_row(conn):
    mid, token = machine(conn)
    ext, started, command = continued_in_panel(conn, mid)
    claim(conn, mid)
    answer(conn, token, str(command["id"]), "failed", data={"external_stopped": False})
    reg = {"origin": "external", "cwd": "/Users/owner/work", "agent_pid": 4321,
           "agent_pid_start": started.isoformat(),
           "agent_session_id": session_row(conn, ext)["agent_session_id"]}
    status, out = call(conn, "POST", "/api/machine/sessions", token, reg)
    assert (status, out) == (201, {"session_id": ext, "generation": 1, "attached": False})
    assert count(conn, "sessions") == 1
    [listed] = call(conn, "GET", "/api/machine/external-sessions", token)[1]["sessions"]
    assert (listed["session_id"], listed["generation"]) == (ext, 1)


def test_continued_matches_only_a_resume_that_may_stop_the_process(conn):
    mid, token = machine(conn)
    ext, started, command = continued_in_panel(conn, mid)
    keys = {"mid": mid, "pid": 4321, "start": started}
    assert sessions._continued(conn, keys, http.utcnow())["session_id"] == ext  # pending
    claim(conn, mid)
    assert sessions._continued(conn, keys, http.utcnow())["session_id"] == ext  # claimed
    answer(conn, token, str(command["id"]), data={"pane_pid": 9})
    assert sessions._continued(conn, keys, http.utcnow())["session_id"] == ext  # just done
    # a resume done long ago stopped its process long ago: the scan ends at the window
    later = http.utcnow() + sessions.CONTINUED_WINDOW + timedelta(seconds=1)
    assert sessions._continued(conn, keys, later) is None
    for status in ("failed", "expired"):
        conn.execute("UPDATE machine_commands SET status = %s WHERE id = %s",
                     (status, command["id"]))
        conn.commit()
        assert sessions._continued(conn, keys, http.utcnow()) is None, status


def test_external_rows_carry_generation(conn):
    mid, token = machine(conn)
    ext = add_session(conn, mid, origin="external", generation=4)
    [listed] = call(conn, "GET", "/api/machine/external-sessions", token)[1]["sessions"]
    assert (listed["session_id"], listed["generation"]) == (ext, 4)


def test_runs_in_from_session_start(conn):
    mid, token = machine(conn)
    ext = add_session(conn, mid, origin="external", generation=1, state="idle")

    def runs_in():
        return call(conn, "GET", f"/api/sessions/{ext}", PANEL_TOKEN)[1]["session"]["runs_in"]

    assert runs_in() is None
    post_events(conn, token, item(ext, "SessionStart", generation=0, source="startup",
                                  runs_in="desktop"))
    assert runs_in() is None
    post_events(conn, token, item(ext, "SessionStart", generation=1, source="startup",
                                  runs_in="terminal"))
    assert runs_in() == "terminal"
    post_events(conn, token, item(ext, "SessionStart", generation=1, source="resume",
                                  runs_in="ide"))
    assert runs_in() == "ide"
    post_events(conn, token, item(ext, "SessionStart", generation=1, source="clear",
                                  runs_in="nonsense"))
    assert runs_in() is None
    out = call(conn, "GET", f"/api/sessions/{ext}", PANEL_TOKEN)[1]["session"]
    assert (out["handoff_pending"], out["continue_command"]) == (False, None)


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
    first = add_session(conn, a)
    gone = add_session(conn, a, state="ended")
    ext = add_session(conn, b, origin="external")
    asking = add_session(conn, a, state="needs_input", origin="platform")
    conn.execute("UPDATE sessions SET account = 3 WHERE id = %s", (asking,))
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
    assert ids(f"?view=all&machine_id={a}&origin=platform") == [asking, gone, first]
    for bad in ("?view=old", "?machine_id=x", "?state=asleep", "?origin=cloud",
                "?origin=local"):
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
