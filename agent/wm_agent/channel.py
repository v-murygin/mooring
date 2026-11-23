"""The outbound channel: one websocket from this daemon to the panel.

The channel is a window, never a control path: the daemon's loop never awaits, slows down for
or fails because of this socket. The socket lives in its own thread; `send_frame` only appends
to a bounded deque that drops the OLDEST and says what it dropped, in the stream. Reconnect is
exponential with jitter and a cap.

Frames are JSON with base64: terminal output is arbitrary bytes, and the panel forwards the
frame verbatim. Up: `out` (to every viewer, or to one with `viewer`), `ack` and other control
frames, and `chat` / `history` through `send_reliable`, which never drops. Down: `keys`,
`resize`, and the panel's `attach` (the moment to replay a session's tail to that viewer).
Down frames dispatch by `t` to the function registered with `handle`; frame contents are never
logged.
"""
import base64
import collections
import json
import logging
import random
import threading
import time

log = logging.getLogger("wm-agent.channel")

# What the socket thread swallows. Not KeyboardInterrupt: Ctrl-C and launchd's SIGTERM must
# still stop this process. SystemExit, so a library exiting from a worker thread becomes a
# logged failure and a reconnect.
_SWALLOWED = (Exception, SystemExit)

# The reconnect ladder: 1s, 2s, 4s ... 30s, each multiplied by the jitter below.
BACKOFF_START_SECONDS = 1
BACKOFF_CAP_SECONDS = 30
# Jitter as a fraction of the delay, never above 1.0, so the cap stays a ceiling. At 0.75 every
# jittered delay is still longer than the one before it (1.0 * d < 0.75 * 2d).
BACKOFF_JITTER_FLOOR = 0.75

# A connection that lasted this long resets the ladder; without it a panel that accepts and
# drops at once is met with a reconnect every second. Sized at the cap.
HEALTHY_SECONDS = BACKOFF_CAP_SECONDS

# The batch timer: a frame per chunk would be a message per keystroke echo, and 100ms still
# reads as live.
FRAME_INTERVAL_SECONDS = 0.1

# The ceiling on ONE frame: a browser handed megabytes in one message stalls. The tail
# survives (`elide`); the whole output is in the pane log.
FRAME_MAX_BYTES = 65536

# How many chunks may wait for the socket before the oldest is dropped (the byte ceiling is per
# frame): a few seconds of a flooding build.
QUEUE_MAX_CHUNKS = 512

# Handshake and shutdown timeouts: the thread must stay responsive to `stop()`.
OPEN_TIMEOUT_SECONDS = 10
CLOSE_TIMEOUT_SECONDS = 5

# The agent's one line about a window it does not have.
NO_PANEL = ("no panel channel configured; sessions run but are not watchable "
            "from the panel")

# The header the panel authenticates the daemon with; the panel refuses an empty token.
TOKEN_HEADER = "X-WM-Machine-Token"

# The longest the socket thread goes without calling its progress function: the
# receive timeout is the batch interval, and every backoff sleep is cut into steps
# of at most this.
PROGRESS_STEP_SECONDS = 5.0

# How many reliable frames, and how many bytes of them, may wait for the socket. Small,
# because the producer blocks when it is full: that is how a transcript tailer reads more
# slowly instead of losing entries. The byte bound holds memory; the frame count lets the
# many small frames of a replay leave in one flush. An empty queue takes any one frame.
CHAT_QUEUE_MAX_FRAMES = 64
CHAT_QUEUE_MAX_BYTES = 1024 * 1024


def encode_out(session, data, viewer=None):
    """One `out` frame: base64 inside JSON. `viewer` addresses ONE browser and is only ever the
    id the panel sent in an `attach` frame, so a replay never repaints another viewer's screen."""
    frame = {"t": "out", "session": session,
             "b64": base64.b64encode(data).decode()}
    if viewer is not None:
        frame["viewer"] = viewer
    return json.dumps(frame)


def marker(text):
    """An in-stream note that bytes are missing here, on a line of its own: a silent splice
    would read as continuous output."""
    return b"\r\n...[" + text + b"]...\r\n"


def elide(data, limit=FRAME_MAX_BYTES):
    """`data` capped to `limit` bytes, keeping the TAIL and saying what it cut. The marker's
    length comes out of the budget, so the result is within `limit`."""
    if len(data) <= limit:
        return data
    keep = limit - len(marker(b"%d bytes elided" % len(data)))
    if keep < 1:
        # a limit smaller than the marker itself (only a test's tiny limit): the marker wins
        return marker(b"%d bytes elided" % len(data))
    return marker(b"%d bytes elided" % (len(data) - keep)) + data[-keep:]


def backoff_delays(start=BACKOFF_START_SECONDS, cap=BACKOFF_CAP_SECONDS,
                   floor=BACKOFF_JITTER_FLOOR):
    """The reconnect ladder, forever: 1s, 2s, 4s ... capped, each jittered so daemons dropped
    by the same panel restart do not reconnect in step."""
    delay = start
    while True:
        yield delay * random.uniform(floor, 1.0)
        delay = min(delay * 2, cap)


def _connect(url, token):
    """Open the real socket; the import is lazy, so a missing window is never an import
    failure. The library's default keepalive is what unwedges a `send` to a peer that stopped
    draining."""
    from websockets.sync.client import connect
    return connect(url, additional_headers={TOKEN_HEADER: token},
                   open_timeout=OPEN_TIMEOUT_SECONDS,
                   close_timeout=CLOSE_TIMEOUT_SECONDS)


class Channel:
    """The daemon's end of the panel socket: frames up, commands down. Everything public is
    thread-safe and only `send_reliable` blocks; the socket is touched only by `_run`."""

    def __init__(self, url, token, connect=None, interval=FRAME_INTERVAL_SECONDS,
                 queue_limit=QUEUE_MAX_CHUNKS, frame_max=FRAME_MAX_BYTES):
        self.url = url or ""
        self.interval = interval
        self.queue_limit = queue_limit
        self.frame_max = frame_max
        self._token = token or ""
        # injected by the tests: any object with send/recv/close
        self._connect = connect or _connect
        self._lock = threading.Lock()
        # (session, bytes) in arrival order; a deque because the bound must drop the OLDEST,
        # and the caller must never block
        self._pending = collections.deque()
        # already-encoded frames for ONE viewer (replays): never batched with the stream,
        # dropped oldest-first like the other queue
        self._direct = collections.deque()
        # already-encoded frames that must not be lost (chat, history): a full queue blocks
        # `send_reliable`; cleared on every new connection, whose `on_open` restarts the producer
        self._reliable = collections.deque()
        self._reliable_bytes = 0
        self._reliable_room = threading.Condition(self._lock)
        self._open_fn = None
        self._state_fn = None
        self._state_failed = False
        # session -> bytes the bound cost it, until the next frame says so.
        self._dropped = {}
        self._handlers = {}
        self._progress = None
        self._progress_failed = False
        self._stopping = threading.Event()
        self._open = threading.Event()
        self._thread = None
        # connect attempts failed since the last success; only the first failure of an outage
        # is logged
        self._failures = 0
        self._handler_failed = False

    # --- what the rest of the daemon calls -----------------------------------

    def send_frame(self, session, data):
        """Queue a session's bytes. NEVER BLOCKS, NEVER RAISES, MAY DROP; no return value, so
        no caller can grow a retry queue on it."""
        if not self.url or not data:
            return
        with self._lock:
            while len(self._pending) >= self.queue_limit:
                lost_session, lost = self._pending.popleft()
                self._dropped[lost_session] = (
                    self._dropped.get(lost_session, 0) + len(lost))
            self._pending.append((session, data))

    def send_replay(self, session, viewer, data):
        """Queue one session's tail for ONE viewer (the id from the panel's `attach`). Same
        contract as `send_frame`; sent whole, so the per-session coalescing never merges a
        replay into every viewer's live output."""
        if not self.url or not data:
            return
        frame = encode_out(session, elide(data, self.frame_max), viewer)
        with self._lock:
            while len(self._direct) >= self.queue_limit:
                self._direct.popleft()
            self._direct.append(frame)

    def send_control(self, frame):
        """Queue one control frame (an ack) up. Same contract as `send_frame`: never
        blocks, never raises, may drop. It goes on the direct queue, so it is sent
        before the next batch of output. A frame that does not encode is dropped."""
        if not self.url or not isinstance(frame, dict):
            return
        try:
            text = json.dumps(frame)
        except (TypeError, ValueError):
            return
        with self._lock:
            while len(self._direct) >= self.queue_limit:
                self._direct.popleft()
            self._direct.append(text)

    def send_reliable(self, frame, timeout):
        """Queue one encoded frame that must arrive whole: True once it is taken.

        THE ONE CALL HERE THAT BLOCKS, up to `timeout` while the queue is full. False when the
        frame was not taken. A frame taken before a connection dropped is lost with it; `on_open`
        tells the producer to start again.
        """
        if not self.url:
            return False
        deadline = time.monotonic() + timeout
        with self._reliable_room:
            while True:
                if not self._open.is_set():
                    return False
                if self._reliable_has_room(len(frame)):
                    self._reliable.append(frame)
                    self._reliable_bytes += len(frame)
                    return True
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._reliable_room.wait(left)

    def _reliable_has_room(self, size):
        """Under `_reliable_room`."""
        if not self._reliable:
            return True
        return (len(self._reliable) < CHAT_QUEUE_MAX_FRAMES
                and self._reliable_bytes + size <= CHAT_QUEUE_MAX_BYTES)

    def on_open(self, fn):
        """Register the function this class's own thread calls on every new connection,
        after the reliable queue is cleared; a second registration replaces the first."""
        self._open_fn = fn

    def on_state(self, fn):
        """Register the function this class's own thread calls with `(True, None)` on every
        new connection and `(False, <exception class name>)` on every failed connect or
        dropped socket; a second registration replaces the first."""
        self._state_fn = fn

    def handle(self, kind, fn):
        """Register the function for down frames whose `t` is `kind`; a second
        registration for the same kind replaces the first. Called on this class's
        own thread, so it must not block for long: it delays the next batch of
        output, though nothing else in the daemon."""
        self._handlers[kind] = fn

    def on_progress(self, fn):
        """Register the function this class's own loop calls at least every
        PROGRESS_STEP_SECONDS whatever its state - connected and idle, connecting,
        or backing off - so a loop stuck anywhere stops calling it."""
        self._progress = fn

    def is_open(self):
        """Is there a live socket right now? A hint, never a gate on work."""
        return self._open.is_set()

    def is_running(self):
        """Is the socket thread alive? A probe for tests: the daemon's alive rule
        watches the channel through its `ExtraThread` progress instead."""
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self):
        """Start the socket thread (a daemon thread). False when no panel is configured."""
        if not self.url:
            log.info(NO_PANEL)
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run,
                                        name="wm-agent-channel", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout=1.0):
        """Ask the thread to end and wait a moment for it; then abandon it (it may be inside a
        connect to an unreachable host)."""
        self._stopping.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout)

    # --- the thread ----------------------------------------------------------

    def _run(self):
        """Connect, pump, and come back at a jittered backoff, forever. Every exception is
        swallowed: this thread ending would leave the window dark until a restart."""
        delays = backoff_delays()
        while not self._stopping.is_set():
            self._tick()
            opened = time.monotonic()
            try:
                conn = self._connect(self.url, self._token)
            except _SWALLOWED as error:
                self._note_failure(error)
                self._backoff(next(delays))
                continue
            self._note_open()
            try:
                self._pump(conn)
            except _SWALLOWED as error:
                # the peer went away or the keepalive decided it had: damped like a failure
                self._note_failure(error)
            finally:
                self._open.clear()
                with self._reliable_room:
                    self._reliable_room.notify_all()
                _close_quietly(conn)
            if time.monotonic() - opened >= HEALTHY_SECONDS:
                # a working window, not a flap: start the ladder again
                delays = backoff_delays()
            self._backoff(next(delays))

    def _wait(self, seconds):
        """Sleep up to `seconds`, waking at `stop()`; True once stopping."""
        return self._stopping.wait(seconds)

    def _backoff(self, seconds):
        """A reconnect delay, in steps of at most PROGRESS_STEP_SECONDS with a
        progress call after each."""
        left = seconds
        while left > 0:
            step = min(left, PROGRESS_STEP_SECONDS)
            if self._wait(step):
                return
            left -= step
            self._tick()

    def _tick(self):
        fn = self._progress
        if fn is None:
            return
        try:
            fn()
        except _SWALLOWED:
            if not self._progress_failed:
                self._progress_failed = True
                log.exception("the channel's progress function raised; further "
                              "failures are not logged")

    def _pump(self, conn):
        """Send what is queued, then wait for a command, and repeat. The receive timeout is the
        batch timer, so one thread serves both directions without a lock."""
        while not self._stopping.is_set():
            self._tick()
            self._flush(conn)
            try:
                raw = conn.recv(timeout=self.interval)
            except TimeoutError:
                # nothing was said in that window: the panel speaks only when a human types
                continue
            self._deliver(raw)

    def _flush(self, conn):
        # Reliable frames first: their producer is blocked until there is room.
        for frame in self._reliable_batch():
            conn.send(frame)
        # the replays next, so an attaching viewer gets the tail BEFORE the live bytes
        for frame in self._direct_batch():
            conn.send(frame)
        for session, data in self._batch():
            conn.send(encode_out(session, data))

    def _reliable_batch(self):
        with self._reliable_room:
            frames = list(self._reliable)
            self._reliable.clear()
            self._reliable_bytes = 0
            self._reliable_room.notify_all()
        return frames

    def _direct_batch(self):
        with self._lock:
            frames = list(self._direct)
            self._direct.clear()
        return frames

    def _batch(self):
        """Everything queued, coalesced into one frame per session in arrival order. The queue
        is emptied under the lock and encoded outside it."""
        with self._lock:
            pending = list(self._pending)
            self._pending.clear()
            dropped, self._dropped = self._dropped, {}
        merged = {}
        for session, chunk in pending:
            merged.setdefault(session, []).append(chunk)
        for session in dropped:
            # a session whose only news this tick is lost bytes still says so
            merged.setdefault(session, [])
        batch = []
        for session, chunks in merged.items():
            lost = dropped.get(session, 0)
            note = marker(b"%d bytes dropped" % lost) if lost else b""
            data = elide(b"".join(chunks), max(self.frame_max - len(note), 1))
            batch.append((session, note + data))
        return batch

    def _deliver(self, raw):
        """Hand one down frame to the function registered for its kind. An unparseable frame is
        dropped in silence (the panel rebuilds every frame it forwards). A raising sink is
        contained and logged once per connection."""
        try:
            frame = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(frame, dict) or not isinstance(frame.get("t"), str):
            return
        handler = self._handlers.get(frame["t"])
        if handler is None:
            return
        try:
            handler(frame)
        except _SWALLOWED:
            if not self._handler_failed:
                self._handler_failed = True
                log.exception("a panel command was refused by its handler; "
                              "further ones are counted, not logged, until the "
                              "channel reconnects")

    # --- the damper ----------------------------------------------------------

    def _note_failure(self, error):
        """One line per outage, not one per attempt, and one on recovery."""
        if self._failures == 0:
            log.error("panel channel is down (%s): %r", self.url, error)
        self._failures += 1
        self._tell_state(False, type(error).__name__)

    def _note_open(self):
        with self._reliable_room:
            self._reliable.clear()
            self._reliable_bytes = 0
        self._open.set()
        self._handler_failed = False
        if self._failures:
            log.info("panel channel attached after %d failed attempts",
                     self._failures)
        else:
            log.info("panel channel attached to %s", self.url)
        self._failures = 0
        self._tell_state(True, None)
        fn = self._open_fn
        if fn is not None:
            try:
                fn()
            except _SWALLOWED:
                log.exception("the channel's open function raised")

    def _tell_state(self, is_open, error):
        fn = self._state_fn
        if fn is None:
            return
        try:
            fn(is_open, error)
        except _SWALLOWED:
            if not self._state_failed:
                self._state_failed = True
                log.exception("the channel's state function raised; further failures are "
                              "not logged")


def _close_quietly(conn):
    """A close that failed is a socket that was already gone, which is the state
    close was asked for. Nothing here is worth a line, let alone a raise."""
    try:
        conn.close()
    except _SWALLOWED:
        pass
