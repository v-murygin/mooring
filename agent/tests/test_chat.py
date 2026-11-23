"""The chat service and the channel's reliable queue.

The service runs against a recording channel (no socket) and real transcript files
under a scratch `CLAUDE_CONFIG_DIR`; the reliable queue runs against fake sockets.
"""
import base64
import collections
import itertools
import json
import logging
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

import wm_agent.chat
import wm_agent.http
from tests.test_channel import _FakeSocket, _until, no_backoff  # noqa: F401 - a fixture
from wm_agent import channel, claude_paths, transcript
from wm_agent.chat import CHAT_FRAME_MAX_BYTES, ChatService
from wm_agent.external import ExternalTracker
from wm_agent.http import CoreClient
from wm_agent.session_map import Entry, SessionMap

SID = "0b6e1f5e-5d1c-4f55-9d1e-3f9a8c7b2a10"
SID2 = "6f1d2c3b-4a59-4e8f-9b7a-1c2d3e4f5a6b"


@pytest.fixture(autouse=True)
def claude_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    return tmp_path / "claude"


# --- helpers -----------------------------------------------------------------

class RecordingChannel:
    """`send_reliable` records the parsed frame and returns True, unless `refuse`
    says how many of the next calls to refuse."""

    def __init__(self):
        self.frames = []
        self.sizes = []
        self.refuse = 0
        self.calls = 0

    def send_reliable(self, frame, timeout):
        self.calls += 1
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


def line(i, size=0):
    return json.dumps({"type": "user", "uuid": f"u{i}", "timestamp": "2000-01-01T00:00:00Z",
                       "pad": "x" * size}) + "\n"


def append_lines(path, first, count, size=0):
    with open(path, "a") as f:
        f.writelines(line(i, size) for i in range(first, first + count))


def append_sentinel_lines(path, sentinel, count):
    with open(path, "a") as f:
        f.writelines(json.dumps({"type": "user", "uuid": f"s{i}",
                                 "message": {"role": "user", "content": f"{sentinel} {i}"}})
                     + "\n" for i in range(count))


def contiguous(entries):
    return all(a["end"] == b["start"] for a, b in itertools.pairwise(entries))


def entries_of(frames, kind="chat"):
    return [e for f in frames if f["t"] == kind for e in f["entries"]]


def attach_frame(since=None, cwd="/work/project", sid=SID, session="7", viewer="v1"):
    return {"t": "chat-attach", "session": session, "viewer": viewer, "since": since,
            "cwd": cwd, "claude_session_id": sid}


def mapped(session_id, transcript_path):
    m = SessionMap()
    m.put(Entry(session_id=session_id, generation=0, pane_pid=1, origin="platform",
                started_at=datetime.now(UTC), prompted=False, saw_hook=True,
                claude_session_id=SID, transcript_path=str(transcript_path)))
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
    for _ in range(2000):
        ch.send_frame("cs-1", b"x" * 1024)       # floods the lossy terminal path
    time.sleep(0.3)
    assert producer.is_alive()                   # the tailer side is blocked, not dropping
    conn.gate.set()
    producer.join(10)
    # True means taken, not yet written: the last frames leave on the pump's next pass.
    _until(lambda: sum('"chat"' in f for f in conn.sent) == 200)
    chat = [json.loads(f)["n"] for f in conn.sent if json.loads(f)["t"] == "chat"]
    assert results == [True] * 200 and chat == list(range(200))
    assert any(b"bytes dropped" in base64.b64decode(json.loads(f)["b64"])
               for f in conn.sent if json.loads(f)["t"] == "out")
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

def test_reattach_after_agent_restart_with_more_than_200_new_entries_has_no_gap_and_no_duplicate(
        tmp_path):
    main = project_file(tmp_path, "/work/project", SID)      # under CLAUDE_CONFIG_DIR/projects
    append_lines(main, 0, 10)
    ch = RecordingChannel()                                  # send_reliable records and returns True
    attach = attach_frame()
    first = ChatService(ch, SessionMap(), FakeExternal())
    first.on_frame(attach)
    first.tick()
    seen = entries_of(ch.frames)
    assert len(seen) == 10
    since = {f"main:{SID}": seen[-1]["end"]}
    append_lines(main, 10, 250)
    restarted = ChatService(ch, SessionMap(), FakeExternal())   # a new agent process
    ch.frames.clear()
    restarted.on_frame({**attach, "since": since})
    for _ in range(20):
        restarted.tick()
    after = entries_of(ch.frames)
    assert len(after) == 250
    assert after[0]["start"] == since[f"main:{SID}"]
    assert contiguous(after)


def test_a_chat_frame_names_its_session_viewer_and_file(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 3)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    [frame, _done] = ch.frames
    assert set(frame) == {"t", "session", "viewer", "file", "entries"}
    assert (frame["t"], frame["session"], frame["viewer"], frame["file"]) == (
        "chat", "7", "v1", {"main": SID})
    assert set(frame["entries"][0]) == {"start", "end", "line"}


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
                      ExternalTracker(CoreClient("http://127.0.0.1:1", "t")))
    svc.on_frame(attach_frame())
    svc.on_frame({"t": "history-list", "viewer": "h1"})
    svc.on_frame(attach_frame(sid="../../etc/passwd", session="8"))   # a refusal logs a line
    for _ in range(5):
        svc.tick()
    assert "SENTINEL-TRANSCRIPT-7f3a" in json.dumps(svc._channel.frames)   # it did stream
    assert "SENTINEL-TRANSCRIPT-7f3a" not in json.dumps(core, default=str)
    assert "SENTINEL-TRANSCRIPT-7f3a" not in caplog.text
    assert "/work/project" not in caplog.text
    # chat.py never imports the core client at all (the heartbeat/forwarder half is
    # test_no_transcript_text_reaches_core against a real core)
    assert "wm_agent.http" not in Path(wm_agent.chat.__file__).read_text()


def test_history_list_round_trip():
    def slow_scan(limit):
        assert limit == 50
        time.sleep(1)
        return [
            {"claude_session_id": SID, "cwd": "/a", "title": "one",
             "last_at": datetime(2026, 11, 20, 9, 30, tzinfo=UTC), "extra": "dropped"},
            {"claude_session_id": SID2, "cwd": "/b", "title": None,
             "last_at": "2026-11-19T08:00:00+00:00"},
        ]

    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal(), scan=slow_scan)
    started = time.monotonic()
    svc.on_frame({"t": "history-list", "viewer": "h1"})
    assert time.monotonic() - started < 0.05
    assert ch.frames == []
    svc.tick()
    assert ch.frames == [{"t": "history", "viewer": "h1", "items": [
        {"claude_session_id": SID, "cwd": "/a", "title": "one",
         "last_at": "2026-11-20T09:30:00+00:00"},
        {"claude_session_id": SID2, "cwd": "/b", "title": None,
         "last_at": "2026-11-19T08:00:00+00:00"},
    ]}]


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
        assert ch.frames == [], frame
        assert svc._attachments == {}
    assert reads == []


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
    assert [f["file"] for f in ch.frames] == [
        {"main": SID}, {"subagent": "y", "tool_use_id": None, "agent_type": None}, {"main": SID}]
    assert {p.name for p in reads} <= {f"{SID}.jsonl", "agent-y.jsonl"}
    assert secret not in reads and older not in reads


def test_a_heavy_session_goes_out_over_many_passes_with_progress_per_frame(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 20)
    subdir = main.parent / SID / "subagents"
    subdir.mkdir(parents=True)
    subs = [subdir / f"agent-a{n:02d}.jsonl" for n in range(24)]
    for sub in subs:                                     # 24 files of ~400 KB, ~9.6 MB in all
        append_lines(sub, 0, 200, size=2000)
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
    marker = next(i for i, frame in enumerate(ch.frames) if frame["entries"] == [])
    replay_passes = next(n for n in range(len(per_pass)) if sum(per_pass[:n + 1]) > marker) + 1
    assert 4 <= replay_passes <= 5
    for n in range(replay_passes):
        assert per_pass[n] <= wm_agent.chat.REPLAY_FRAMES_PER_PASS
        assert (bytes_per_pass[n]
                < wm_agent.chat.REPLAY_BYTES_PER_PASS + wm_agent.chat.CHAT_FRAME_MAX_BYTES)
    live = per_pass[replay_passes:]
    assert max(live) <= wm_agent.chat.FRAMES_PER_PASS
    assert sum(1 for n in live if n) > 3                 # spread over many passes
    for n in range(1, len(ch.frames) + 1):               # progress after every frame sent
        assert n in progress
    by_file = collections.defaultdict(list)
    for frame in ch.frames:
        by_file[transcript.file_key(frame["file"])].extend(frame["entries"])
    assert len(by_file[f"main:{SID}"]) == 20
    for n in range(24):
        entries = by_file[f"subagent:a{n:02d}"]
        assert len(entries) == 200 and entries[0]["start"] == 0 and contiguous(entries)


def test_a_malformed_attach_is_dropped(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 3)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    for bad in ({"session": "cs-7"}, {"session": 7}, {"viewer": None}, {"since": [1]},
                {"since": {"main:x": -1}}, {"since": {"main:x": True}}, {"cwd": None},
                {"claude_session_id": None}):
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
    assert [f["file"] for f in ch.frames] == [{"main": SID}, {"main": SID}]
    assert [json.loads(e["line"])["uuid"] for e in entries_of(ch.frames)] == [
        "u0", "u1", "u2", "u3"]


def test_the_session_map_path_wins_and_a_missing_one_falls_through(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 2)
    resumed = project_file(tmp_path, "/work/original", SID2)
    append_lines(resumed, 50, 2)
    ch = RecordingChannel()
    svc = ChatService(ch, mapped(7, resumed), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert [f["file"] for f in ch.frames] == [{"main": SID2}, {"main": SID2}]

    ch = RecordingChannel()
    gone = resumed.parent / f"{SID}-missing.jsonl"
    svc = ChatService(ch, mapped(7, gone), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert [f["file"] for f in ch.frames] == [{"main": SID}, {"main": SID}]


def test_a_live_session_follows_its_newest_transcript_after_clear(tmp_path):
    first = project_file(tmp_path, "/work/project", SID)
    append_lines(first, 0, 5)
    session_map = mapped(7, first)
    ch = RecordingChannel()
    svc = ChatService(ch, session_map, FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert [f["file"] for f in ch.frames] == [{"main": SID}, {"main": SID}]
    second = project_file(tmp_path, "/work/project", SID2)
    append_lines(second, 100, 3)
    session_map.update(7, transcript_path=str(second))
    ch.frames.clear()
    svc.tick()
    assert [f["file"] for f in ch.frames] == [{"main": SID2}]
    entries = entries_of(ch.frames)
    assert entries[0]["start"] == 0 and len(entries) == 3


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
    for frame in ch.frames:
        assert sum(len(e["line"].encode()) for e in frame["entries"]) <= CHAT_FRAME_MAX_BYTES
    entries = entries_of(ch.frames)
    assert len(entries) == 200 and entries[0]["start"] == 0
    assert contiguous(entries)

    append_lines(main, 200, 100, size=3000)
    ch.frames.clear()
    ch.refuse = 1
    svc.tick()                                   # polled, its first frame refused
    assert ch.frames == []
    svc.tick()                                   # the same entries again, nothing re-polled
    svc.tick()
    more = entries_of(ch.frames)
    assert more[0]["start"] == entries[-1]["end"] and len(more) == 100
    assert contiguous(more)


def test_a_single_entry_larger_than_the_cap_goes_alone(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    append_lines(main, 0, 1)
    with open(main, "a") as f:
        f.write(json.dumps({"type": "system", "pad": "y" * (CHAT_FRAME_MAX_BYTES + 10)}) + "\n")
    append_lines(main, 2, 1)
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert [len(f["entries"]) for f in ch.frames] == [1, 1, 1, 0]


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
        append_lines(main, 2, 2)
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
    ends = [e["end"] for e in entries_of(ch.frames)]
    ch.frames.clear()
    svc.on_frame(attach_frame(since={f"main:{SID}": ends[1]}))
    svc.tick()
    svc.tick()
    assert [e["start"] for e in entries_of(ch.frames)] == ends[1:3]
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


def test_a_replay_ends_with_one_empty_main_frame_also_when_it_had_no_lines(tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    done = {"t": "chat", "session": "7", "viewer": "v1", "file": {"main": SID}, "entries": []}
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())                         # an empty transcript
    svc.tick()
    assert ch.frames == [done]
    append_lines(main, 0, 3)
    svc.tick()
    assert [len(f["entries"]) for f in ch.frames] == [0, 3]     # live lines, no second marker
    ch.frames.clear()
    svc.on_frame(attach_frame())                         # with lines
    svc.tick()
    assert [len(f["entries"]) for f in ch.frames] == [3, 0] and ch.frames[-1] == done
    ch.frames.clear()
    since = {f"main:{SID}": main.stat().st_size}
    svc.on_frame(attach_frame(since=since))              # a resume with nothing new
    svc.tick()
    assert ch.frames == [done]
    ch.frames.clear()
    svc.on_frame(attach_frame(sid="not-a-uuid", session="8"))   # a refused attach sends nothing
    svc.tick()
    assert ch.frames == []


def test_a_replay_of_many_subagent_files_goes_in_one_pass_and_live_lines_at_the_live_rate(
        tmp_path):
    main = project_file(tmp_path, "/work/project", SID)
    subdir = main.parent / SID / "subagents"
    subdir.mkdir(parents=True)
    with open(main, "a") as f:
        f.writelines(json.dumps({"type": "assistant", "uuid": f"c{n}", "message": {
            "role": "assistant", "content": [{"type": "tool_use", "id": f"toolu_{n}",
                                              "name": "Task", "input": {}}]}}) + "\n"
                     for n in range(120))
    for n in range(120):
        append_lines(subdir / f"agent-a{n:03d}.jsonl", 0, 3)
        (subdir / f"agent-a{n:03d}.meta.json").write_text(json.dumps({"toolUseId": f"toolu_{n}"}))
    ch = RecordingChannel()
    svc = ChatService(ch, SessionMap(), FakeExternal())
    svc.on_frame(attach_frame())
    svc.tick()
    assert len(ch.frames) == 122                          # main, 120 subagents, the marker
    assert wm_agent.chat.FRAMES_PER_PASS < 122 <= wm_agent.chat.REPLAY_FRAMES_PER_PASS
    assert ch.frames[-1]["entries"] == []
    assert len({transcript.file_key(f["file"]) for f in ch.frames}) == 121
    for n in range(120):
        append_lines(subdir / f"agent-a{n:03d}.jsonl", 3, 1)
    ch.frames.clear()
    per_pass = []
    for _ in range(40):
        before = len(ch.frames)
        svc.tick()
        per_pass.append(len(ch.frames) - before)
    assert max(per_pass) == wm_agent.chat.FRAMES_PER_PASS and len(ch.frames) == 120
