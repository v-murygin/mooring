"""Fork: a new session continues a copy of another one's conversation, in its folder
and on its machine; and the detail's start prompt that a Duplicate prefills."""

from helpers import BOTH_AGENTS, CLAUDE_AGENTS, PANEL_TOKEN, call
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    commands_for,
    fresh_absences,
    machine,
    session_row,
    set_agents,
    start,
)


def current_agent(conn, mid: int, version: str = "0.4.0") -> None:
    conn.execute("UPDATE machines SET agent_version = %s WHERE id = %s", (version, mid))
    conn.commit()


def fork_body(mid: int, source: int, **over) -> dict:
    base = {"machine_id": mid, "fork_from": source, "model": "sonnet", "effort": "low",
            "permission_mode": "plan", "prompt": "try the other way"}
    base.update(over)
    return base


def fork(conn, mid: int, source: int, **over) -> tuple[int, dict]:
    return call(conn, "POST", "/api/sessions", PANEL_TOKEN, fork_body(mid, source, **over))


def test_fork_copies_source_cwd_and_machine(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid)
    src = add_session(conn, mid, state="ended")
    status, out = fork(conn, mid, src, cwd="/somewhere/else")
    assert status == 201, out
    new, old = session_row(conn, out["session_id"]), session_row(conn, src)
    assert new["cwd"] == old["cwd"] == "/Users/owner/work"
    assert new["machine_id"] == mid and new["forked_from"] == src
    assert new["agent_session_id"] != old["agent_session_id"]
    assert (new["model"], new["effort"], new["permission_mode"]) == ("sonnet", "low", "plan")
    [command] = commands_for(conn, out["session_id"])
    assert command["args"]["cwd"] == "/Users/owner/work"
    assert command["args"]["agent_session_id"] == new["agent_session_id"]
    # a live source forks too: the fork does not touch it
    live = add_session(conn, mid)
    assert fork(conn, mid, live)[0] == 201
    other, _ = machine(conn, "book")
    status, out = fork(conn, other, src)
    assert status == 400 and "another machine" in out["detail"]


def test_fork_start_args_carry_source_claude_id(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid)
    src = add_session(conn, mid, state="ended")
    status, out = fork(conn, mid, src)
    assert status == 201, out
    [command] = commands_for(conn, out["session_id"])
    assert command["type"] == "start"
    assert command["args"]["fork_from"] == session_row(conn, src)["agent_session_id"]
    assert command["args"]["prompt"] == "try the other way"
    assert "resume_from" not in command["args"] and "worktree" not in command["args"]


AT = "1B4E28BA-2FA1-41D2-883F-0016D3CCA427"


def test_fork_at_goes_to_the_start_args_as_the_lowercase_id_only(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid, "0.8.0")
    src = add_session(conn, mid, state="ended")
    status, out = fork(conn, mid, src, fork_at=AT)
    assert status == 201, out
    [command] = commands_for(conn, out["session_id"])
    assert command["args"]["fork_at"] == AT.lower()
    assert command["args"]["fork_from"] == session_row(conn, src)["agent_session_id"]
    assert command["args"]["agent_session_id"] == session_row(conn, out["session_id"])[
        "agent_session_id"]
    assert session_row(conn, out["session_id"])["forked_from"] == src


def test_fork_at_needs_the_agents_fork_at_capability(conn):
    mid, _ = machine(conn)
    set_agents(conn, mid, BOTH_AGENTS)
    current_agent(conn, mid, "0.8.0")
    src = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET agent = 'codex' WHERE id = %s", (src,))
    conn.commit()
    status, out = fork(conn, mid, src, model="gpt-5.5-codex", effort="low", permission_mode="ask",
                       fork_at=AT)
    assert (status, out["detail"]) == (
        400, "fork_at_unsupported: codex on studio cannot fork from a chosen message")
    assert commands_for(conn, src) == []
    # a whole fork of the same source still starts, and a Claude fork_at does too
    status, out = fork(conn, mid, src, model="gpt-5.5-codex", effort="low", permission_mode="ask")
    assert status == 201, out
    assert "fork_at" not in commands_for(conn, out["session_id"])[0]["args"]
    claude = add_session(conn, mid, state="ended")
    assert fork(conn, mid, claude, fork_at=AT)[0] == 201


def test_fork_at_must_be_a_uuid_and_needs_fork_from(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid, "0.8.0")
    src = add_session(conn, mid, state="ended")
    for bad in ("nope", "", 7, True, ["x"], {"uuid": AT}, AT + "0", "{" + AT + "}",
                AT.replace("-", ""), "urn:uuid:" + AT, " " + AT):
        status, out = fork(conn, mid, src, fork_at=bad)
        assert (status, out["detail"]) == (400, "fork_at must be a UUID"), bad
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, {
        "machine_id": mid, "cwd": "/r", "agent": "claude", "model": "opus", "effort": "high",
        "permission_mode": "auto", "fork_at": AT})
    assert (status, out["detail"]) == (400, "fork_at needs fork_from")
    assert commands_for(conn, src) == []
    # null reads as not given: a whole fork
    status, out = fork(conn, mid, src, fork_at=None)
    assert status == 201 and "fork_at" not in commands_for(conn, out["session_id"])[0]["args"]


def test_fork_title_default(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid)
    named = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET title = 'build' WHERE id = %s", (named,))
    conn.commit()
    plain = add_session(conn, mid, state="ended")
    titles = []
    for src, over in ((named, {}), (plain, {}), (named, {"title": "mine"})):
        status, out = fork(conn, mid, src, **over)
        assert status == 201, out
        titles.append(session_row(conn, out["session_id"])["title"])
    assert titles == ["build (fork)", f"cs-{plain} (fork)", "mine"]


def test_fork_refuses_without_conversation(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid)
    src = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET agent_session_id = NULL WHERE id = %s", (src,))
    conn.commit()
    status, out = fork(conn, mid, src)
    assert status == 409 and out["detail"] == "This session has no conversation to fork"


def test_fork_with_resume_from_is_400(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid)
    src = add_session(conn, mid, state="ended")
    status, out = fork(conn, mid, src, resume_from=session_row(conn, src)["agent_session_id"])
    assert status == 400 and "resume_from" in out["detail"]
    for bad in ("1", 1.5, True):
        assert fork(conn, mid, bad)[0] == 400, bad


def test_fork_unknown_source_404(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid)
    for missing in (9999, 0, -3, 2**40):
        assert fork(conn, mid, missing)[0] == 404, missing


def test_detail_has_start_prompt(conn):
    mid, _ = machine(conn)
    sid, _ = start(conn, mid)
    ext = add_session(conn, mid, origin="external")

    def detail(session_id):
        status, out = call(conn, "GET", f"/api/sessions/{session_id}", PANEL_TOKEN)
        assert status == 200, out
        return out["session"]

    assert detail(sid)["start_prompt"] == "fix the build"
    assert detail(ext)["start_prompt"] is None
    bare, _ = start(conn, mid, prompt=None)
    assert detail(bare)["start_prompt"] is None


def test_a_fork_keeps_the_agent_of_its_source(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid)
    set_agents(conn, mid, [*CLAUDE_AGENTS, {**CLAUDE_AGENTS[0], "agent": "codex"}])
    src = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET agent = 'codex' WHERE id = %s", (src,))
    conn.commit()
    # naming no agent takes the source's, not the default
    status, out = fork(conn, mid, src)
    assert status == 201, out
    assert session_row(conn, out["session_id"])["agent"] == "codex"
    [command] = commands_for(conn, out["session_id"])
    assert command["args"]["agent"] == "codex"
    # naming the same agent is fine, naming another is refused
    assert fork(conn, mid, src, agent="codex")[0] == 201
    status, out = fork(conn, mid, src, agent="claude")
    assert (status, out["detail"]) == (400, "A fork keeps its agent")
    assert fork(conn, mid, src, agent="nope")[0] == 400
