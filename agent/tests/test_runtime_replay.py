"""The runtime against a scripted bridge over socket pairs: restarts, replays, lost acks, failed
appends and frames while the bridge is away, step by step and with no tmux. `Bridge` keeps lines
as the real bridge does: numbered, held until acknowledged, replayed after each `hello`."""
import dataclasses
import json
import socket
from datetime import UTC, datetime, timedelta

import pytest

from tests import fakes_claude as fc
from wm_agent import paths, spool, startup
from wm_agent.adapters import Outgoing, registry
from wm_agent.adapters.claude import ClaudeAdapter
from wm_agent.bridge import BridgeClient
from wm_agent.runtime import Runtime, event_id
from wm_agent.session_map import Entry, SessionMap
from wm_agent.tmux import PaneInfo

SID = 9


class Channel:
    def __init__(self):
        self.sent = []

    def send_control(self, frame):
        self.sent.append(frame)

    def ack(self, ack):
        return next((f for f in self.sent if f.get("ack") == ack), None)


class Bridge:
    def __init__(self):
        self.next_seq = 1
        self.lines: list[tuple[int, str]] = []
        self.acked = 0
        self.peer: socket.socket | None = None
        self.buf = b""
        self.writes: list[dict] = []
        self.acks: list[int] = []
        self.up = True
        self.exited = False
        # as the real bridge: the request ids of the answers written, while their request may
        # be replayed (the last line Claude had written then is not acknowledged)
        self.answered: dict[str, int] = {}

    def connect(self, _session_id) -> BridgeClient:
        if not self.up:
            raise OSError("no bridge")
        mine, theirs = socket.socketpair()
        self.peer, self.buf = mine, b""
        self._send({"hello": {"child_pid": 4321, "child_start": 1.5,
                              "next_seq": self.next_seq, "answered": list(self.answered)}})
        for seq, line in self.lines:
            if seq > self.acked:
                self._send({"seq": seq, "line": line})
        if self.exited:
            self._send({"exit": {"status": 0, "signal": None}})
        return BridgeClient(theirs)

    def _send(self, message):
        try:
            self.peer.sendall((json.dumps(message) + "\n").encode())
        except BrokenPipeError:  # the client went; it gets everything again on its connect
            self.peer.close()
            self.peer = None

    def emit(self, *lines: str) -> list[int]:
        seqs = []
        for line in lines:
            seq, self.next_seq = self.next_seq, self.next_seq + 1
            self.lines.append((seq, line))
            seqs.append(seq)
            if self.peer is not None:
                self._send({"seq": seq, "line": line})
        return seqs

    def exit(self):
        self.exited = True
        if self.peer is not None:
            self._send({"exit": {"status": 0, "signal": None}})

    def drop(self, read_first=True):
        """The connection ends; with `read_first` False, what the client sent last is lost."""
        if read_first:
            self.pump()
        self.peer.close()
        self.peer = None

    def pump(self):
        if self.peer is None:
            return
        self.peer.setblocking(False)
        try:
            while True:
                data = self.peer.recv(65536)
                if not data:
                    break
                self.buf += data
        except BlockingIOError:
            pass
        *raws, self.buf = self.buf.split(b"\n")
        for raw in raws:
            message = json.loads(raw)
            if "write" in message:
                written = json.loads(message["write"])
                self.writes.append(written)
                if written.get("type") == "control_response":
                    self.answered[written["response"]["request_id"]] = self.next_seq - 1
            elif "ack" in message:
                self.acks.append(message["ack"])
                self.acked = max(self.acked, message["ack"])
                self.answered = {r: m for r, m in self.answered.items() if m > self.acked}

    def written(self, kind=None) -> list[dict]:
        self.pump()
        return [w for w in self.writes if kind is None or w.get("type") == kind]


class Lab:
    def __init__(self, tmp_path):
        self.spool = tmp_path / "spool"
        self.bridge = Bridge()
        self.channel = Channel()
        self.map = SessionMap()
        self.now = 0.0
        self.forbidden: tuple[str, ...] = ()
        self.catalog = fc.catalog(tmp_path, models=("opus", "sonnet"),
                                  resolved={"opus": fc.MODEL, "sonnet": fc.SONNET})
        # What the runtime publishes, live and from a history read: (session, updates, facts).
        self.published: list[tuple[int, list[dict], dict | None]] = []
        # (session, ack, updates, facts, turns) of each history read `history_for` asked.
        self.replayed: list[tuple] = []
        self.runtime = self.new_runtime()

    def new_runtime(self) -> Runtime:
        return Runtime(self.channel, self.map, self.spool, connect=self.bridge.connect,
                       panes=lambda: [PaneInfo(SID, False, None, None, 100, 0)],
                       monotonic=lambda: self.now, catalog=self.catalog,
                       forbidden_modes=self.forbidden,
                       publish=lambda s, u, f: self.published.append((s, u, f)),
                       publish_replay=lambda *args: self.replayed.append(args))

    def run(self, passes=6):
        for _ in range(passes):
            self.runtime.step(0)
            self.bridge.pump()

    def later(self, seconds=6.0):
        self.now += seconds
        self.run()

    def start(self, prompt="go", mode="ask"):
        """A start: the map entry as the command writes it, then a fresh attach, which writes
        `initialize` and the prompt at once."""
        entry = Entry(session_id=SID, generation=0, pane_pid=100, origin="platform",
                      started_at=datetime.now(UTC), prompted=bool(prompt), identified=False,
                      agent_session_id=fc.SESSION, transcript_path=None, agent="claude")
        self.map.put(entry)
        self.runtime.attach(entry, mode=mode, model=fc.MODEL, effort="high", prompt=prompt,
                            fresh=True)
        self.run()

    def answer_initialize(self):
        return self.bridge.emit(fc.initialize_response("mooring-1"))[0]

    def restart(self, prompted=False):
        """The agent restarts: the runtime goes, the map is rebuilt from tmux (`prompted`: the
        pane notes that its start wrote a prompt) and every live session attached again."""
        self.runtime.close()
        self.map = SessionMap()
        self.map.rebuild([PaneInfo(SID, False, None, None, 100, 0, prompted=prompted,
                                   agent="claude")],
                         datetime.now(UTC))
        self.runtime = self.new_runtime()
        for entry in self.map.entries():
            self.runtime.attach(entry)

    def frame(self, kind, ack, **fields):
        self.runtime.on_frame({"t": kind, "session": str(SID), "ack": ack, **fields})
        self.run()
        return self.channel.ack(ack)

    def records(self, event_type=None) -> list[dict]:
        found = [json.loads(line) for path in sorted(self.spool.glob("*.jsonl"))
                 for line in path.read_text().splitlines()]
        return [r for r in found if event_type is None or r["type"] == event_type]

    def unique(self) -> list[str]:
        """The event types in order, a copy (the same event id) counted once, as core does."""
        seen, types = set(), []
        for record in self.records():
            if record["event_id"] not in seen:
                seen.add(record["event_id"])
                types.append(record["type"])
        return types


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(startup, "_fired", set())
    return Lab(tmp_path)


def test_restart_mid_turn_a_prompt_is_queued_once_the_replay_ended(lab):
    lab.start()
    lab.answer_initialize()
    lab.run()
    assert [w["type"] for w in lab.bridge.written()] == ["control_request", "user",
                                                         "control_request"]
    lab.bridge.emit(fc.system_init(), fc.assistant_text())
    lab.run()
    lab.restart()
    # before the replay arrived, and after it: the old turn still runs
    lab.runtime.on_frame({"t": "prompt", "session": str(SID), "text": "next", "ack": "p0"})
    lab.runtime.step(0)
    assert lab.channel.ack("p0")["reason"] == "busy"
    lab.run()
    assert lab.frame("prompt", "p1", text="next")["queued"] is True
    assert lab.bridge.written("user")[-1] == {
        "type": "user", "message": {"role": "user", "content": "next"},
        "parent_tool_use_id": None, "session_id": "default", "priority": "later"}
    # a request of that turn is held, not denied
    lab.bridge.emit(fc.bash("r1"))
    lab.run()
    assert lab.runtime.waiting(SID)
    assert lab.bridge.written("control_response") == []
    assert lab.frame("decide", "d1", request_id="r1", decision="allow")["ok"] is True
    assert lab.bridge.written("control_response")[0]["response"]["request_id"] == "r1"
    lab.bridge.emit(fc.result(), fc.system_init(), fc.assistant_text())
    lab.run()
    # the old turn ended and the queued prompt's opened with its first turn line
    assert lab.unique() == ["agent.identified", "agent.turn_started", "agent.approval",
                            "agent.resolved", "agent.turn_ended", "agent.turn_started"]


def test_restart_between_turns_takes_prompts_once_the_replay_ended(lab):
    lab.start()
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.result())
    lab.run()
    assert lab.bridge.acked == lab.bridge.next_seq - 2  # the last line stays
    lab.restart()
    lab.run()
    assert lab.frame("prompt", "p1", text="again")["ok"] is True
    assert lab.unique().count("agent.turn_ended") == 1


def test_claude_opening_a_turn_itself_is_spooled_as_a_turn(lab):
    lab.start(prompt=None)
    lab.answer_initialize()
    lab.run()
    _init, ask, end = lab.bridge.emit(fc.system_init(), fc.bash("r1"), fc.result())
    lab.run()
    started, approval = lab.records("agent.turn_started")[0], lab.records("agent.approval")[0]
    # an init opens no turn: the request is the turn's first line, its opener at index 0
    assert started["event_id"] == event_id(SID, 0, ask, 0)
    assert approval["event_id"] == event_id(SID, 0, ask, 1)
    assert lab.records("agent.turn_ended")[0]["event_id"] == event_id(SID, 0, end, 2)
    assert lab.unique() == ["agent.identified", "agent.turn_started", "agent.approval",
                            "agent.resolved", "agent.turn_ended"]


def test_a_failed_append_replays_the_line_through_a_new_adapter(lab, monkeypatch):
    lab.start()
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.bash("r1"))
    lab.run()
    real, failed = spool.append, []

    def append(record, where=None):
        if record["type"] == "agent.turn_ended" and not failed:
            failed.append(record)
            raise OSError("disk full")
        real(record, where)

    monkeypatch.setattr(spool, "append", append)
    lab.bridge.emit(fc.result())
    lab.run()
    assert failed
    lab.later()
    by_id = {}
    for record in lab.records():
        assert by_id.setdefault(record["event_id"], record["type"]) == record["type"]
    assert lab.unique() == ["agent.identified", "agent.turn_started", "agent.approval",
                            "agent.resolved", "agent.turn_ended"]
    assert lab.frame("prompt", "p1", text="next")["ok"] is True


def test_a_frame_while_the_bridge_is_away_is_busy_and_changes_nothing(lab):
    lab.start()
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.bash("r1"))
    lab.run()
    lab.bridge.up = False
    lab.bridge.drop()
    lab.run()
    assert lab.frame("decide", "d1", request_id="r1", decision="allow")["reason"] == "busy"
    assert lab.frame("interrupt", "i1")["reason"] == "busy"
    lab.bridge.up = True
    lab.later()
    assert lab.frame("decide", "d2", request_id="r1", decision="allow")["ok"] is True
    assert [w["response"]["request_id"] for w in lab.bridge.written("control_response")] == \
        ["r1"]


def test_an_ok_ack_waits_until_the_line_reached_the_bridge(lab, monkeypatch):
    lab.start()
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.bash("r1"))
    lab.run()
    session = lab.runtime._sessions[SID]
    real = BridgeClient.write

    def write_fails_once(self, line):
        monkeypatch.setattr(BridgeClient, "write", real)
        raise OSError("broken pipe")

    monkeypatch.setattr(BridgeClient, "write", write_fails_once)
    lab.runtime.on_frame({"t": "decide", "session": str(SID), "request_id": "r1",
                          "decision": "allow", "ack": "d1"})
    lab.run()
    assert lab.channel.ack("d1") is None and session.client is None
    lab.later()
    assert lab.channel.ack("d1")["ok"] is True
    assert lab.bridge.written("control_response")[0]["response"]["request_id"] == "r1"


def test_a_line_never_written_before_claude_exits_is_acked_stale(lab, monkeypatch):
    lab.start()
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.bash("r1"))
    lab.run()
    real = BridgeClient.write

    def write_fails_once(self, line):
        monkeypatch.setattr(BridgeClient, "write", real)
        raise OSError("broken pipe")

    monkeypatch.setattr(BridgeClient, "write", write_fails_once)
    lab.runtime.on_frame({"t": "decide", "session": str(SID), "request_id": "r1",
                          "decision": "allow", "ack": "d1"})
    lab.run()
    lab.bridge.drop()
    lab.bridge.exit()  # Claude exits while the runtime is away
    lab.later()
    assert lab.channel.ack("d1") == {"t": "ack", "ack": "d1", "ok": False, "reason": "stale"}
    assert lab.bridge.written("control_response") == []


def test_an_ack_lost_with_the_connection_is_sent_again_after_reconnect(lab):
    lab.start()
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.result(), fc.rate_limit())
    lab.run()
    target = lab.bridge.next_seq - 2
    lab.bridge.acked = 0       # the ack was in flight when the bridge dropped the client
    lab.bridge.drop(read_first=False)
    lab.run()
    lab.later()
    assert lab.bridge.acked == target


def test_restart_before_claude_answers_initialize_keeps_the_first_prompt(lab):
    lab.start(prompt="first")
    assert [w["type"] for w in lab.bridge.written()] == ["control_request", "user"]
    lab.restart()
    lab.run()
    # the prompt waits in Claude's input: nothing is written again, nothing kept on disk
    assert [w["type"] for w in lab.bridge.written()] == ["control_request", "user"]
    assert lab.map.get(SID).identified is False
    state = paths.state_dir()
    files = [f for root in (state, lab.spool) if root.exists()
             for f in root.rglob("*") if f.is_file()]
    assert all("first" not in f.read_text(errors="replace") for f in files)
    lab.answer_initialize()
    lab.run()
    assert lab.map.get(SID).identified
    lab.bridge.emit(fc.system_init(), fc.assistant_text(), fc.result())
    lab.run()
    assert lab.unique() == ["agent.identified", "agent.turn_started", "agent.turn_ended"]


def test_restart_before_claude_answers_and_it_never_does_flags_the_start(lab):
    lab.start(prompt="first")
    lab.restart()
    lab.run()
    entry = lab.map.get(SID)
    assert entry.identified is False
    startup.check(lab.map, entry.started_at + timedelta(seconds=29))
    startup.check(lab.map, entry.started_at + timedelta(seconds=30))
    timeouts = [json.loads(line) for path in spool.default_dir().glob("*.jsonl")
                for line in path.read_text().splitlines()]
    assert [r["type"] for r in timeouts] == ["wm.startup_timeout"]


def test_restart_after_claude_answered_replays_the_first_turn_once(lab):
    lab.start(prompt="first")
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.assistant_text())
    lab.run()
    assert lab.bridge.acked == 0  # the first turn runs from Claude's answer on
    lab.restart()
    lab.run()
    assert lab.map.get(SID).identified
    lab.bridge.emit(fc.result())
    lab.run()
    assert len(lab.bridge.written("user")) == 1
    assert lab.unique() == ["agent.identified", "agent.turn_started", "agent.turn_ended"]


def no_id_reused(lab):
    by_id = {}
    for record in lab.records():
        assert by_id.setdefault(record["event_id"], record["type"]) == record["type"]


def test_a_tool_running_across_a_restart_lets_its_request_go_on_its_live_result(lab):
    lab.start()
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.bash("r1"))
    lab.run()
    assert lab.frame("decide", "d1", request_id="r1", decision="allow")["ok"] is True
    lab.restart()
    lab.run()
    # the bridge names the request as answered: it is not held again
    assert not lab.runtime.waiting(SID)
    assert len(lab.bridge.written("control_response")) == 1
    lab.bridge.emit(fc.tool_result(tool_use_id="toolu_r1"))
    lab.run()
    assert not lab.runtime.waiting(SID)
    lab.bridge.emit(fc.result())
    lab.run()
    assert lab.unique().count("agent.resolved") == 1
    assert lab.unique()[-1] == "agent.turn_ended"


def test_a_failed_append_of_claudes_answer_to_initialize_still_identifies(lab, monkeypatch):
    lab.start(prompt="first")
    real, failed = spool.append, []

    def append(record, where=None):
        if record["type"] == "agent.identified" and not failed:
            failed.append(record)
            raise OSError("disk full")
        real(record, where)

    monkeypatch.setattr(spool, "append", append)
    lab.answer_initialize()
    lab.run()
    assert failed
    lab.later()
    assert lab.unique() == ["agent.identified", "agent.turn_started"]
    assert lab.map.get(SID).identified
    no_id_reused(lab)


def test_a_restart_just_after_claudes_answer_still_starts_the_first_turn(lab):
    lab.start(prompt="first")
    lab.answer_initialize()  # the agent stops before it reads the answer
    lab.restart(prompted=True)
    lab.run()
    lab.bridge.emit(fc.system_init(), fc.assistant_text(), fc.result())
    lab.run()
    assert lab.unique() == ["agent.identified", "agent.turn_started", "agent.turn_ended"]
    started = lab.records("agent.turn_started")[0]
    assert started["event_id"] == event_id(SID, 0, 1, 1)
    assert len(lab.bridge.written("user")) == 1


def test_a_replayed_turn_opener_keeps_the_ids_of_its_other_events(lab):
    lab.start(prompt=None)
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.bash("r1"))  # Claude opens a turn itself with a request
    lab.run()
    lab.restart()
    lab.run()
    no_id_reused(lab)
    assert len({r["event_id"] for r in lab.records("agent.approval")}) == 1
    assert lab.unique() == ["agent.identified", "agent.turn_started", "agent.approval"]


def test_a_restart_in_full_mode_while_the_tool_runs_writes_no_second_allow(lab):
    lab.start(mode="full")
    lab.answer_initialize()
    lab.run()
    lab.bridge.emit(fc.system_init(mode="bypassPermissions"), fc.bash("r1"))
    lab.run()
    assert [w["response"]["request_id"] for w in lab.bridge.written("control_response")] == \
        ["r1"]
    lab.restart()
    lab.run()
    lab.later()
    assert [w["response"]["request_id"] for w in lab.bridge.written("control_response")] == \
        ["r1"]
    assert not lab.runtime.waiting(SID)


def test_a_failed_append_on_the_opener_of_a_turn_claude_opens_keeps_its_start(lab, monkeypatch):
    lab.start(prompt=None)
    lab.answer_initialize()
    lab.run()
    real, failed = spool.append, []

    def append(record, where=None):
        if record["type"] == "agent.turn_started" and not failed:
            failed.append(record)
            raise OSError("disk full")
        real(record, where)

    monkeypatch.setattr(spool, "append", append)
    lab.bridge.emit(fc.bash("r1"))
    lab.run()
    assert failed
    lab.later()
    assert lab.unique() == ["agent.identified", "agent.turn_started", "agent.approval"]
    assert lab.runtime.waiting(SID)
    no_id_reused(lab)


def test_an_allow_still_waiting_when_the_adapter_is_rebuilt_is_written_once(lab, monkeypatch):
    lab.start(mode="full")
    lab.answer_initialize()
    lab.run()
    real_write, real_append, failed = BridgeClient.write, spool.append, []

    def write_fails_once(self, line):
        monkeypatch.setattr(BridgeClient, "write", real_write)
        raise OSError("broken pipe")

    def append(record, where=None):
        if record["type"] == "agent.mode" and not failed:
            failed.append(record)
            raise OSError("disk full")
        real_append(record, where)

    monkeypatch.setattr(BridgeClient, "write", write_fails_once)
    monkeypatch.setattr(spool, "append", append)
    # the allow for r1 is made live, its write fails: it waits in the runtime
    lab.bridge.emit(fc.system_init(mode="bypassPermissions"), fc.bash("r1"))
    lab.run()
    assert lab.bridge.written("control_response") == []
    # the next connection brings a line whose append fails: the adapter is rebuilt
    lab.bridge.emit(fc.system_init(mode="default"))
    lab.later()
    assert failed
    lab.later()
    assert [w["response"]["request_id"] for w in lab.bridge.written("control_response")] == \
        ["r1"]


def requested(lab, subtype):
    return [w for w in lab.bridge.written("control_request")
            if w["request"]["subtype"] == subtype]


def identified(lab):
    lab.start()
    lab.answer_initialize()
    lab.run()


def test_a_mode_frame_acks_once_claude_answers(lab):
    identified(lab)
    assert lab.frame("mode", "m1", mode="auto_edit") is None  # waits for Claude's answer
    (asked,) = requested(lab, "set_permission_mode")
    assert asked["request"]["mode"] == "acceptEdits"
    lab.bridge.emit(fc.control_success(asked["request_id"], {"mode": "acceptEdits"}))
    lab.run()
    assert lab.channel.ack("m1") == {"t": "ack", "ack": "m1", "ok": True}
    assert lab.records("agent.mode")[-1]["fields"] == {"mode": "auto_edit"}
    no_id_reused(lab)


def test_a_forbidden_or_unknown_mode_is_refused_and_writes_nothing(lab):
    lab.forbidden = ("full",)
    lab.runtime = lab.new_runtime()
    identified(lab)
    before = len(lab.bridge.written())
    assert lab.frame("mode", "m1", mode="full")["reason"] == "forbidden"
    for n, bad in enumerate(("bypassPermissions", "default", 3, None)):
        assert lab.frame("mode", f"b{n}", mode=bad)["reason"] == "bad_mode"
    assert len(lab.bridge.written()) == before


def test_a_model_frame_takes_only_a_catalog_model(lab):
    identified(lab)
    before = len(lab.bridge.written())
    for n, bad in enumerate(("haiku", "opus; rm -rf ~", fc.SONNET, 3, None)):
        assert lab.frame("model", f"b{n}", model=bad)["reason"] == "unknown_model"
    assert len(lab.bridge.written()) == before
    assert lab.frame("model", "m1", model="sonnet") is None
    (asked,) = requested(lab, "set_model")
    assert asked["request"]["model"] == "sonnet"
    lab.bridge.emit(fc.control_success(asked["request_id"], {"model": fc.SONNET}))
    lab.run()
    assert lab.channel.ack("m1")["ok"] is True
    assert [r["fields"] for r in lab.records("agent.model")] == [
        {"model": "sonnet", "effort": "high"}]


def _claude_as(monkeypatch, adapter) -> None:
    monkeypatch.setitem(registry.AGENTS, "claude",
                        dataclasses.replace(registry.AGENTS["claude"], adapter=adapter))


def test_a_model_frame_checks_its_effort_against_the_catalog(lab, monkeypatch):
    calls = []

    class Recording(ClaudeAdapter):
        def set_model(self, model, ack, effort=None):
            calls.append((model, effort))
            return super().set_model(model, ack, effort)

    _claude_as(monkeypatch, Recording)
    identified(lab)
    before = len(lab.bridge.written())
    for n, bad in enumerate(("turbo", "", 3)):
        assert lab.frame("model", f"b{n}", model="sonnet", effort=bad)["reason"] == "bad_effort"
    assert calls == []
    # a catalog effort reaches the adapter; Claude takes none live and writes nothing
    assert lab.frame("model", "e1", model="sonnet", effort="high")["reason"] == "bad_effort"
    assert calls == [("sonnet", "high")]
    assert len(lab.bridge.written()) == before
    assert lab.frame("model", "m1", model="sonnet") is None
    assert calls[-1] == ("sonnet", None)
    assert requested(lab, "set_model")[0]["request"] == {"subtype": "set_model",
                                                         "model": "sonnet"}


def test_a_history_read_goes_to_publish_replay_as_the_agent_gave_it(lab, monkeypatch):
    old = {"op": "completed", "id": "old-1", "kind": "message", "text": "", "truncated": False,
           "status": "done"}

    class Reading(ClaudeAdapter):
        def history(self, ack, after=0):
            return Outgoing(replay=[dict(old)], replay_facts={"model": "older",
                                                              "title": "From history"},
                            replay_turns=4, acks=[{"t": "ack", "ack": ack, "ok": True,
                                                   "replay": True}])

    _claude_as(monkeypatch, Reading)
    identified(lab)
    lab.bridge.emit(fc.system_init(), fc.result())
    lab.run()
    live = lab.runtime.snapshot(SID)[1]
    assert live.get("model") is not None
    lab.runtime.history_for(SID, "h1")
    lab.run()
    # no clock, and the live facts win over what the history says
    assert lab.replayed == [(SID, "h1", [old], {"title": "From history"}, 4, None)]
    assert all(u["id"] != "old-1" for _, updates, _ in lab.published for u in updates)
    assert lab.runtime.snapshot(SID)[1].get("title") is None


def test_the_adapter_maps_model_ids_from_the_catalog_before_initialize(lab):
    lab.start()
    assert lab.runtime._sessions[SID].adapter.models == (
        {"value": "opus", "resolvedModel": fc.MODEL},
        {"value": "sonnet", "resolvedModel": fc.SONNET})


def test_a_mode_ack_still_waiting_when_claude_exits_is_stale(lab):
    identified(lab)
    assert lab.frame("mode", "m1", mode="plan") is None
    lab.bridge.exit()
    lab.run()
    assert lab.channel.ack("m1") == {"t": "ack", "ack": "m1", "ok": False, "reason": "stale"}


def test_a_mode_ack_still_waiting_when_the_pane_goes_is_stale(lab):
    identified(lab)
    assert lab.frame("model", "m1", model="sonnet") is None
    lab.bridge.up = False
    lab.bridge.drop()
    lab.run()  # the runtime sees the connection end
    lab.runtime._panes = list
    lab.later()
    assert lab.channel.ack("m1")["reason"] == "stale"
    assert lab.runtime.commands(SID) is None


def test_a_rebuilt_adapter_answers_the_old_ones_acks_and_initializes_again(lab, monkeypatch):
    identified(lab)
    assert lab.frame("mode", "m1", mode="plan") is None
    real, failed = spool.append, []

    def append(record, where=None):
        if record["type"] == "agent.mode" and not failed:
            failed.append(record)
            raise OSError("disk full")
        real(record, where)

    monkeypatch.setattr(spool, "append", append)
    lab.bridge.emit(fc.status("auto"))
    lab.run()
    assert failed
    assert lab.channel.ack("m1")["reason"] == "stale"
    lab.later()
    (_, again) = requested(lab, "initialize")
    assert again["request_id"] != "mooring-1"
    assert [r["fields"] for r in lab.records("agent.mode")] == [{"mode": "auto"}]
    no_id_reused(lab)


def test_an_adopted_session_initializes_again_for_its_commands(lab):
    identified(lab)
    lab.bridge.emit(fc.system_init(), fc.result())
    lab.run()
    assert [c["name"] for c in lab.runtime.commands(SID)] == ["compact", "review"]
    lab.restart()
    lab.run()
    (_, again) = requested(lab, "initialize")
    assert again["request_id"] != "mooring-1"
    lab.bridge.emit(fc.initialize_response(again["request_id"], commands=[
        {"name": "deploy", "description": "Ship it"}]))
    lab.run()
    assert lab.runtime.commands(SID) == (
        {"name": "deploy", "description": "Ship it", "argument_hint": None},)
    assert lab.runtime.commands(SID + 1) is None
    assert lab.unique().count("agent.identified") == 1
    assert lab.records("agent.model") == []
    no_id_reused(lab)
