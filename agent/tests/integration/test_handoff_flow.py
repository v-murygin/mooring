"""End to end: one conversation moves between the panel and the Mac and stays one row. Continue
on the Mac ends a platform session as `handed_off`, the agent keeps the handoff record, `mooring
continue` (with a fake `execvpe`) gets the resume argv, and the next hand-started run attaches to
the row. Continue in panel stops an idle hand-started `claude` by SIGINT and resumes it headless
on the same row."""
import signal
import threading
import time
import uuid

from tests.integration.conftest import sql
from tests.integration.test_agent_flow import (
    agent_types,
    external_row,
    session_of,
    start_session,
    wait_for,
    wait_state,
)
from wm_agent import handoff

RESUME = {"model": "opus", "effort": "high", "permission_mode": "auto"}


class Exec:
    """A fake `os.execvpe` and `os.chdir`: records the call and returns."""

    def __init__(self):
        self.calls: list[tuple[str, list[str], dict]] = []
        self.folders: list[str] = []

    def execvpe(self, file: str, argv: list[str], env: dict) -> None:
        self.calls.append((file, list(argv), dict(env)))

    def chdir(self, path: str) -> None:
        self.folders.append(path)


def events_of(sid: int, kind: str) -> list[dict]:
    return sql("SELECT payload FROM session_events WHERE session_id = %s AND type = %s "
               "ORDER BY id", [sid, kind])


def assert_resume_exec(exec_: Exec, agent_session_id: str, work) -> None:
    [(file, argv, env)] = exec_.calls
    assert (file, argv) == ("claude", ["claude", "--resume", agent_session_id])
    assert not [name for name in env if name.startswith("WM_")]
    assert exec_.folders == [str(work)]


def test_continue_on_mac_then_attach(core_server, owner, paired, real_tmux, agent, work,
                                     scenario, spawn_claude):
    scenario([{"prompt": True}, {"init": True}, {"result": "success"}])
    agent()
    sid = start_session(owner, paired, work)
    session = wait_state(owner, sid, "idle")
    assert session["capabilities"]["resume"] is True
    agent_session_id, generation = session["agent_session_id"], session["generation"]

    assert "command_id" in owner.post(f"/api/sessions/{sid}/handoff")
    session = wait_state(owner, sid, "ended")
    assert session["end_reason"] == "handed_off"
    assert session["continue_command"] == f"claude --resume {agent_session_id}"
    record = wait_for(lambda: handoff.read(sid), 20, "the handoff record")
    assert (record.agent_session_id, record.cwd, record.account) == \
        (agent_session_id, str(work), None)

    exec_ = Exec()
    assert handoff.continue_main([str(sid)], execvpe=exec_.execvpe, chdir=exec_.chdir) == 0
    assert_resume_exec(exec_, agent_session_id, work)

    # the conversation opened by hand: its first hook attaches it to the row
    steps = scenario([{"hook": "SessionStart", "payload": {"source": "resume"}}], name="hand")
    proc = spawn_claude(steps, agent_session_id)

    def attached():
        row = session_of(owner, sid)["session"]
        return row if row["state"] != "ended" and row["agent_pid"] == proc.pid else None

    row = wait_for(attached, 20, "the attach")
    assert (row["generation"], row["origin"]) == (generation + 1, "external")
    assert row["end_reason"] is None
    assert events_of(sid, "core.attached") == [{"payload": {"generation": generation + 1}}]
    wait_for(lambda: handoff.read(sid) is None and not list(handoff.folder().glob(f"{sid}*")),
             20, "the record removed after the attach")
    rows = owner.get("/api/sessions?view=all")["sessions"]
    assert [r["id"] for r in rows if r["agent_session_id"] == agent_session_id] == [sid]


def test_mooring_continue_hands_over_a_running_session(core_server, owner, paired, real_tmux,
                                                      agent, work, scenario):
    gate = work / "gate-turn"
    scenario([{"prompt": True}, {"init": True}, {"wait_for": str(gate)},
              {"result": "success"}])
    agent()
    sid = start_session(owner, paired, work)
    wait_state(owner, sid, "running")
    wait_for(lambda: "agent.turn_started" in agent_types(sid), 20, "the turn")
    agent_session_id = session_of(owner, sid)["session"]["agent_session_id"]

    exec_ = Exec()
    deadline = time.monotonic() + 60
    outcome: list[int] = []

    def sleep(seconds: float) -> None:
        assert time.monotonic() < deadline, "mooring continue waited 60 s"
        time.sleep(seconds)

    def run() -> None:
        outcome.append(handoff.continue_main([str(sid)], execvpe=exec_.execvpe,
                                             chdir=exec_.chdir, sleep=sleep))

    thread = threading.Thread(target=run, name="it-continue", daemon=True)
    thread.start()
    wait_for(lambda: events_of(sid, "core.handoff_requested"), 20, "the handoff asked of core")
    session = session_of(owner, sid)["session"]
    assert session["state"] == "running" and session["handoff_pending"] is True
    assert exec_.calls == []

    gate.touch()
    session = wait_state(owner, sid, "ended", timeout=30)
    assert session["end_reason"] == "handed_off"
    thread.join(30)
    assert not thread.is_alive() and outcome == [0]
    assert_resume_exec(exec_, agent_session_id, work)
    stops = sql("SELECT args FROM machine_commands WHERE session_id = %s AND type = 'stop'",
                [sid])
    assert [s["args"]["handoff"]["agent_session_id"] for s in stops] == [agent_session_id]


def test_continue_in_panel_stops_and_resumes(core_server, owner, paired, real_tmux, agent, work,
                                             scenario, spawn_claude):
    scenario([])  # the headless run takes no prompt: it only answers the control requests
    agent()
    steps = scenario([{"hook": "SessionStart", "payload": {"source": "startup"}}], name="hand")
    agent_session_id = str(uuid.uuid4())
    proc = spawn_claude(steps, agent_session_id)
    sid = external_row(owner, proc.pid)
    session = wait_state(owner, sid, "idle")
    generation = session["generation"]
    assert (session["origin"], session["agent_session_id"]) == ("external", agent_session_id)

    owner.post(f"/api/sessions/{sid}/resume", RESUME)
    assert proc.wait(timeout=30) == -signal.SIGINT          # the first signal was enough
    [resume] = sql("SELECT args FROM machine_commands WHERE session_id = %s AND type = 'resume'",
                   [sid])
    assert resume["args"]["stop_external"]["agent_pid"] == proc.pid

    session = wait_state(owner, sid, "idle", timeout=30)
    assert (session["id"], session["generation"], session["origin"]) == \
        (sid, generation + 1, "platform")
    assert session["pane_pid"] and session["agent_session_id"] == agent_session_id
    # the stopped process's pid-gone end carries the old generation and changes nothing
    wait_for(lambda: [e for e in events_of(sid, "wm.ended")
                      if e["payload"].get("generation") == generation], 20,
             "the old generation's end")
    session = session_of(owner, sid)["session"]
    assert (session["state"], session["generation"]) == ("idle", generation + 1)
