"""An agent the owner turned off on a Mac (`enabled: false` in its heartbeat entry): no new
session of it, while its sessions resume; and `carry_from`, which continues another agent's
conversation in a new session."""

from datetime import timedelta

from helpers import CODEX_ENTRY, PANEL_TOKEN, call
from test_schedules import NOW, PATH, beat, create, runs, sbody, scheduled, tick
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    CLAUDE_ENTRY,
    add_session,
    body,
    fresh_absences,
    machine,
    refused,
    set_agents,
    start,
)

OFF = "agent_off: Codex is off on studio"
CODEX = {"agent": "codex", "model": "gpt-5.5-codex", "effort": "high",
         "permission_mode": "auto_edit"}


def codex_off(conn, mid: int, **extra) -> None:
    set_agents(conn, mid, [CLAUDE_ENTRY, {**CODEX_ENTRY, "enabled": False, **extra}])


def command_args(conn, command_id: int) -> dict:
    row = conn.execute("SELECT args FROM machine_commands WHERE id = %s",
                       (command_id,)).fetchone()
    conn.commit()
    return row["args"]


def test_a_new_session_of_an_off_agent_is_refused(conn):
    mid, _ = machine(conn)
    codex_off(conn, mid, label="Codex")
    assert refused(conn, mid, **CODEX) == (409, OFF)
    # the label of a custom agent names it; the name stands in without one
    codex_off(conn, mid)
    assert refused(conn, mid, **CODEX) == (409, "agent_off: codex is off on studio")
    # Claude stays on
    start(conn, mid)


def test_an_off_agent_s_session_resumes_and_its_duplicate_is_refused(conn):
    mid, _ = machine(conn)
    set_agents(conn, mid, [CLAUDE_ENTRY, CODEX_ENTRY])
    sid, _ = start(conn, mid, **CODEX)
    # Codex names its thread itself, in `agent.identified`
    conn.execute("UPDATE sessions SET state = 'ended', agent_session_id = '019a-thread' "
                 "WHERE id = %s", (sid,))
    conn.commit()
    codex_off(conn, mid, label="Codex")
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})
    assert status == 201, out
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN,
                       body(mid, fork_from=sid, **CODEX))
    assert (status, out["detail"]) == (409, OFF)


def test_a_schedule_of_an_off_agent(conn):
    mid, _ = machine(conn)
    set_agents(conn, mid, [CLAUDE_ENTRY, CODEX_ENTRY])
    sid = scheduled(conn, mid, **CODEX)
    codex_off(conn, mid, label="Codex")
    # a new schedule, or one moved to the off agent, is refused
    status, out = call(conn, "POST", PATH, PANEL_TOKEN, sbody(mid, **CODEX))
    assert (status, out["detail"]) == (409, OFF)
    claude = create(conn, mid)["id"]
    status, out = call(conn, "PATCH", f"{PATH}/{claude}", PANEL_TOKEN, CODEX)
    assert (status, out["detail"]) == (409, OFF)
    # an edit of anything else still saves, also of the model
    status, out = call(conn, "PATCH", f"{PATH}/{sid}", PANEL_TOKEN,
                       {"prompt": "run it all", "effort": "low"})
    assert status == 200, out
    # its run fails with the reason, and no session starts
    beat(conn, mid, NOW)
    tick(conn, NOW + timedelta(seconds=10))
    [run] = runs(conn, sid)
    assert (run["status"], run["reason"], run["session_id"]) == ("failed", OFF, None)


def test_carry_from_reaches_the_start_command(conn):
    mid, _ = machine(conn)
    set_agents(conn, mid, [CLAUDE_ENTRY, CODEX_ENTRY])
    carried = {"agent": "codex", "conversation": "019a-thread", "account": 2}
    _, command_id = start(conn, mid, carry_from=carried)
    args = command_args(conn, command_id)
    assert args["carry_from"] == carried and args["agent"] == "claude"
    assert "resume_from" not in args
    # the source agent may be off: that is why it is carried
    codex_off(conn, mid)
    _, command_id = start(conn, mid, carry_from={"agent": "codex", "conversation": "x"})
    assert command_args(conn, command_id)["carry_from"] == {
        "agent": "codex", "conversation": "x", "account": None}


def test_carry_from_refusals(conn):
    mid, _ = machine(conn)
    shape = "carry_from must be an object of agent, conversation, account"
    for value, detail in (
        ("codex", shape),
        ({"agent": "codex", "conversation": "x", "extra": 1}, shape),
        ({"agent": "claude", "conversation": "x"}, "carry_from names the new session's own agent"),
        ({"agent": "codex", "conversation": "bad id!"},
         "carry_from.conversation must be a conversation id"),
        ({"agent": "Codex", "conversation": "x"},
         "agent must be an agent name (a-z, 0-9, -, from a letter)"),
        ({"agent": "codex", "conversation": "x", "account": 0}, "account must be an integer >= 1"),
    ):
        assert refused(conn, mid, carry_from=value) == (400, detail), value
    both = "carry_from cannot be combined with resume_from or fork_from"
    carried = {"agent": "codex", "conversation": "x"}
    assert refused(conn, mid, carry_from=carried,
                   resume_from="6f1c1b8e-1f63-4f0e-9d63-0a8f8d0c2e11") == (400, both)
    assert refused(conn, mid, carry_from=carried, fork_from=1) == (400, both)


def test_the_heartbeat_carries_on_off_and_a_custom_agent_s_label(conn):
    from test_machines import BEAT, _paired, row

    machine_id, token = _paired(conn, "Agents")
    goose = {**CODEX_ENTRY, "agent": "goose", "custom": True, "label": "Goose", "enabled": False,
             "env": {"KEY": "secret"}}
    sent = [{**CLAUDE_ENTRY, "enabled": "yes"}, goose]
    assert call(conn, "POST", "/api/machine/heartbeat", token, {**BEAT, "agents": sent})[0] == 200
    claude, stored = row(conn, machine_id)["agents"]
    assert claude["enabled"] is True  # anything but false is on
    assert (stored["enabled"], stored["custom"], stored["label"]) == (False, True, "Goose")
    assert "env" not in stored
    for label in (None, "", "x" * 41):
        bad = [{**goose, "label": label}]
        status, out = call(conn, "POST", "/api/machine/heartbeat", token, {**BEAT, "agents": bad})
        assert (status, out["detail"]) == (
            400, "agents[].label must be text of at most 40 characters"), label
