"""The channel's per-kind dispatch, its control frames and its progress report. A fake
connect object stands in for the socket, as in `test_channel.py`."""
import collections
import itertools
import json
import threading
import time

import pytest

from wm_agent import channel


class _Gone(Exception):
    pass


class _FakeSocket:
    def __init__(self, inbox=(), on_recv=None):
        self.sent = []
        self.inbox = collections.deque(inbox)
        self.closed = False
        self.on_recv = on_recv

    def send(self, text):
        if self.closed:
            raise _Gone("send after close")
        self.sent.append(text)

    def recv(self, timeout=None):
        if self.on_recv is not None:
            self.on_recv(timeout)
            if not self.inbox and not self.closed:
                raise TimeoutError
        if self.inbox:
            return self.inbox.popleft()
        if self.closed:
            raise _Gone("recv after close")
        time.sleep(min(timeout or 0, 0.005))
        raise TimeoutError

    def close(self):
        self.closed = True


def _until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


@pytest.fixture
def no_backoff(monkeypatch):
    monkeypatch.setattr(channel, "backoff_delays", lambda *a, **k: itertools.repeat(0.0))


def test_frames_dispatch_by_kind_and_unknown_kinds_are_dropped(no_backoff):
    queries, uploads = [], []
    sock = _FakeSocket(inbox=[json.dumps({"t": "query", "session": "7", "text": "a"}),
                              json.dumps({"t": "chat-attach", "session": "7"}),
                              json.dumps({"t": "upload-end", "session": "7", "id": "u"}),
                              json.dumps({"t": "query", "session": "7", "text": "b"})])
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock, interval=0.01)
    ch.handle("query", queries.append)
    ch.handle("upload-end", uploads.append)
    try:
        ch.start()
        assert _until(lambda: len(queries) == 2)
    finally:
        ch.stop()
    assert [f["text"] for f in queries] == ["a", "b"]
    assert uploads == [{"t": "upload-end", "session": "7", "id": "u"}]


def test_a_later_handle_for_the_same_kind_replaces_the_first(no_backoff):
    first, second = [], []
    sock = _FakeSocket(inbox=[json.dumps({"t": "query", "session": "7"})])
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock, interval=0.01)
    ch.handle("query", first.append)
    ch.handle("query", second.append)
    try:
        ch.start()
        assert _until(lambda: second)
    finally:
        ch.stop()
    assert first == []


def test_control_frames_are_sent_in_the_order_they_were_queued(no_backoff):
    sock = _FakeSocket()
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock, interval=0.01)
    ch.send_control({"t": "ack", "ack": "a1", "ok": True})
    ch.send_control({"t": "ack", "ack": "a2", "ok": False, "reason": "busy"})
    try:
        ch.start()
        assert _until(lambda: len(sock.sent) == 2)
    finally:
        ch.stop()
    assert [json.loads(frame)["ack"] for frame in sock.sent] == ["a1", "a2"]


def test_send_control_never_raises_without_a_url():
    ch = channel.Channel("", "")
    assert ch.send_control({"t": "ack", "ack": "a", "ok": True}) is None
    ch = channel.Channel("wss://x/ws", "tok")
    assert ch.send_control({"t": "ack", "ack": object(), "ok": True}) is None   # unencodable
    assert ch.send_control("not a dict") is None


class _FakeTime:
    """Fake seconds: every wait and every receive timeout moves the clock; the
    channel is stopped once it passes `end`."""

    def __init__(self, ch, end):
        self.ch, self.end, self.now = ch, end, 0.0
        self.progress = []

    def advance(self, seconds):
        self.now += seconds or 0
        if self.now >= self.end:
            self.ch._stopping.set()

    def wait(self, seconds):
        self.advance(seconds)
        return self.ch._stopping.is_set()

    def gaps(self):
        marks = [0.0, *self.progress]
        return [b - a for a, b in itertools.pairwise(marks)]


def test_the_channel_loop_reports_progress_while_idle_and_while_backing_off(monkeypatch):
    monkeypatch.setattr(channel, "backoff_delays", lambda *a, **k: itertools.repeat(30.0))
    # idle: connected, every receive times out
    ch = channel.Channel("wss://x/ws", "tok", interval=0.1)
    clock = _FakeTime(ch, end=60.0)
    sock = _FakeSocket(on_recv=clock.advance)
    ch._connect = lambda url, token: sock
    ch._wait = clock.wait
    ch.on_progress(lambda: clock.progress.append(clock.now))
    ch._run()
    assert clock.progress and max(clock.gaps()) <= 5.0
    assert clock.progress[-1] >= 55.0
    # backing off: every connect is refused, each backoff step is 30 s
    ch = channel.Channel("wss://x/ws", "tok", interval=0.1)
    clock = _FakeTime(ch, end=300.0)

    def refuse(url, token):
        raise OSError("refused")

    ch._connect = refuse
    ch._wait = clock.wait
    ch.on_progress(lambda: clock.progress.append(clock.now))
    ch._run()
    assert len(clock.progress) >= 60 and max(clock.gaps()) <= 5.0
    assert clock.progress[-1] >= 295.0


def test_a_receive_that_blocks_forever_stops_the_progress(no_backoff):
    release = threading.Event()

    def blocked(timeout):
        release.wait()
        raise _Gone("released")

    sock = _FakeSocket(on_recv=blocked)
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock, interval=0.01)
    calls = []
    ch.on_progress(lambda: calls.append(1))
    try:
        ch.start()
        assert _until(lambda: ch.is_open())
        time.sleep(0.1)
        seen = len(calls)
        time.sleep(0.3)
        assert len(calls) == seen
    finally:
        release.set()
        ch.stop()


def test_a_progress_callback_that_raises_does_not_end_the_loop(no_backoff):
    sock = _FakeSocket()
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock, interval=0.01)

    def broken():
        raise RuntimeError("broken")

    ch.on_progress(broken)
    try:
        ch.start()
        assert _until(lambda: ch.is_open())
        ch.send_control({"t": "ack", "ack": "still", "ok": True})
        assert _until(lambda: sock.sent)
    finally:
        ch.stop()
