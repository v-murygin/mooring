"""End to end with an ACP agent: the assembled agent against a real core, Postgres, the panel and
tmux, with the integration fake (`fake_acp.py`) as every `hermes` process: a session's
`hermes acp` behind its bridge, the catalog's probe and a history read's one-shot. Hermes is the
profile that runs shell commands without asking, so its heartbeat entry says
`gates_commands: false`."""
import json
import logging
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.integration import fake_acp as fake_acp_peer
from tests.integration.conftest import INTEGRATION_DIR, sql
from tests.integration.test_agent_flow import (
    ChatViewer,
    acked,
    agent_types,
    browser,
    session_of,
    wait_for,
    wait_state,
)
from tests.integration.test_handoff_flow import Exec
from wm_agent import assemble, handoff, paths
from wm_agent.config import AgentConfig

MODEL = "openrouter:openrouter/free"
OTHER_MODEL = "openrouter:anthropic/claude-sonnet-5-5"
HERMES = {"agent": "hermes", "model": MODEL, "effort": "medium", "permission_mode": "ask",
          "title": "acp-it"}
# An API key in the agent's environment, which no ACP process may see.
API_KEY = "it-fake-openai-key"


@dataclass(frozen=True)
class FakeAcp:
    log: Path
    scenario_file: Path
    home: Path

    def scenario(self, turns: dict[str, list[dict]]) -> None:
        self.scenario_file.write_text(json.dumps(turns))

    def lines(self) -> list[dict]:
        return [json.loads(raw) for raw in self.log.read_text().splitlines() if raw]

    def requests(self, method: str, pid: int | None = None) -> list[dict]:
        return [line for line in self.lines() if line["kind"] == "request"
                and line["method"] == method and (pid is None or line["pid"] == pid)]

    def session_process(self, pane_pid: int) -> dict:
        """The start line of the `hermes acp` whose parent, the bridge, is `pane_pid`."""
        return wait_for(lambda: next((line for line in self.lines()
                                      if line["kind"] == "start" and line["ppid"] == pane_pid),
                                     None), 20, f"the hermes under {pane_pid}")

    def decisions(self, pid: int) -> list[tuple[str, str | None]]:
        return [(line["outcome"], line["option"]) for line in self.lines()
                if line["kind"] == "decision" and line["pid"] == pid]


@pytest.fixture
def fake_acp(fake_claude, tmp_path, monkeypatch) -> FakeAcp:
    """`hermes` beside the fake claude, in place of the stand-in that is not installed."""
    target = fake_claude.path.parent / "hermes"
    target.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"sys.path.insert(0, {str(INTEGRATION_DIR.parents[1])!r})\n"
        "from tests.integration import fake_acp\n"
        "sys.exit(fake_acp.main())\n")
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    log = tmp_path / "fake-acp.jsonl"
    log.touch()
    scenario_file = tmp_path / "acp-scenario.json"
    scenario_file.write_text("{}")
    home = tmp_path / "hermes-sessions"
    monkeypatch.setenv(fake_acp_peer.LOG_ENV, str(log))
    monkeypatch.setenv(fake_acp_peer.SCENARIO_ENV, str(scenario_file))
    monkeypatch.setenv(fake_acp_peer.HOME_ENV, str(home))
    monkeypatch.setenv("OPENAI_API_KEY", API_KEY)
    return FakeAcp(log, scenario_file, home)


def machine(owner, machine_id: int) -> dict:
    return next(m for m in owner.get("/api/machines")["machines"] if m["id"] == machine_id)


def hermes_entry(owner, machine_id: int) -> dict | None:
    return next((a for a in machine(owner, machine_id)["agents"] or []
                 if a["agent"] == "hermes" and a.get("signed_in")), None)


@pytest.fixture
def acp_agent(panel, agent, owner, paired, work, fake_acp, monkeypatch):
    """The assembled agent with its channel on the test panel; returns once a heartbeat carried
    Hermes signed in."""

    def start():
        monkeypatch.setattr(assemble, "panel_ws_url", lambda server: panel.agent_url)
        handle = agent(AgentConfig(roots=(work,), forbidden_modes=()))
        wait_for(lambda: panel.call("GET", f"machines/{paired.machine_id}/history")[0] == 200,
                 20, "the agent socket on the relay")
        wait_for(lambda: hermes_entry(owner, paired.machine_id), 30,
                 "Hermes in a heartbeat")
        return handle

    return start


def start_hermes(owner, paired, work, **extra) -> int:
    body = {"machine_id": paired.machine_id, "cwd": str(work), **HERMES, **extra}
    return owner.post("/api/sessions", body)["session_id"]


def turn_ends(sid: int) -> list[dict]:
    return [r["payload"]["fields"] for r in sql(
        "SELECT payload FROM session_events WHERE session_id = %s AND type = 'agent.turn_ended' "
        "ORDER BY id", [sid])]


def turn_types(sid: int) -> list[str]:
    return [t for t in agent_types(sid) if t != "agent.usage"]


def answer_marker(owner, ws, sid: int, decision: str, ack: str) -> dict:
    session = wait_for(lambda: (s := session_of(owner, sid)["session"])["markers"] and s, 20,
                       "a marker")
    [marker] = session["markers"]
    answer = owner.post(f"/api/sessions/{sid}/answers",
                        {"marker_id": marker["id"], "generation": session["generation"],
                         "decision": decision})
    assert acked(ws, {"t": "decide", **answer}, ack)["ok"] is True
    return marker


# --- a start in auto_edit, an edit permission and the turn's end ------------------------------

def test_acp_start_permission_and_end(core_server, owner, panel, paired, acp_agent, work,
                                      fake_acp):
    notes = work / "notes.txt"
    fake_acp.scenario({"make notes": [{"edit": str(notes), "content": "hello\n"},
                                      {"say": "Made notes.txt."}]})
    acp_agent()
    hermes = hermes_entry(owner, paired.machine_id)
    assert hermes["version"] == fake_acp_peer.VERSION
    assert [m["value"] for m in hermes["models"]] == [
        MODEL, OTHER_MODEL, "openrouter:example/retired-model"]
    assert hermes["default_model"] == MODEL
    assert hermes["modes"] == ["ask", "auto_edit", "full"]
    capabilities = hermes["capabilities"]
    assert capabilities["gates_commands"] is False
    assert capabilities["questions"] is False and capabilities["usage_windows"] is False
    assert capabilities["resume"] is True and capabilities["fork"] is True
    assert capabilities["live_mode"] is True and capabilities["live_model"] is True
    assert capabilities["continue_on_mac"] is True

    sid = start_hermes(owner, paired, work, permission_mode="auto_edit", model=OTHER_MODEL,
                       effort="high", prompt="make notes")
    session = wait_state(owner, sid, "needs_input", kind="permission")
    process = fake_acp.session_process(session["pane_pid"])
    assert process["argv"] == ["acp"]
    assert process["api_keys"] == []
    [opened] = fake_acp.requests("session/new", process["pid"])
    assert opened["cwd"] == str(work)
    settings = [(r["configId"], r["value"])
                for r in fake_acp.requests("session/set_config_option", process["pid"])]
    assert settings == [("edit_approval_policy", "workspace_session"), ("model", OTHER_MODEL),
                        ("reasoning_effort", "high")]
    assert session["agent_session_id"]                       # the id Hermes picked
    assert (session["permission_mode"], session["model"]) == ("auto_edit", OTHER_MODEL)

    [marker] = session["markers"]
    tool_call_id, rpc_id = marker["request_id"].split("/")
    assert tool_call_id.startswith("tc-") and rpc_id == "0"
    assert set(marker["options"]) == {"allow", "deny"}
    ws = browser(panel, sid)
    try:
        answer_marker(owner, ws, sid, "allow", "d1")
    finally:
        ws.close()
    wait_state(owner, sid, "idle")
    assert fake_acp.decisions(process["pid"]) == [("selected", "allow_once")]
    assert notes.read_text() == "hello\n"
    assert [e["status"] for e in turn_ends(sid)] == ["completed"]
    assert turn_types(sid) == ["agent.identified", "agent.turn_started", "agent.approval",
                               "agent.resolved", "agent.turn_ended"]

    owner.post(f"/api/sessions/{sid}/stop")
    assert wait_state(owner, sid, "ended")["end_reason"] == "stopped"
    wait_for(lambda: [line for line in fake_acp.lines() if line["kind"] == "eof"
                      and line["pid"] == process["pid"]], 20, "Hermes's input closed")


# --- an interrupt while a request is open ------------------------------------------------------

def test_acp_cancel(core_server, owner, panel, paired, acp_agent, work, fake_acp):
    fake_acp.scenario({"edit then wait": [{"edit": str(work / "never.txt"), "content": "x\n"},
                                          {"say": "Not reached."}]})
    acp_agent()
    sid = start_hermes(owner, paired, work, prompt="edit then wait")
    session = wait_state(owner, sid, "needs_input", kind="permission")
    assert len(session["markers"]) == 1
    process = fake_acp.session_process(session["pane_pid"])
    ws = browser(panel, sid)
    try:
        assert acked(ws, {"t": "interrupt"}, "i1")["ok"] is True
        session = wait_state(owner, sid, "idle")
    finally:
        ws.close()
    assert session["markers"] == []
    assert [e["status"] for e in turn_ends(sid)] == ["interrupted"]
    resolved = [r["payload"]["fields"] for r in sql(
        "SELECT payload FROM session_events WHERE session_id = %s AND type = 'agent.resolved'",
        [sid])]
    assert [r["decision"] for r in resolved] == ["cancelled"]
    assert fake_acp.requests("session/cancel", process["pid"])
    assert fake_acp.decisions(process["pid"]) == [("cancelled", None)]
    assert not (work / "never.txt").exists()


# --- resume through session/load, and the chat replayed ---------------------------------------

FIRST = "ACP-FIRST-41c9 hello"
FIRST_REPLY = "ACP-REPLY-41c9 hi there"
SECOND = "ACP-SECOND-41c9 again"
SECOND_REPLY = "ACP-AGAIN-41c9 still here"


def test_acp_resume_and_chat_replay(core_server, owner, panel, paired, acp_agent, work,
                                    fake_acp):
    fake_acp.scenario({FIRST: [{"say": FIRST_REPLY}], SECOND: [{"say": SECOND_REPLY}]})
    acp_agent()
    sid = start_hermes(owner, paired, work, permission_mode="full", prompt=FIRST)
    session = wait_state(owner, sid, "idle")
    agent_session_id = session["agent_session_id"]
    owner.post(f"/api/sessions/{sid}/stop")
    wait_state(owner, sid, "ended")

    owner.post(f"/api/sessions/{sid}/resume", {"message": SECOND})
    session = wait_state(owner, sid, "idle", timeout=30)
    assert (session["generation"], session["agent_session_id"]) == (1, agent_session_id)
    process = fake_acp.session_process(session["pane_pid"])
    [loaded] = fake_acp.requests("session/load", process["pid"])
    assert (loaded["sessionId"], loaded["cwd"]) == (agent_session_id, str(work))
    assert fake_acp.requests("session/new", process["pid"]) == []
    # Hermes kept the session's policy: nothing to set again
    assert fake_acp.requests("session/set_config_option", process["pid"]) == []
    assert session["permission_mode"] == "full"

    texts = ((("user", FIRST), ("message", FIRST_REPLY), ("user", SECOND),
              ("message", SECOND_REPLY)))

    def whole(v):
        return all(v.text(kind, text) for kind, text in texts)

    running = ChatViewer(panel, sid)
    try:
        running.until(ChatViewer.replayed, "the replay from the live adapter")
        running.until(whole, "both turns, the first from the load")
    finally:
        running.close()

    owner.post(f"/api/sessions/{sid}/stop")
    wait_state(owner, sid, "ended")
    pids = {line["pid"] for line in fake_acp.lines() if line["kind"] == "start"}
    ended = ChatViewer(panel, sid)
    try:
        ended.until(ChatViewer.replayed, "the replay from a one-shot session/load")
        ended.until(whole, "both turns from the one-shot")
    finally:
        ended.close()
    reads = [line for line in fake_acp.requests("session/load") if line["pid"] not in pids]
    assert reads and {r["sessionId"] for r in reads} == {agent_session_id}


# --- Continue on the Mac -----------------------------------------------------------------------

def test_acp_handoff_to_mac(core_server, owner, paired, acp_agent, work, fake_acp):
    acp_agent()
    sid = start_hermes(owner, paired, work, prompt="hi")
    session = wait_state(owner, sid, "idle")
    assert session["capabilities"]["continue_on_mac"] is True
    agent_session_id = session["agent_session_id"]

    assert "command_id" in owner.post(f"/api/sessions/{sid}/handoff")
    session = wait_state(owner, sid, "ended")
    assert session["end_reason"] == "handed_off"
    record = wait_for(lambda: handoff.read(sid), 20, "the handoff record")
    assert (record.agent, record.agent_session_id) == ("hermes", agent_session_id)

    exec_ = Exec()
    assert handoff.continue_main([str(sid)], execvpe=exec_.execvpe, chdir=exec_.chdir) == 0
    [(file, argv, env)] = exec_.calls
    assert (file, argv) == ("hermes", ["hermes", "--resume", agent_session_id])
    assert "OPENAI_API_KEY" not in env
    assert not [name for name in env if name.startswith("WM_")]
    assert exec_.folders == [str(work)]


# --- no text leaves the Mac --------------------------------------------------------------------

SENTINEL = "ACP-SENTINEL-6d0e"


def test_acp_texts_absent_from_core_and_logs(core_server, owner, panel, paired, acp_agent, work,
                                             fake_acp, caplog):
    """An ACP turn's prompt from the panel, its edit's content and its replies reach no row of
    core, no file of the agent's state and no log of the agent, core or the panel. The start
    prompt is stored by core with the start command, so it carries no sentinel."""
    caplog.set_level(logging.DEBUG)
    prompt = f"{SENTINEL} prompt"
    fake_acp.scenario({prompt: [
        {"say": f"{SENTINEL} reply"},
        {"edit": str(work / "notes.txt"), "content": f"{SENTINEL} content\n"},
        {"say": f"{SENTINEL} after"}]})
    acp_agent()
    sid = start_hermes(owner, paired, work, prompt="hi")
    wait_state(owner, sid, "idle")
    ws = browser(panel, sid)
    try:
        assert acked(ws, {"t": "prompt", "text": prompt}, "p1")["ok"] is True
        wait_state(owner, sid, "needs_input", kind="permission")
        answer_marker(owner, ws, sid, "allow", "d1")
        wait_for(lambda: len(turn_ends(sid)) == 2, 20, "the second turn's end")
        wait_state(owner, sid, "idle")
    finally:
        ws.close()
    owner.post(f"/api/sessions/{sid}/stop")
    wait_state(owner, sid, "ended")

    for table in [r["tablename"] for r in sql(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]:
        rows = sql(f"SELECT row_to_json(t)::text AS row FROM {table} t")
        assert not [r for r in rows if SENTINEL in r["row"]], table
    for path in paths.state_dir().rglob("*"):
        if path.is_file() and not path.is_socket():
            assert SENTINEL not in path.read_text(errors="replace"), path
    for log in (core_server.log, panel.log):
        assert SENTINEL not in log.read_text(errors="replace"), log
    agent_records = [r for r in caplog.records if r.name.startswith("wm")]
    assert agent_records
    assert not [r.name for r in agent_records if SENTINEL in r.getMessage()]
    assert SENTINEL not in fake_acp.log.read_text()
    assert os.environ.get("OPENAI_API_KEY") == API_KEY       # the agent's own env kept it
