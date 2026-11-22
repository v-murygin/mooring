"""The outbound channel: a window, never a control path. A dead channel that stops the daemon,
a full queue that blocks its producer or a pass that waits on the socket would each fail a test
here. No real socket except in the last test: `Channel` takes its connector.
"""
import base64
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


def _sessions(sent):
    return [json.loads(frame)["session"] for frame in sent]


def _payload(frame):
    return base64.b64decode(json.loads(frame)["b64"])


# --- framing -----------------------------------------------------------------

def test_a_frame_is_json_with_base64_so_control_bytes_survive():
    """The reason the wire is not text: none of these bytes can travel in a
    JSON string, and the escape codes are exactly what the browser renders."""
    frame = channel.encode_out("cs-1", b"\x1b[2J\x00binary\xff\xfe")
    assert json.loads(frame)["t"] == "out"
    assert json.loads(frame)["session"] == "cs-1"
    assert _payload(frame) == b"\x1b[2J\x00binary\xff\xfe"


def test_a_frame_the_panel_can_read_is_what_the_relay_parses():
    """The keys panel's relay and terminal actually look at. Three
    names on two sides of a wire, and a rename on one side is silent."""
    assert set(json.loads(channel.encode_out("cs-1", b"hi"))) == {"t", "session", "b64"}


def test_output_over_the_cap_is_cut_to_its_tail_and_says_so():
    """A `swift build` floods; a browser handed six megabytes in one message
    stalls. The tail survives because that is the screen a viewer is reading."""
    out = channel.elide(b"a" * 500 + b"THE END", limit=200)
    assert len(out) <= 200
    assert out.endswith(b"THE END")
    assert b"bytes elided" in out


def test_output_under_the_cap_is_passed_through_untouched():
    assert channel.elide(b"quiet pane", limit=200) == b"quiet pane"


def test_a_marker_stands_on_its_own_line():
    """Injected into a live terminal stream, and the bytes on both sides of it
    are a stream that was just cut - so it must not be swallowed into whatever
    half-written escape sequence it landed in."""
    assert channel.marker(b"12 bytes dropped") == b"\r\n...[12 bytes dropped]...\r\n"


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
    ch.send_frame("cs-1", b"hello")


def test_sending_with_no_panel_configured_is_a_no_op():
    ch = channel.Channel("", "")
    ch.send_frame("cs-1", b"hello")
    assert ch._batch() == []


def test_the_queue_drops_the_oldest_when_it_is_full():
    """A terminal viewer wants the last screen, never the first. Dropping the
    newest would show them the beginning of a build forever."""
    ch = channel.Channel("wss://x/ws", "t", queue_limit=3)
    for n in range(6):
        ch.send_frame("cs-1", b"%d" % n)
    (_, data), = ch._batch()
    assert data.endswith(b"345")
    assert b"012" not in data


def test_a_drop_is_announced_in_the_stream_not_swallowed():
    """A silent splice is worse than a gap: the reader takes the join for what
    happened."""
    ch = channel.Channel("wss://x/ws", "t", queue_limit=2)
    for n in range(5):
        ch.send_frame("cs-1", b"chunk%d" % n)
    (_, data), = ch._batch()
    assert b"18 bytes dropped" in data, data


def test_a_session_whose_only_news_is_a_loss_still_reports_it():
    """The drop and the next output can land in different ticks. If a loss were
    only ever reported alongside new bytes, a session that went quiet right
    after the drop would never mention it."""
    ch = channel.Channel("wss://x/ws", "t", queue_limit=1)
    ch.send_frame("cs-1", b"lost-to-the-bound")
    ch.send_frame("cs-2", b"kept")
    batch = dict(ch._batch())
    assert b"17 bytes dropped" in batch["cs-1"]
    assert batch["cs-2"] == b"kept"


def test_a_flood_neither_blocks_nor_grows_without_bound():
    """The rule that keeps a dead channel harmless. A blocking put would stall
    the pane pump, and an unbounded one would eat the Mac."""
    ch = channel.Channel("wss://x/ws", "t", queue_limit=64)
    started = time.monotonic()
    for _ in range(20000):
        ch.send_frame("cs-1", b"x" * 64)
    assert len(ch._pending) == 64
    assert time.monotonic() - started < 2.0


def test_one_session_gets_one_frame_per_tick():
    """Coalesced, because a session's bytes are a stream and two messages the
    browser writes back to back are one write with extra framing."""
    ch = channel.Channel("wss://x/ws", "t")
    for part in (b"one ", b"two ", b"three"):
        ch.send_frame("cs-1", part)
    assert ch._batch() == [("cs-1", b"one two three")]


def test_two_sessions_are_two_frames_because_they_are_two_terminals():
    ch = channel.Channel("wss://x/ws", "t")
    ch.send_frame("cs-1", b"a")
    ch.send_frame("cs-2", b"b")
    ch.send_frame("cs-1", b"c")
    assert sorted(ch._batch()) == [("cs-1", b"ac"), ("cs-2", b"b")]


def test_a_single_frame_is_capped_even_when_the_batch_is_huge():
    ch = channel.Channel("wss://x/ws", "t", frame_max=128)
    for _ in range(50):
        ch.send_frame("cs-1", b"y" * 64)
    (_, data), = ch._batch()
    assert len(data) <= 128
    assert b"bytes elided" in data


# --- the replay: one frame, one viewer ---------------------------------------

def test_a_replay_carries_the_viewer_it_is_addressed_to():
    """The whole difference from `send_frame`. Broadcast, a session's tail
    repaints the terminal of whoever was already watching at the moment a second
    device opens the same session."""
    ch = channel.Channel("wss://x/ws", "t")
    ch.send_replay("cs-1", "7", b"the last screen")
    frame, = ch._direct_batch()
    assert json.loads(frame)["viewer"] == "7"
    assert _payload(frame) == b"the last screen"


def test_ordinary_output_carries_no_viewer_and_reaches_everyone():
    """The relay branches on the field's presence, so live output must not have
    one."""
    assert "viewer" not in json.loads(channel.encode_out("cs-1", b"live"))


def test_a_replay_is_not_coalesced_into_the_live_stream():
    """Two queues, because `_batch` merges a session's chunks into one frame per
    tick - which is right for a stream and would send the addressed tail to
    every viewer of the session."""
    ch = channel.Channel("wss://x/ws", "t")
    ch.send_frame("cs-1", b"live")
    ch.send_replay("cs-1", "7", b"tail")
    assert ch._batch() == [("cs-1", b"live")]
    assert len(ch._direct_batch()) == 1


def test_a_replay_is_capped_like_any_other_frame():
    """A browser handed six megabytes in one message stalls the tab that was
    supposed to be showing the session."""
    ch = channel.Channel("wss://x/ws", "t", frame_max=128)
    ch.send_replay("cs-1", "7", b"z" * 4096)
    frame, = ch._direct_batch()
    assert len(_payload(frame)) <= 128
    assert b"bytes elided" in _payload(frame)


def test_the_replay_queue_is_bounded_like_the_other_one():
    """Nothing in this module may grow without bound, whatever the panel does."""
    ch = channel.Channel("wss://x/ws", "t", queue_limit=4)
    for n in range(50):
        ch.send_replay("cs-1", str(n), b"tail")
    assert len(ch._direct_batch()) == 4


def test_a_replay_on_an_unconfigured_channel_is_a_no_op():
    ch = channel.Channel("", "")
    ch.send_replay("cs-1", "7", b"tail")
    assert ch._direct_batch() == []


def test_the_replay_is_written_before_the_output_that_follows_it(no_backoff):
    """A viewer that attached during this tick has to read the tail before the
    live bytes, or it reads history spliced in after the present."""
    sock = _FakeSocket()
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    try:
        ch.start()
        assert _until(lambda: ch.is_open())
        ch.send_frame("cs-1", b"live")
        ch.send_replay("cs-1", "7", b"tail")
        assert _until(lambda: len(sock.sent) >= 2)
    finally:
        ch.stop()
    assert [_payload(frame) for frame in sock.sent[:2]] == [b"tail", b"live"]


# --- the socket loop ---------------------------------------------------------

def test_the_channel_writes_what_was_queued(no_backoff):
    sock = _FakeSocket()
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    try:
        ch.start()
        assert _until(lambda: ch.is_open())
        ch.send_frame("cs-1", b"\x1b[32mgreen\x1b[0m")
        assert _until(lambda: sock.sent)
    finally:
        ch.stop()
    assert _sessions(sock.sent) == ["cs-1"]
    assert _payload(sock.sent[0]) == b"\x1b[32mgreen\x1b[0m"


def test_a_command_reaches_the_handler(no_backoff):
    seen = []
    sock = _FakeSocket(inbox=[json.dumps({"t": "keys", "session": "cs-1",
                                          "text": "ls\r"})])
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    ch.handle("keys", seen.append)
    try:
        ch.start()
        assert _until(lambda: seen)
    finally:
        ch.stop()
    assert seen[0]["t"] == "keys" and seen[0]["session"] == "cs-1"


@pytest.mark.parametrize("raw", ["not json at all", "[]", '"a string"', "null",
                                 json.dumps({"session": "cs-1"}),
                                 json.dumps({"t": 7})])
def test_garbage_from_the_panel_is_ignored(no_backoff, raw):
    """Dropped in silence: the panel rebuilds every frame it forwards, so
    anything that does not parse here is noise, and this socket has no error
    channel to answer it on anyway."""
    seen = []
    sock = _FakeSocket(inbox=[raw, json.dumps({"t": "keys", "session": "cs-1"})])
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    ch.handle("keys", seen.append)
    try:
        ch.start()
        assert _until(lambda: seen)
    finally:
        ch.stop()
    assert [frame["t"] for frame in seen] == ["keys"]


def test_a_handler_that_raises_does_not_take_the_window_down(no_backoff):
    """The sink runs on this thread. A handler that throws on every keystroke
    must cost keystrokes, not the terminal everyone else is watching."""
    seen = []

    def handler(frame):
        seen.append(frame)
        raise RuntimeError("the handler is broken")

    sock = _FakeSocket(inbox=[json.dumps({"t": "keys", "session": "cs-1"}),
                              json.dumps({"t": "keys", "session": "cs-1"})])
    ch = channel.Channel("wss://x/ws", "tok", connect=lambda url, token: sock,
                         interval=0.01)
    ch.handle("keys", handler)
    try:
        ch.start()
        assert _until(lambda: len(seen) == 2)
        ch.send_frame("cs-1", b"still here")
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
        ch.send_frame("cs-1", b"after the reconnect")
        assert _until(lambda: second.sent)
    finally:
        ch.stop()
    assert _payload(second.sent[0]) == b"after the reconnect"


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
        ch.send_frame("cs-1", b"still flowing")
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
    header, and `recv(timeout=...)` raising TimeoutError (the batch timer)."""
    from websockets.sync.server import serve

    seen = {"token": None, "frames": []}
    ready = threading.Event()

    def handler(ws):
        seen["token"] = ws.request.headers.get(channel.TOKEN_HEADER)
        ready.set()
        ws.send(json.dumps({"t": "keys", "session": "cs-1", "text": "hi"}))
        seen["frames"].append(ws.recv())

    server = serve(handler, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    commands = []
    ch = channel.Channel(f"ws://127.0.0.1:{port}", "the-token", interval=0.01)
    ch.handle("keys", commands.append)
    try:
        ch.start()
        assert ready.wait(5)
        assert _until(lambda: commands)
        ch.send_frame("cs-1", b"\x1b[2J\x00bytes")
        assert _until(lambda: seen["frames"])
    finally:
        ch.stop()
        server.shutdown()
    assert seen["token"] == "the-token"
    assert commands[0]["text"] == "hi"
    assert _payload(seen["frames"][0]) == b"\x1b[2J\x00bytes"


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
