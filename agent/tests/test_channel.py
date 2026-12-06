"""The outbound channel: a window, never a control path. A dead channel that stops the daemon,
a full queue that blocks its producer or a pass that waits on the socket would each fail a test
here. No real socket except in the last test: `Channel` takes its connector.
"""
import collections
import itertools
import json
import threading
import time

import pytest

from wm_agent import channel


class _Gone(Exception):
    """What a peer that went away raises. `websockets.ConnectionClosed` in
    production; the point is only that it is not TimeoutError."""


class _FakeSocket:
    """A stand-in for websockets' sync ClientConnection: `recv` answers a message,
    `TimeoutError` for a silent window, and a raise once the socket is gone."""

    def __init__(self, inbox=()):
        self.sent = []
        self.inbox = collections.deque(inbox)
        self.closed = False

    def send(self, text):
        if self.closed:
            raise _Gone("send after close")
        self.sent.append(text)

    def recv(self, timeout=None):
        if self.inbox:
            return self.inbox.popleft()
        if self.closed:
            raise _Gone("recv after close")
        time.sleep(min(timeout or 0, 0.005))
        raise TimeoutError

    def close(self):
        self.closed = True


def _until(predicate, timeout=3.0):
    """Wait for a threaded channel to get somewhere, or give up.

    A deadline rather than a sleep: these tests drive a real thread, and a fixed
    sleep is either a slow suite or a flaky one.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def no_backoff(monkeypatch):
    """Reconnect immediately. The ladder itself is tested on its own; a test
    that also waited for it would be testing `time.sleep`."""
    monkeypatch.setattr(channel, "backoff_delays",
                        lambda *a, **k: itertools.repeat(0.0))


def _ack(name):
    return {"t": "ack", "ack": name, "ok": True}


# --- the reconnect ladder ----------------------------------------------------

def test_the_backoff_grows_and_then_caps():
    delays = list(itertools.islice(channel.backoff_delays(), 10))
    assert delays[0] < delays[1] < delays[2]
    assert max(delays) <= channel.BACKOFF_CAP_SECONDS


def test_the_backoff_is_jittered_so_a_restart_does_not_synchronise():
    a = list(itertools.islice(channel.backoff_delays(), 6))
    b = list(itertools.islice(channel.backoff_delays(), 6))
    assert a != b


def test_the_jitter_can_only_ever_shorten_a_delay():
    """The cap is a real ceiling only if the jitter multiplies by at most 1.0.
    Jitter that could go over would put a 37-second wait behind a 30-second cap,
    which is a promise this module makes to whoever reads the constant."""
    delays = list(itertools.islice(channel.backoff_delays(), 400))
    assert max(delays) <= channel.BACKOFF_CAP_SECONDS
    assert min(delays) >= channel.BACKOFF_START_SECONDS * channel.BACKOFF_JITTER_FLOOR


def test_every_step_of_the_ladder_is_longer_than_the_one_before_it():
    """Not a property of jitter in general: it holds because the floor is 0.75
    and the ladder doubles. A wider jitter would let an unlucky draw reconnect
    sooner than the attempt before, which is a hot loop against a panel that is
    still coming up."""
    for _ in range(50):
        rungs = list(itertools.islice(channel.backoff_delays(), 5))
        below_cap = [d for d in rungs if d < channel.BACKOFF_CAP_SECONDS * 0.7]
        assert below_cap == sorted(below_cap)


# --- the queue: bounded, oldest-first, and never in the way -------------------

def test_sending_on_a_dead_channel_is_a_no_op_not_an_exception():
    """The signature the daemon's loop is allowed to call. It never connected,
    it never will, and this must be as uneventful as a print."""
    ch = channel.Channel("wss://example.invalid/ws/agent", "t")
    ch.send_control(_ack("a"))


def test_sending_with_no_panel_configured_is_a_no_op():
    ch = channel.Channel("", "")
    ch.send_control(_ack("a"))
    assert ch._direct_batch() == []


def test_the_queue_drops_the_oldest_when_it_is_full():
    ch = channel.Channel("wss://x/ws", "t", queue_limit=3)
    for n in range(6):
        ch.send_control(_ack(str(n)))
    assert [json.loads(frame)["ack"] for frame in ch._direct_batch()] == ["3", "4", "5"]


def test_a_flood_neither_blocks_nor_grows_without_bound():
    """The rule that keeps a dead channel harmless. A blocking put would stall
    its caller, and an unbounded one would eat the Mac."""
    ch = channel.Channel("wss://x/ws", "t", queue_limit=64)
    started = time.monotonic()
    for n in range(20000):
        ch.send_control(_ack(str(n)))
    assert len(ch._direct) == 64
    assert time.monotonic() - started < 2.0


# --- the socket loop ---------------------------------------------------------

def test_the_channel_writes_what_was_queued(no_backoff):
    sock = _FakeSocket()
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    try:
        ch.start()
        assert _until(lambda: ch.is_open())
        ch.send_control(_ack("a1"))
        ch.send_control(_ack("a2"))
        assert _until(lambda: len(sock.sent) == 2)
    finally:
        ch.stop()
    assert [json.loads(frame) for frame in sock.sent] == [_ack("a1"), _ack("a2")]


def test_a_command_reaches_the_handler(no_backoff):
    seen = []
    sock = _FakeSocket(inbox=[json.dumps({"t": "query", "session": "cs-1",
                                          "text": "ls\r"})])
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    ch.handle("query", seen.append)
    try:
        ch.start()
        assert _until(lambda: seen)
    finally:
        ch.stop()
    assert seen[0]["t"] == "query" and seen[0]["session"] == "cs-1"


@pytest.mark.parametrize("raw", ["not json at all", "[]", '"a string"', "null",
                                 json.dumps({"session": "cs-1"}),
                                 json.dumps({"t": 7})])
def test_garbage_from_the_panel_is_ignored(no_backoff, raw):
    """Dropped in silence: the panel rebuilds every frame it forwards, so
    anything that does not parse here is noise, and this socket has no error
    channel to answer it on anyway."""
    seen = []
    sock = _FakeSocket(inbox=[raw, json.dumps({"t": "query", "session": "cs-1"})])
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    ch.handle("query", seen.append)
    try:
        ch.start()
        assert _until(lambda: seen)
    finally:
        ch.stop()
    assert [frame["t"] for frame in seen] == ["query"]


def test_a_handler_that_raises_does_not_take_the_window_down(no_backoff):
    """The sink runs on this thread. A handler that throws on every frame must
    cost those frames, not the window everyone else is using."""
    seen = []

    def handler(frame):
        seen.append(frame)
        raise RuntimeError("the handler is broken")

    sock = _FakeSocket(inbox=[json.dumps({"t": "query", "session": "cs-1"}),
                              json.dumps({"t": "query", "session": "cs-1"})])
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    ch.handle("query", handler)
    try:
        ch.start()
        assert _until(lambda: len(seen) == 2)
        ch.send_control(_ack("still here"))
        assert _until(lambda: sock.sent)
    finally:
        ch.stop()


def test_the_channel_reconnects_after_the_socket_drops(no_backoff):
    """A panel restart costs a reconnect and nothing else: the connector refuses while no
    socket is queued, which is a panel that is down."""
    waiting = collections.deque()
    taken = []

    def connect(url, token):
        if not waiting:
            raise OSError("connection refused")
        sock = waiting.popleft()
        taken.append(sock)
        return sock

    first, second = _FakeSocket(), _FakeSocket()
    ch = channel.Channel("wss://x/ws", "tok", connect=connect, interval=0.01)
    try:
        ch.start()
        assert _until(lambda: not ch.is_open() and not taken)
        waiting.append(first)
        assert _until(lambda: taken == [first] and ch.is_open())
        first.close()                       # the panel went away mid-session
        waiting.append(second)
        assert _until(lambda: taken == [first, second] and ch.is_open())
        ch.send_control(_ack("after the reconnect"))
        assert _until(lambda: second.sent)
    finally:
        ch.stop()
    assert json.loads(second.sent[0]) == _ack("after the reconnect")


def test_on_state_reports_open_and_the_failure_class(no_backoff):
    """The panel socket's state for the status file: open, or the class of what failed,
    never its text (which may carry the URL)."""
    states = []
    socks = collections.deque()

    def connect(url, token):
        if not socks:
            raise ConnectionRefusedError("refused by wss://x/ws?token=abc")
        return socks.popleft()

    first = _FakeSocket()
    ch = channel.Channel("wss://x/ws", "tok", connect=connect, interval=0.01)
    ch.on_state(lambda open, error: states.append((open, error)))
    try:
        ch.start()
        assert _until(lambda: (False, "ConnectionRefusedError") in states)
        socks.append(first)
        assert _until(lambda: (True, None) in states)
        first.close()
        assert _until(lambda: (False, "_Gone") in states)
    finally:
        ch.stop()
    assert all(error is None if open else error in ("ConnectionRefusedError", "_Gone")
               for open, error in states)


def test_a_raising_state_function_does_not_take_the_window_down(no_backoff):
    def boom(open, error):
        raise RuntimeError("broken status")

    sock = _FakeSocket()
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock, interval=0.01)
    ch.on_state(boom)
    try:
        ch.start()
        assert _until(ch.is_open)
        ch.send_control(_ack("still flowing"))
        assert _until(lambda: sock.sent)
    finally:
        ch.stop()


def test_a_channel_with_no_url_starts_no_thread():
    """The ordinary state of a Mac with no panel, and it must cost nothing: no
    thread, no dependency, no line every five seconds."""
    ch = channel.Channel("", "")
    assert ch.start() is False
    assert ch._thread is None
    assert ch.is_open() is False
    assert ch.is_running() is False


def test_is_running_follows_the_socket_thread():
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: _FakeSocket(),
                         interval=0.01)
    assert ch.is_running() is False
    try:
        ch.start()
        assert ch.is_running() is True
    finally:
        ch.stop()
    assert ch.is_running() is False


def test_stopping_a_channel_that_never_started_is_harmless():
    channel.Channel("", "").stop()


def test_a_connect_that_never_succeeds_never_stops_trying(no_backoff):
    attempts = []

    def connect(url, token):
        attempts.append(url)
        raise OSError("nowhere.invalid does not resolve")

    ch = channel.Channel("wss://nowhere.invalid/ws/agent", "tok",
                         connect=connect, interval=0.01)
    try:
        ch.start()
        assert _until(lambda: len(attempts) > 3)
    finally:
        ch.stop()


# --- the real library --------------------------------------------------------

def test_the_real_socket_carries_the_token_and_the_frames():
    """The contract with `websockets` over a real loopback socket: the `X-WM-Machine-Token`
    header, and `recv(timeout=...)` raising TimeoutError (the frame interval)."""
    from websockets.sync.server import serve

    seen = {"token": None, "frames": []}
    ready = threading.Event()

    def handler(ws):
        seen["token"] = ws.request.headers.get(channel.TOKEN_HEADER)
        ready.set()
        ws.send(json.dumps({"t": "query", "session": "cs-1", "text": "hi"}))
        seen["frames"].append(ws.recv())

    server = serve(handler, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    commands = []
    ch = channel.Channel(f"ws://127.0.0.1:{port}", "the-token", interval=0.01)
    ch.handle("query", commands.append)
    try:
        ch.start()
        assert ready.wait(5)
        assert _until(lambda: commands)
        ch.send_control(_ack("over the wire"))
        assert _until(lambda: seen["frames"])
    finally:
        ch.stop()
        server.shutdown()
    assert seen["token"] == "the-token"
    assert commands[0]["text"] == "hi"
    assert json.loads(seen["frames"][0]) == _ack("over the wire")


def test_the_token_travels_in_the_wm_header(monkeypatch):
    """`_connect` hands the token to the library as the X-WM-Machine-Token header."""
    import websockets.sync.client

    seen = {}

    def fake_connect(url, **kwargs):
        seen["url"] = url
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(websockets.sync.client, "connect", fake_connect)
    channel._connect("ws://panel.invalid/agent", "t")
    assert seen["additional_headers"] == {"X-WM-Machine-Token": "t"}
    assert seen["url"] == "ws://panel.invalid/agent"
