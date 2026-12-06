"""Continue on the Mac: the handoff route, the stop it sends after the turn, the `handed_off`
end and the command to copy."""

import uuid
from datetime import timedelta

from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call
from psycopg.types.json import Jsonb
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    answer,
    claim,
    commands_for,
    events_of,
    fresh_absences,
    item,
    machine,
    notifications,
    post_events,
    session_row,
)

from wm_core import handoff, http


def platform(conn, mid: int, *, state: str = "idle", continue_on_mac: bool = True,
             account: int | None = None) -> int:
    """A live platform session whose agent reported its capabilities."""
    sid = add_session(conn, mid, state=state)
    capabilities = {"chat": True, "resume": True, "continue_on_mac": continue_on_mac}
    conn.execute("UPDATE sessions SET capabilities = %s, account = %s WHERE id = %s",
                 (Jsonb(capabilities), account, sid))
    conn.commit()
    return sid


def ask(conn, sid: int, token: str = PANEL_TOKEN) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/handoff", token, {})


def stops(conn, sid: int) -> list[dict]:
    return [c for c in commands_for(conn, sid) if c["type"] == "stop"]


def detail(conn, sid: int) -> dict:
    status, out = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)
    assert status == 200, out
    return out["session"]


def turn_ended(sid: int, generation: int = 0) -> dict:
    return item(sid, "agent.turn_ended", generation=generation, turn_id="t1", status="completed")


def test_handoff_idle_sends_stop_with_ids(conn):
    mid, _ = machine(conn)
    sid = platform(conn, mid)
    row = session_row(conn, sid)
    status, out = ask(conn, sid)
    assert status == 200, out
    [stop] = stops(conn, sid)
    assert out == {"command_id": str(stop["id"])}
    assert stop["args"] == {"session_id": sid, "handoff": {
        "agent": "claude", "agent_session_id": row["agent_session_id"], "cwd": row["cwd"]}}
    assert stop["requested_by"] == "panel"
    assert ("core.handoff", {"generation": 0, "command_id": out["command_id"]}) in [
        (e["type"], e["payload"]) for e in events_of(conn, sid)]
    # a pinned session carries its account, so the Mac runs it on the same one
    pinned = platform(conn, mid, account=2)
    assert ask(conn, pinned)[0] == 200
    assert stops(conn, pinned)[0]["args"]["handoff"]["account"] == 2


def test_handoff_in_turn_waits_for_turn_end(conn):
    mid, token = machine(conn)
    for state in ("running", "needs_input"):
        sid = platform(conn, mid, state=state)
        status, out = ask(conn, sid, TELEGRAM_TOKEN)
        assert (status, out) == (200, {"pending": True}), state
        assert commands_for(conn, sid) == []
        assert ("core.handoff_requested", {"generation": 0, "requested_by": "telegram"}) in [
            (e["type"], e["payload"]) for e in events_of(conn, sid)]
        assert handoff.pending(conn, sid, 0) is True
        assert detail(conn, sid)["handoff_pending"] is True
        # another generation's turn end sends nothing
        post_events(conn, token, turn_ended(sid, generation=5))
        assert commands_for(conn, sid) == []
        post_events(conn, token, turn_ended(sid))
        [stop] = stops(conn, sid)
        assert "handoff" in stop["args"] and stop["requested_by"] == "telegram"
        assert handoff.pending(conn, sid, 0) is False
        assert detail(conn, sid)["handoff_pending"] is False
        post_events(conn, token, turn_ended(sid))
        assert len(stops(conn, sid)) == 1
        assert "core.handoff" in [e["type"] for e in events_of(conn, sid)]


def test_handoff_refusals(conn):
    mid, _ = machine(conn)
    external = add_session(conn, mid, origin="external", state="idle")
    ended = platform(conn, mid, state="ended")
    starting = platform(conn, mid, state="starting")
    for sid in (external, ended, starting):
        assert ask(conn, sid)[0] == 409, sid
        assert commands_for(conn, sid) == []
    assert ask(conn, ended)[1] == {"detail": "The session has already ended"}
    assert ask(conn, starting)[1] == {"detail": "The session is still starting"}
    no_continue = platform(conn, mid, continue_on_mac=False)
    assert ask(conn, no_continue)[0] == 400
    assert commands_for(conn, no_continue) == []
    pending = platform(conn, mid, state="running")
    assert ask(conn, pending)[0] == 200
    assert ask(conn, pending)[0] == 409
    sent = platform(conn, mid)
    assert ask(conn, sent)[0] == 200
    assert ask(conn, sent)[0] == 409
    assert len(stops(conn, sent)) == 1
    stopping = platform(conn, mid)
    assert call(conn, "POST", f"/api/sessions/{stopping}/stop", PANEL_TOKEN)[0] == 201
    assert ask(conn, stopping)[0] == 409
    assert ask(conn, 999999)[0] == 404


def test_handoff_refused_while_the_agent_never_started(conn):
    mid, _ = machine(conn)
    sid = platform(conn, mid, state="needs_input")
    conn.execute("UPDATE sessions SET needs_input_kind = 'startup' WHERE id = %s", (sid,))
    conn.commit()
    assert ask(conn, sid) == (
        409, {"detail": "The agent has not started in this session - stop it instead"})
    assert commands_for(conn, sid) == []
    assert "core.handoff_requested" not in [e["type"] for e in events_of(conn, sid)]


def test_machine_handoff_route(conn):
    mid, token = machine(conn)
    other_mid, other_token = machine(conn, "book")
    sid = platform(conn, mid)
    running = platform(conn, mid, state="running")
    path = f"/api/machine/sessions/{sid}/handoff"
    assert call(conn, "POST", path, PANEL_TOKEN, {})[0] == 403
    assert call(conn, "POST", path, other_token, {}) == (404, {"detail": "not found"})
    assert commands_for(conn, sid) == []
    status, out = call(conn, "POST", path, token, {})
    assert status == 200
    [stop] = stops(conn, sid)
    assert out == {"command_id": str(stop["id"])}
    assert stop["requested_by"] == f"machine:{mid}"
    assert call(conn, "POST", f"/api/machine/sessions/{running}/handoff", token, {}) == (
        200, {"pending": True})
    assert call(conn, "POST", path, token, {})[0] == 409
    assert other_mid != mid


def test_machine_progress_route(conn):
    mid, token = machine(conn)

    def progress(sid):
        status, out = call(conn, "GET", f"/api/machine/sessions/{sid}/handoff", token)
        assert status == 200, out
        return out

    sid = platform(conn, mid, state="running")
    assert progress(sid) == {"state": "running", "end_reason": None,
                             "handoff_pending": False, "stopping": False}
    assert ask(conn, sid)[0] == 200
    assert progress(sid)["handoff_pending"] is True
    post_events(conn, token, turn_ended(sid))
    assert progress(sid)["stopping"] is True
    [stop] = stops(conn, sid)
    claim(conn, mid)
    # a stop that gave up: nothing is stopping any more, the session stays
    assert answer(conn, token, str(stop["id"]), "failed", detail="still running")[0] == 200
    assert progress(sid) == {"state": session_row(conn, sid)["state"], "end_reason": None,
                             "handoff_pending": False, "stopping": False}
    assert ask(conn, sid)[0] == 200
    claim(conn, mid)
    post_events(conn, token, item(sid, "wm.ended", exit_status=0, pane_dead=True))
    assert progress(sid) == {"state": "ended", "end_reason": "handed_off",
                             "handoff_pending": False, "stopping": False}


def test_handoff_end_reason(conn):
    mid, token = machine(conn)
    for exit_status in (0, 1):
        sid = platform(conn, mid)
        assert ask(conn, sid)[0] == 200
        claim(conn, mid)
        post_events(conn, token, item(sid, "wm.ended", exit_status=exit_status, pane_dead=True))
        row = session_row(conn, sid)
        assert (row["state"], row["end_reason"]) == ("ended", "handed_off"), exit_status
        assert detail(conn, sid)["continue_command"] == (
            f"claude --resume {row['agent_session_id']}")
    assert notifications(conn) == []
    plain = platform(conn, mid)
    assert call(conn, "POST", f"/api/sessions/{plain}/stop", PANEL_TOKEN)[0] == 201
    claim(conn, mid)
    post_events(conn, token, item(plain, "wm.ended", exit_status=1, pane_dead=True))
    assert session_row(conn, plain)["end_reason"] == "stopped"
    assert detail(conn, plain)["continue_command"] is None


def beat(conn, token: str, boot, sessions: list | None = None) -> None:
    body = {"agent_version": "0.1.0", "cswap_version": None, "pid": 1,
            "boot_time": boot.isoformat(), "roots": [], "sessions": sessions}
    assert call(conn, "POST", "/api/machine/heartbeat", token, body)[0] == 200


def test_a_handoff_stop_that_found_no_pane_ends_handed_off(conn):
    # the agent wrote the record at once: the absence end must read handed_off, not vanished
    mid, token = machine(conn)
    sid = platform(conn, mid)
    assert ask(conn, sid)[0] == 200
    [stop] = stops(conn, sid)
    claim(conn, mid)
    assert answer(conn, token, str(stop["id"]), detail="not running")[0] == 200
    boot = http.utcnow() - timedelta(days=1)
    beat(conn, token, boot, [])
    beat(conn, token, boot, [])
    assert session_row(conn, sid)["end_reason"] == "handed_off"
    assert notifications(conn) == []
    # without a handoff the same absence reads vanished
    plain = platform(conn, mid)
    beat(conn, token, boot, [])
    beat(conn, token, boot, [])
    assert session_row(conn, plain)["end_reason"] == "vanished"


def test_a_handoff_stop_before_a_reboot_ends_handed_off(conn):
    mid, token = machine(conn)
    sid = platform(conn, mid)
    assert ask(conn, sid)[0] == 200
    [stop] = stops(conn, sid)
    claim(conn, mid)
    assert answer(conn, token, str(stop["id"]), detail="not running")[0] == 200
    plain = platform(conn, mid)
    beat(conn, token, http.utcnow())
    assert session_row(conn, sid)["end_reason"] == "handed_off"
    assert session_row(conn, plain)["end_reason"] == "rebooted"
    [notice] = notifications(conn)
    assert notice["kind"] == "restarted" and "1 session ended" in notice["text"]


def test_stop_cancels_pending_handoff(conn):
    mid, token = machine(conn)
    sid = platform(conn, mid, state="running")
    assert ask(conn, sid) == (200, {"pending": True})
    assert call(conn, "POST", f"/api/sessions/{sid}/stop", PANEL_TOKEN)[0] == 201
    assert handoff.pending(conn, sid, 0) is False
    post_events(conn, token, turn_ended(sid))
    [stop] = stops(conn, sid)
    assert "handoff" not in stop["args"]
    claim(conn, mid)
    post_events(conn, token, item(sid, "wm.ended", exit_status=0, pane_dead=True))
    assert session_row(conn, sid)["end_reason"] == "stopped"


def test_a_stop_pending_when_the_session_ends_is_never_handed_out(conn):
    mid, token = machine(conn)
    sid = platform(conn, mid)
    assert ask(conn, sid)[0] == 200
    post_events(conn, token, item(sid, "wm.ended", exit_status=1, pane_dead=True))
    assert session_row(conn, sid)["state"] == "ended"
    [stop] = stops(conn, sid)
    assert (stop["status"], stop["detail"]) == ("expired", "the session ended")
    assert claim(conn, mid) is None
    assert not [n for n in notifications(conn) if n["kind"] == "command_not_done"]


def test_detail_stopping(conn):
    mid, token = machine(conn)
    fresh = platform(conn, mid)
    assert detail(conn, fresh)["stopping"] is False
    # an idle handoff sends its stop at once: no pending handoff, but stopping
    idle = platform(conn, mid)
    assert ask(conn, idle)[0] == 200
    assert (detail(conn, idle)["stopping"], detail(conn, idle)["handoff_pending"]) == (
        True, False)
    plain = platform(conn, mid)
    assert call(conn, "POST", f"/api/sessions/{plain}/stop", PANEL_TOKEN)[0] == 201
    assert detail(conn, plain)["stopping"] is True
    claim(conn, mid)
    post_events(conn, token, item(plain, "wm.ended", exit_status=0, pane_dead=True))
    assert session_row(conn, plain)["state"] == "ended"
    assert detail(conn, plain)["stopping"] is False


def test_continue_command():
    claude_id = str(uuid.uuid4())
    row = {"state": "ended", "end_reason": "handed_off", "agent": "claude",
           "agent_session_id": claude_id, "account": None}
    assert handoff.continue_command(row) == f"claude --resume {claude_id}"
    assert handoff.continue_command({**row, "account": 2}) == (
        f"cswap run 2 --share-history -- claude --resume {claude_id}")
    for over in ({"end_reason": "stopped"}, {"end_reason": "exited"},
                 {"state": "idle", "end_reason": None}, {"agent_session_id": "x; rm -rf /"},
                 {"agent_session_id": None}):
        assert handoff.continue_command({**row, **over}) is None, over
    for account in ("2", True, 0, 2.0, 2**31):
        assert handoff.continue_command({**row, "account": account}) is None, account


def test_continue_on_mac_needs_the_capability(conn):
    mid, _ = machine(conn)
    # `resume` alone is not enough: the capability is that the CLI reopens a conversation by id
    sid = add_session(conn, mid, state="idle")
    conn.execute("UPDATE sessions SET capabilities = %s WHERE id = %s",
                 (Jsonb({"resume": True}), sid))
    conn.commit()
    status, out = ask(conn, sid)
    assert status == 400 and out["detail"].startswith("cannot_continue_on_mac")
    assert stops(conn, sid) == []
    off = platform(conn, mid, continue_on_mac=False)
    assert ask(conn, off)[0] == 400
    # a Codex session that reports the capability is handed over with its own agent
    codex = platform(conn, mid)
    conn.execute("UPDATE sessions SET agent = 'codex', agent_session_id = 'thr_1' WHERE id = %s",
                 (codex,))
    conn.commit()
    assert ask(conn, codex)[0] == 200
    [stop] = stops(conn, codex)
    assert stop["args"]["handoff"] == {
        "agent": "codex", "agent_session_id": "thr_1", "cwd": session_row(conn, codex)["cwd"]}


def test_codex_continue_command():
    row = {"state": "ended", "end_reason": "handed_off", "agent": "codex",
           "agent_session_id": "019a3f-thread_1", "account": None}
    assert handoff.continue_command(row) == "codex resume 019a3f-thread_1"
    # the first home is account 1, with or without the pin
    assert handoff.continue_command({**row, "account": 1}) == "codex resume 019a3f-thread_1"
    # another home needs its CODEX_HOME: a command to copy holds ids only
    assert handoff.continue_command({**row, "account": 2}) is None
    for over in ({"end_reason": "stopped"}, {"state": "idle", "end_reason": None},
                 {"agent_session_id": "x; rm -rf /"}, {"agent_session_id": "-x"},
                 {"agent_session_id": "a b"}, {"agent_session_id": "a" * 129},
                 {"agent_session_id": ""}, {"agent_session_id": None}, {"agent_session_id": 7},
                 {"account": "1"}, {"account": 0}, {"account": True}):
        assert handoff.continue_command({**row, **over}) is None, over
    # no other agent has a command here
    assert handoff.continue_command({**row, "agent": "hermes"}) is None
    assert handoff.continue_command({**row, "agent": None}) is None
