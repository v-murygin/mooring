"""End to end: the assembled agent against a real core, Postgres, the panel and tmux. A platform
session runs a fake `claude -p` behind its bridge; an external session is a fake `claude` started
by hand, whose hooks go through `wm hook` and the fast-path script."""
import json
import logging
import os
import signal
import time
import uuid
from collections import Counter
from pathlib import Path

import pytest

from tests import fakes
from tests.integration import fake_claude as fake_claude_peer
from tests.integration.conftest import sql
from wm_agent import assemble, fuse, paths
from wm_agent.claude_paths import transcript_for
from wm_agent.config import Credentials, save_credentials
from wm_agent.http import CoreClient

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hooks"
SENTINEL = "TRANSCRIPT-SENTINEL-41c9"
START = {"agent": "claude", "model": "opus", "effort": "high", "permission_mode": "auto",
         "prompt": "hello", "title": "it"}


# --- helpers ------------------------------------------------------------------------------

def wait_for(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"{what}: not within {timeout} s")
        time.sleep(0.1)


def session_of(owner, sid: int) -> dict:
    return owner.get(f"/api/sessions/{sid}")


def wait_state(owner, sid: int, state: str, kind: str | None = None, timeout: float = 20):
    last = {}

    def reached():
        nonlocal last
        last = session_of(owner, sid)
        session = last["session"]
        if session["state"] == state and (kind is None or session["needs_input_kind"] == kind):
            return session
        return None

    try:
        return wait_for(reached, timeout, f"session {sid} -> {state}/{kind}")
    except AssertionError:
        session = last.get("session", {})
        seen = [e["type"] for e in last.get("events", [])]
        raise AssertionError(f"session {sid} is {session.get('state')}/"
                             f"{session.get('needs_input_kind')}, wanted {state}/{kind}; "
                             f"events {seen}") from None


def external_row(owner, pid: int) -> int:
    """The id of the external session core registered for the claude with `pid`."""
    def registered():
        rows = owner.get("/api/sessions?view=all&origin=external")["sessions"]
        return next((r["id"] for r in rows if r["agent_pid"] == pid), None)
    return wait_for(registered, 20, f"the external row of {pid}")


def start_session(owner, paired, work, **extra) -> int:
    body = {"machine_id": paired.machine_id, "cwd": str(work), **START, **extra}
    return owner.post("/api/sessions", body)["session_id"]


def fixture(name: str) -> dict:
    """A recorded hook payload, as the hook received it."""
    return json.loads(next(FIXTURES.glob(f"{name}-*.json")).read_text())


def spooled(pid: int) -> list[dict]:
    """Every spool line whose `agent_pid` is `pid`, in spool order."""
    lines = []
    for path in sorted(paths.spool_dir().glob("*.jsonl")):
        for raw in path.read_text().splitlines():
            record = json.loads(raw)
            if record.get("agent_pid") == pid:
                lines.append(record)
    return lines


def recorded_events(sid: int) -> list[dict]:
    return sql("SELECT event_id::text AS event_id, type FROM session_events "
               "WHERE session_id = %s AND type NOT LIKE 'core.%%' ORDER BY id", [sid])


def fake_log(fake_claude, pid: int) -> list[dict]:
    lines = [json.loads(raw) for raw in fake_claude.log.read_text().splitlines() if raw]
    return [line for line in lines if line["pid"] == pid]


def wait_hook_done(fake_claude, pid: int, step: int) -> dict:
    def done():
        return next((e for e in fake_log(fake_claude, pid) if e.get("step") == step), None)
    return wait_for(done, 20, f"fake claude {pid} step {step}")


def gated(steps: list[dict], gate_dir: Path, tag: str) -> list[dict]:
    """The steps with a gate file before each one after the first."""
    out = []
    for index, step in enumerate(steps):
        if index:
            out.append({"wait_for": str(gate_dir / f"gate-{tag}-{index}")})
        out.append(step)
    return out


def hook_step_index(index: int) -> int:
    """The scenario index of hook `index` in a `gated` list."""
    return 0 if index == 0 else 2 * index


def wait_forwarded(pid: int, sid: int) -> None:
    """Every spool line of `pid` has reached core's `session_events` for `sid`."""
    def caught_up():
        return len(recorded_events(sid)) == len(spooled(pid))
    wait_for(caught_up, 20, f"spool of {pid} forwarded to session {sid}")


def needs_input_rows(rows: list[dict], sid: int) -> list[dict]:
    """The session's rows but the note that the panel started it (remote_action)."""
    return [r for r in rows if r["session_id"] == sid and r.get("kind") != "remote_action"]


def drain_until(outbox, predicate, what: str, timeout: float = 20) -> list[dict]:
    """Drain the outbox until the rows drained so far satisfy `predicate`."""
    drained: list[dict] = []

    def satisfied():
        drained.extend(outbox())
        return predicate(drained)

    wait_for(satisfied, timeout, what)
    return drained


# --- a platform session, headless ---------------------------------------------------------

TRICKY = 'line one\nline "two" $(rm -rf ~) `id`\n/compact'


@pytest.fixture
def linked(panel, agent, paired, monkeypatch):
    """Start the assembled agent with its channel on the test panel; returns once the relay
    has this machine's socket."""

    def start():
        monkeypatch.setattr(assemble, "panel_ws_url", lambda server: panel.agent_url)
        handle = agent()
        # The history route answers 503 until the relay has this machine's socket.
        wait_for(lambda: panel.call("GET", f"machines/{paired.machine_id}/history")[0] == 200,
                 20, "the agent socket on the relay")
        return handle

    return start


def browser(panel, sid: int):
    """The session's socket as a browser opens it, asking for no chat."""
    ws = panel.session_socket(sid)
    ws.send(json.dumps({"t": "streams", "chat": False}))
    return ws


def acked(ws, frame: dict, ack: str) -> dict:
    ws.send(json.dumps({**frame, "ack": ack}))
    deadline = time.monotonic() + 15
    while True:
        left = deadline - time.monotonic()
        assert left > 0, f"no ack {ack} from the relay"
        answer = json.loads(ws.recv(timeout=left))
        if answer.get("t") == "ack" and answer.get("ack") == ack:
            return answer


def headless_steps(fake_log, pid: int, kind: str) -> list[dict]:
    """The fake claude's log lines of `kind` whose parent, the bridge, is `pid`."""
    lines = [json.loads(raw) for raw in fake_log.read_text().splitlines() if raw]
    return [line for line in lines if line["ppid"] == pid and line["kind"] == kind]


def agent_types(sid: int) -> list[str]:
    return [e["type"] for e in recorded_events(sid) if e["type"].startswith("agent.")]


def turn_types(sid: int) -> list[str]:
    """`agent_types` but `agent.usage`, which comes whenever Claude answers `get_usage`."""
    return [t for t in agent_types(sid) if t != "agent.usage"]


def test_a_platform_session_asks_is_answered_takes_a_prompt_and_stops(
        core_server, owner, panel, paired, linked, work, scenario, outbox, fake_claude):
    scenario([
        {"prompt": True}, {"init": True},
        {"ask": {"request_id": "r1", "tool_name": "Bash", "input": {"command": "ls"}}},
        {"decision": True}, {"result": "success"},
        {"prompt": True}, {"init": True}, {"result": "success"},
    ])
    linked()
    sid = start_session(owner, paired, work)
    session = wait_state(owner, sid, "needs_input", kind="permission")
    drained = drain_until(outbox, lambda rows: needs_input_rows(rows, sid),
                          "the needs-input row")
    assert [r["title"] for r in needs_input_rows(drained, sid)] == ["⏸️ Needs your OK · it"]
    pane_pid = session["pane_pid"]
    assert [p["text"] for p in headless_steps(fake_claude.log, pane_pid, "prompt")] == ["hello"]
    start = headless_steps(fake_claude.log, pane_pid, "start")[0]
    assert "hello" not in start["argv"] and start["argv"][:2] == ["-p", "--input-format"]

    [marker] = session["markers"]
    assert (marker["request_id"], marker["options"]) == ("r1", ["allow", "deny"])
    answer = owner.post(f"/api/sessions/{sid}/answers",
                        {"marker_id": marker["id"], "generation": session["generation"],
                         "decision": "allow"})
    assert answer == {"request_id": "r1", "decision": "allow"}
    ws = browser(panel, sid)
    try:
        assert acked(ws, {"t": "decide", **answer}, "d1")["ok"] is True
        wait_state(owner, sid, "idle")
        [decision] = headless_steps(fake_claude.log, pane_pid, "decision")
        assert decision["request_id"] == "r1"
        assert decision["permission"] == {"behavior": "allow", "updatedInput": {"command": "ls"}}
        # The same request again: the agent no longer holds it.
        assert acked(ws, {"t": "decide", **answer}, "d2") == {
            "t": "ack", "ack": "d2", "ok": False, "reason": "stale"}

        assert acked(ws, {"t": "prompt", "text": TRICKY}, "p1")["ok"] is True
        wait_for(lambda: len(headless_steps(fake_claude.log, pane_pid, "prompt")) == 2, 15,
                 "the second prompt")
        assert headless_steps(fake_claude.log, pane_pid, "prompt")[1]["text"] == TRICKY
        wait_state(owner, sid, "idle")
        ws.send(json.dumps({"t": "keys", "session": str(sid), "text": "x"}))
        assert json.loads(ws.recv(timeout=10)) == {"t": "error", "reason": "unknown_frame"}
    finally:
        ws.close()

    owner.post(f"/api/sessions/{sid}/stop")
    session = wait_state(owner, sid, "ended")
    assert session["end_reason"] == "stopped"
    assert headless_steps(fake_claude.log, pane_pid, "eof")      # Claude's input was closed
    assert turn_types(sid) == [
        "agent.identified", "agent.turn_started", "agent.approval", "agent.resolved",
        "agent.turn_ended", "agent.turn_started", "agent.turn_ended"]
    assert agent_types(sid).count("agent.usage") == 1
    assert [r["title"] for r in needs_input_rows(outbox(), sid)] == []   # a stop sends none


class ChatViewer:
    """A browser tab with the chat open: its session socket asks for the chat, and `items`
    merges every update it got by id, as the browser's item store does (a null clears)."""

    def __init__(self, panel, sid: int):
        self.ws = panel.session_socket(sid)
        self.ws.send(json.dumps({"t": "streams", "chat": True}))
        self.ws.send(json.dumps({"t": "chat-resume", "since": None}))
        self.items: dict[str, dict] = {}
        self.order: list[str] = []
        self.frames: list[dict] = []
        self.acks: dict[str, dict] = {}

    def _take(self, timeout: float) -> None:
        frame = json.loads(self.ws.recv(timeout=timeout))
        if frame.get("t") == "ack":
            self.acks[frame["ack"]] = frame
        elif frame.get("t") == "chat":
            self.frames.append(frame)
            for update in frame["items"]:
                item = self.items.get(update["id"])
                if item is None:
                    item = self.items[update["id"]] = {}
                    self.order.append(update["id"])
                for key, value in update.items():
                    if key == "op":
                        continue
                    if value is None:
                        item.pop(key, None)
                    else:
                        item[key] = value

    def until(self, predicate, what: str, timeout: float = 20):
        deadline = time.monotonic() + timeout
        while not (value := predicate(self)):
            left = deadline - time.monotonic()
            assert left > 0, f"{what}: not within {timeout} s; items {self.items}"
            try:
                self._take(left)
            except TimeoutError:
                continue
        return value

    def replayed(self) -> bool:
        return any(frame.get("replay_done") for frame in self.frames)

    def acked(self, frame: dict, ack: str) -> dict:
        self.ws.send(json.dumps({**frame, "ack": ack}))
        return self.until(lambda v: v.acks.get(ack), f"the ack {ack}", timeout=15)

    def kind(self, kind: str) -> list[dict]:
        return [self.items[i] for i in self.order if self.items[i].get("kind") == kind]

    def text(self, kind: str, text: str) -> dict | None:
        return next((i for i in self.kind(kind) if i.get("text") == text), None)

    def close(self) -> None:
        self.ws.close()


CHAT_PROMPT = "CHAT-PROMPT-7d21 list the files"
CHAT_REPLY = "CHAT-REPLY-7d21 I will list them"
CHAT_COMMAND = "ls CHAT-COMMAND-7d21"
CHAT_OUTPUT = "CHAT-OUTPUT-7d21 a.txt b.txt"
CHAT_AFTER = "CHAT-AFTER-7d21 two files"
CHAT_TEXTS = ("7d21",)


def test_platform_chat_items_reach_the_viewer(
        core_server, owner, panel, paired, linked, work, scenario, fake_claude):
    """A viewer gets a turn's items live, a viewer who attaches during the open approval gets
    the request through the runtime's snapshot, and a reload replays the same ids from the
    transcript; no item text reaches the spool or core."""
    scenario([
        {"prompt": True}, {"init": True}, {"result": "success"},
        {"prompt": True}, {"init": True}, {"say": CHAT_REPLY},
        {"ask": {"request_id": "r1", "tool_name": "Bash", "input": {"command": CHAT_COMMAND},
                 "output": CHAT_OUTPUT}},
        {"decision": True}, {"say": CHAT_AFTER}, {"result": "success"},
    ])
    linked()
    sid = start_session(owner, paired, work)
    wait_state(owner, sid, "idle")
    viewer = ChatViewer(panel, sid)
    late = reload = None
    try:
        viewer.until(ChatViewer.replayed, "the replay of the first turn")
        hello = viewer.text("user", "hello")
        assert hello is not None and hello["fork_at"]
        assert viewer.acked({"t": "prompt", "text": CHAT_PROMPT}, "p1")["ok"] is True

        def asked(v):
            tool = next((t for t in v.kind("tool") if t.get("request_id") == "r1"), None)
            return tool if v.text("user", CHAT_PROMPT) and v.text("message", CHAT_REPLY) \
                else None

        tool = viewer.until(asked, "the prompt, the reply and the asking tool, live")
        assert (tool["id"], tool["name"], tool["tool_kind"]) == ("toolu_r1", "Bash", "command")
        assert tool["detail"] == {"command": CHAT_COMMAND}
        assert tool["status"] == "running"
        live_frames = [f for f in viewer.frames if not f.get("replay_done")
                       and any(u["id"] == "toolu_r1" for u in f["items"])]
        assert live_frames and all("since" not in f for f in live_frames)

        # A viewer who attaches while the approval is open: the transcript holds the tool
        # call, the runtime's snapshot its request.
        session = wait_state(owner, sid, "needs_input", kind="permission")
        late = ChatViewer(panel, sid)
        late.until(lambda v: v.replayed() and v.items.get("toolu_r1", {}).get("request_id"),
                   "the open request for a late viewer")
        assert late.items["toolu_r1"]["request_id"] == "r1"
        assert set(late.order) == set(viewer.order)
        late.close()
        late = None

        [marker] = session["markers"]
        answer = owner.post(f"/api/sessions/{sid}/answers",
                            {"marker_id": marker["id"], "generation": session["generation"],
                             "decision": "allow"})
        assert viewer.acked({"t": "decide", **answer}, "d1")["ok"] is True

        def finished(v):
            item = v.items.get("toolu_r1", {})
            return item.get("status") == "done" and v.text("message", CHAT_AFTER)

        viewer.until(finished, "the tool's result and the last reply")
        tool = viewer.items["toolu_r1"]
        assert "request_id" not in tool
        assert tool["output"] == {"text": CHAT_OUTPUT, "truncated": False, "is_error": False}
        wait_state(owner, sid, "idle")
        seen = {i: (viewer.items[i]["kind"], viewer.items[i].get("parent")) for i in viewer.order}
    finally:
        viewer.close()
        if late is not None:
            late.close()

    reload = ChatViewer(panel, sid)
    try:
        reload.until(ChatViewer.replayed, "the replay after a reload")
        assert {i: (reload.items[i]["kind"], reload.items[i].get("parent"))
                for i in reload.order} == seen
        assert reload.order == list(seen)
        replayed_tool = reload.items["toolu_r1"]
        assert (replayed_tool["status"], replayed_tool["output"]["text"]) == ("done", CHAT_OUTPUT)
        assert "request_id" not in replayed_tool
        assert reload.text("user", CHAT_PROMPT)["fork_at"] == \
            viewer.text("user", CHAT_PROMPT)["fork_at"]
        assert all("since" in f for f in reload.frames if f["items"])
    finally:
        reload.close()

    for path in paths.spool_dir().rglob("*"):
        if path.is_file():
            assert not [t for t in CHAT_TEXTS if t in path.read_text(errors="replace")], path
    for table in [r["tablename"] for r in sql(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]:
        rows = sql(f"SELECT row_to_json(t)::text AS row FROM {table} t")
        assert not [r for r in rows if any(t in r["row"] for t in CHAT_TEXTS)], table


def controls(fake_log, pid: int, *subtypes: str) -> list[tuple]:
    """The control requests of `subtypes` the fake claude under bridge `pid` answered, as
    (subtype, the mode or model it named)."""
    return [(c["subtype"], c.get("mode") or c.get("model"))
            for c in headless_steps(fake_log, pid, "control") if c["subtype"] in subtypes]


def test_models_from_the_mac_and_a_live_mode_and_model_change(
        core_server, owner, panel, paired, linked, work, scenario, fake_claude):
    scenario([{"prompt": True}, {"init": True}, {"result": "success"}])
    linked()
    [machine] = [m for m in owner.get("/api/machines")["machines"]
                 if m["id"] == paired.machine_id]
    [claude] = machine["agents"]
    assert (claude["agent"], claude["version"], claude["signed_in"]) == \
        ("claude", fake_claude_peer.VERSION, True)
    assert [m["value"] for m in claude["models"]] == [m["value"] for m in fake_claude_peer.MODELS]
    status, answer = owner.call("POST", "/api/sessions", {
        "machine_id": paired.machine_id, "cwd": str(work), **START, "model": "nope"})
    assert status == 400 and "unknown_model" in json.dumps(answer)

    sid = start_session(owner, paired, work, model="fable")
    session = wait_state(owner, sid, "idle")
    pane_pid = session["pane_pid"]
    argv = headless_steps(fake_claude.log, pane_pid, "start")[0]["argv"]
    assert argv[argv.index("--model") + 1] == "fable"
    assert (session["model"], session["permission_mode"]) == ("fable", "auto")
    ws = browser(panel, sid)
    try:
        assert acked(ws, {"t": "mode", "mode": "plan"}, "m1")["ok"] is True
        wait_for(lambda: session_of(owner, sid)["session"]["permission_mode"] == "plan", 15,
                 "the live mode on the session row")
        assert acked(ws, {"t": "model", "model": "sonnet"}, "m2")["ok"] is True
        wait_for(lambda: session_of(owner, sid)["session"]["model"] == "sonnet", 15,
                 "the live model on the session row")
    finally:
        ws.close()
    assert controls(fake_claude.log, pane_pid, "set_permission_mode", "set_model") == [
        ("set_permission_mode", "plan"), ("set_model", "sonnet")]
    session = session_of(owner, sid)["session"]
    assert (session["state"], session["pane_pid"]) == ("idle", pane_pid)   # no restart
    types = agent_types(sid)
    assert (types.count("agent.mode"), types.count("agent.model")) == (1, 1)


def test_a_prompt_during_a_turn_is_queued_and_runs_as_the_next_turn(
        core_server, owner, panel, paired, linked, work, scenario, fake_claude):
    gate = work / "gate-queued"
    scenario([{"prompt": True}, {"init": True}, {"wait_for": str(gate)}, {"say": "one"},
              {"result": "success"},
              {"prompt": True}, {"say": "two"}, {"result": "success"}])
    linked()
    sid = start_session(owner, paired, work)
    pane_pid = wait_state(owner, sid, "running")["pane_pid"]
    wait_for(lambda: "agent.turn_started" in agent_types(sid), 20, "the first turn")
    ws = browser(panel, sid)
    try:
        answer = acked(ws, {"t": "prompt", "text": "after this turn"}, "q1")
        assert (answer["ok"], answer.get("queued")) == (True, True), answer
    finally:
        ws.close()
    gate.touch()
    wait_for(lambda: agent_types(sid).count("agent.turn_ended") == 2, 20, "two turns")
    prompts = headless_steps(fake_claude.log, pane_pid, "prompt")
    assert [(p["text"], p["priority"]) for p in prompts] == [
        ("hello", None), ("after this turn", "later")]
    assert turn_types(sid) == ["agent.identified", "agent.turn_started", "agent.turn_ended",
                               "agent.turn_started", "agent.turn_ended"]
    assert wait_state(owner, sid, "idle")["last_error"] is None


def test_a_rejected_limit_writes_the_paused_notice(
        core_server, owner, paired, agent, work, scenario, outbox):
    resets = int(time.time()) + 3600
    scenario([{"prompt": True}, {"init": True},
              {"rate_limit": {"status": "rejected", "rateLimitType": "five_hour",
                              "resetsAt": resets, "utilization": 1.0}},
              {"result": "error_during_execution"}])
    agent()
    sid = start_session(owner, paired, work)
    wait_for(lambda: "agent.turn_ended" in agent_types(sid), 20, "the turn's end")
    session = wait_state(owner, sid, "idle")
    assert session["last_error"] == "usage_limit"
    rows = drain_until(outbox, lambda rows: needs_input_rows(rows, sid), "the paused notice")
    [paused] = needs_input_rows(rows, sid)
    assert (paused["kind"], paused["title"]) == ("paused", "\U0001f4a4 Paused at the usage limit · it")


ACCOUNTS = {"activeAccountNumber": 1, "accounts": [
    {"number": n, "email": f"owner{n}@example.invalid", "active": n == 1,
     "usage": {"fiveHour": {"pct": 5, "resetsAt": None}}} for n in (1, 2)]}


def five_hour(machine_id: int) -> dict[int, int]:
    """Each Claude account's five-hour use as core stores it for the machine."""
    [row] = sql("SELECT accounts FROM machines WHERE id = %s", [machine_id])
    accounts = json.loads(row["accounts"]) if isinstance(row["accounts"], str) \
        else row["accounts"]
    return {a["id"]: a["usage"]["fiveHour"]["pct"] for a in accounts or []
            if a["agent"] == "claude"}


def test_usage_lands_on_the_active_account_or_the_pinned_one(
        core_server, owner, paired, agent, work, scenario, fake_claude, agent_env, tmp_path,
        monkeypatch):
    listing = tmp_path / "cswap-list.json"
    listing.write_text(json.dumps(ACCOUNTS))
    monkeypatch.setenv("WM_FAKE_CSWAP_STDOUT", str(listing))
    scenario([{"prompt": True}, {"init": True}, {"result": "success"}])
    agent()
    wait_for(lambda: five_hour(paired.machine_id) == {1: 5, 2: 5}, 20, "the Mac's accounts")

    active = start_session(owner, paired, work)
    assert wait_state(owner, active, "idle")["account"] is None
    # the fake's usage: 30 % on the Mac's active account, 30 + 10 * n behind `cswap run <n>`
    wait_for(lambda: five_hour(paired.machine_id) == {1: 30, 2: 5}, 20,
             "usage on the active account")
    assert [c for c in fakes.calls(agent_env.fake_log, "cswap") if c[:1] == ["run"]] == []

    pinned = start_session(owner, paired, work, account=2)
    session = wait_state(owner, pinned, "idle")
    assert session["account"] == 2
    wait_for(lambda: five_hour(paired.machine_id) == {1: 30, 2: 50}, 20,
             "usage on the pinned account")
    [run] = [c for c in fakes.calls(agent_env.fake_log, "cswap") if c[:1] == ["run"]]
    assert run[:5] == ["run", "2", "--share-history", "--", "claude"]
    assert run[5:7] == ["-p", "--input-format"]
    assert "switch" not in [c[0] for c in fakes.calls(agent_env.fake_log, "cswap") if c]
    # behind `cswap run`, the claude is still the bridge's own child
    assert headless_steps(fake_claude.log, session["pane_pid"], "start")


def test_a_platform_session_that_crashes_sends_one_failed_notice(
        core_server, owner, paired, agent, work, scenario, outbox):
    scenario([{"prompt": True}, {"init": True}, {"result": "success"}])
    agent()
    sid = start_session(owner, paired, work)
    pane_pid = wait_state(owner, sid, "idle")["pane_pid"]
    outbox()
    os.kill(pane_pid, signal.SIGKILL)
    session = wait_state(owner, sid, "ended")
    assert session["end_reason"] == "crashed"
    assert session["exit_status"] == 128 + signal.SIGKILL
    failed = needs_input_rows(outbox(), sid)
    assert [r["title"] for r in failed] == ["❌ Crashed · it"]     # exactly one


def test_an_external_claude_is_registered_and_ended_after_an_agent_restart(
        core_server, owner, paired, real_tmux, agent, work, scenario, spawn_claude, outbox):
    steps = scenario([{"hook": "SessionStart", "payload": {"source": "startup"}}],
                     name="external")
    first = agent()
    proc = spawn_claude(steps, str(uuid.uuid4()))

    def registered():
        rows = owner.get("/api/sessions?view=all&origin=external")["sessions"]
        return [r for r in rows if r["agent_pid"] == proc.pid]

    rows = wait_for(registered, 20, "the external row")
    assert len(rows) == 1 and rows[0]["origin"] == "external"
    sid = rows[0]["id"]
    wait_forwarded(proc.pid, sid)
    first.stop()
    proc.kill()
    proc.wait()
    agent()
    session = wait_state(owner, sid, "ended", timeout=10)
    assert session["end_reason"] == "exited"
    assert needs_input_rows(outbox(), sid) == []                       # externals get no "failed"


def test_the_agent_restarts_without_losing_or_repeating_events(
        core_server, owner, paired, real_tmux, agent, work, scenario, spawn_claude,
        fake_claude, monkeypatch):
    batches: list[list[str]] = []
    original = CoreClient.request

    def recording(self, method, path, body=None, **kwargs):
        status, answer = original(self, method, path, body, **kwargs)
        if path == "/api/machine/events" and 200 <= status < 300:
            batches.append([item["event_id"] for item in body["events"]])
        return status, answer

    monkeypatch.setattr(CoreClient, "request", recording)
    steps = [{"hook": "SessionStart", "payload": {"source": "startup"}}]
    for _ in range(29):
        steps += [{"sleep": 0.1},
                  {"hook": "Notification", "payload": {"notification_type": "idle_prompt",
                                                       "message": "waiting"}}]
    first = agent()
    proc = spawn_claude(scenario(steps, name="burst"), str(uuid.uuid4()))
    wait_for(lambda: len(spooled(proc.pid)) >= 5 and batches, 30, "5 spooled, 1 posted")
    first.stop()
    by_first = len(batches)
    second = agent()
    wait_for(lambda: len(spooled(proc.pid)) >= 15 and len(batches) > by_first, 30,
             "15 spooled, 1 more posted")
    second.stop()
    agent()
    wait_hook_done(fake_claude, proc.pid, len(steps) - 1)
    ids = [r["event_id"] for r in spooled(proc.pid)]
    assert len(ids) == 30
    sid = sql("SELECT id FROM sessions WHERE agent_pid = %s", [proc.pid])[0]["id"]
    wait_forwarded(proc.pid, sid)
    posted = Counter(event_id for batch in batches for event_id in batch)
    assert set(posted) == set(ids)
    assert [event_id for event_id, n in posted.items() if n > 1] == []
    assert len(recorded_events(sid)) == 30


@pytest.fixture
def restore_root_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in root.handlers[:]:
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


def test_wm_agent_main_honours_the_fuse(monkeypatch, caplog, restore_root_logging):
    def no_build(*args, **kwargs):
        raise AssertionError("build ran")

    monkeypatch.setattr(assemble, "build", no_build)
    crashloop = fuse.crashloop_path()
    crashloop.parent.mkdir(parents=True, exist_ok=True)
    crashloop.write_text("tripped\n")
    assert assemble.main([]) == 0
    assert not fuse.starts_path().exists()            # a tripped fuse records no start
    crashloop.unlink()
    with caplog.at_level(logging.INFO):
        assert assemble.main([]) == 0
    assert assemble.NOT_PAIRED in caplog.text
    assert len(json.loads(fuse.starts_path().read_text())) == 1
    assert (paths.state_dir() / "agent.log").exists()


def test_a_component_import_failure_exits_non_zero_after_the_fuse_counted_it(
        monkeypatch, restore_root_logging):
    def broken(*args, **kwargs):
        raise ImportError("a component is broken")

    save_credentials(Credentials("http://127.0.0.1:9", 1, "t"))
    monkeypatch.setattr(assemble, "build", broken)
    with pytest.raises(ImportError):
        assemble.main([])
    assert len(json.loads(fuse.starts_path().read_text())) == 1


# --- the recorded payloads ------------------------------------------------------------------

# (fixture, the session's state and needs-input kind after it, the notification texts it
# adds, whether the event reaches core). Expectations from `docs/reference/claude-code.md`. A
# PostToolUse with no open marker never reaches core: the fast path drops it. An external session
# is idle until the owner's first prompt.
RECORDED_SEQUENCES = {
    "bash-permission": [
        ("01", "idle", None, [], True),
        ("02", "running", None, [], True),
        ("07", "needs_input", "permission", [], True),
        ("18", "needs_input", "permission", ["Claude wants to use Bash."], True),
        ("21", "running", None, [], True),
    ],
    "ask-user-question": [
        ("01", "idle", None, [], True),
        ("02", "running", None, [], True),
        ("10", "needs_input", "question", [], True),
        ("11", "needs_input", "question", [], True),
        ("18", "needs_input", "question", ["Which color do you prefer?"], True),
        ("54", "running", None, [], True),
    ],
    "elicitation": [
        ("01", "idle", None, [], True),
        ("02", "running", None, [], True),
        ("35", "needs_input", "permission", [], True),
        ("18", "needs_input", "permission", ["Claude wants to use mcp__probe__ask_flag."], True),
        ("36", "needs_input", "elicitation", ["Confirm?"], True),
        ("37", "needs_input", "elicitation", [], True),
        ("38", "running", None, [], True),
        ("39", "running", None, [], True),
        ("40", "running", None, [], True),
    ],
    "stop-with-a-background-subagent": [
        ("01", "idle", None, [], True),
        ("02", "running", None, [], True),
        ("44", "running", None, [], False),
        ("46", "running", None, [], True),
        ("48", "running", None, [], False),
        ("52", "running", None, [], True),
        ("03", "idle", None, [], True),
    ],
}


@pytest.mark.parametrize("name", list(RECORDED_SEQUENCES))
def test_recorded_payloads_drive_the_recorded_states(
        name, core_server, owner, paired, real_tmux, agent, work, scenario, outbox,
        fake_claude, spawn_claude):
    sequence = RECORDED_SEQUENCES[name]
    hooks = [{"hook": fixture(f)["hook_event_name"], "payload": fixture(f)}
             for f, *_ in sequence]
    agent()
    proc = spawn_claude(scenario(gated(hooks, work, name), name=name), str(uuid.uuid4()))
    pid = proc.pid
    sid = external_row(owner, pid)
    for index, (number, state, kind, texts, reaches_core) in enumerate(sequence):
        # The first hook is not gated: it may have fired before the row was known.
        before = len(spooled(pid)) if index else 0
        if index:
            (work / f"gate-{name}-{index}").touch()
        done = wait_hook_done(fake_claude, pid, hook_step_index(index))
        assert (done["rc"], done["out"], done["err"]) == (0, 0, 0), (number, done)
        assert len(spooled(pid)) == before + reaches_core, number
        wait_forwarded(pid, sid)
        if reaches_core:
            assert recorded_events(sid)[-1]["type"] == fixture(number)["hook_event_name"]
        session = session_of(owner, sid)["session"]
        assert (session["state"], session["needs_input_kind"]) == (state, kind), number
        assert [r["text"] or r["quote"] for r in needs_input_rows(outbox(), sid)] == texts, number


# --- spool markers against core markers -----------------------------------------------------

def _subagent(payload: dict) -> dict:
    agent_fields = fixture("47")
    return {**payload, "agent_id": agent_fields["agent_id"],
            "agent_type": agent_fields["agent_type"]}


def _marker_hooks() -> list[dict]:
    return [fixture("01"),
            fixture("07"), fixture("18"), fixture("21"),             # permission
            fixture("10"), fixture("18"), fixture("54"),             # question
            fixture("18"), fixture("25"),                            # notify, then idle_prompt
            _subagent(fixture("10")), fixture("46"),                 # subagent question, Stop
            _subagent(fixture("54"))]


def _spool_kinds(pid: int) -> set[str]:
    return {p.name.split(".")[2] for p in paths.spool_dir().glob(f"{pid}.waiting.*")}


def test_spool_markers_track_core_markers(core_server, owner, paired, real_tmux, agent, work,
                                          scenario, fake_claude, spawn_claude):
    hooks = _marker_hooks()
    steps = [{"hook": p["hook_event_name"], "payload": p} for p in hooks]
    agent()
    proc = spawn_claude(scenario(gated(steps, work, "markers"), name="markers"), str(uuid.uuid4()))
    pid = proc.pid
    sid = external_row(owner, pid)
    open_kinds_seen = []
    for index, payload in enumerate(hooks):
        if index:
            (work / f"gate-markers-{index}").touch()
        wait_hook_done(fake_claude, pid, hook_step_index(index))
        wait_forwarded(pid, sid)
        markers = session_of(owner, sid)["session"]["markers"]
        open_kinds = sorted({m["kind"] for m in markers} & {"permission", "question"})
        open_kinds_seen.append(open_kinds)
        for kind in open_kinds:
            assert list(paths.spool_dir().glob(f"{pid}.waiting.{kind}.*")), (
                index, payload["hook_event_name"], kind)
    # The subagent's question outlived the main agent's Stop with a background task.
    assert open_kinds_seen[10] == ["question"]
    assert open_kinds_seen[-1] == []
    assert session_of(owner, sid)["session"]["markers"] == []
    assert list(paths.spool_dir().glob(f"{pid}.waiting.*")) == []


def test_every_spool_marker_has_an_open_core_marker(core_server, owner, paired, real_tmux,
                                                    agent, work, scenario, fake_claude,
                                                    spawn_claude):
    """The reverse of the test above: a spool marker core no longer holds would refuse every
    reply and panel message as "a dialog is open". A notify marker announces a dialog core
    holds under its own kind, so it needs any open dialog marker."""
    hooks = _marker_hooks() + [
        fixture("07"), fixture("18"), fixture("41"),                 # /clear: SessionEnd
        fixture("10"), fixture("18"), fixture("42"),                 # /clear: SessionStart
    ]
    steps = [{"hook": p["hook_event_name"], "payload": p} for p in hooks]
    agent()
    proc = spawn_claude(scenario(gated(steps, work, "reverse"), name="reverse"), str(uuid.uuid4()))
    pid = proc.pid
    sid = external_row(owner, pid)
    seen = []
    for index, payload in enumerate(hooks):
        if index:
            (work / f"gate-reverse-{index}").touch()
        wait_hook_done(fake_claude, pid, hook_step_index(index))
        wait_forwarded(pid, sid)
        core_kinds = {m["kind"] for m in session_of(owner, sid)["session"]["markers"]}
        spool_kinds = _spool_kinds(pid)
        seen.append(sorted(spool_kinds))
        where = (index, payload["hook_event_name"], sorted(spool_kinds), sorted(core_kinds))
        for kind in spool_kinds:
            if kind == "notify":
                assert core_kinds & {"permission", "question", "elicitation", "notify"}, where
            else:
                assert kind in core_kinds, where
    # both /clear events left a dialog open in the spool before them and none after; core keeps
    # an external session's markers across /clear, so the spool holds fewer than core
    assert seen[-5:] == [["notify", "permission"], [], ["question"], ["notify", "question"], []]


# --- text that never leaves the Mac --------------------------------------------------------------------------

def test_no_transcript_text_reaches_core(core_server, owner, paired, real_tmux, agent, work,
                                         scenario, fake_claude):
    """Neither the transcript nor what Claude says or asks with reaches core: a turn ends with
    an approval still open, which the turn's end cancels."""
    lines = [
        json.dumps({"type": "user", "cwd": str(work),
                    "message": {"role": "user", "content": f"{SENTINEL} first prompt"}}),
        json.dumps({"type": "assistant", "cwd": str(work),
                    "message": {"role": "assistant",
                                "content": [{"type": "text", "text": f"{SENTINEL} reply"}]}}),
        json.dumps({"type": "last-prompt", "lastPrompt": f"{SENTINEL} first prompt"}),
    ]
    scenario([
        {"transcript": lines},
        {"prompt": True}, {"init": True}, {"say": f"{SENTINEL} reply"},
        {"ask": {"request_id": "r1", "tool_name": "Bash",
                 "input": {"command": f"echo {SENTINEL}"}}},
        {"say": f"{SENTINEL} after"}, {"result": "success"},
    ])
    first = agent()
    sid = start_session(owner, paired, work, prompt="a different start prompt")
    wait_state(owner, sid, "idle", timeout=20)
    session = session_of(owner, sid)["session"]
    assert SENTINEL in transcript_for(str(work), session["agent_session_id"]).read_text()
    first.stop()
    # A fresh agent reads the folders and accounts again at its first beats.
    agent()
    beats = sql("SELECT last_seen_at FROM machines WHERE id = %s", [paired.machine_id])
    wait_for(lambda: sql("SELECT last_seen_at FROM machines WHERE id = %s",
                         [paired.machine_id]) != beats, 10, "a heartbeat")
    time.sleep(3)
    for table in ("sessions", "session_events", "machines", "notifications"):
        rows = sql(f"SELECT row_to_json(t)::text AS row FROM {table} t")
        assert rows, table
        assert not [r for r in rows if SENTINEL in r["row"]], table


def test_panel_ws_url():
    assert assemble.panel_ws_url("https://agents.example.org") == \
        "wss://agents.example.org/ws/agent"
    assert assemble.panel_ws_url("http://127.0.0.1:58129") == "ws://127.0.0.1:58129/ws/agent"
    assert assemble.panel_ws_url("https://agents.example.org/") == \
        "wss://agents.example.org/ws/agent"
