"""The chat service and the channel's reliable queue.

The service runs against a recording channel (no socket) and real transcript files
under a scratch `CLAUDE_CONFIG_DIR`; the reliable queue runs against fake sockets.
"""
import collections
import json
import logging
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

import wm_agent.chat
import wm_agent.chat_claude
import wm_agent.chat_frames
import wm_agent.http
from tests.test_channel import _FakeSocket, _until, no_backoff  # noqa: F401 - a fixture
from wm_agent import channel, chat_items, claude_paths, transcript
from wm_agent.adapters.claude_items import ClaudeItems
from wm_agent.chat import ChatService
from wm_agent.chat_frames import CHAT_FRAME_MAX_BYTES, History
from wm_agent.external import ExternalTracker
from wm_agent.http import CoreClient
from wm_agent.session_map import Entry, SessionMap

SID = "0b6e1f5e-5d1c-4f55-9d1e-3f9a8c7b2a10"
SID2 = "6f1d2c3b-4a59-4e8f-9b7a-1c2d3e4f5a6b"
DONE_BASE = {"t": "chat", "session": "7", "viewer": "v1"}
# The frame that ends a replay with nothing in it, and answers an attach that cannot be served.
DONE = {**DONE_BASE, "items": [], "replay_done": True}


@pytest.fixture(autouse=True)
def claude_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    return tmp_path / "claude"


# --- helpers -----------------------------------------------------------------

class RecordingChannel:
    """`send_reliable` records the parsed frame and returns True, unless `refuse`
    says how many of the next calls to refuse. `on_send` runs inside each send."""

    def __init__(self):
        self.frames = []
        self.sizes = []
        self.refuse = 0
        self.calls = 0
        self.on_send = None

    def send_reliable(self, frame, timeout):
        self.calls += 1
        if self.on_send is not None:
            self.on_send()
        if self.refuse:
            self.refuse -= 1
            return False
        self.frames.append(json.loads(frame))
        self.sizes.append(len(frame))
        return True


class FakeExternal:
    def __init__(self, paths=None):
        self.paths = paths or {}

    def transcript_path(self, session_id):
        return self.paths.get(session_id)


def project_file(tmp_path, cwd, sid):
    path = claude_paths.transcript_for(cwd, sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path


def prompt(uuid, text, sidechain=None):
    entry = {"type": "user", "uuid": uuid, "timestamp": "2000-01-01T00:00:00Z",
             "message": {"role": "user", "content": text}}
    if sidechain is not None:
        entry.update(isSidechain=True, agentId=sidechain)
    return json.dumps(entry) + "\n"


def text(msg_id, uuid, body, sidechain=None):
    entry = {"type": "assistant", "uuid": uuid, "timestamp": "2000-01-01T00:00:01Z",
             "message": {"id": msg_id, "role": "assistant",
                         "content": [{"type": "text", "text": body}]}}
    if sidechain is not None:
        entry.update(isSidechain=True, agentId=sidechain)
    return json.dumps(entry) + "\n"


def task_call(msg_id, uuid, call):
    return json.dumps({"type": "assistant", "uuid": uuid, "timestamp": "2000-01-01T00:00:01Z",
                       "message": {"id": msg_id, "role": "assistant", "content": [
                           {"type": "tool_use", "id": call, "name": "Task",
                            "input": {"description": "d", "prompt": "p"}}]}}) + "\n"


def subdir_of(main):
    return main.parent / main.stem / "subagents"


def subagent_file(main, agent_id, call, agent_type):
    subdir = subdir_of(main)
    subdir.mkdir(parents=True, exist_ok=True)
    (subdir / f"agent-{agent_id}.meta.json").write_text(
        json.dumps({"toolUseId": call, "agentType": agent_type}))
    path = subdir / f"agent-{agent_id}.jsonl"
    path.touch()
    return path


def append_lines(path, first, count, size=0, prefix="u"):
    """Prompts `<prefix><i>` with the text `m<i>` and `size` more characters."""
    with open(path, "a") as f:
        f.writelines(prompt(f"{prefix}{i}", f"m{i}" + "x" * size)
                     for i in range(first, first + count))


def append_sentinel_lines(path, sentinel, count):
    with open(path, "a") as f:
        f.writelines(prompt(f"s{i}", f"{sentinel} {i}") for i in range(count))


def line_ends(path):
    data = path.read_bytes()
    return [i + 1 for i, b in enumerate(data) if b == 0x0A]


def ids_of(frames):
    return [u["id"] for f in frames if f["t"] == "chat" for u in f["items"]]


def attach_frame(since=None, cwd="/work/project", sid=SID, session="7", viewer="v1"):
    return {"t": "chat-attach", "session": session, "viewer": viewer, "since": since,
            "cwd": cwd, "agent_session_id": sid}


def mapped(session_id, transcript_path):
    m = SessionMap()
    m.put(Entry(session_id=session_id, generation=0, pane_pid=1, origin="platform",
                started_at=datetime.now(UTC), prompted=False, identified=True,
                agent_session_id=SID, transcript_path=str(transcript_path), agent="claude"))
    return m


class BlockingSocket(_FakeSocket):
    """`send` waits on `gate`; `die()` makes the waiting send, and every later call,
    raise as a peer that went away."""

    def __init__(self):
        super().__init__()
        self.gate = threading.Event()
        self.waiting = threading.Event()
        self.dead = False

    def send(self, text):
        self.waiting.set()
        self.gate.wait()
        if self.dead:
            raise ConnectionError("gone")
        super().send(text)

    def recv(self, timeout=None):
        if self.dead:
            raise ConnectionError("gone")
        return super().recv(timeout)

    def die(self):
        self.dead = True
        self.gate.set()


# --- the reliable queue -------------------------------------------------------

@pytest.mark.usefixtures("no_backoff")
def test_chat_frames_are_never_dropped_under_backpressure():
    conn = BlockingSocket()                      # send() waits on conn.gate, records frames
    ch = channel.Channel("wss://panel.test/ws/agent", "t", connect=lambda u, t: conn,
                         queue_limit=8)
    ch.start()
    assert _until(ch.is_open)
    results: list[bool] = []
    producer = threading.Thread(target=lambda: results.extend(
        ch.send_reliable(json.dumps({"t": "chat", "n": i}), timeout=10) for i in range(200)))
    producer.start()
    for n in range(2000):
        ch.send_control({"t": "ack", "ack": str(n), "ok": True})   # floods the lossy path
    time.sleep(0.3)
    assert producer.is_alive()                   # the tailer side is blocked, not dropping
    conn.gate.set()
    producer.join(10)
    # True means taken, not yet written: the last frames leave on the pump's next pass.
    _until(lambda: sum('"chat"' in f for f in conn.sent) == 200)
    chat = [json.loads(f)["n"] for f in conn.sent if json.loads(f)["t"] == "chat"]
    assert results == [True] * 200 and chat == list(range(200))
    assert 0 < sum(json.loads(f)["t"] == "ack" for f in conn.sent) < 2000   # acks dropped
    ch.stop()


@pytest.mark.usefixtures("no_backoff")
def test_send_reliable_refuses_without_a_socket_and_after_its_timeout():
    ch = channel.Channel("wss://panel.test/ws/agent", "t", connect=lambda u, t: conn)
    assert ch.send_reliable("{}", timeout=1) is False          # never started
    conn = BlockingSocket()
    ch.start()
    assert _until(ch.is_open)
    assert ch.send_reliable(json.dumps({"n": 0}), timeout=0.2)
    assert _until(conn.waiting.is_set)          # the pump holds frame 0 in a blocked send
    taken = [ch.send_reliable(json.dumps({"n": i}), timeout=0.2)
             for i in range(1, channel.CHAT_QUEUE_MAX_FRAMES + 1)]
    started = time.monotonic()
    refused = ch.send_reliable("{}", timeout=0.2)
    assert refused is False and time.monotonic() - started >= 0.2
    assert all(taken)
    conn.gate.set()
    ch.stop()


@pytest.mark.usefixtures("no_backoff")
def test_on_open_clears_the_reliable_queue():
    first, second = BlockingSocket(), _FakeSocket()
    conns = iter([first, second])
    ch = channel.Channel("wss://panel.test/ws/agent", "t", connect=lambda u, t: next(conns))
    opened = []
    ch.on_open(lambda: opened.append(True))
    ch.start()
    assert _until(ch.is_open)
    assert ch.send_reliable(json.dumps({"t": "chat", "n": 0}), timeout=1)
    assert _until(first.waiting.is_set)          # the pump holds frame 0 in a blocked send
    assert ch.send_reliable(json.dumps({"t": "chat", "n": 1}), timeout=1)
    assert ch.send_reliable(json.dumps({"t": "chat", "n": 2}), timeout=1)
    first.die()
    assert _until(lambda: len(opened) == 2)
    assert ch.send_reliable(json.dumps({"t": "chat", "n": 3}), timeout=1)
    assert _until(lambda: second.sent)
    time.sleep(0.05)
    assert [json.loads(f)["n"] for f in second.sent if json.loads(f)["t"] == "chat"] == [3]
    assert opened == [True, True]
    ch.stop()


@pytest.mark.usefixtures("no_backoff")
def test_the_reliable_queue_is_bounded_by_bytes_and_takes_one_large_frame_when_empty():
    conn = BlockingSocket()
    ch = channel.Channel("wss://panel.test/ws/agent", "t", connect=lambda u, t: conn)
    ch.start()
    assert _until(ch.is_open)
    assert ch.send_reliable("{}", timeout=0.2)
    assert _until(conn.waiting.is_set)          # the pump holds that frame in a blocked send
    big = "x" * (channel.CHAT_QUEUE_MAX_BYTES // 2)
    assert ch.send_reliable(big, timeout=0.2) and ch.send_reliable(big, timeout=0.2)
    assert ch.send_reliable("{}", timeout=0.2) is False         # one byte over the bound
    conn.gate.set()
    assert _until(lambda: len(conn.sent) >= 3)
    conn.gate.clear()
    conn.waiting.clear()
    assert ch.send_reliable("{}", timeout=0.2)
    assert _until(conn.waiting.is_set)
    huge = "x" * (channel.CHAT_QUEUE_MAX_BYTES * 2)
    assert ch.send_reliable(huge, timeout=0.2)                   # alone in an empty queue
    assert ch.send_reliable("{}", timeout=0.2) is False
    conn.gate.set()
    ch.stop()


# --- the chat service ---------------------------------------------------------

def test_attach_replays_items_then_replay_done(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "hello"))
        f.write(text("m1", "a1", "first"))
        f.write(text("m1", "a2", "second"))
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    [frame] = ch.frames
    assert frame["replay_done"] is True
    assert [(u["id"], u["kind"], u.get("text")) for u in frame["items"]] == [
        ("p1", "user", "hello"), ("m1/0", "message", "first"), ("m1/1", "message", "second")]
    assert frame["items"][0]["fork_at"] == "p1"
    assert frame["since"] == {f"main:{SID}": main.stat().st_size}
    for update in frame["items"]:
        chat_items.check(update)


def test_reattach_after_agent_restart_with_more_than_200_new_entries_has_no_gap_and_no_duplicate(
        tmp_path):
    main = project_file(tmp_path, "/work/project", SID)      # under CLAUDE_CONFIG_DIR/projects
    append_lines(main, 0, 10)
    ch = RecordingChannel()                                  # send_reliable records and returns True
    attach = attach_frame()
    first = ChatService(ch, SessionMap(), FakeExternal())
    first.on_frame(attach)
    first.tick()
    assert ids_of(ch.frames) == [f"u{i}" for i in range(10)]
    since = ch.frames[-1]["since"]
    append_lines(main, 10, 250)
    restarted = ChatService(ch, SessionMap(), FakeExternal())   # a new agent process
    ch.frames.clear()
    restarted.on_frame({**attach, "since": since})
    for _ in range(20):
        restarted.tick()
    assert ids_of(ch.frames) == [f"u{i}" for i in range(10, 260)]


def test_resume_from_since_sends_only_later_items(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 4)
    with open(main, "a") as f:
        f.write(text("m1", "a1", "reply"))
    append_lines(main, 4, 2)
    ends = line_ends(main)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame(since={f"main:{SID}": ends[5]}))
    svc.tick()
    assert ids_of(ch.frames) == ["u5"]
    assert ch.frames[-1]["since"] == {f"main:{SID}": ends[-1]}
    ch.frames.clear()
    svc.on_frame(attach_frame(since={f"main:{SID}": ends[4]}))
    svc.tick()
    assert ids_of(ch.frames) == ["u4", "u5"]


def test_a_resume_inside_a_message_gives_its_blocks_their_ids(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "hello"))
        f.write(text("m1", "a1", "first"))
        f.write(text("m1", "a2", "second"))
    ends = line_ends(main)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame(since={f"main:{SID}": ends[1]}))   # after the message's first line
    svc.tick()
    items = {u["id"]: u["text"] for u in ch.frames[0]["items"]}
    assert items == {"m1/0": "first", "m1/1": "second"}
    ch.frames.clear()
    svc.on_frame(attach_frame(since={f"main:{SID}": ends[2]}))   # at the end: m1 may go on
    svc.tick()
    assert {u["id"]: u["text"] for u in ch.frames[0]["items"]} == {
        "m1/0": "first", "m1/1": "second"}
    with open(main, "a") as f:
        f.write(text("m2", "b1", "third"))
    ch.frames.clear()
    svc.on_frame(attach_frame(since={f"main:{SID}": ends[2]}))   # another message follows
    svc.tick()
    assert {u["id"]: u["text"] for u in ch.frames[0]["items"]} == {"m2/0": "third"}


def test_subagent_lines_go_under_their_call_after_the_main_file(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "go"))
        f.write(task_call("m1", "a1", "toolu_1"))
        f.write(prompt("p2", "meanwhile"))
    sub = subagent_file(main, "x1", "toolu_1", "Explore")
    with open(sub, "a") as f:
        f.write(prompt("s1", "look", sidechain="x1"))
        f.write(text("m2", "s2", "found", sidechain="x1"))
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    items = [u for f in ch.frames for u in f["items"]]
    assert [u["id"] for u in items] == ["p1", "toolu_1", "p2", "s1", "m2/0"]
    assert [u.get("parent") for u in items] == [None, None, None, "toolu_1", "toolu_1"]
    # A resume that starts after the call keeps the run's lines under it.
    with open(sub, "a") as f:
        f.write(text("m3", "s3", "more", sidechain="x1"))
    ch.frames.clear()
    since = {f"main:{SID}": main.stat().st_size, "subagent:x1": line_ends(sub)[1]}
    svc.on_frame(attach_frame(since=since))
    svc.tick()
    # The call is not fed again: a bare start, which takes nothing from the item the viewer
    # holds, keeps the line under it.
    assert next(u for f in ch.frames for u in f["items"]) == {
        "op": "started", "id": "toolu_1", "kind": "subagent", "agent_type": "Explore"}
    assert [(u["id"], u.get("parent")) for f in ch.frames for u in f["items"]][1:] == [
        ("m3/0", "toolu_1")]


def test_a_chat_frame_names_its_session_and_viewer_and_carries_no_lines(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 3)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    [frame] = ch.frames
    assert set(frame) == {"t", "session", "viewer", "items", "since", "replay_done"}
    assert (frame["t"], frame["session"], frame["viewer"]) == ("chat", "7", "v1")


def test_no_transcript_content_in_any_core_request_or_log(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    main = project_file(tmp_path, "/work/project", SID)
    append_sentinel_lines(main, "SENTINEL-TRANSCRIPT-7f3a", count=30)
    core = []                                     # every CoreClient.request made by ANY instance
    monkeypatch.setattr(wm_agent.http.CoreClient, "request",
                        lambda self, *a, **k: core.append((a, k)) or (200, {}))
    # a real ExternalTracker over a real CoreClient, so a core call from the chat path would be
    # recorded
    svc = ChatService(RecordingChannel(), SessionMap(),
                      ExternalTracker(CoreClient("http://127.0.0.1:1", "t")),
                      live=lambda session_id: session_id == 9)
    svc.on_frame(attach_frame())
    svc.on_frame(attach_frame(session="9"))
    svc.on_frame({"t": "history-list", "viewer": "h1"})
    svc.on_frame(attach_frame(sid="../../etc/passwd", session="8"))   # a refusal logs a line
    svc.tick()
    svc.publish(9, [{"op": "started", "id": "x1", "kind": "message",
                     "text": "SENTINEL-LIVE-c41d"}], {"title": "SENTINEL-TITLE-0b2e"})
    for _ in range(5):
        svc.tick()
    sent = json.dumps(svc._channel.frames)
    for sentinel in ("SENTINEL-TRANSCRIPT-7f3a", "SENTINEL-LIVE-c41d", "SENTINEL-TITLE-0b2e"):
        assert sentinel in sent                   # it did stream
        assert sentinel not in json.dumps(core, default=str)
        assert sentinel not in caplog.text
    assert "/work/project" not in caplog.text
    # chat.py never imports the core client at all (the heartbeat/forwarder half is
    # test_no_transcript_text_reaches_core against a real core)
    assert "wm_agent.http" not in Path(wm_agent.chat.__file__).read_text()


def test_history_list_round_trip():
    def slow_scan(limit):
        assert limit == 50
        time.sleep(1)
        return [
            {"agent": "claude", "agent_session_id": SID, "cwd": "/a", "title": "one",
             "last_at": datetime(2026, 11, 20, 9, 30, tzinfo=UTC), "extra": "dropped",
             "account": None},
            {"agent": "codex", "agent_session_id": "thread-1", "cwd": "/b", "title": None,
             "last_at": "2026-11-19T08:00:00+00:00", "account": 2},
        ]

    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), scan=slow_scan)
    started = time.monotonic()
    svc.on_frame({"t": "history-list", "viewer": "h1"})
    assert time.monotonic() - started < 0.05
    assert ch.frames == []
    svc.tick()
    # the list is read on a thread of its own: the chat loop does not wait for it
    assert time.monotonic() - started < 0.5 and ch.frames == []
    assert _until(lambda: ch.frames, timeout=5)
    assert ch.frames == [{"t": "history", "viewer": "h1", "items": [
        {"agent": "claude", "agent_session_id": SID, "cwd": "/a", "title": "one",
         "last_at": "2026-11-20T09:30:00+00:00", "account": None},
        {"agent": "codex", "agent_session_id": "thread-1", "cwd": "/b", "title": None,
         "last_at": "2026-11-19T08:00:00+00:00", "account": 2},
    ]}]


def test_history_list_drops_a_viewers_duplicate_while_one_is_pending():
    gate = threading.Event()
    scans = []

    def scan(limit):
        scans.append(limit)
        gate.wait(5)
        return []

    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), scan=scan)
    for viewer in ("h1", "h1", "h1", "h2"):
        svc.on_frame({"t": "history-list", "viewer": viewer})
    svc.tick()
    gate.set()
    assert _until(lambda: len(ch.frames) == 2, timeout=5)
    assert sorted(f["viewer"] for f in ch.frames) == ["h1", "h2"] and len(scans) == 2
    svc.on_frame({"t": "history-list", "viewer": "h1"})   # answered: asked again
    svc.tick()
    assert _until(lambda: len(ch.frames) == 3, timeout=5)


def test_chat_attach_never_reads_outside_the_projects_dir(tmp_path, monkeypatch):
    reads = []
    real_read = transcript._read_at
    monkeypatch.setattr(transcript, "_read_at",
                        lambda path, offset, size: reads.append(path) or real_read(
                            path, offset, size))
    elsewhere = tmp_path / "elsewhere.jsonl"
    append_lines(elsewhere, 0, 5)
    inside = project_file(tmp_path, "/work/project", SID)
    inside.unlink()
    inside.symlink_to(elsewhere)                 # a link out of the projects dir
    not_jsonl = project_file(tmp_path, "/work/other", SID2).with_suffix(".txt")
    append_lines(not_jsonl, 0, 5)
    cases = [
        (SessionMap(), FakeExternal(), attach_frame(sid="../../etc/passwd")),
        (SessionMap(), FakeExternal(), attach_frame(sid="not-a-uuid")),
        (mapped(7, elsewhere), FakeExternal(), attach_frame()),
        (SessionMap(), FakeExternal({7: str(elsewhere)}), attach_frame()),
        (SessionMap(), FakeExternal(), attach_frame()),                  # the symlink
        (mapped(7, not_jsonl), FakeExternal(), attach_frame(sid=SID2)),
    ]
    for session_map, external, frame in cases:
        ch = RecordingChannel()
        svc = ChatService(ch, session_map, external)
        svc.on_frame(frame)
        for _ in range(3):
            svc.tick()
        assert ch.frames == [DONE], frame        # answered, and nothing read
        assert svc._attachments == {}
    assert reads == []


def test_an_attach_it_cannot_serve_is_answered_with_an_empty_replay_done(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    outside = tmp_path / "outside.jsonl"
    append_lines(outside, 0, 2)

    def raising(resolve, readable):
        raise OSError("no")

    cases = [
        (ChatService(RecordingChannel(), SessionMap(), FakeExternal()),
         attach_frame(sid="not-a-uuid"), False),
        (ChatService(RecordingChannel(), mapped(7, outside), FakeExternal()),
         attach_frame(), False),
        (ChatService(RecordingChannel(), SessionMap(), FakeExternal(), tailer_factory=raising),
         attach_frame(), False),
        (ChatService(RecordingChannel(), SessionMap(), FakeExternal()),
         attach_frame(sid=None), True),          # waits for the session to name its id
    ]
    item = {"op": "started", "id": "x", "kind": "message", "text": "t"}
    for svc, frame, kept in cases:
        svc.on_frame(frame)
        svc.publish(7, [item], None)
        svc.tick()
        svc.tick()
        # One that waits takes what was published since its frame came.
        assert svc._channel.frames == [DONE] + ([{**DONE_BASE, "items": [item]}] if kept
                                                else []), frame
        assert bool(svc._attachments) is kept, frame
    # A refused send is sent again: the answer is never lost.
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame(sid="not-a-uuid"))
    ch.refuse = 1
    for _ in range(3):
        svc.tick()
    assert ch.frames == [DONE] and svc._attachments == {}


@pytest.mark.parametrize("agent", ["nope", ""])
def test_attach_for_an_unknown_agent_is_refused(tmp_path, agent):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    sessions = SessionMap()
    sessions.put(Entry(session_id=7, generation=0, pane_pid=1, origin="platform",
                       started_at=datetime.now(UTC), prompted=False, identified=True,
                       agent_session_id=SID, transcript_path=str(main), agent=agent))
    ch = RecordingChannel()
    svc = ChatService(ch, sessions, FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    svc.tick()
    assert ch.frames == [DONE]
    assert svc._attachments == {}


def test_an_attach_without_an_id_is_served_once_the_session_names_one(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    session_map = SessionMap()
    session_map.put(Entry(session_id=7, generation=0, pane_pid=1, origin="platform",
                          started_at=datetime.now(UTC), prompted=False, identified=False,
                          agent_session_id=None, transcript_path=None, agent="claude"))
    live = {"on": True}
    ch = RecordingChannel()
    svc = ChatService(ch, session_map, FakeExternal(), live=lambda _: live["on"])
    svc.on_frame(attach_frame(sid=None))
    svc.tick()
    assert ch.frames == [DONE]
    svc.publish(7, [{"op": "started", "id": "u1", "kind": "user", "text": "m1"}], None)
    svc.tick()                                   # live items flow before the id is known
    assert ids_of(ch.frames) == ["u1"] and "since" not in ch.frames[-1]
    session_map.update(7, agent_session_id=SID, transcript_path=str(main))
    svc.tick()
    assert ids_of(ch.frames[2:]) == ["u0", "u1"]
    assert ch.frames[-1]["since"] == {f"main:{SID}": main.stat().st_size}
    assert all("replay_done" not in f for f in ch.frames[1:])
    live["on"] = False
    append_lines(main, 2, 1)
    svc.tick()
    assert ids_of(ch.frames[3:]) == ["u2"]
    # An external session names its transcript through the tracker.
    other = project_file(tmp_path, "/work/other", SID2)
    append_lines(other, 50, 1)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal({7: str(other)}))
    svc.on_frame(attach_frame(sid=None))
    svc.tick()
    svc.tick()
    assert ch.frames[0] == DONE and ids_of(ch.frames) == ["u50"]


def test_a_planted_symlink_beside_the_main_file_is_never_read(tmp_path, monkeypatch):
    secret = tmp_path / "credentials.json"
    secret.write_text(json.dumps({"token": "SENTINEL-SECRET-91c2"}) + "\n")
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    subdir = main.parent / SID / "subagents"
    subdir.mkdir(parents=True)
    (subdir / "agent-x.jsonl").symlink_to(secret)        # a subagent file out of projects
    real_sub = subdir / "agent-y.jsonl"
    append_lines(real_sub, 10, 1)
    (subdir / "agent-y.meta.json").symlink_to(secret)    # its meta, out of projects
    older = main.parent / f"{SID2}.jsonl"
    older.symlink_to(secret)                             # an older main `since` names
    reads = []
    real_read = transcript._read_at
    monkeypatch.setattr(transcript, "_read_at",
                        lambda path, offset, size: reads.append(Path(path)) or real_read(
                            path, offset, size))
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame(since={f"main:{SID2}": 0, "subagent:x": 0}))
    for _ in range(3):
        svc.tick()
    with open(secret, "a") as f:
        f.write("{}\n")
    svc.tick()
    assert "SENTINEL-SECRET-91c2" not in json.dumps(ch.frames)
    assert sorted(ids_of(ch.frames)) == ["u0", "u1", "u10"]
    assert {p.name for p in reads} <= {f"{SID}.jsonl", "agent-y.jsonl"}
    assert secret not in reads and older not in reads


def test_a_heavy_session_goes_out_over_many_passes_with_progress_per_frame(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 20)
    subdir = main.parent / SID / "subagents"
    subdir.mkdir(parents=True)
    subs = [subdir / f"agent-a{n:02d}.jsonl" for n in range(24)]
    for n, sub in enumerate(subs):                       # 24 files of ~400 KB, ~9.6 MB in all
        append_lines(sub, 0, 200, size=2000, prefix=f"a{n:02d}-")
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    per_pass, bytes_per_pass, progress = [], [], []
    for _ in range(200):
        before = len(ch.frames)
        svc.tick(lambda: progress.append(len(ch.frames)))
        per_pass.append(len(ch.frames) - before)
        bytes_per_pass.append(sum(ch.sizes[before:]))
        if per_pass[-1] == 0 and len(per_pass) > 1:
            break
    # The replay (the first 4 MiB) goes at about 1 MiB a pass and ends with its marker; what
    # the replay did not reach follows at the live rate.
    marker = next(i for i, frame in enumerate(ch.frames) if frame.get("replay_done"))
    replay_passes = next(n for n in range(len(per_pass)) if sum(per_pass[:n + 1]) > marker) + 1
    assert 4 <= replay_passes <= 5
    for n in range(replay_passes):
        assert per_pass[n] <= wm_agent.chat.REPLAY_FRAMES_PER_PASS
        assert (bytes_per_pass[n]
                < wm_agent.chat.REPLAY_BYTES_PER_PASS + wm_agent.chat_frames.CHAT_FRAME_MAX_BYTES)
    live = per_pass[replay_passes:]
    assert max(live) <= wm_agent.chat.FRAMES_PER_PASS
    assert sum(1 for n in live if n) > 3                 # spread over many passes
    for n in range(1, len(ch.frames) + 1):               # progress after every frame sent
        assert n in progress
    ids = ids_of(ch.frames)
    assert len(ids) == len(set(ids)) == 20 + 24 * 200
    for n in range(24):
        own = [i for i in ids if i.startswith(f"a{n:02d}-")]
        assert own == [f"a{n:02d}-{i}" for i in range(200)]


def test_a_malformed_attach_is_dropped(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 3)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    for bad in ({"session": "cs-7"}, {"session": 7}, {"viewer": None}, {"since": [1]},
                {"since": {"main:x": -1}}, {"since": {"main:x": True}}, {"cwd": None},
                {"agent_session_id": 7}):
        svc.on_frame({**attach_frame(), **bad})
    svc.tick()
    assert ch.frames == []


def test_chat_attach_resolves_a_cwd_with_spaces_dots_and_unicode(tmp_path):
    cwd = "/work/video production/v1.2/проект"
    main = project_file(tmp_path, cwd, SID)
    assert main == claude_paths.transcript_for(cwd, SID)
    append_lines(main, 0, 4)
    other = project_file(tmp_path, "/work/video-production/v1-2", SID2)
    append_lines(other, 100, 4)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame(cwd=cwd))
    svc.tick()
    assert ids_of(ch.frames) == ["u0", "u1", "u2", "u3"]


def test_the_session_map_path_wins_and_a_missing_one_falls_through(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    resumed = project_file(tmp_path, "/work/original", SID2)
    append_lines(resumed, 50, 2)
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, resumed), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert ids_of(ch.frames) == ["u50", "u51"]
    assert list(ch.frames[-1]["since"]) == [f"main:{SID2}"]

    ch = RecordingChannel()
    gone = resumed.parent / f"{SID}-missing.jsonl"
    svc = ChatService(ch, mapped(7, gone), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert ids_of(ch.frames) == ["u0", "u1"]


def test_a_live_session_follows_its_newest_transcript_after_clear(tmp_path):
    first = project_file(tmp_path, "/work/project", SID)
    append_lines(first, 0, 2)
    session_map = mapped(7, first)
    ch = RecordingChannel()
    svc = ChatService(ch, session_map, FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert [u.get("fork_at") for u in ch.frames[0]["items"]] == ["u0", "u1"]
    second = project_file(tmp_path, "/work/project", SID2)
    append_lines(second, 100, 3)
    session_map.update(7, transcript_path=str(second))
    ch.frames.clear()
    svc.tick()
    [frame] = ch.frames
    assert frame["items"][:2] == [{"op": "completed", "id": "u0", "fork_at": None},
                                  {"op": "completed", "id": "u1", "fork_at": None}]
    assert [u["id"] for u in frame["items"][2:]] == ["u100", "u101", "u102"]
    assert [u["fork_at"] for u in frame["items"][2:]] == ["u100", "u101", "u102"]
    assert frame["since"][f"main:{SID2}"] == second.stat().st_size


def test_frames_are_capped_by_bytes_and_a_refused_send_is_resent_first(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 200, size=3000)        # ~600 KB
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    ch.refuse = 1
    svc.tick()
    assert ch.frames == [] and ch.calls == 1     # the pass stops at the refused frame
    svc.tick()
    assert len(ch.frames) >= 3
    assert all(size <= CHAT_FRAME_MAX_BYTES for size in ch.sizes)
    assert ids_of(ch.frames) == [f"u{i}" for i in range(200)]
    # Only the batch's last frame carries `since`, past every item: a resume from it
    # misses nothing and sends nothing again.
    assert ["since" in frame for frame in ch.frames] == [False] * (len(ch.frames) - 1) + [True]
    resumed = RecordingChannel()
    again = ChatService(resumed, SessionMap(), FakeExternal())
    again.on_frame(attach_frame(since=ch.frames[-1]["since"]))
    again.tick()
    assert ids_of(resumed.frames) == []

    append_lines(main, 200, 100, size=3000)
    ch.frames.clear()
    ch.refuse = 1
    svc.tick()                                   # polled, its first frame refused
    assert ch.frames == []
    svc.tick()                                   # the same items again, nothing re-polled
    svc.tick()
    assert ids_of(ch.frames) == [f"u{i}" for i in range(200, 300)]


def test_a_single_item_larger_than_the_cap_goes_alone(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 1)
    with open(main, "a") as f:
        f.write(prompt("big", "\U0001F600" * chat_items.TEXT_MAX_CHARS))   # ~393 KB as JSON
    append_lines(main, 2, 1)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert [[u["id"] for u in f["items"]] for f in ch.frames] == [["u0"], ["big"], ["u2"]]
    assert ch.sizes[1] > CHAT_FRAME_MAX_BYTES
    assert ch.sizes[0] <= CHAT_FRAME_MAX_BYTES and ch.sizes[2] <= CHAT_FRAME_MAX_BYTES


def test_tailing_stops_on_detach_and_on_connect(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    for stop in ("detach", "connect"):
        ch = RecordingChannel()
        svc = ChatService(ch, SessionMap(), FakeExternal())
        svc.on_frame(attach_frame())
        svc.on_frame(attach_frame(viewer="v2"))
        svc.tick()
        assert {f["viewer"] for f in ch.frames} == {"v1", "v2"}
        if stop == "detach":
            svc.on_frame({"t": "chat-detach", "session": "7", "viewer": "v1"})
        else:
            svc.on_frame(attach_frame(viewer="v3"))
            svc.on_connect()                      # also drops the attach not yet handled
        ch.frames.clear()
        append_lines(main, 2 + 2 * (stop == "connect"), 2)
        svc.tick()
        viewers = {f["viewer"] for f in ch.frames}
        assert viewers == ({"v2"} if stop == "detach" else set()), stop


def test_a_second_attach_for_the_same_viewer_replaces_the_first(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 4)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    ch.frames.clear()
    svc.on_frame(attach_frame(since={f"main:{SID}": line_ends(main)[1]}))
    svc.tick()
    svc.tick()
    assert ids_of(ch.frames) == ["u2", "u3"]
    assert len(svc._attachments) == 1


def test_run_ticks_and_reports_progress_until_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(wm_agent.chat, "CHAT_POLL_SECONDS", 0.01)
    svc = ChatService(RecordingChannel(), SessionMap(), FakeExternal())
    ticks = collections.Counter()
    monkeypatch.setattr(svc, "tick", lambda on_progress: ticks.update(["tick"]) or 1 / 0)
    stop = threading.Event()
    thread = threading.Thread(target=svc.run, args=(stop, lambda: ticks.update(["progress"])))
    thread.start()
    assert _until(lambda: ticks["progress"] >= 3)
    stop.set()
    thread.join(2)
    assert not thread.is_alive() and ticks["tick"] >= 3


def test_every_accepted_attach_ends_its_replay_with_one_replay_done(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())                         # an empty transcript
    svc.tick()
    assert ch.frames == [{**DONE, "since": {f"main:{SID}": 0}}]
    append_lines(main, 0, 3)
    svc.tick()
    assert [len(f["items"]) for f in ch.frames] == [0, 3]       # live items, no second marker
    assert "replay_done" not in ch.frames[1]
    ch.frames.clear()
    svc.on_frame(attach_frame())                         # with lines: on its last frame
    svc.tick()
    assert [(len(f["items"]), f.get("replay_done")) for f in ch.frames] == [(3, True)]
    ch.frames.clear()
    since = {f"main:{SID}": main.stat().st_size}
    svc.on_frame(attach_frame(since=since))              # a resume with nothing new
    svc.tick()
    assert ch.frames == [{**DONE, "since": since}]


def test_a_replay_of_many_subagent_files_goes_in_one_pass_and_live_lines_at_the_live_rate(
        tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.writelines(task_call(f"m{n}", f"c{n}", f"toolu_{n}") for n in range(120))
    for n in range(120):
        sub = subagent_file(main, f"a{n:03d}", f"toolu_{n}", None)
        append_lines(sub, 0, 3, prefix=f"a{n:03d}-")
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert ch.frames[-1].get("replay_done") is True
    ids = ids_of(ch.frames)
    assert len(ids) == 120 + 120 * 3
    assert len(ch.frames[-1]["since"]) == 121
    for n in range(120):
        append_lines(subdir_of(main) / f"agent-a{n:03d}.jsonl", 3, 1, size=8000,
                     prefix=f"a{n:03d}-")
    ch.frames.clear()
    per_pass = []
    for _ in range(40):
        before = len(ch.frames)
        svc.tick()
        per_pass.append(len(ch.frames) - before)
    assert max(per_pass) <= wm_agent.chat.FRAMES_PER_PASS
    assert len(ids_of(ch.frames)) == 120


def test_live_session_takes_published_items_after_replay(tmp_path, monkeypatch):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: True)
    ch.on_send = lambda: svc.publish(7, [{"op": "started", "id": "live1", "kind": "message",
                                          "text": "now"}], None)
    svc.on_frame(attach_frame())
    svc.tick()                                   # the replay; publishes while it is sent
    ch.on_send = None
    svc.tick()
    assert [f.get("replay_done") for f in ch.frames] == [True, None]
    assert ids_of(ch.frames) == ["u0", "u1", "live1"]
    polls = []
    monkeypatch.setattr(transcript.Tailer, "poll", lambda self, n: polls.append(n) or [])
    append_lines(main, 2, 2)
    for _ in range(3):
        svc.tick()
    assert polls == [] and ids_of(ch.frames) == ["u0", "u1", "live1"]


def test_published_items_for_an_unattached_session_are_dropped(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True)
    item = [{"op": "started", "id": "x1", "kind": "message", "text": "t"}]
    svc.publish(7, item, {"model": "m"})             # nobody attached yet
    svc.on_frame(attach_frame())
    svc.tick()
    svc.publish(8, item, {"model": "m"})             # another session
    svc.on_frame({"t": "chat-detach", "session": "7", "viewer": "v1"})
    svc.tick()
    svc.publish(7, item, None)                       # detached
    svc.tick()
    assert ch.frames == [{**DONE, "since": {f"main:{SID}": 0}}]
    assert main.exists()


def test_external_session_tails_its_transcript(tmp_path):
    main = project_file(tmp_path, "/work/elsewhere", SID)
    append_lines(main, 0, 1)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal({7: str(main)}), live=lambda _: False)
    svc.on_frame(attach_frame(cwd="/not/its/folder"))
    svc.tick()
    append_lines(main, 1, 2)
    svc.tick()
    assert ids_of(ch.frames) == ["u0", "u1", "u2"]
    assert ch.frames[-1]["since"] == {f"main:{SID}": main.stat().st_size}


def test_source_switches_when_the_runtime_lets_go(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "start"))
    live = {"on": True}
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: live["on"])
    svc.on_frame(attach_frame())
    svc.tick()
    since = ch.frames[-1]["since"]
    # The runtime runs a turn: Claude writes it to the transcript and the runtime publishes it.
    turn = [prompt("p2", "next"), text("m1", "a1", "one"), text("m1", "a2", "two")]
    runtime_items = ClaudeItems(SID)
    published = [u for line_ in turn for u in runtime_items.feed(json.loads(line_))]
    with open(main, "a") as f:
        f.write("".join(turn[:2]))
    svc.publish(7, published[:2], None)
    svc.tick()
    assert ids_of(ch.frames[1:]) == ["p2", "m1/0"] and "since" not in ch.frames[1]
    # The session ends mid-message: the tail goes on from where the live view began.
    with open(main, "a") as f:
        f.write(turn[2])
    live["on"] = False
    svc.tick()
    tail = ch.frames[2:]
    assert ids_of(tail) == ["p2", "m1/0", "m1/1"]
    assert {u["id"]: u for u in published} == {u["id"]: u for f in tail for u in f["items"]}
    assert since == {f"main:{SID}": line_ends(main)[0]}
    assert tail[-1]["since"] == {f"main:{SID}": main.stat().st_size}


def test_dropped_published_updates_come_from_the_transcript(tmp_path, monkeypatch):
    monkeypatch.setattr(wm_agent.chat, "PUBLISHED_MAX_UPDATES", 3)
    main = project_file(tmp_path, "/work/project", SID)
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: True)
    svc.on_frame(attach_frame())
    svc.tick()
    append_lines(main, 0, 5)
    for i in range(5):
        svc.publish(7, [{"op": "started", "id": f"u{i}", "kind": "user", "text": f"m{i}"}], None)
    svc.tick()
    svc.tick()
    # u3 overflowed the queue: it and all before it come from the transcript, and u4,
    # published after, waits until it was read.
    assert ids_of(ch.frames) == ["u0", "u1", "u2", "u3", "u4", "u4"]
    assert ch.frames[-2]["since"] == {f"main:{SID}": main.stat().st_size}
    append_lines(main, 5, 1)                     # live again: no read
    svc.tick()
    assert ids_of(ch.frames) == ["u0", "u1", "u2", "u3", "u4", "u4"]


def test_a_frame_made_from_the_transcript_carries_since_and_a_live_one_does_not(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 1)
    live = {"on": False}
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: live["on"])
    svc.on_frame(attach_frame())
    svc.tick()
    append_lines(main, 1, 1)
    svc.tick()
    live["on"] = True
    svc.publish(7, [{"op": "started", "id": "x1", "kind": "message", "text": "t"}], None)
    svc.tick()
    assert ["since" in f for f in ch.frames] == [True, True, False]


def test_facts_ride_the_frame_when_they_change(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(json.dumps({"type": "ai-title", "aiTitle": "First title"}) + "\n")
        f.write(prompt("p1", "hi"))
    live = {"on": False}
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: live["on"])
    svc.on_frame(attach_frame())
    svc.tick()
    assert ch.frames[0]["facts"] == {"title": "First title"}
    append_lines(main, 0, 1)                     # no fact changes
    svc.tick()
    assert "facts" not in ch.frames[1]
    with open(main, "a") as f:
        f.write(json.dumps({"type": "custom-title", "customTitle": "Mine"}) + "\n")
    svc.tick()
    assert ch.frames[2] == {**DONE_BASE, "items": [], "facts": {"title": "Mine"},
                            "since": {f"main:{SID}": main.stat().st_size}}
    live["on"] = True                            # the runtime knows no title: none is cleared
    svc.publish(7, [], {"model": "claude-x", "context_tokens": 10})
    svc.tick()
    assert ch.frames[3]["facts"] == {"model": "claude-x", "context_tokens": 10}
    svc.publish(7, [], {"context_tokens": None})  # a compaction clears it
    svc.tick()
    assert ch.frames[4]["facts"] == {"context_tokens": None}
    svc.publish(7, [], {"context_tokens": None})
    svc.tick()
    assert len(ch.frames) == 5


def test_publish_never_blocks(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 1)
    gate, waiting = threading.Event(), threading.Event()

    class BlockingChannel(RecordingChannel):
        def send_reliable(self, frame, timeout):
            waiting.set()
            gate.wait(10)
            return super().send_reliable(frame, timeout)

    ch = BlockingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: True)
    svc.on_frame(attach_frame())
    thread = threading.Thread(target=svc.tick)
    thread.start()
    assert waiting.wait(5)                       # the run loop is held in a send
    started = time.monotonic()
    for i in range(100):
        svc.publish(7, [{"op": "started", "id": f"x{i}", "kind": "message", "text": "t"}],
                    {"model": "m"})
    assert time.monotonic() - started < 0.5
    gate.set()
    thread.join(5)
    svc.tick()
    assert ids_of(ch.frames) == ["u0"] + [f"x{i}" for i in range(100)]


HEADLESS = Path(__file__).parent / "fixtures" / "claude" / "transcripts" / "headless-sdk-cli.jsonl"


def test_headless_transcript_tails(tmp_path):
    main = project_file(tmp_path, "/work/app", SID)
    lines = HEADLESS.read_text().splitlines(keepends=True)
    main.write_text("".join(lines[:3]))
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame(cwd="/work/app"))
    svc.tick()
    assert [u["kind"] for u in ch.frames[0]["items"]] == ["user"]
    assert "facts" not in ch.frames[0]
    ch.frames.clear()
    with open(main, "a") as f:
        f.writelines(lines[3:])
    svc.tick()
    [frame] = ch.frames
    assert [u["kind"] for u in frame["items"]] == ["message"]
    assert frame["facts"]["title"] == "Rename utils helper"
    assert frame["facts"]["model"] == "claude-opus-5-5"


def test_a_live_attach_gets_what_the_replay_did_not_reach_then_stands_still(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 50, size=40_000)                  # ~2 MB, past the replay's 1 MiB
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: True)
    svc.on_frame(attach_frame())
    svc.tick()
    svc.publish(7, [{"op": "started", "id": "live1", "kind": "message", "text": "now"}], None)
    for _ in range(30):
        svc.tick()
    # every entry, and the live item only after them: the browser lists items as first seen
    assert ids_of(ch.frames) == [f"u{i}" for i in range(50)] + ["live1"]
    assert ch.frames[-2]["since"] == {f"main:{SID}": main.stat().st_size}
    append_lines(main, 50, 1)                               # the live turn: not tailed
    for _ in range(3):
        svc.tick()
    assert ids_of(ch.frames)[-1] == "live1"


def test_a_resume_with_an_old_since_during_a_long_live_turn_misses_nothing(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 3)
    since = {f"main:{SID}": main.stat().st_size}
    append_lines(main, 3, 50, size=40_000)                  # the turn the viewer missed
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: True)
    svc.on_frame(attach_frame(since=since))
    for _ in range(30):
        svc.tick()
    assert ids_of(ch.frames) == [f"u{i}" for i in range(3, 53)]
    assert [f.get("replay_done") for f in ch.frames].count(True) == 1


def test_requests_and_facts_published_before_an_attach_reach_it(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "run it"))
    open_requests = [{"op": "completed", "id": "toolu_1", "request_id": "r1"}]
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: True,
                      snapshot=lambda s: (open_requests, {"model": "claude-x", "mode": None})
                      if s == 7 else ([], {}))
    svc.on_frame(attach_frame())
    # published between the attach frame and the run loop: kept, not dropped
    svc.publish(7, [{"op": "completed", "id": "toolu_2", "request_id": None}], None)
    svc.tick()
    svc.tick()
    assert ch.frames[0]["replay_done"] is True and ids_of(ch.frames[:1]) == ["p1"]
    assert ch.frames[1:] == [
        {**DONE_BASE, "items": open_requests, "facts": {"model": "claude-x"}},
        {**DONE_BASE, "items": [{"op": "completed", "id": "toolu_2", "request_id": None}]}]
    svc.tick()                                               # the snapshot goes out once
    assert len(ch.frames) == 3


def test_the_snapshot_holds_what_stood_at_the_attach_not_what_the_buffer_brings(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "run it"))
    requests: list[dict] = []
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: True,
                      snapshot=lambda s: (list(requests), {}))
    svc.on_frame(attach_frame())
    # The runtime asks after the attach and before the run loop's next pass: the request
    # follows the item it patches, from the buffer, and is not sent ahead of it.
    asked = [{"op": "started", "id": "toolu_1", "kind": "tool", "name": "Bash"},
             {"op": "completed", "id": "toolu_1", "request_id": "r1"}]
    requests.append(asked[1])
    svc.publish(7, asked, None)
    svc.tick()
    svc.tick()
    assert ids_of(ch.frames[:1]) == ["p1"]
    assert ch.frames[1:] == [{**DONE_BASE, "items": asked}]


def test_an_overflow_keeps_the_latest_request_patch_of_each_item(tmp_path, monkeypatch):
    monkeypatch.setattr(wm_agent.chat, "PUBLISHED_MAX_UPDATES", 4)
    main = project_file(tmp_path, "/work/project", SID)
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: True)
    svc.on_frame(attach_frame())
    svc.tick()
    append_lines(main, 0, 4)
    svc.publish(7, [{"op": "started", "id": "u0", "kind": "user", "text": "m0"},
                    {"op": "completed", "id": "t1", "request_id": "r1"},
                    {"op": "completed", "id": "t2", "request_id": "r2"}], None)
    svc.publish(7, [{"op": "completed", "id": "t2", "request_id": None},
                    {"op": "started", "id": "u1", "kind": "user", "text": "m1"},
                    {"op": "started", "id": "u2", "kind": "user", "text": "m2"}], None)
    svc.tick()
    svc.tick()
    assert ids_of(ch.frames[1:]) == ["u0", "u1", "u2", "u3", "t1", "t2"]
    assert ch.frames[-1]["items"] == [{"op": "completed", "id": "t1", "request_id": "r1"},
                                      {"op": "completed", "id": "t2", "request_id": None}]


def test_lines_written_before_a_session_becomes_live_are_read(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 1)
    live = {"on": False}
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: live["on"])
    svc.on_frame(attach_frame())
    svc.tick()
    append_lines(main, 1, 2)                     # the external session's last lines
    live["on"] = True                            # continued in the panel before the next pass
    svc.tick()
    assert ids_of(ch.frames) == ["u0", "u1", "u2"]
    append_lines(main, 3, 1)                     # live now: the tail stands still
    svc.tick()
    svc.tick()
    assert ids_of(ch.frames) == ["u0", "u1", "u2"]


def test_a_huge_since_rides_only_the_last_frame_and_frames_stay_capped(tmp_path):
    project_file(tmp_path, "/work/project", SID)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    att = next(iter(svc._attachments.values()))
    # 4096 file keys, the relay's cap, with agent ids as long as Claude's and large offsets
    since = {f"subagent:a{i:016x}": 2**40 + i for i in range(4095)}
    since[f"main:{SID}"] = 2**40
    units = [([{"op": "started", "id": f"u{i}", "kind": "user", "text": "x" * 30_000}],
              f"main:{SID}", 2**40 + i) for i in range(20)]
    raw = wm_agent.chat_frames.pack(att, units, since, {"title": "t"})
    frames, sizes = [json.loads(f) for f in raw], [len(f) for f in raw]
    assert len(json.dumps(since)) > 128 * 1024
    assert all(size <= CHAT_FRAME_MAX_BYTES for size in sizes)
    assert ["since" in f for f in frames] == [False] * (len(frames) - 1) + [True]
    assert frames[-1]["since"][f"main:{SID}"] == 2**40 + 19
    assert frames[-1]["facts"] == {"title": "t"}
    assert ids_of(frames) == [f"u{i}" for i in range(20)]


def test_an_attach_without_an_id_sends_its_replay_before_the_live_items(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    session_map = SessionMap()
    session_map.put(Entry(session_id=7, generation=0, pane_pid=1, origin="platform",
                          started_at=datetime.now(UTC), prompted=False, identified=False,
                          agent_session_id=None, transcript_path=None, agent="claude"))
    ch = RecordingChannel()
    svc = ChatService(ch, session_map, FakeExternal(), live=lambda _: True)
    svc.on_frame(attach_frame(sid=None))
    svc.tick()
    svc.publish(7, [{"op": "started", "id": "x1", "kind": "message", "text": "new"}], None)
    session_map.update(7, agent_session_id=SID, transcript_path=str(main))
    svc.tick()
    assert ids_of(ch.frames) == ["u0", "u1", "x1"]


def test_the_title_follows_while_live_and_the_tail_stands_still(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 1)
    live = {"on": True}
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: live["on"])
    svc.on_frame(attach_frame())
    svc.tick()
    append_lines(main, 1, 1)
    with open(main, "a") as f:
        f.write(json.dumps({"type": "ai-title", "aiTitle": "Live title"}) + "\n")
    svc.tick()
    assert ch.frames[1:] == [{**DONE_BASE, "items": [], "facts": {"title": "Live title"}}]
    with open(main, "a") as f:
        f.write(json.dumps({"type": "custom-title", "customTitle": "Mine"}) + "\n")
    svc.tick()
    assert ch.frames[2]["facts"] == {"title": "Mine"}
    live["on"] = False                           # the tail goes on from where it stood
    svc.tick()
    assert ids_of(ch.frames[3:]) == ["u1"] and "facts" not in ch.frames[3]


def test_the_title_follows_a_clear_while_live_from_a_readable_main_file(tmp_path, monkeypatch):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 1)
    session_map = mapped(7, main)
    ch = RecordingChannel()
    svc = ChatService(ch, session_map, FakeExternal(), live=lambda _: True)
    svc.on_frame(attach_frame())
    svc.tick()
    # `/clear` while live: a new main file, with a title of its own.
    cleared = project_file(tmp_path, "/work/project", SID2)
    with open(cleared, "a") as f:
        f.write(json.dumps({"type": "ai-title", "aiTitle": "After clear"}) + "\n")
    session_map.update(7, agent_session_id=SID2, transcript_path=str(cleared))
    readable = wm_agent.chat_claude._readable
    monkeypatch.setattr(wm_agent.chat_claude, "_readable", lambda path: path != cleared and
                        readable(path))
    svc.tick()
    assert len(ch.frames) == 1                   # a main file `_readable` refuses is not read
    monkeypatch.setattr(wm_agent.chat_claude, "_readable", readable)
    svc.tick()
    assert ch.frames[1:] == [{**DONE_BASE, "items": [], "facts": {"title": "After clear"}}]


def modeled(msg_id, uuid, model):
    return json.dumps({"type": "assistant", "uuid": uuid, "timestamp": "2000-01-01T00:00:01Z",
                       "message": {"id": msg_id, "role": "assistant", "model": model,
                                   "content": [{"type": "text", "text": "ok"}]}}) + "\n"


def test_facts_of_both_sources_go_out_once_and_never_older(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "hi"))
        f.write(modeled("m1", "a1", "model-a"))
    live = {"on": True}
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: live["on"])
    svc.on_frame(attach_frame())
    svc.tick()
    svc.publish(7, [], {"model": "model-b"})      # the runtime switches the model
    svc.tick()
    # The live turn in the transcript, over more than one read; it ends on model-b.
    append_lines(main, 0, 8, size=40_000)
    with open(main, "a") as f:
        f.write(modeled("m2", "a2", "model-b"))
    live["on"] = False                           # the runtime lets go: the tail reads it again
    for _ in range(4):
        svc.tick()
    with open(main, "a") as f:                   # continued by hand on another model
        f.write(modeled("m3", "a3", "model-d"))
    svc.tick()
    live["on"] = True                            # and in the panel again, on model-b
    svc.publish(7, [], {"model": "model-b"})
    svc.tick()
    models = [f["facts"]["model"] for f in ch.frames if "model" in f.get("facts", {})]
    assert models == ["model-a", "model-b", "model-d", "model-b"]


def test_a_subagent_file_read_before_its_call_stays_under_the_call(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "go"))
    live = {"on": True}
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, main), FakeExternal(), live=lambda _: live["on"])
    svc.on_frame(attach_frame())
    svc.tick()
    # A live period: more than one read of main-file backlog, then the Task call; its
    # subagent file is new, so the tail reads it from its start on the first pass.
    append_lines(main, 0, 8, size=40_000)
    with open(main, "a") as f:
        f.write(task_call("m1", "a1", "toolu_1"))
    sub = subagent_file(main, "x1", "toolu_1", "Explore")
    with open(sub, "a") as f:
        f.write(prompt("s1", "look", sidechain="x1"))
        f.write(text("m2", "s2", "found", sidechain="x1"))
    live["on"] = False
    for _ in range(4):
        svc.tick()
    items = [u for f in ch.frames for u in f["items"]]
    assert {u["id"]: u.get("parent") for u in items if u["id"] in ("s1", "m2/0")} == {
        "s1": "toolu_1", "m2/0": "toolu_1"}
    assert {u["id"] for u in items if u.get("kind") == "subagent"} == {"toolu_1"}
    assert ids_of(ch.frames).index("s1") < ids_of(ch.frames).index("u7")


def task_create(msg_id, uuid, call, subject):
    return json.dumps({"type": "assistant", "uuid": uuid, "timestamp": "2000-01-01T00:00:01Z",
                       "message": {"id": msg_id, "role": "assistant", "content": [
                           {"type": "tool_use", "id": call, "name": "TaskCreate",
                            "input": {"subject": subject, "description": "d"}}]}}) + "\n"


def task_created(uuid, call, task_id):
    return json.dumps({"type": "user", "uuid": uuid, "timestamp": "2000-01-01T00:00:02Z",
                       "message": {"role": "user", "content": [
                           {"type": "tool_result", "tool_use_id": call,
                            "content": f"Task #{task_id} created successfully"}]},
                       "toolUseResult": {"task": {"id": task_id}}}) + "\n"


def test_a_resume_sends_the_whole_task_list_or_none(tmp_path, monkeypatch):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "plan"))
        f.write(task_create("m1", "a1", "t1", "First"))
        f.write(task_created("r1", "t1", "1"))
        f.write(task_create("m2", "a2", "t2", "Second"))
        f.write(task_created("r2", "t2", "2"))
        f.write(prompt("p2", "more"))
    since = {f"main:{SID}": main.stat().st_size}
    with open(main, "a") as f:
        f.write(task_create("m3", "a3", "t3", "Third"))
        f.write(task_created("r3", "t3", "3"))
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame(since=since))
    svc.tick()
    lists = [u["todos"] for f in ch.frames for u in f["items"] if u["id"] == f"tasks:{SID}"]
    assert [[t["text"] for t in todos] for todos in lists] == [["First", "Second", "Third"]]
    # Too far from the file's start to read every Task call: no list, rather than a part.
    monkeypatch.setattr(wm_agent.chat_claude, "TASKS_SCAN_MAX_BYTES", 100)
    ch.frames.clear()
    svc.on_frame(attach_frame(since=since))
    svc.tick()
    assert "t3" in ids_of(ch.frames) and f"tasks:{SID}" not in ids_of(ch.frames)


def test_a_main_file_rewritten_shorter_builds_its_task_list_again(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    with open(main, "a") as f:
        f.write(prompt("p1", "plan"))
        f.write(task_create("m1", "a1", "t1", "First"))
        f.write(task_created("r1", "t1", "1"))
        f.write(task_create("m2", "a2", "t2", "Second"))
        f.write(task_created("r2", "t2", "2"))
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    # The file is written again, shorter: the tail reads it from its start.
    main.write_text(prompt("p1", "plan") + task_create("m9", "a9", "t9", "Only")
                    + task_created("r1", "t9", "1"))
    ch.frames.clear()
    svc.tick()
    lists = [u["todos"] for f in ch.frames for u in f["items"] if u["id"] == f"tasks:{SID}"]
    assert [[t["text"] for t in todos] for todos in lists] == [["Only"]]


def test_an_attach_without_an_id_refuses_a_transcript_it_cannot_serve_once(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    outside = tmp_path / "elsewhere" / f"{SID}.jsonl"
    outside.parent.mkdir()
    outside.write_text(prompt("p1", "secret"))
    session_map = SessionMap()
    session_map.put(Entry(session_id=7, generation=0, pane_pid=1, origin="platform",
                          started_at=datetime.now(UTC), prompted=False, identified=False,
                          agent_session_id=None, transcript_path=None, agent="claude"))
    ch = RecordingChannel()
    svc = ChatService(ch, session_map, FakeExternal(), live=lambda _: True)
    svc.on_frame(attach_frame(sid=None))
    svc.tick()
    session_map.update(7, agent_session_id=SID, transcript_path=str(outside))
    svc.publish(7, [{"op": "started", "id": "x1", "kind": "message", "text": "t"}],
                {"model": "m"})
    for _ in range(4):
        svc.tick()
    assert ch.frames == [DONE]
    assert [r.getMessage() for r in caplog.records].count("chat attach refused for session 7") == 1
    assert svc._attachments == {}


# --- Codex ---------------------------------------------------------------------

THREAD = "00000000-0000-4000-8000-000000000001"


def codex_attach(since=None, account=2, sid=THREAD):
    return {"t": "chat-attach", "session": "7", "viewer": "v1", "since": since, "cwd": "/w",
            "agent_session_id": sid, "agent": "codex", "account": account}


def codex_read(after=0):
    """The thread-read fixture's items, as the one-shot and the adapter make them."""
    from tests.test_codex_history import READ, FakeRun
    from wm_agent import codex_history
    return codex_history.read(Path("/h"), THREAD, after=after, env={}, cwd=Path("/"),
                              run=FakeRun([[READ]]))


def codex_later_ids():
    """The ids of the thread-read fixture's items after its first turn."""
    from tests.test_codex_history import READ
    return [item["id"] for turn in READ["thread"]["turns"][1:] for item in turn["items"]]


def test_codex_live_session_replays_from_adapter_then_live():
    asks = []
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *args: asks.append(args),
                      read_history=lambda *_: pytest.fail("a live session reads its adapter"))
    svc.on_frame(codex_attach())
    svc.publish(7, [{"op": "delta", "id": "msg-1", "text": "before the read"}], None)
    svc.tick()
    ((session, ack, after),) = asks
    assert (session, after) == (7, 0) and ack.startswith("history-")
    svc.publish(7, [{"op": "delta", "id": "msg-1", "text": "also before"}], None)
    svc.tick()
    assert ch.frames == []                       # the replay comes first
    read = codex_read()
    svc.publish_replay(7, "someone-else", [], None, 0)   # another reader's answer: not ours
    svc.publish_replay(7, ack, read.items, {"title": "Thread"}, read.turns)
    live = {"op": "started", "id": "msg-2", "kind": "message", "text": "", "status": "running",
            "turn": None}
    svc.publish(7, [live], None)
    for _ in range(3):
        svc.tick()
    replay, after_replay = ch.frames
    assert [u["id"] for u in replay["items"]] == [u["id"] for u in read.items]
    assert replay["since"] == {"turns": 2} and replay["replay_done"] is True
    assert replay["facts"] == {"title": "Thread"}
    # what was published before the read is in it; only what came after goes out
    assert after_replay["items"] == [live] and "since" not in after_replay


def test_codex_ended_session_replays_from_one_shot():
    reads = []
    ch = RecordingChannel()

    def read_history(*args):
        reads.append(args)
        return codex_read(args[3])

    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: False,
                      ask_history=lambda *_: pytest.fail("no process runs it"),
                      read_history=read_history)
    svc.on_frame(codex_attach())
    svc.tick()
    assert _until(lambda: reads)
    assert reads == [("codex", 2, THREAD, 0, "/w")]
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    (replay,) = ch.frames
    assert [u["id"] for u in replay["items"]] == [u["id"] for u in codex_read().items]
    assert replay["since"] == {"turns": 2} and replay["replay_done"] is True
    # no tail: nothing changes a thread no process runs
    for _ in range(3):
        svc.tick()
    assert len(ch.frames) == 1 and len(reads) == 1


def test_codex_since_turns(monkeypatch):
    from wm_agent import codex_history
    reads, asks = [], []
    live = {"on": False}
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: live["on"],
                      ask_history=lambda *args: asks.append(args),
                      read_history=lambda *args: reads.append(args) or codex_read(args[3]))
    svc.on_frame(codex_attach(since={"turns": 1}, account=None))
    svc.tick()
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert reads == [("codex", None, THREAD, 1, "/w")]
    (resumed,) = ch.frames
    assert [u["id"] for u in resumed["items"]] == codex_later_ids()
    assert resumed["since"] == {"turns": 2}
    # live: the adapter is asked from the viewer's turns; with no answer in time, the one-shot
    monkeypatch.setattr(codex_history, "ASK_TIMEOUT_SECONDS", 0.0)
    live["on"] = True
    ch.frames.clear()
    svc.on_frame({**codex_attach(since={"turns": 2}), "viewer": "v2"})
    svc.tick()
    assert [(s, after) for s, _, after in asks] == [(7, 2)]
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert reads[-1] == ("codex", 2, THREAD, 2, "/w")
    (frame,) = ch.frames
    assert frame["items"] == [] and frame["since"] == {"turns": 2} and frame["replay_done"]


def test_codex_failed_adapter_read_falls_back_to_the_one_shot():
    reads = []
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *_: None,
                      read_history=lambda *args: reads.append(args) or codex_read(args[3]))
    svc.on_frame(codex_attach(since={"turns": 1}))
    svc.tick()
    ((_, att),) = svc._attachments.items()
    svc.publish_replay(7, att.reader._asked, None, None, None)   # refused, or the agent exited
    svc.tick()
    assert ch.frames == []                       # held for the one-shot
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert reads == [("codex", 2, THREAD, 1, "/w")]
    (frame,) = ch.frames
    assert [u["id"] for u in frame["items"]] == codex_later_ids()
    assert frame["since"] == {"turns": 2} and frame["replay_done"] is True


def test_codex_failed_one_shot_ends_the_replay_without_since():
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *_: None,
                      read_history=lambda *_: History(reason="error -32001"))
    svc.on_frame(codex_attach(since={"turns": 3}))
    svc.tick()
    ((_, att),) = svc._attachments.items()
    svc.publish_replay(7, att.reader._asked, None, None, None)
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert ch.frames == [{**DONE_BASE, "items": [], "replay_done": True}]


def test_codex_attach_before_the_thread_id_replays_once_it_is_known():
    reads = []
    sessions = SessionMap()
    ch = RecordingChannel()
    svc = ChatService(ch, sessions, FakeExternal(), live=lambda _: False,
                      read_history=lambda *args: reads.append(args) or codex_read(args[3]))
    svc.on_frame(codex_attach(sid=None))
    svc.tick()
    assert ch.frames == [DONE] and reads == []
    sessions.put(Entry(session_id=7, generation=0, pane_pid=1, origin="platform",
                       started_at=datetime.now(UTC), prompted=False, identified=True,
                       agent_session_id=THREAD, transcript_path=None, agent="codex"))
    assert _until(lambda: (svc.tick(), len(ch.frames) > 1)[1])
    assert reads == [("codex", 2, THREAD, 0, "/w")]
    replay = ch.frames[1]
    assert [u["id"] for u in replay["items"]] == [u["id"] for u in codex_read().items]
    assert replay["since"] == {"turns": 2} and "replay_done" not in replay


def test_codex_overflow_during_a_read_reads_again_after_it(monkeypatch):
    asks = []
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *args: asks.append(args),
                      read_history=lambda *_: pytest.fail("the adapter answers"))
    monkeypatch.setattr(wm_agent.chat, "PUBLISHED_MAX_UPDATES", 2)
    svc.on_frame(codex_attach())
    svc.tick()
    (first,) = asks
    read = codex_read()
    svc.publish_replay(7, first[1], read.items, None, read.turns)
    # dropped after the answer came, before the pass took it: the read does not hold them
    svc.publish(7, [{"op": "delta", "id": "msg-1", "text": "x"}] * 3, None)
    svc.tick()
    assert len(asks) == 2 and asks[1][2] == 2    # asked again from the read's turns
    (replay,) = ch.frames
    assert replay["replay_done"] is True
    svc.publish_replay(7, asks[1][1], [], None, 2)
    for _ in range(3):
        svc.tick()
    assert len(asks) == 2


def test_codex_overflow_held_by_the_adapter_read_asks_once():
    asks = []
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *args: asks.append(args))
    svc.on_frame(codex_attach())
    svc.tick()
    ((_, att),) = svc._attachments.items()
    att.reader.fill(att, True)                   # dropped before the answer: it holds them
    read = codex_read()
    svc.publish_replay(7, asks[0][1], read.items, None, read.turns)
    for _ in range(3):
        svc.tick()
    assert len(asks) == 1 and len(ch.frames) == 1


# --- ACP -----------------------------------------------------------------------

def acp_attach(since=None, viewer="v1"):
    return {"t": "chat-attach", "session": "7", "viewer": viewer, "since": since, "cwd": "/w",
            "agent_session_id": THREAD, "agent": "hermes", "account": None}


def acp_adapter_read():
    """A Hermes session's adapter after a whole turn, and its history read."""
    from tests.acp_peer import started
    script = started()
    script.run()
    adapter = script.peer.adapter
    return adapter, adapter.history("unused")


def acp_load_read(after=0):
    """The Hermes session-load fixture's items, as the one-shot `session/load` makes them."""
    from tests.test_acp_history import fixture_run, loaded_session
    from wm_agent import acp_history
    from wm_agent.adapters.acp_profiles import PROFILES
    return acp_history.read(PROFILES["hermes"], loaded_session("hermes"), "/w", after=after,
                            env={}, cwd=Path("/"), run=fixture_run("hermes"))


def test_acp_live_session_replays_then_live():
    asks = []
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *args: asks.append(args),
                      read_history=lambda *_: pytest.fail("a live session reads its adapter"))
    adapter, read = acp_adapter_read()
    stream = adapter._token
    svc.on_frame(acp_attach())
    svc.publish(7, [{"op": "delta", "id": f"{stream}:i2", "text": "before the read"}], None)
    svc.tick()
    ((session, ack, after),) = asks
    assert (session, after) == (7, 0)
    assert ch.frames == []                       # the replay comes first
    svc.publish_replay(7, ack, read.replay, read.replay_facts, read.replay_turns, stream)
    live = {"op": "started", "id": f"{stream}:i99", "kind": "message", "text": "",
            "status": "running", "turn": None}
    svc.publish(7, [live], None)
    for _ in range(3):
        svc.tick()
    replay, after_replay = ch.frames
    assert replay["items"] == read.replay and replay["replay_done"] is True
    assert replay["since"] == {f"updates:{stream}": read.replay_turns}
    assert "reset" not in replay
    assert after_replay["items"] == [live] and "since" not in after_replay
    # a viewer back from that `since` gets what the adapter made after it
    ch.frames.clear()
    svc.on_frame(acp_attach(since=replay["since"], viewer="v2"))
    svc.tick()
    assert asks[-1][2] == read.replay_turns
    later = adapter.history("x", after=read.replay_turns)
    svc.publish_replay(7, asks[-1][1], later.replay, None, later.replay_turns, stream)
    svc.tick()
    (resumed,) = ch.frames
    assert resumed["items"] == [] and resumed["since"] == replay["since"]


def test_acp_since_of_another_stream_reads_again_from_the_start():
    """Positions an adapter made before this one counted in its own stream: they mean nothing
    in this one's, whose ids the viewer's items do not share either."""
    asks = []
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *args: asks.append(args))
    adapter, read = acp_adapter_read()
    stream = adapter._token
    svc.on_frame(acp_attach(since={"updates:0ld0ld00": 3}))
    svc.tick()
    assert asks[0][2] == 3
    sliced = adapter.history("x", after=3)
    svc.publish_replay(7, asks[0][1], sliced.replay, None, sliced.replay_turns, stream)
    svc.tick()
    assert ch.frames == [] and len(asks) == 2 and asks[1][2] == 0
    svc.publish_replay(7, asks[1][1], read.replay, None, read.replay_turns, stream)
    for _ in range(2):
        svc.tick()
    (replay,) = ch.frames
    assert replay["items"] == read.replay and replay["replay_done"] is True
    assert replay["since"] == {f"updates:{stream}": read.replay_turns}
    # the viewer drops the other stream's items before it takes these
    assert replay["reset"] is True


def test_acp_ended_session_replays_from_load():
    reads = []
    ch = RecordingChannel()

    def read_history(*args):
        reads.append(args)
        return acp_load_read(args[3])

    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: False,
                      ask_history=lambda *_: pytest.fail("no process runs it"),
                      read_history=read_history)
    svc.on_frame(acp_attach())
    svc.tick()
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert reads == [("hermes", None, THREAD, 0, "/w")]
    (replay,) = ch.frames
    whole = acp_load_read()
    assert replay["items"] == whole.items and replay["replay_done"] is True
    assert replay["since"] == {"updates:load": whole.turns}
    assert replay["facts"]["context_tokens"] == 900
    # from that `since`, a read again sends nothing it sent
    ch.frames.clear()
    svc.on_frame(acp_attach(since=replay["since"], viewer="v2"))
    svc.tick()
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert reads[-1][3] == whole.turns
    assert ch.frames[0]["items"] == [] and ch.frames[0]["since"] == replay["since"]


def test_acp_live_session_never_reads_beside_its_process(monkeypatch):
    """An adapter that does not answer (not settled, being made again, timed out) is asked
    again: no one-shot `session/load` runs beside the live process."""
    from wm_agent import acp_history, codex_history
    monkeypatch.setattr(acp_history, "RETRY_SECONDS", 0.0)
    asks = []
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *args: asks.append(args),
                      read_history=lambda *_: pytest.fail("a live session reads its adapter"))
    adapter, read = acp_adapter_read()
    svc.on_frame(acp_attach())
    svc.tick()
    svc.publish_replay(7, asks[0][1], None, None, None)      # not answered
    svc.tick()
    svc.tick()
    assert len(asks) == 2 and ch.frames == []
    monkeypatch.setattr(codex_history, "ASK_TIMEOUT_SECONDS", 0.0)
    svc.tick()                                               # no answer in time
    svc.tick()
    assert len(asks) >= 3 and ch.frames == []
    monkeypatch.setattr(codex_history, "ASK_TIMEOUT_SECONDS", 10.0)
    svc.tick()
    ((_, att),) = svc._attachments.items()
    assert att.reader._asked == asks[-1][1]
    svc.publish_replay(7, asks[-1][1], read.replay, read.replay_facts, read.replay_turns,
                       adapter._token)
    svc.tick()
    (replay,) = ch.frames
    assert replay["items"] == read.replay and replay["replay_done"] is True


def test_acp_waits_before_it_asks_again():
    from wm_agent import acp_history
    asks = []
    svc = ChatService(RecordingChannel(), SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *args: asks.append(args))
    svc.on_frame(acp_attach())
    svc.tick()
    ((_, att),) = svc._attachments.items()
    now = [100.0]
    att.reader._mono = lambda: now[0]
    svc.publish_replay(7, asks[0][1], None, None, None)
    svc.tick()
    assert att.reader._asked == acp_history.RETRY and len(asks) == 1
    now[0] += acp_history.RETRY_SECONDS / 2
    svc.tick()
    assert len(asks) == 1
    now[0] += acp_history.RETRY_SECONDS
    svc.tick()
    assert len(asks) == 2 and asks[1][2] == 0


def test_acp_session_live_then_ended_reads_once_from_the_start():
    """A tab that watched the session live attaches again after it ended: one one-shot from
    the start, its first frame `reset`, so the conversation shows once."""
    reads = []
    ch = RecordingChannel()

    def read_history(*args):
        reads.append(args)
        return acp_load_read(args[3])

    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: False,
                      ask_history=lambda *_: pytest.fail("no process runs it"),
                      read_history=read_history)
    svc.on_frame(acp_attach(since={"updates:0ld0ld00": 12}))
    svc.tick()
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert reads == [("hermes", None, THREAD, 0, "/w")]
    (replay,) = ch.frames
    whole = acp_load_read()
    assert replay["reset"] is True and replay["items"] == whole.items
    assert replay["since"] == {"updates:load": whole.turns}
    # the facts go again whole: the viewer dropped its own
    assert replay["facts"]["context_tokens"] == 900


def test_acp_ended_session_resumed_resets_the_viewer():
    """Viewed under the one-shot's ids after it ended, then resumed: the adapter's read
    replaces what the viewer holds."""
    asks = []
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: True,
                      ask_history=lambda *args: asks.append(args))
    adapter, read = acp_adapter_read()
    svc.on_frame(acp_attach(since={"updates:load": 8}))
    svc.tick()
    sliced = adapter.history("x", after=8)
    svc.publish_replay(7, asks[0][1], sliced.replay, None, sliced.replay_turns, adapter._token)
    svc.tick()
    assert asks[1][2] == 0
    svc.publish_replay(7, asks[1][1], read.replay, read.replay_facts, read.replay_turns,
                       adapter._token)
    svc.tick()
    (replay,) = ch.frames
    assert replay["reset"] is True and replay["items"] == read.replay


def test_acp_failed_read_keeps_what_the_viewer_holds():
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: False,
                      read_history=lambda *_: History(reason="error -32001"))
    svc.on_frame(acp_attach(since={"updates:0ld0ld00": 3}))
    svc.tick()
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert ch.frames == [DONE]


def test_reset_goes_on_the_first_frame_only():
    from wm_agent.chat_frames import Attachment, pack
    att = Attachment("7", "v1", None, "/w", THREAD, "hermes", None)
    big = [{"op": "completed", "id": f"i{n}", "kind": "message",
            "text": "x" * (CHAT_FRAME_MAX_BYTES // 3)} for n in range(4)]
    frames = [json.loads(f) for f in pack(att, [(big, None, 0)], {"updates:t": 4}, {},
                                          True, reset=True)]
    assert len(frames) > 1 and [f.get("reset") for f in frames] == \
        [True] + [None] * (len(frames) - 1)
    # with nothing to send, the reset still goes
    (alone,) = [json.loads(f) for f in pack(att, [([], None, 0)], None, {}, reset=True)]
    assert alone["reset"] is True and alone["items"] == []
    assert pack(att, [([], None, 0)], None, {}) == []


def test_acp_without_load_says_so():
    from wm_agent import acp_history
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), live=lambda _: False,
                      read_history=lambda *_: History(reason=acp_history.NO_LOAD))
    svc.on_frame(acp_attach())
    svc.tick()
    assert _until(lambda: (svc.tick(), ch.frames)[1])
    assert ch.frames == [{**DONE, "items": [acp_history.NO_HISTORY]}]
