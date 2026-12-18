"""End to end with Codex: the assembled agent against a real core, Postgres, the panel and tmux,
with the integration fake `codex` (`fake_codex.py`) as every Codex process: a session's
`codex app-server` behind its bridge, the catalog's probe and the one-shots. Two Codex accounts
are two `CODEX_HOME` folders under the test's own folder."""
import json
import logging
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.integration import fake_codex as fake_codex_peer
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

MODEL = "gpt-5.6-luna"
OTHER_MODEL = fake_codex_peer.SECOND_MODEL
CODEX = {"agent": "codex", "model": MODEL, "effort": "medium", "permission_mode": "ask",
         "title": "codex-it"}
EMAILS = ("first@example.invalid", "second@example.invalid")
FIVE_HOUR = (10, 20)
CLAUDE_ACCOUNTS = {"activeAccountNumber": 1, "accounts": [
    {"number": 1, "email": "claude@example.invalid", "active": True,
     "usage": {"fiveHour": {"pct": 5, "resetsAt": None}}}]}
# An API key in the agent's environment, which no Codex process may see.
API_KEY = "it-fake-openai-key"


@dataclass(frozen=True)
class FakeCodex:
    log: Path
    scenario_file: Path
    homes: tuple[Path, ...]

    def scenario(self, turns: dict[str, list[dict]]) -> None:
        self.scenario_file.write_text(json.dumps(turns))

    def lines(self) -> list[dict]:
        return [json.loads(raw) for raw in self.log.read_text().splitlines() if raw]

    def requests(self, method: str, pid: int | None = None) -> list[dict]:
        return [line for line in self.lines() if line["kind"] == "request"
                and line["method"] == method and (pid is None or line["pid"] == pid)]

    def session_process(self, pane_pid: int) -> dict:
        """The start line of the app-server whose parent, the bridge, is `pane_pid`."""
        return wait_for(lambda: next((line for line in self.lines()
                                      if line["kind"] == "start" and line["ppid"] == pane_pid),
                                     None), 20, f"the codex under {pane_pid}")

    def decisions(self, pid: int) -> list[str]:
        return [line["decision"] for line in self.lines()
                if line["kind"] == "decision" and line["pid"] == pid]


@pytest.fixture
def fake_codex(fake_claude, tmp_path, monkeypatch) -> FakeCodex:
    """`codex` beside the fake claude, in place of the stand-in that is not installed, and two
    signed-in homes."""
    target = fake_claude.path.parent / "codex"
    target.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"sys.path.insert(0, {str(INTEGRATION_DIR.parents[1])!r})\n"
        "from tests.integration import fake_codex\n"
        "sys.exit(fake_codex.main())\n")
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    homes = []
    for number, (email, pct) in enumerate(zip(EMAILS, FIVE_HOUR, strict=True), start=1):
        home = tmp_path / f"codex-{number}"
        home.mkdir()
        (home / fake_codex_peer.ACCOUNT_FILE).write_text(
            json.dumps({"email": email, "five_hour": pct, "seven_day": 5}))
        homes.append(home)
    log = tmp_path / "fake-codex.jsonl"
    log.touch()
    scenario_file = tmp_path / "codex-scenario.json"
    scenario_file.write_text("{}")
    monkeypatch.setenv(fake_codex_peer.LOG_ENV, str(log))
    monkeypatch.setenv(fake_codex_peer.SCENARIO_ENV, str(scenario_file))
    monkeypatch.setenv("OPENAI_API_KEY", API_KEY)
    # one Claude account from cswap: a beat sends no accounts until a cswap read worked
    listing = tmp_path / "cswap-list.json"
    listing.write_text(json.dumps(CLAUDE_ACCOUNTS))
    monkeypatch.setenv("WM_FAKE_CSWAP_STDOUT", str(listing))
    return FakeCodex(log, scenario_file, tuple(homes))


@pytest.fixture
def codex_agent(panel, agent, owner, paired, work, fake_codex, monkeypatch):
    """The assembled agent with both homes as its `codex_homes` and its channel on the test
    panel; returns once a heartbeat carried Codex and its two accounts."""

    def start():
        monkeypatch.setattr(assemble, "panel_ws_url", lambda server: panel.agent_url)
        handle = agent(AgentConfig(roots=(work,), forbidden_modes=(),
                                   codex_homes=fake_codex.homes))
        wait_for(lambda: panel.call("GET", f"machines/{paired.machine_id}/history")[0] == 200,
                 20, "the agent socket on the relay")
        wait_for(lambda: len(codex_accounts(owner, paired.machine_id)) == 2, 30,
                 "the Codex accounts in a heartbeat")
        return handle

    return start


def machine(owner, machine_id: int) -> dict:
    return next(m for m in owner.get("/api/machines")["machines"] if m["id"] == machine_id)


def codex_accounts(owner, machine_id: int) -> list[dict]:
    return [a for a in machine(owner, machine_id)["accounts"] or [] if a["agent"] == "codex"]


def five_hour(owner, machine_id: int) -> dict[int, int | None]:
    return {a["id"]: ((a["usage"] or {}).get("fiveHour") or {}).get("pct")
            for a in codex_accounts(owner, machine_id)}


def start_codex(owner, paired, work, **extra) -> int:
    body = {"machine_id": paired.machine_id, "cwd": str(work), **CODEX, **extra}
    return owner.post("/api/sessions", body)["session_id"]


def turn_ends(sid: int) -> list[dict]:
    return [r["payload"]["fields"] for r in sql(
        "SELECT payload FROM session_events WHERE session_id = %s AND type = 'agent.turn_ended' "
        "ORDER BY id", [sid])]


def turn_types(sid: int) -> list[str]:
    return [t for t in agent_types(sid) if t != "agent.usage"]


# --- a start on the second account, an approval and the turn's end -----------------------------

def test_codex_start_approve_and_end(core_server, owner, panel, paired, codex_agent, work,
                                     fake_codex):
    fake_codex.scenario({"make it": [
        {"limits": {"five_hour": 77}},
        {"command": "touch made.txt", "output": "made"},
        {"say": "Made it."}]})
    codex_agent()
    [codex] = [a for a in machine(owner, paired.machine_id)["agents"] if a["agent"] == "codex"]
    assert (codex["version"], codex["signed_in"]) == (fake_codex_peer.VERSION, True)
    assert [m["value"] for m in codex["models"]] == [MODEL, OTHER_MODEL]
    assert codex["default_model"] == MODEL
    assert codex["modes"] == ["ask", "auto_edit", "plan", "allowed_only", "full"]
    assert codex["capabilities"]["continue_on_mac"] is True
    assert codex["capabilities"]["chosen_session_id"] is False
    accounts = codex_accounts(owner, paired.machine_id)
    assert [(a["id"], a["label"], a["active"], a["signed_in"]) for a in accounts] == [
        (1, EMAILS[0], True, True), (2, EMAILS[1], False, True)]
    assert five_hour(owner, paired.machine_id) == {1: 10, 2: 20}

    sid = start_codex(owner, paired, work, account=2, prompt="make it")
    session = wait_state(owner, sid, "needs_input", kind="permission")
    assert session["account"] == 2
    process = fake_codex.session_process(session["pane_pid"])
    assert process["argv"] == ["app-server"]
    assert process["home"] == str(fake_codex.homes[1])
    assert process["api_keys"] == []
    [opened] = fake_codex.requests("thread/start", process["pid"])
    assert (opened["model"], opened["approvalPolicy"], opened["sandbox"], opened["cwd"]) == \
        (MODEL, "untrusted", "workspace-write", str(work))
    assert session["agent_session_id"]                       # the thread id Codex picked

    [marker] = session["markers"]
    _turn, item_id, number = marker["request_id"].split("/")
    assert number == "1" and item_id.startswith("exec-")
    assert "allow" in marker["options"] and "deny" in marker["options"]
    answer = owner.post(f"/api/sessions/{sid}/answers",
                        {"marker_id": marker["id"], "generation": session["generation"],
                         "decision": "allow"})
    ws = browser(panel, sid)
    try:
        assert acked(ws, {"t": "decide", **answer}, "d1")["ok"] is True
    finally:
        ws.close()
    wait_state(owner, sid, "idle")
    assert fake_codex.decisions(process["pid"]) == ["accept"]
    assert [e["status"] for e in turn_ends(sid)] == ["completed"]
    assert turn_types(sid) == ["agent.identified", "agent.turn_started", "agent.approval",
                               "agent.resolved", "agent.turn_ended"]
    # the session's reading lands on Codex account 2 only
    wait_for(lambda: five_hour(owner, paired.machine_id) == {1: 10, 2: 77}, 20,
             "the session's usage on account 2")
    claude = [a for a in machine(owner, paired.machine_id)["accounts"] or []
              if a["agent"] == "claude"]
    assert all((a["usage"] or {}).get("fiveHour", {}).get("pct") != 77 for a in claude)

    owner.post(f"/api/sessions/{sid}/stop")
    assert wait_state(owner, sid, "ended")["end_reason"] == "stopped"
    wait_for(lambda: [line for line in fake_codex.lines() if line["kind"] == "eof"
                      and line["pid"] == process["pid"]], 20, "Codex's input closed")


# --- steering and interrupting ---------------------------------------------------------------

def test_codex_steer_and_interrupt(core_server, owner, panel, paired, codex_agent, work,
                                   fake_codex):
    gate = work / "gate-count"
    fake_codex.scenario({"count": [{"wait_for": str(gate)}, {"say": "Counted."}],
                         "spin": [{"wait": "interrupt"}]})
    codex_agent()
    sid = start_codex(owner, paired, work, permission_mode="auto_edit", prompt="count")
    session = wait_state(owner, sid, "running")
    wait_for(lambda: "agent.turn_started" in agent_types(sid), 20, "the first turn")
    process = fake_codex.session_process(session["pane_pid"])
    ws = browser(panel, sid)
    try:
        answer = acked(ws, {"t": "prompt", "text": "Stop at 5."}, "s1")
        assert (answer["ok"], answer.get("steered")) == (True, True), answer
        [steer] = fake_codex.requests("turn/steer", process["pid"])
        [started] = fake_codex.requests("turn/start", process["pid"])
        assert steer["threadId"] == started["threadId"] == session_of(
            owner, sid)["session"]["agent_session_id"]
        gate.touch()
        wait_state(owner, sid, "idle")
        # a steer opens no turn of its own
        assert turn_types(sid) == ["agent.identified", "agent.turn_started",
                                   "agent.turn_ended"]

        assert acked(ws, {"t": "prompt", "text": "spin"}, "p2")["ok"] is True
        wait_for(lambda: agent_types(sid).count("agent.turn_started") == 2, 20, "the next turn")
        wait_state(owner, sid, "running")
        assert acked(ws, {"t": "interrupt"}, "i1")["ok"] is True
        wait_state(owner, sid, "idle")
    finally:
        ws.close()
    [interrupt] = fake_codex.requests("turn/interrupt", process["pid"])
    assert interrupt["threadId"] == steer["threadId"]
    assert [e["status"] for e in turn_ends(sid)] == ["completed", "interrupted"]
    assert len(fake_codex.requests("turn/start", process["pid"])) == 2


# --- resume and fork keep the session's model ------------------------------------------------

def test_codex_resume_and_fork_keep_model(core_server, owner, paired, codex_agent, work,
                                          fake_codex):
    codex_agent()
    sid = start_codex(owner, paired, work, model=OTHER_MODEL, effort="high",
                      permission_mode="auto_edit", prompt="hi")
    session = wait_state(owner, sid, "idle")
    thread_id = session["agent_session_id"]
    owner.post(f"/api/sessions/{sid}/stop")
    wait_state(owner, sid, "ended")

    owner.post(f"/api/sessions/{sid}/resume", {"message": "again"})
    session = wait_state(owner, sid, "idle", timeout=30)
    assert (session["generation"], session["agent_session_id"]) == (1, thread_id)
    process = fake_codex.session_process(session["pane_pid"])
    [resumed] = fake_codex.requests("thread/resume", process["pid"])
    assert (resumed["threadId"], resumed["model"]) == (thread_id, OTHER_MODEL)
    assert fake_codex.requests("thread/start", process["pid"]) == []
    assert [r["model"] for r in fake_codex.requests("turn/start", process["pid"])] == \
        [OTHER_MODEL]

    fork = owner.post("/api/sessions", {"machine_id": paired.machine_id, "fork_from": sid,
                                        "model": OTHER_MODEL, "effort": "high",
                                        "permission_mode": "auto_edit"})["session_id"]
    forked = wait_state(owner, fork, "idle", timeout=30)
    assert forked["agent"] == "codex" and forked["model"] == OTHER_MODEL
    process = fake_codex.session_process(forked["pane_pid"])
    [forking] = fake_codex.requests("thread/fork", process["pid"])
    assert (forking["threadId"], forking["model"]) == (thread_id, OTHER_MODEL)
    assert forked["agent_session_id"] not in (None, thread_id)


# --- chat items, live and replayed --------------------------------------------------------------

CHAT_REPLY = "CODEX-REPLY-5e3a reading"
CHAT_COMMAND = "ls CODEX-COMMAND-5e3a"
CHAT_OUTPUT = "CODEX-OUTPUT-5e3a a.txt"
CHAT_AFTER = "CODEX-AFTER-5e3a one file"


def test_codex_chat_items_live_and_replayed(core_server, owner, panel, paired, codex_agent,
                                            work, fake_codex):
    """A viewer gets a turn's items live; a viewer who attaches while the session runs gets the
    same ids from the adapter's thread read, and one who attaches after it ended from a one-shot
    read in the session's home."""
    fake_codex.scenario({"look": [{"say": CHAT_REPLY},
                                  {"command": CHAT_COMMAND, "output": CHAT_OUTPUT},
                                  {"say": CHAT_AFTER}]})
    codex_agent()
    sid = start_codex(owner, paired, work, account=2, prompt="hi")
    wait_state(owner, sid, "idle")
    viewer = ChatViewer(panel, sid)
    try:
        viewer.until(ChatViewer.replayed, "the replay of the first turn")
        assert viewer.text("user", "hi") is not None
        assert viewer.acked({"t": "prompt", "text": "look"}, "p1")["ok"] is True

        def asked(v):
            tool = next((t for t in v.kind("tool") if t.get("request_id")), None)
            return tool if v.text("user", "look") and v.text("message", CHAT_REPLY) else None

        tool = viewer.until(asked, "the prompt, the reply and the asking command, live")
        assert (tool["tool_kind"], tool["detail"]) == ("command", {"command": CHAT_COMMAND})
        assert tool["status"] == "running"
        session = wait_state(owner, sid, "needs_input", kind="permission")
        [marker] = session["markers"]
        assert marker["request_id"] == tool["request_id"]
        answer = owner.post(f"/api/sessions/{sid}/answers",
                            {"marker_id": marker["id"], "generation": session["generation"],
                             "decision": "allow"})
        assert viewer.acked({"t": "decide", **answer}, "d1")["ok"] is True

        def finished(v):
            item = v.items.get(tool["id"], {})
            return item.get("status") == "done" and v.text("message", CHAT_AFTER)

        viewer.until(finished, "the command's output and the last reply")
        assert viewer.items[tool["id"]]["output"]["text"] == CHAT_OUTPUT
        wait_state(owner, sid, "idle")
        seen = {i: viewer.items[i]["kind"] for i in viewer.order}
    finally:
        viewer.close()

    running = ChatViewer(panel, sid)
    try:
        running.until(ChatViewer.replayed, "the replay from the live adapter")
        assert {i: running.items[i]["kind"] for i in running.order} == seen
        assert running.items[tool["id"]]["output"]["text"] == CHAT_OUTPUT
    finally:
        running.close()

    owner.post(f"/api/sessions/{sid}/stop")
    wait_state(owner, sid, "ended")
    pids = {line["pid"] for line in fake_codex.lines() if line["kind"] == "start"}
    ended = ChatViewer(panel, sid)
    try:
        ended.until(ChatViewer.replayed, "the replay from a one-shot read")
        assert {i: ended.items[i]["kind"] for i in ended.order} == seen
        assert ended.text("message", CHAT_AFTER) is not None
    finally:
        ended.close()
    reads = [line for line in fake_codex.requests("thread/read") if line["pid"] not in pids]
    assert reads, "no one-shot read the thread"
    homes = {line["pid"]: line["home"] for line in fake_codex.lines() if line["kind"] == "start"}
    assert {homes[r["pid"]] for r in reads} == {str(fake_codex.homes[1])}


# --- Continue on the Mac -----------------------------------------------------------------------

def test_codex_handoff_to_mac(core_server, owner, paired, codex_agent, work, fake_codex):
    codex_agent()
    sid = start_codex(owner, paired, work, account=2, prompt="hi")
    session = wait_state(owner, sid, "idle")
    assert session["capabilities"]["continue_on_mac"] is True
    thread_id = session["agent_session_id"]

    assert "command_id" in owner.post(f"/api/sessions/{sid}/handoff")
    session = wait_state(owner, sid, "ended")
    assert session["end_reason"] == "handed_off"
    # a command to copy holds only ids, and account 2 needs its home: `mooring continue` alone
    assert session["continue_command"] is None
    record = wait_for(lambda: handoff.read(sid), 20, "the handoff record")
    assert (record.agent, record.agent_session_id, record.account) == ("codex", thread_id, 2)

    exec_ = Exec()
    assert handoff.continue_main([str(sid)], execvpe=exec_.execvpe, chdir=exec_.chdir,
                                 codex_homes=lambda: fake_codex.homes) == 0
    [(file, argv, env)] = exec_.calls
    assert (file, argv) == ("codex", ["codex", "resume", thread_id])
    assert env["CODEX_HOME"] == str(fake_codex.homes[1])
    assert "OPENAI_API_KEY" not in env
    assert not [name for name in env if name.startswith("WM_")]
    assert exec_.folders == [str(work)]


def test_codex_continue_command_on_the_first_account(core_server, owner, paired, codex_agent,
                                                     work, fake_codex):
    codex_agent()
    sid = start_codex(owner, paired, work, prompt="hi")
    thread_id = wait_state(owner, sid, "idle")["agent_session_id"]
    owner.post(f"/api/sessions/{sid}/handoff")
    session = wait_state(owner, sid, "ended")
    assert session["continue_command"] == f"codex resume {thread_id}"


# --- no text leaves the Mac --------------------------------------------------------------------

SENTINEL = "CODEX-SENTINEL-8b1f"


def test_codex_texts_absent_from_core_and_logs(core_server, owner, panel, paired, codex_agent,
                                               work, fake_codex, caplog):
    """A Codex turn's steer, command, output, diff and replies reach no row of core, no spool
    file, no file of the agent's state and no log of the agent, core or the panel. The start
    prompt is stored by core with the start command, so it carries no sentinel."""
    caplog.set_level(logging.DEBUG)
    gate = work / "gate-sentinel"
    fake_codex.scenario({"go": [
        {"say": f"{SENTINEL} reply"},
        {"command": f"echo {SENTINEL}", "output": f"{SENTINEL} output"},
        {"edit": str(work / "notes.txt"), "diff": f"{SENTINEL} diff\n"},
        {"wait_for": str(gate)},
        {"say": f"{SENTINEL} after"}]})
    codex_agent()
    sid = start_codex(owner, paired, work, prompt="go")
    ws = browser(panel, sid)
    try:
        for index in (1, 2):
            session = wait_for(lambda: (s := session_of(owner, sid)["session"])["markers"]
                               and s, 20, f"approval {index}")
            [marker] = session["markers"]
            answer = owner.post(f"/api/sessions/{sid}/answers",
                                {"marker_id": marker["id"],
                                 "generation": session["generation"], "decision": "allow"})
            assert acked(ws, {"t": "decide", **answer}, f"d{index}")["ok"] is True
            wait_for(lambda m=marker: m["id"] not in [
                x["id"] for x in session_of(owner, sid)["session"]["markers"]], 20,
                f"approval {index} closed")
        steered = acked(ws, {"t": "prompt", "text": f"{SENTINEL} steer"}, "s1")
        assert steered.get("steered") is True, steered
        gate.touch()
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
    # the agent's own loggers, at every level; the websockets library's frame dumps at DEBUG
    # are the test browser's and the channel's transport, off in the agent's log
    agent_records = [r for r in caplog.records if r.name.startswith("wm")]
    assert agent_records
    assert not [r.name for r in agent_records if SENTINEL in r.getMessage()]
    assert SENTINEL not in fake_codex.log.read_text()
    assert os.environ.get("OPENAI_API_KEY") == API_KEY       # the agent's own env kept it
