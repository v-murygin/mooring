"""The runtime against real bridges: real tmux on this run's socket, the commands that open the
sessions, and a fake `claude` (in `$HOME/.local/bin`, first on the launch spec's PATH) that is a
small stream-json peer. The peer logs what it reads; what it writes depends on the prompt."""
import json
import os
import stat
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar
from uuid import uuid4

import psutil
import pytest

from tests.fakes_claude import catalog
from tests.realtmux import read_log, use_real_tmux, wait_for
from wm_agent import argv as argv_mod
from wm_agent import chat_items, paths, startup, tmux
from wm_agent.bridge import BridgeClient
from wm_agent.claude_paths import project_dir_for
from wm_agent.commands import CommandContext, make_handlers
from wm_agent.config import AgentConfig
from wm_agent.cswap import Cswap
from wm_agent.runtime import FRAMES, Runtime, _answered_in, _Write, event_id
from wm_agent.session_map import Entry, SessionMap

HEADLESS = list(argv_mod.HEADLESS)

# Prompts: `approve` asks for Bash (after its `tool_use`) and ends the turn with its result once
# answered; `wait` ends the turn when the trigger file exists; `hold` runs until interrupted; one
# that starts with `edit` edits a file and ends; any other ends at once. Each turn echoes its
# prompt with a uuid (`--replay-user-messages`) and writes a text block first. `WM_FAKE_SILENT`
# never answers `initialize`.
REPLY = "the fake claude reply words"
OUTPUT = "the fake bash output body"
OLD = "the old line of the edited file"
NEW = "the new line of the edited file"
PEER = '''#!{python}
import json, os, sys, time
def log(**rec):
    rec["pid"] = os.getpid()
    with open({log!r}, "a") as f:
        f.write(json.dumps(rec) + "\\n")
def out(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")
    sys.stdout.flush()
def result(subtype="success"):
    out({{"type": "result", "subtype": subtype, "is_error": subtype != "success",
          "session_id": session}})
args = sys.argv[1:]
log(kind="start", argv=args, ppid=os.getppid())
if os.environ.get("WM_FAKE_EXIT"):
    sys.stderr.write("not signed in\\n")
    sys.exit(3)
session = args[args.index("--session-id") + 1] if "--session-id" in args \\
    else args[args.index("--resume") + 1]
turn = False
prompts = 0
def assistant(n, block):
    out({{"type": "assistant", "message": {{"id": "msg_%d_%s" % (prompts, n),
          "role": "assistant", "model": "claude-opus-5-5", "content": [block]}},
          "parent_tool_use_id": None, "session_id": session}})
def tool_result(tool_use_id, text, extra=None):
    line = {{"type": "user", "message": {{"role": "user", "content": [
        {{"type": "tool_result", "tool_use_id": tool_use_id, "content": text}}]}},
        "parent_tool_use_id": None, "session_id": session}}
    if extra:
        line["tool_use_result"] = extra
    out(line)
for raw in sys.stdin:
    msg = json.loads(raw)
    kind = msg.get("type")
    if kind == "control_request":
        sub = msg["request"]["subtype"]
        log(kind="control", subtype=sub, request_id=msg["request_id"],
            value=msg["request"].get("mode") or msg["request"].get("model"))
        if sub == "initialize" and not os.environ.get("WM_FAKE_SILENT"):
            out({{"type": "control_response", "response": {{
                "subtype": "success", "request_id": msg["request_id"],
                "response": {{"claude_code_version": "2.1.337", "commands": [
                    {{"name": "review", "description": "Review a change",
                      "argumentHint": "<pr>"}}]}}}}}})
        elif sub == "set_permission_mode":
            out({{"type": "control_response", "response": {{
                "subtype": "success", "request_id": msg["request_id"],
                "response": {{"mode": msg["request"]["mode"]}}}}}})
        elif sub == "set_model":
            out({{"type": "control_response", "response": {{
                "subtype": "success", "request_id": msg["request_id"],
                "response": {{"model": msg["request"]["model"]}}}}}})
        elif sub == "interrupt":
            out({{"type": "control_response", "response": {{
                "subtype": "success", "request_id": msg["request_id"], "response": {{}}}}}})
            if turn:
                result("error_during_execution")
                turn = False
    elif kind == "control_response":
        response = msg["response"]
        log(kind="decision", request_id=response["request_id"],
            behavior=response["response"].get("behavior"))
        tool_result("toolu_1", {output!r})
        result()
        turn = False
    elif kind == "user":
        text = msg["message"]["content"]
        log(kind="prompt", text=text)
        turn = True
        out({{"type": "system", "subtype": "init", "session_id": session, "model": "opus",
              "permissionMode": "auto", "claude_code_version": "2.1.337"}})
        prompts += 1
        if "--replay-user-messages" in args:
            out({{"type": "user", "message": msg["message"], "parent_tool_use_id": None,
                  "session_id": session, "isReplay": True,
                  "uuid": "00000000-0000-4000-8000-%012d" % prompts}})
        assistant(0, {{"type": "text", "text": {reply!r}}})
        if text.startswith("edit"):
            assistant(1, {{"type": "tool_use", "id": "toolu_e%d" % prompts, "name": "Edit",
                           "input": {{"file_path": "/w/a.txt", "old_string": {old!r},
                                     "new_string": {new!r}}}}})
            tool_result("toolu_e%d" % prompts, "edited", {{"filePath": "/w/a.txt",
                "structuredPatch": [{{"oldStart": 1, "oldLines": 1, "newStart": 1,
                                     "newLines": 1, "lines": ["-" + {old!r}, "+" + {new!r}]}}]}})
        if text == "approve":
            assistant(1, {{"type": "tool_use", "id": "toolu_1", "name": "Bash",
                           "input": {{"command": "ls"}}}})
            out({{"type": "control_request", "request_id": "r1", "request": {{
                "subtype": "can_use_tool", "tool_name": "Bash",
                "input": {{"command": "ls"}}, "tool_use_id": "toolu_1"}}}})
        elif text == "wait":
            while not os.path.exists({trigger!r}):
                time.sleep(0.05)
            result()
            turn = False
        elif text != "hold":
            result()
            turn = False
log(kind="eof")
'''


class FakeChannel:
    def __init__(self):
        self.sent = []

    def send_control(self, frame):
        self.sent.append(frame)

    def ack(self, ack):
        return wait_for(lambda: next((f for f in self.sent if f.get("ack") == ack), None))


class Recorded(BridgeClient):
    """A bridge client that notes the lines it received and the acks it sent."""
    seen: ClassVar[list] = []
    acks: ClassVar[list] = []

    def receive(self):
        messages = super().receive()
        for message in messages or ():
            if "seq" in message:
                Recorded.seen.append((message["seq"], json.loads(message["line"])))
        return messages

    def ack(self, seq):
        Recorded.acks.append(seq)
        super().ack(seq)


class Lab:
    def __init__(self, tmp_path: Path, home: Path, monkeypatch):
        self.log = tmp_path / "peer.log"
        self.trigger = tmp_path / "trigger"
        self.work = Path(os.path.realpath(tmp_path)) / "work"
        self.work.mkdir()
        peer = home / ".local" / "bin" / "claude"
        peer.parent.mkdir(parents=True)
        peer.write_text(PEER.format(python=sys.executable, log=str(self.log),
                                    trigger=str(self.trigger), reply=REPLY, output=OUTPUT,
                                    old=OLD, new=NEW))
        peer.chmod(peer.stat().st_mode | stat.S_IXUSR)
        self.spool = paths.spool_dir()
        self.channel = FakeChannel()
        self.map = SessionMap()
        self.config = AgentConfig(roots=(self.work,), forbidden_modes=())
        self.catalog = catalog(tmp_path)
        Recorded.seen, Recorded.acks = [], []
        self.runs: list[tuple[threading.Event, threading.Thread]] = []
        # What each runtime published, by its index: (session, updates, facts).
        self.published: list[list[tuple[int, list[dict], dict | None]]] = []
        self.runtime = self.new_runtime()
        self.handlers = make_handlers(CommandContext(self.config, self.map, Cswap(),
                                                     self.spool, self.runtime, self.catalog))

    def new_runtime(self) -> Runtime:
        published: list[tuple[int, list[dict], dict | None]] = []
        self.published.append(published)
        runtime = Runtime(self.channel, self.map, self.spool, connect=Recorded.connect,
                          catalog=self.catalog, forbidden_modes=self.config.forbidden_modes,
                          publish=lambda s, u, f: published.append((s, u, f)))
        stop = threading.Event()
        thread = threading.Thread(target=runtime.run, args=(stop,), daemon=True)
        thread.start()
        self.runs.append((stop, thread))
        return runtime

    def drop(self, index=0):
        stop, thread = self.runs[index]
        stop.set()
        thread.join(5)

    def args(self, session_id=9, prompt="hello", **extra) -> dict:
        return {"session_id": session_id, "generation": 0, "origin": "platform",
                "agent": "claude", "cwd": str(self.work), "model": "opus", "effort": "high",
                "permission_mode": "auto", "prompt": prompt,
                "agent_session_id": str(uuid4()), **extra}

    def start(self, **kwargs) -> dict:
        args = self.args(**kwargs)
        result = self.handlers["start"](args)
        assert result.status == "done", result.detail
        return args

    def peer(self, kind=None, count=1) -> list[dict]:
        def ready():
            found = [r for r in read_log(self.log) if kind is None or r["kind"] == kind]
            return found if len(found) >= count else None
        return wait_for(ready, timeout=10)

    def records(self) -> list[dict]:
        return [json.loads(line) for path in sorted(self.spool.glob("*.jsonl"))
                for line in path.read_text().splitlines()]

    def record(self, event_type, count=1) -> list[dict]:
        def ready():
            found = [r for r in self.records() if r["type"] == event_type]
            return found if len(found) >= count else None
        return wait_for(ready, timeout=10)


@pytest.fixture
def lab(tmp_path, agent_env, short_state, monkeypatch):
    monkeypatch.delenv("WM_FAKE_SILENT", raising=False)
    monkeypatch.setattr(startup, "_fired", set())
    use_real_tmux(monkeypatch)
    lab = Lab(tmp_path, agent_env.home, monkeypatch)
    yield lab
    for stop, thread in lab.runs:
        stop.set()
        thread.join(5)


def pane(session_id):
    return next((p for p in tmux.list_panes() or () if p.session_id == session_id), None)


def test_start_runs_bridge_and_identifies(lab):
    args = lab.start(prompt="hello")
    identified = lab.record("agent.identified")[0]
    started = lab.record("agent.turn_started")[0]
    ended = lab.record("agent.turn_ended")[0]
    assert [r["type"] for r in lab.records()] == [
        "agent.identified", "agent.turn_started", "agent.turn_ended"]
    (begun,) = lab.peer("start")
    (prompt,) = lab.peer("prompt")
    assert prompt["text"] == "hello" and "hello" not in begun["argv"]
    assert begun["argv"][:len(HEADLESS) - 1] == HEADLESS[1:]
    assert lab.peer("control")[0]["subtype"] == "initialize"
    bridge = psutil.Process(pane(9).pane_pid)
    assert begun["ppid"] == bridge.pid and "wm_agent.bridge" in bridge.cmdline()
    for record in (identified, started, ended):
        assert record["session_id"] == 9 and record["generation"] == 0 and record["v"] == 1
        assert set(record) == {"v", "event_id", "at", "type", "session_id", "generation",
                               "agent_session_id", "fields"}
    assert identified["fields"]["agent_session_id"] == args["agent_session_id"]
    assert identified["fields"]["mode"] == "auto" and identified["fields"]["effort"] == "high"
    entry = wait_for(lambda: lab.map.get(9) if lab.map.get(9).agent_pid else None)
    assert entry.identified and entry.agent_pid == begun["pid"] and entry.pane_pid == bridge.pid
    # the start's own prompt answers no front
    assert lab.channel.sent == []
    assert "hello" not in (lab.spool / os.listdir(lab.spool)[0]).read_text()


def test_restart_mid_turn_replays_and_dedupes(lab):
    lab.start(prompt="wait")
    lab.record("agent.identified")
    # the start's turn runs from Claude's answer to `initialize`: nothing is acknowledged
    assert Recorded.acks == []
    lab.drop()
    lab.trigger.touch()
    lab.peer("prompt")

    # the agent starts again: the map from tmux, every live session attached
    lab.map.rebuild(tmux.list_panes(), datetime.now(UTC))
    assert lab.map.get(9).origin == "platform" and lab.map.get(9).prompted
    second = lab.new_runtime()
    for entry in lab.map.entries():
        second.attach(entry)
    (ended,) = lab.record("agent.turn_ended")
    assert ended["fields"]["status"] == "completed"

    result_seq = next(seq for seq, line in Recorded.seen if line["type"] == "result")
    assert ended["event_id"] == event_id(9, 0, result_seq, 1)  # in a turn: from index 1
    answer_seq = next(seq for seq, line in Recorded.seen if line["type"] == "control_response")
    # Claude's answer is replayed too (the turn held it back): the same id, one event for core
    identified = {r["event_id"] for r in lab.records() if r["type"] == "agent.identified"}
    assert identified == {event_id(9, 0, answer_seq, 0)}
    # the last line stays unacknowledged, so a later replay is never empty
    wait_for(lambda: Recorded.acks[-1] == result_seq - 1)
    # a connect acknowledges its position again (an ack in flight may have been lost), never less
    assert Recorded.acks == sorted(Recorded.acks)
    # the replayed answer owes the start's turn again: the same id, one event for core
    assert len({r["event_id"] for r in lab.record("agent.turn_started")}) == 1


def test_restart_with_an_open_request_holds_it_again(lab):
    lab.start(prompt="approve")
    (approval,) = lab.record("agent.approval")
    request_seq = next(seq for seq, line in Recorded.seen if line["type"] == "control_request")
    assert all(ack < request_seq for ack in Recorded.acks)
    lab.drop()

    lab.map.rebuild(tmux.list_panes(), datetime.now(UTC))
    second = lab.new_runtime()
    second.attach(lab.map.get(9))
    wait_for(lambda: [seq for seq, _ in Recorded.seen].count(request_seq) == 2)
    second.on_frame({"t": "decide", "session": "9", "request_id": "r1", "decision": "allow",
                     "ack": "d1"})
    assert lab.channel.ack("d1")["ok"] is True
    assert lab.peer("decision")[0]["behavior"] == "allow"
    lab.record("agent.turn_ended")
    approvals = [r for r in lab.records() if r["type"] == "agent.approval"]
    assert {r["event_id"] for r in approvals} == {approval["event_id"]}


def test_decide_reaches_child(lab):
    lab.start(prompt="approve")
    (approval,) = lab.record("agent.approval")
    assert approval["fields"]["request_id"] == "r1" and approval["fields"]["tool_name"] == "Bash"
    wait_for(lambda: lab.runtime.waiting(9))
    assert not lab.runtime.waiting(8)
    lab.runtime.on_frame({"t": "decide", "session": "9", "request_id": "r1", "decision": "allow",
                          "ack": "d1"})
    assert lab.channel.ack("d1") == {"t": "ack", "ack": "d1", "ok": True}
    wait_for(lambda: not lab.runtime.waiting(9))
    (decision,) = lab.peer("decision")
    assert (decision["request_id"], decision["behavior"]) == ("r1", "allow")
    resolved = lab.record("agent.resolved")[0]
    assert resolved["fields"] == {"request_id": "r1", "decision": "allow"}
    assert lab.record("agent.turn_ended")[0]["fields"]["status"] == "completed"
    lab.runtime.on_frame({"t": "decide", "session": "9", "request_id": "r1", "decision": "allow",
                          "ack": "d2"})
    assert lab.channel.ack("d2")["reason"] == "stale"


def test_interrupt_reaches_child(lab):
    lab.start(prompt="hold")
    lab.record("agent.identified")
    lab.runtime.on_frame({"t": "interrupt", "session": "9", "ack": "i1"})
    assert lab.channel.ack("i1")["ok"] is True
    assert [r["subtype"] for r in lab.peer("control", 3)] == [
        "initialize", "get_usage", "interrupt"]
    assert lab.record("agent.turn_ended")[0]["fields"]["status"] == "interrupted"


def test_a_prompt_frame_reaches_child_and_a_second_is_queued(lab):
    lab.start(prompt=None)
    wait_for(lambda: lab.map.get(9).identified)
    lab.runtime.on_frame({"t": "prompt", "session": "9", "text": "hold", "ack": "p1"})
    lab.runtime.on_frame({"t": "prompt", "session": "9", "text": "again", "ack": "p2"})
    assert lab.channel.ack("p1") == {"t": "ack", "ack": "p1", "ok": True}
    assert lab.channel.ack("p2") == {"t": "ack", "ack": "p2", "ok": True, "queued": True}
    assert [r["text"] for r in lab.peer("prompt", 2)] == ["hold", "again"]


def test_a_prompt_before_claude_answers_initialize_is_busy(lab, monkeypatch):
    monkeypatch.setenv("WM_FAKE_SILENT", "1")
    lab.start(session_id=15, prompt=None)
    lab.peer("control")
    lab.runtime.on_frame({"t": "prompt", "session": "15", "text": "early", "ack": "p1"})
    assert lab.channel.ack("p1")["reason"] == "busy"
    assert [r["kind"] for r in read_log(lab.log)] == ["start", "control"]
    assert not [r for r in lab.records() if r["type"] == "agent.turn_started"]


def test_stop_closes_then_pane_dies_with_status(lab):
    lab.start(prompt="hold")
    lab.record("agent.identified")
    result = lab.handlers["stop"]({"session_id": 9})
    assert result.status == "done" and result.detail == "stopped after close"
    lab.peer("eof")
    dead = wait_for(lambda: pane(9) if pane(9).dead else None)
    assert dead.dead_status == 0 and dead.stopped


def _started_fast(lab) -> float:
    began = datetime.now(UTC)
    lab.start(prompt="hello")
    return (datetime.now(UTC) - began).total_seconds()


def test_a_claude_that_exits_at_once_keeps_its_pane_and_its_status(lab, monkeypatch):
    monkeypatch.setenv("WM_FAKE_EXIT", "1")
    assert _started_fast(lab) < 10
    dead = wait_for(lambda: pane(9) if pane(9) and pane(9).dead else None)
    assert dead.dead_status == 3


def test_a_claude_that_cannot_spawn_keeps_its_pane_and_its_status(lab, agent_env):
    (agent_env.home / ".local" / "bin" / "claude").unlink()
    assert _started_fast(lab) < 10
    dead = wait_for(lambda: pane(9) if pane(9) and pane(9).dead else None)
    assert dead.dead_status == 127


class AnyModel:
    def models(self, agent):
        return ("opus",)

    def efforts(self, agent, model):
        return ()


def test_adapter_chosen_by_entry_agent(lab, monkeypatch):
    import dataclasses

    from wm_agent.adapters import registry
    from wm_agent.adapters.claude import ClaudeAdapter
    seen = []

    class Recording(ClaudeAdapter):
        def on_line(self, line, *, replayed=False):
            seen.append((self.session_id, json.loads(line)["type"]))
            return super().on_line(line, replayed=replayed)

    kind = dataclasses.replace(registry.AGENTS["claude"], name="picks", adapter=Recording,
                               modes=("ask", "auto"))
    monkeypatch.setitem(registry.AGENTS, "picks", kind)
    handlers = make_handlers(CommandContext(lab.config, lab.map, Cswap(), lab.spool,
                                            lab.runtime, AnyModel()))
    assert handlers["start"](lab.args(agent="picks", prompt="hello")).status == "done"
    lab.record("agent.turn_ended")
    assert lab.map.get(9).agent == "picks"
    assert (9, "control_response") in seen and (9, "result") in seen
    # frames are checked against the entry's agent: its modes and its catalog entry
    lab.runtime.on_frame({"t": "mode", "session": "9", "mode": "plan", "ack": "m1"})
    assert lab.channel.ack("m1")["reason"] == "bad_mode"
    lab.runtime.on_frame({"t": "model", "session": "9", "model": "opus", "ack": "m2"})
    assert lab.channel.ack("m2")["reason"] == "unknown_model"


def test_history_for_publishes_the_adapters_read_not_to_the_front(lab, monkeypatch):
    """`history_for` asks the session's adapter; the answer's ack goes to `publish_replay` with
    the read's items, never to a front. A session the runtime does not run, and a read its
    adapter refuses, are published as failed."""
    import dataclasses

    from wm_agent.adapters import Outgoing, registry
    from wm_agent.adapters.claude import ClaudeAdapter
    item = {"op": "completed", "id": "i1", "kind": "notice", "notice_kind": "other",
            "text": "t", "truncated": False}

    class Reads(ClaudeAdapter):
        def history(self, ack, after=0):
            if after == 9:
                return Outgoing(acks=[{"t": "ack", "ack": ack, "ok": False,
                                       "reason": "refused"}])
            return Outgoing(replay=[item], replay_facts={"title": "T"}, replay_turns=after + 1,
                            acks=[{"t": "ack", "ack": ack, "ok": True, "replay": True}])

    replays = []
    lab.runtime._publish_replay = lambda *args: replays.append(args)
    kind = dataclasses.replace(registry.AGENTS["claude"], name="reads", adapter=Reads)
    monkeypatch.setitem(registry.AGENTS, "reads", kind)
    handlers = make_handlers(CommandContext(lab.config, lab.map, Cswap(), lab.spool,
                                            lab.runtime, AnyModel()))
    assert handlers["start"](lab.args(agent="reads", prompt="hello")).status == "done"
    lab.record("agent.turn_ended")
    lab.runtime.history_for(9, "h1", 2)
    lab.runtime.history_for(9, "h2", 9)
    lab.runtime.history_for(404, "h3")
    wait_for(lambda: len(replays) == 3)
    assert sorted(replays, key=lambda r: r[1]) == [
        (9, "h1", [item], {"title": "T"}, 3, None), (9, "h2", None, None, None, None),
        (404, "h3", None, None, None, None)]
    assert not [f for f in lab.channel.sent if str(f.get("ack", "")).startswith("h")]


@pytest.mark.parametrize(("start", "method"), [("resume", "thread/resume"),
                                               ("fork", "thread/fork")])
def test_a_codex_resume_opens_the_source_thread(start, method):
    """A fresh Codex process's adapter gets how it opens its thread; an adopted one does not."""
    from types import SimpleNamespace

    from wm_agent.adapters import registry
    fake = SimpleNamespace(_catalog=SimpleNamespace(table=lambda agent: ()))
    kind = registry.AGENTS["codex"]
    opening = {"start": start, "source": "thread_01:ab", "cwd": "/w"}
    adapter = Runtime._adapter(fake, kind, 9, "ask", "gpt-5.5-codex", None, None, opening)
    (initialize,) = [json.loads(line) for line in adapter.begin("go").lines]
    after = adapter.on_line(json.dumps({"id": initialize["id"], "result": {
        "codexHome": "/h", "platformFamily": "unix", "platformOs": "macos",
        "userAgent": "codex/0.151.0"}}))
    (opened,) = [body for body in map(json.loads, after.lines) if body.get("method") == method]
    assert opened["params"]["threadId"] == "thread_01:ab"
    assert opened["params"]["cwd"] == "/w" and opened["params"]["model"] == "gpt-5.5-codex"
    # Claude's adapter is never handed an opening: its argv opens the conversation
    claude = Runtime._adapter(fake, registry.AGENTS["claude"], 9, "ask", "opus", None,
                              str(uuid4()), opening)
    assert claude.mode == "ask"


@pytest.mark.parametrize("start", ["new", "resume", "fork"])
def test_a_refused_thread_ends_the_start_at_once(start):
    """Codex refuses to open the thread: the prompt's turn fails with the refusal's class, no
    turn is asked for, and the adapter has the runtime close Codex's input."""
    from wm_agent.adapters.codex import CodexAdapter
    source = None if start == "new" else "thread_01:ab"
    adapter = CodexAdapter(9, "ask", model="gpt-5.5-codex", start=start, source=source,
                           cwd="/w")
    (initialize,) = [json.loads(line) for line in adapter.begin("go").lines]
    after = adapter.on_line(json.dumps({"id": initialize["id"], "result": {}}))
    (thread,) = [b for b in map(json.loads, after.lines) if str(b.get("method", "")).startswith(
        "thread/")]
    out = adapter.on_line(json.dumps({"id": thread["id"], "error": {
        "code": -32600, "message": "You are not logged in; run codex login"}}))
    assert out.close is True and out.lines == []
    assert [e.type for e in out.events] == ["agent.turn_started", "agent.turn_ended"]
    ended = out.events[1].fields
    assert ended["status"] == "failed" and ended["error_class"] == "auth"
    assert "codex login" not in json.dumps([e.fields for e in out.events])
    assert adapter.prompt("again", "a1").acks[0]["reason"] == "stale"


def test_an_outgoing_close_stops_the_session():
    from types import SimpleNamespace

    from wm_agent.adapters import Outgoing
    stopped = []
    fake = SimpleNamespace(_stop=stopped.append, _channel=SimpleNamespace(send_control=None),
                           _chat=None, _title_of=lambda session, out: None)
    session = SimpleNamespace(session_id=9, generation=0, open={}, history=set(),
                              adapter=SimpleNamespace(held=list))
    Runtime._take(fake, session, Outgoing(close=True))
    assert stopped == [9]


def test_an_acp_start_settles_its_first_write_and_its_stop_cancels(lab, agent_env):
    """A Hermes session through the real bridge: the start's first write settles, the agent
    answers as the fake's script says, and a stop sends `session/cancel` before stdin closes."""
    from tests.fakes_acp import FakeAcp, expect, notification, out, request, result
    from wm_agent.adapters import acp_profiles

    sid = "00000000-0000-4000-8000-000000000009"
    options = [{"id": "edit_approval_policy", "name": "Edit approval", "category": "mode",
                "type": "select", "currentValue": "ask",
                "options": [{"value": "ask", "name": "Ask"}]}]
    script = [
        {"header": {"agent": "hermes", "cli_version": "0.23.4", "ignore_keys": ["clientInfo"]}},
        expect(request(1, "initialize", acp_profiles.initialize_params())),
        out(result(1, {"protocolVersion": 1, "agentCapabilities": {"loadSession": True},
                       "agentInfo": {"name": "hermes-agent", "version": "0.23.4"}})),
        expect(request(2, "session/new", {"cwd": str(lab.work), "mcpServers": []})),
        out(result(2, {"sessionId": sid, "configOptions": options})),
        expect(request(3, "session/prompt", {"sessionId": sid,
                                             "prompt": [{"type": "text", "text": "x"}]})),
        out(result(3, {"stopReason": "end_turn"})),
        expect(notification("session/cancel", {"sessionId": sid})),
        {"dir": "in", "eof": True}, {"exit": 0}]
    fake = FakeAcp(agent_env.home / ".local" / "bin", script, program="hermes")
    handlers = make_handlers(CommandContext(lab.config, lab.map, Cswap(), lab.spool,
                                            lab.runtime, AnyModel()))
    args = lab.args(agent="hermes", permission_mode="ask", prompt="hello")
    del args["agent_session_id"]
    started = handlers["start"](args)
    assert started.status == "done", started.detail
    identified = lab.record("agent.identified")[0]
    assert identified["fields"]["agent"] == "hermes"
    assert identified["fields"]["agent_session_id"] == sid
    (ended,) = lab.record("agent.turn_ended")
    assert ended["fields"]["status"] == "completed"
    lab.runtime.stop(9)
    wait_for(lambda: len(fake.received()) == 4 or None, timeout=10)
    assert fake.mismatches() == []
    assert json.loads(fake.received()[-1])["method"] == "session/cancel"


def test_a_stop_while_disconnected_closes_input_after_its_lines(monkeypatch):
    """A stop with no bridge connected: its `session/cancel` waits, and the child's input closes
    only once the reconnected bridge greeted and the line was written."""
    from types import SimpleNamespace

    from wm_agent import runtime as runtime_mod
    from wm_agent.adapters import AgentEvent, Outgoing, registry
    from wm_agent.runtime import _Session

    calls = []
    client = SimpleNamespace(write=lambda line: calls.append(("write", line)),
                             close_child=lambda: calls.append("close"),
                             sock=SimpleNamespace(settimeout=lambda t: None))
    adapter = SimpleNamespace(
        shutdown=lambda: Outgoing(lines=["cancel"], events=[AgentEvent("agent.resolved", {
            "request_id": "r", "decision": "cancelled"}, None)]),
        held=list, identified=True, initialized=True, mode="ask", model=None, effort=None,
        agent_session_id=None, in_turn=False)
    entry = SimpleNamespace(session_id=9, generation=0, agent_session_id=None, prompted=False)
    session = _Session(entry, registry.AGENTS["claude"], adapter)
    recorded = []
    fake = SimpleNamespace(_sessions={9: session}, _connect_fn=lambda sid: client,
                           _title_of=lambda session, out: None,
                           _sel=SimpleNamespace(register=lambda *a: None),
                           _channel=SimpleNamespace(send_control=None), _chat=None,
                           _spool_dir=None, _lost=lambda s: None)
    fake._send = lambda sess, call: Runtime._send(fake, sess, call)
    fake._flush = lambda sess: Runtime._flush(fake, sess)
    fake._stop = lambda sid: Runtime._stop(fake, sid)
    fake._record = lambda sess, event, eid: recorded.append(event.type) or {}
    fake._take = lambda sess, out, *a, **k: Runtime._take(fake, sess, out, *a, **k)
    monkeypatch.setattr(runtime_mod.spool, "append", lambda record, spool_dir: None)
    Runtime._stop(fake, 9)
    assert calls == [] and recorded == ["agent.resolved"]
    Runtime._connect(fake, session)
    assert calls == []  # no hello yet: nothing may be written, and input stays open
    session.greeted = True
    Runtime._flush(fake, session)
    assert calls == [("write", "cancel"), "close"]
    Runtime._flush(fake, session)
    assert calls == [("write", "cancel"), "close"]  # closed once per connection


def test_unknown_session_frame_acks_not_mapped(lab):
    lab.map.put(Entry(session_id=31, generation=0, pane_pid=None, origin="external",
                      started_at=datetime.now(UTC), prompted=False, identified=True,
                      agent_session_id=None, transcript_path=None, agent="claude"))
    for n, sid in enumerate(("31", "77", 9, None)):
        for kind in FRAMES:
            ack = f"{kind}-{n}"
            lab.runtime.on_frame({"t": kind, "session": sid, "ack": ack, "text": "x",
                                  "request_id": "r1", "decision": "allow"})
            assert lab.channel.ack(ack) == {"t": "ack", "ack": ack, "ok": False,
                                            "reason": "not_mapped"}
    # a session that ended
    lab.start(prompt="hello")
    lab.record("agent.identified")
    lab.handlers["stop"]({"session_id": 9})
    wait_for(lambda: pane(9).dead)
    lab.runtime.on_frame({"t": "prompt", "session": "9", "text": "x", "ack": "late"})
    assert lab.channel.ack("late")["reason"] == "not_mapped"
    assert lab.records() and not [r for r in lab.records() if r["session_id"] in (31, 77)]


@pytest.mark.parametrize("fresh", [True, False])
def test_entry_without_a_known_agent_gets_no_adapter(lab, fresh):
    entry = Entry(session_id=9, generation=0, pane_pid=None, origin="platform",
                  started_at=datetime.now(UTC), prompted=False, identified=True,
                  agent_session_id=None, transcript_path=None, agent="")
    lab.map.put(entry)
    written = lab.runtime.attach(entry, prompt="hello" if fresh else None, fresh=fresh)
    assert written.wait(5) == "gone"
    assert lab.runtime.runs(9) is False
    for n, kind in enumerate(FRAMES):
        ack = f"{kind}-{n}"
        lab.runtime.on_frame({"t": kind, "session": "9", "ack": ack, "text": "x",
                              "request_id": "r1", "decision": "allow"})
        assert lab.channel.ack(ack) == {"t": "ack", "ack": ack, "ok": False,
                                        "reason": "not_mapped"}
    assert lab.records() == [] and Recorded.seen == []


def _transcript(cwd: Path, agent_session_id: str) -> None:
    path = project_dir_for(str(cwd)) / f"{agent_session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "user", "cwd": str(cwd)}) + "\n")


def test_resume_and_fork_argv(lab):
    first = lab.start(prompt="hello")
    lab.record("agent.turn_ended")
    lab.handlers["stop"]({"session_id": 9})
    wait_for(lambda: pane(9).dead)
    _transcript(lab.work, first["agent_session_id"])
    resumed = lab.handlers["resume"]({**first, "generation": 1, "prompt": None,
                                      "message": "next"})
    assert resumed.status == "done", resumed.detail
    argv = lab.peer("start", 2)[1]["argv"]
    assert argv[argv.index("--resume") + 1] == first["agent_session_id"]
    assert "--session-id" not in argv
    assert lab.peer("prompt", 2)[1]["text"] == "next"
    assert len(lab.record("agent.identified", 2)) == 2

    forked = lab.start(session_id=10, prompt="hello", fork_from=first["agent_session_id"])
    argv = lab.peer("start", 3)[2]["argv"]
    assert argv[argv.index("--resume") + 1] == first["agent_session_id"]
    assert argv[argv.index("--fork-session") + 1:argv.index("--fork-session") + 3] == \
        ["--session-id", forked["agent_session_id"]]


def test_fork_at_cuts_then_resumes(lab):
    source, new = str(uuid4()), str(uuid4())
    prompts = [str(uuid4()), str(uuid4())]
    lines = []
    for n, at in enumerate(prompts):
        lines += [{"type": "user", "uuid": at, "message": {"content": f"prompt {n}"}},
                  {"type": "assistant", "uuid": str(uuid4()), "message": {"content": []}}]
    path = project_dir_for(str(lab.work)) / f"{source}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({**line, "sessionId": source}) + "\n" for line in lines))
    lab.start(prompt="try b", fork_from=source, fork_at=prompts[0], agent_session_id=new)
    argv = lab.peer("start")[0]["argv"]
    assert argv[argv.index("--resume") + 1] == new and "--fork-session" not in argv
    copy = project_dir_for(str(lab.work)) / f"{new}.jsonl"
    assert [json.loads(line).get("uuid") for line in copy.read_text().splitlines()][:1] == \
        [prompts[0]]
    assert lab.peer("prompt")[0]["text"] == "try b"


def test_startup_marker_when_not_identified(lab, monkeypatch):
    monkeypatch.setenv("WM_FAKE_SILENT", "1")
    lab.start(session_id=12, prompt=None)
    lab.peer("control")
    entry = lab.map.get(12)
    assert not entry.identified
    startup.check(lab.map, entry.started_at + timedelta(seconds=29))
    assert not [r for r in lab.records() if r["type"] == "wm.startup_timeout"]
    startup.check(lab.map, entry.started_at + timedelta(seconds=30))
    (timeout,) = lab.record("wm.startup_timeout")
    assert (timeout["session_id"], timeout["generation"]) == (12, 0)


def test_no_startup_marker_once_claude_answers_initialize(lab):
    lab.start(session_id=13, prompt=None)
    entry = wait_for(lambda: lab.map.get(13) if lab.map.get(13).identified else None)
    startup.check(lab.map, entry.started_at + timedelta(seconds=300))
    assert not [r for r in lab.records() if r["type"] == "wm.startup_timeout"]


def test_a_start_without_a_prompt_is_identified_before_any_prompt(lab):
    args = lab.start(session_id=14, prompt=None)
    (identified,) = lab.record("agent.identified")
    assert identified["fields"] == {
        "agent": "claude", "agent_session_id": args["agent_session_id"], "model": "opus",
        "effort": "high", "mode": "auto", "capabilities": identified["fields"]["capabilities"],
        "agent_version": "2.1.337"}
    assert [r["type"] for r in lab.records()] == ["agent.identified"]
    assert [r["subtype"] for r in lab.peer("control", 2)] == ["initialize", "get_usage"]
    assert [r["kind"] for r in read_log(lab.log)] == ["start", "control", "control"]


def _forbid_full(lab):
    lab.config = AgentConfig(roots=(lab.work,), forbidden_modes=("full",))
    lab.runtime = lab.new_runtime()
    lab.handlers = make_handlers(CommandContext(lab.config, lab.map, Cswap(), lab.spool,
                                                lab.runtime, lab.catalog))


def _controls(lab, subtype):
    return [r for r in read_log(lab.log) if r["kind"] == "control" and r["subtype"] == subtype]


def test_mode_frame_reaches_child(lab):
    lab.start(prompt=None)
    (begun,) = lab.peer("start")
    # `full` is allowed on this Mac: every start can switch to it live
    assert "--allow-dangerously-skip-permissions" in begun["argv"]
    wait_for(lambda: lab.map.get(9).identified)
    lab.runtime.on_frame({"t": "mode", "session": "9", "mode": "full", "ack": "m1"})
    assert lab.channel.ack("m1") == {"t": "ack", "ack": "m1", "ok": True}
    assert [r["value"] for r in _controls(lab, "set_permission_mode")] == ["bypassPermissions"]
    assert lab.record("agent.mode")[0]["fields"] == {"mode": "full"}


def test_mode_frame_forbidden(lab):
    _forbid_full(lab)
    lab.start(prompt=None)
    assert "--allow-dangerously-skip-permissions" not in lab.peer("start")[0]["argv"]
    wait_for(lambda: lab.map.get(9).identified)
    lab.runtime.on_frame({"t": "mode", "session": "9", "mode": "full", "ack": "m1"})
    lab.runtime.on_frame({"t": "mode", "session": "9", "mode": "plan", "ack": "m2"})
    assert lab.channel.ack("m1") == {"t": "ack", "ack": "m1", "ok": False,
                                     "reason": "forbidden"}
    assert lab.channel.ack("m2")["ok"] is True
    assert [r["value"] for r in _controls(lab, "set_permission_mode")] == ["plan"]
    assert [r["fields"] for r in lab.record("agent.mode")] == [{"mode": "plan"}]


def test_model_frame_reaches_child(lab):
    lab.start(prompt=None)
    wait_for(lambda: lab.map.get(9).identified)
    lab.runtime.on_frame({"t": "model", "session": "9", "model": "sonnet", "ack": "m1"})
    assert lab.channel.ack("m1") == {"t": "ack", "ack": "m1", "ok": True}
    assert [r["value"] for r in _controls(lab, "set_model")] == ["sonnet"]
    assert lab.record("agent.model")[0]["fields"] == {"model": "sonnet", "effort": "high"}


def test_model_frame_unknown_model(lab):
    lab.start(prompt=None)
    wait_for(lambda: lab.map.get(9).identified)
    lab.runtime.on_frame({"t": "model", "session": "9", "model": "gpt-9", "ack": "m1"})
    lab.runtime.on_frame({"t": "model", "session": "9", "model": "haiku", "ack": "m2"})
    assert lab.channel.ack("m1") == {"t": "ack", "ack": "m1", "ok": False,
                                     "reason": "unknown_model"}
    assert lab.channel.ack("m2")["ok"] is True
    assert [r["value"] for r in _controls(lab, "set_model")] == ["haiku"]


def test_commands_from_live_session(lab):
    assert lab.runtime.commands(9) is None
    lab.start(prompt=None)
    wait_for(lambda: lab.map.get(9).identified)
    assert wait_for(lambda: lab.runtime.commands(9)) == (
        {"name": "review", "description": "Review a change", "argument_hint": "<pr>"},)
    lab.handlers["stop"]({"session_id": 9})
    wait_for(lambda: lab.runtime.commands(9) is None)


def test_adopted_session_sends_initialize(lab):
    lab.start(prompt="hello")
    lab.record("agent.turn_ended")
    lab.drop()
    lab.map.rebuild(tmux.list_panes(), datetime.now(UTC))
    second = lab.new_runtime()
    second.attach(lab.map.get(9))
    initializes = wait_for(lambda: (found := _controls(lab, "initialize"))
                           and len(found) == 2 and found)
    assert initializes[0]["request_id"] == "mooring-1"
    assert initializes[1]["request_id"] != "mooring-1"
    assert wait_for(lambda: second.commands(9))[0]["name"] == "review"
    assert len(lab.records()) == len({r["event_id"] for r in lab.records()})
    assert [r["type"] for r in lab.records()].count("agent.identified") == 1


def _updates(lab, index=0) -> list[dict]:
    return [u for _, updates, _ in list(lab.published[index]) for u in updates]


def _item(lab, item_id: str, index=0) -> dict | None:
    merged = {}
    for update in _updates(lab, index):
        if update["id"] == item_id:
            merged.update({k: v for k, v in update.items() if k != "op"})
    return merged or None


EDIT_PROMPT = "edit: the secret prompt words"


def test_items_go_to_publish_not_spool(lab, caplog):
    caplog.set_level("DEBUG")
    lab.start(prompt="approve")
    lab.record("agent.approval")
    assert wait_for(lambda: (_item(lab, "toolu_1") or {}).get("request_id")) == "r1"
    lab.runtime.on_frame({"t": "decide", "session": "9", "request_id": "r1",
                          "decision": "allow", "ack": "d1"})
    lab.record("agent.turn_ended")
    lab.runtime.on_frame({"t": "prompt", "session": "9", "text": EDIT_PROMPT, "ack": "p1"})
    lab.record("agent.turn_ended", 2)
    tool = wait_for(lambda: (i := _item(lab, "toolu_1")) and "output" in i and i)
    assert tool["output"]["text"] == OUTPUT and tool["request_id"] is None
    edit = wait_for(lambda: (i := _item(lab, "toolu_e2")) and "diff" in i.get("detail", {}) and i)
    assert OLD in edit["detail"]["diff"] and NEW in edit["detail"]["diff"]
    prompt = _item(lab, "00000000-0000-4000-8000-000000000002")
    assert prompt["kind"] == "user" and prompt["text"] == EDIT_PROMPT
    assert _item(lab, "msg_1_0/0")["text"] == REPLY
    assert all(s == 9 for s, _, _ in lab.published[0])
    # not one of the texts in any spool record, nor in the log
    spooled = "".join(path.read_text() for path in lab.spool.glob("*.jsonl"))
    assert spooled
    for text in (EDIT_PROMPT, REPLY, OUTPUT, OLD, NEW):
        assert text not in spooled
        assert text not in caplog.text
    for record in lab.records():
        assert set(record) == {"v", "event_id", "at", "type", "session_id", "generation",
                               "agent_session_id", "fields"}


def test_replayed_line_republishes_the_same_ids(lab):
    lab.start(prompt="wait")
    ids = {"00000000-0000-4000-8000-000000000001", "msg_1_0/0"}
    wait_for(lambda: ids <= {u["id"] for u in _updates(lab)})
    lab.drop()
    first = {u["id"] for u in _updates(lab)}
    lab.trigger.touch()
    lab.peer("prompt")

    lab.map.rebuild(tmux.list_panes(), datetime.now(UTC))
    second = lab.new_runtime()
    for entry in lab.map.entries():
        second.attach(entry)
    lab.record("agent.turn_ended")
    replayed = wait_for(lambda: (found := {u["id"] for u in _updates(lab, 1)}) >= first
                        and found)
    assert replayed >= ids
    assert _item(lab, "msg_1_0/0", 1)["text"] == REPLY
    # the replayed lines keep the times the first runtime gave: they get none again
    for item_id in ids:
        assert "started_at" in _item(lab, item_id)
        assert "started_at" not in _item(lab, item_id, 1)


def test_live_items_are_stamped_with_time(lab):
    lab.start(prompt="approve")
    lab.record("agent.approval")
    lab.runtime.on_frame({"t": "decide", "session": "9", "request_id": "r1",
                          "decision": "allow", "ack": "d1"})
    lab.record("agent.turn_ended")
    wait_for(lambda: (_item(lab, "toolu_1") or {}).get("status") == "done")
    updates = _updates(lab)
    started = [u for u in updates if u["op"] == "started"]
    ended = [u for u in updates if u["op"] == "completed" and "status" in u]
    assert started and ended
    for update in started:
        datetime.fromisoformat(update["started_at"])
    for update in ended:
        datetime.fromisoformat(update["ended_at"])
    # a patch that changes no status gets no time
    requests = [u for u in updates if "request_id" in u and u["op"] == "completed"]
    assert requests and all(set(u) == {"op", "id", "request_id"} for u in requests)


def test_runs_is_true_only_while_attached(lab):
    assert not lab.runtime.runs(9)
    lab.start(prompt="hold")
    assert wait_for(lambda: lab.runtime.runs(9))
    assert not lab.runtime.runs(77)
    lab.handlers["stop"]({"session_id": 9})
    wait_for(lambda: pane(9).dead)
    assert wait_for(lambda: not lab.runtime.runs(9))


def test_snapshot_holds_the_open_requests_and_the_facts_published(lab):
    assert lab.runtime.snapshot(9) == ([], {})
    lab.start(prompt="approve")
    lab.record("agent.approval")
    assert wait_for(lambda: lab.runtime.snapshot(9)[0])
    updates, facts = lab.runtime.snapshot(9)
    # the open request's item goes whole, so a later viewer sees what is asked about
    (update,) = updates
    assert update["op"] == "started" and update["kind"] == "tool"
    assert update["id"] == "toolu_1" and update["request_id"] == "r1"
    assert update["title"]
    assert facts and set(facts) <= set(chat_items.FACT_KEYS)
    lab.runtime.on_frame({"t": "decide", "session": "9", "request_id": "r1",
                          "decision": "allow", "ack": "d1"})
    lab.record("agent.turn_ended")
    # a cleared request is not handed to a later viewer; the facts stay
    assert wait_for(lambda: lab.runtime.snapshot(9)[0] == [])
    assert lab.runtime.snapshot(9)[1] == facts


def _name_conversation(lab, agent_session_id: str, title: str) -> None:
    project = project_dir_for(str(lab.work))
    project.mkdir(parents=True, exist_ok=True)
    (project / f"{agent_session_id}.jsonl").write_text(
        json.dumps({"type": "ai-title", "aiTitle": title, "sessionId": agent_session_id}) + "\n")


def test_claude_s_conversation_title_is_spooled_once_per_change(lab):
    agent_session_id = str(uuid4())
    _name_conversation(lab, agent_session_id, "Fix the login bug")
    lab.start(prompt="hello", agent_session_id=agent_session_id)
    (titled,) = lab.record("agent.title")
    assert titled["fields"] == {"title": "Fix the login bug"}
    assert titled["agent_session_id"] == agent_session_id
    # the same title after the next turn is not sent again
    lab.runtime.on_frame({"t": "prompt", "session": "9", "text": "again", "ack": "p1"})
    lab.record("agent.turn_ended", 2)
    assert [r for r in lab.records() if r["type"] == "agent.title"] == [titled]
    # a new one is
    _name_conversation(lab, agent_session_id, "Login bug, part two")
    lab.runtime.on_frame({"t": "prompt", "session": "9", "text": "more", "ack": "p2"})
    second = lab.record("agent.title", 2)[1]
    assert second["fields"] == {"title": "Login bug, part two"}
    assert "hello" not in json.dumps(lab.records())


def test_the_answers_among_writes_are_claude_s_request_ids_and_json_rpc_ids_as_json():
    lines = [{"type": "control_response", "response": {"subtype": "success",
                                                       "request_id": "r1", "response": {}}},
             {"id": 5, "result": {"decision": "accept"}},
             {"jsonrpc": "2.0", "id": "x", "error": {"code": -32601, "message": "no"}},
             {"jsonrpc": "2.0", "id": 6, "method": "session/prompt", "params": {}},
             {"jsonrpc": "2.0", "method": "session/cancel", "params": {}},
             {"type": "user", "message": {}}]
    writes = [_Write(json.dumps(line), [], None) for line in lines]
    assert _answered_in(writes) == ["r1", "5", '"x"']
