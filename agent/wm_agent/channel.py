"""The outbound channel: one websocket from this daemon to the panel.

THE CHANNEL IS A WINDOW, NEVER A CONTROL PATH. Every shape in this module comes
out of that one sentence, so it is worth writing down what the sentence forbids:
the daemon's loop may not await this socket, may not slow down for it, and may
not fail because of it. If the panel is unreachable for a week, commands still
run, sessions still run, the pane logs still fill, and core is still the
authority on all of it. The only thing lost is watching.

Three consequences, each of which is a design decision below rather than a
"be careful" comment:

- **The socket lives in its own thread.** `send_frame` is the only thing the
  rest of the daemon touches, and all it does is append to a deque under a lock
  it holds for microseconds. Nothing in a pass ever sees the socket.
- **The queue is BOUNDED and drops the OLDEST.** A blocking put would stall
  whatever thread feeds it, which is the pane pump, which is what would then
  stop reading the logs. Dropping the newest would be worse than dropping the
  oldest: a terminal viewer wants the last screen, never the first. What is
  dropped is SAID, in the stream, so a reader is never shown a splice as if it
  were continuous output.
- **Reconnect is exponential with jitter and a cap.** A panel restart must not
  be met with a hot retry loop, and the jitter is what keeps the daemons of
  every other Mac, dropped by the same restart, from resynchronising with this
  one onto the same second forever.

FRAMES ARE JSON WITH BASE64, not text. Terminal output is arbitrary bytes -
escape sequences, a partial UTF-8 codepoint at a chunk boundary, NUL - and a
JSON string cannot carry most of that. The lossy decode a text frame would need
corrupts exactly the escape codes the browser needs to draw the screen, so the
bytes travel encoded and are decoded once, in the terminal that renders them.
`panel/wm_panel/relay.py` never decodes them at all: it forwards the frame verbatim.

  up   (this daemon -> panel -> viewers): {"t": "out", "session": ..., "b64": ...}
  up   (this daemon -> panel -> ONE viewer): the same, plus "viewer": <id>
  up   (this daemon -> panel):            {"t": "ack", ...} and other control frames
  up   (this daemon -> panel -> ONE viewer): {"t": "chat", ...} and {"t": "history", ...},
                                          through `send_reliable`, which never drops
  down (viewer -> panel -> this daemon):  {"t": "keys", "session": ..., "text": ...}
                                          {"t": "resize", "session": ..., "cols": ..., "rows": ...}
  down (panel -> this daemon):            {"t": "attach", "session": ..., "viewer": <id>}

Down frames dispatch by `t` to the function registered for that kind with `handle`;
a kind nobody registered is dropped.

`attach` is the panel's, not a browser's: the relay knows when a viewer opens a
terminal socket and this daemon does not, and the replay of a session's tail
(`pane.Ring`) is the one thing that has to happen at exactly that moment. The
`viewer` id it carries is opaque here and echoed back on the reply.

Frame contents are never logged. Terminal output is whatever the session printed,
which includes anything a build, a test or a credential-shaped environment
variable happened to echo.
"""
import base64
import collections
import json
import logging
import random
import threading
import time

log = logging.getLogger("wm-agent.channel")

# What the socket thread swallows, with KeyboardInterrupt deliberately absent
# for this reason: Ctrl-C and launchd's SIGTERM must
# still stop this process. SystemExit is in it because a library that decides to
# exit the interpreter from a worker thread must not take the window down
# silently instead - it lands here as a logged failure and a reconnect.
_SWALLOWED = (Exception, SystemExit)

# The reconnect ladder: 1s, 2s, 4s ... 30s, each multiplied by the jitter below.
BACKOFF_START_SECONDS = 1
BACKOFF_CAP_SECONDS = 30
# Jitter as a fraction of the delay, never above 1.0, so a jittered delay can
# only ever be SHORTER than the ladder's step and the cap stays a real ceiling.
# The floor is 0.75 rather than something wider because the ladder doubles: at
# 0.75 every jittered delay is still strictly longer than the one before it
# (1.0 * d < 0.75 * 2d), so the backoff cannot accidentally go backwards on an
# unlucky draw and hammer a panel that is still coming up.
BACKOFF_JITTER_FLOOR = 0.75

# How long a connection has to last before it is treated as healthy enough to
# reset the ladder. Without it, a panel that accepts and immediately drops -
# a deploy loop, a proxy with no upstream - is met with a reconnect every
# second forever, because every failed attempt would follow a "successful"
# connect. Sized at the cap: a connection that outlived the longest backoff
# step was a working window, not a flap.
HEALTHY_SECONDS = BACKOFF_CAP_SECONDS

# The batch timer. Terminal output arrives in whatever chunks the pane produced;
# a frame per chunk is a websocket message per keystroke echo, and 100ms is
# under the threshold where a human reads the terminal as live.
FRAME_INTERVAL_SECONDS = 0.1

# The ceiling on ONE frame. A `swift build` floods, and a browser handed six
# megabytes in a single message stalls the tab that was supposed to be showing
# the build. The tail is what survives (see `elide`): the last screen is what a
# terminal reader wants, and the whole of it is in the pane log anyway, which is
# the record this is only a window onto.
FRAME_MAX_BYTES = 65536

# How many chunks may wait for the socket before the oldest is dropped. Chunks,
# not bytes, because that is the unit the deque bounds for free and the byte
# ceiling is enforced per frame above. 512 of them is a few seconds of a
# flooding build at the pump's rate, which is the right amount of slack for a
# panel that is restarting and the wrong amount for one that is gone.
QUEUE_MAX_CHUNKS = 512

# Handshake and shutdown timeouts for the real socket. Both bounded because this
# thread must stay responsive to `stop()`: the daemon exits on launchd's SIGTERM
# and on the crash-loop fuse, and neither may wait on a panel.
OPEN_TIMEOUT_SECONDS = 10
CLOSE_TIMEOUT_SECONDS = 5

# The agent's one line about a window it does not have. A named constant so a
# message spelled twice cannot disagree with itself.
NO_PANEL = ("no panel channel configured; sessions run but are not watchable "
            "from the panel")

# The header the panel authenticates the daemon with (the panel's agent
# socket). A shared secret rather than the panel's cookie: this side is not a
# browser, and the panel refuses the empty string, so a missing token is a
# refused handshake rather than an anonymous keyboard.
TOKEN_HEADER = "X-WM-Machine-Token"

# The longest the socket thread goes without calling its progress function: the
# receive timeout is the batch interval, and every backoff sleep is cut into steps
# of at most this.
PROGRESS_STEP_SECONDS = 5.0

# How many reliable frames may wait for the socket. Small, because the producer blocks
# when it is full: that is how a transcript tailer reads more slowly instead of losing
# entries.
CHAT_QUEUE_MAX_FRAMES = 4


def encode_out(session, data, viewer=None):
    """One `out` frame: base64 inside JSON, not raw text.

    See the module docstring for why the bytes cannot travel as a string. The
    session name is passed through as the panel gave it to us: it is what
    `relay.broadcast` fans out on, and a name this daemon does not recognise
    simply reaches no viewer.

    `viewer` addresses ONE browser instead of every viewer of the session, and
    it is only ever the id the panel itself sent in an `attach` frame - echoed
    back, never invented here. It exists for the replay: a tail resent to the
    whole session would repaint the terminal of somebody who was already
    watching, at the moment a second device opened the same session.
    """
    frame = {"t": "out", "session": session,
             "b64": base64.b64encode(data).decode()}
    if viewer is not None:
        frame["viewer"] = viewer
    return json.dumps(frame)


def marker(text):
    """An in-stream note that bytes are missing here.

    WHEN THIS MODULE DROPS, IT SAYS SO. A silent splice is worse than a gap: the
    reader sees a build jump from one line to another and reads it as what
    happened. The `\\r\\n` on both sides is not decoration - the surrounding
    bytes are, by definition, a stream that has just been cut, so the marker is
    put on a line of its own instead of being swallowed into whatever half
    written escape sequence it landed in.
    """
    return b"\r\n...[" + text + b"]...\r\n"


def elide(data, limit=FRAME_MAX_BYTES):
    """`data` capped to `limit` bytes, keeping the TAIL and saying what it cut.

    The tail, because a terminal viewer is reading the newest screen; the head
    is in the pane log, which is the record. The marker's own length is taken
    out of the budget so the returned frame really is within `limit` - counted
    against `len(data)`, which is an upper bound on the number it will print, so
    one pass is enough and no fixed point has to be chased.
    """
    if len(data) <= limit:
        return data
    keep = limit - len(marker(b"%d bytes elided" % len(data)))
    if keep < 1:
        # A limit smaller than the marker itself. Only reachable from a test's
        # tiny limit; saying that bytes are missing is worth more than the one
        # or two of them that would fit.
        return marker(b"%d bytes elided" % len(data))
    return marker(b"%d bytes elided" % (len(data) - keep)) + data[-keep:]


def backoff_delays(start=BACKOFF_START_SECONDS, cap=BACKOFF_CAP_SECONDS,
                   floor=BACKOFF_JITTER_FLOOR):
    """The reconnect ladder, forever: 1s, 2s, 4s ... capped, each jittered.

    A generator rather than a counter on the class because "how long to wait" is
    a sequence with one rule, and the caller's only two operations on it are
    "next" and "start again" - which is what `_run` does after a connection that
    lasted (HEALTHY_SECONDS).

    THE JITTER IS THE POINT of this being more than `min(2 ** n, 30)`. Two
    daemons that lose the same panel at the same moment - a deploy - come back
    on the same rung of an unjittered ladder and stay in step forever, and each
    reconnect storm then lands on the same second. There is one daemon today, so
    what jitter buys today is smaller and still real: the retry does not phase
    lock with whatever fixed rhythm took the panel down.
    """
    delay = start
    while True:
        yield delay * random.uniform(floor, 1.0)
        delay = min(delay * 2, cap)


def _connect(url, token):
    """Open the real socket. The import is lazy so that this module imports
    without a socket library in play and a missing window can never be an import
    failure; a failure to connect is one damped log line.

    The keepalive is left at the library's default (ping every 20s, 20s to
    answer) on purpose: it is what unwedges a `send` that is blocked on a peer
    which stopped draining, and what tells this side that a panel behind a proxy
    is gone rather than quiet.
    """
    from websockets.sync.client import connect
    return connect(url, additional_headers={TOKEN_HEADER: token},
                   open_timeout=OPEN_TIMEOUT_SECONDS,
                   close_timeout=CLOSE_TIMEOUT_SECONDS)


class Channel:
    """The daemon's end of the panel socket: frames up, commands down.

    Everything public here is safe to call from any thread and none of it
    blocks except `send_reliable`, which may wait up to its own timeout: `send_frame`
    and `send_control` append under a lock, `handle`, `on_progress` and `on_open`
    assign, `start` and `stop` move a thread. The socket is touched only by `_run` and
    what it calls.
    """

    def __init__(self, url, token, connect=None, interval=FRAME_INTERVAL_SECONDS,
                 queue_limit=QUEUE_MAX_CHUNKS, frame_max=FRAME_MAX_BYTES):
        self.url = url or ""
        self.interval = interval
        self.queue_limit = queue_limit
        self.frame_max = frame_max
        self._token = token or ""
        # Injected by the tests, which have no websockets and want no socket:
        # what breaks in this class is the QUEUEING and the RECONNECT, and both
        # are exercised through any object with send/recv/close.
        self._connect = connect or _connect
        self._lock = threading.Lock()
        # (session, bytes) in arrival order. A deque and not a queue.Queue
        # because the bound has to drop the OLDEST, and a Queue can only refuse
        # the newest or block the caller - and blocking the caller is the one
        # thing this module may never do.
        self._pending = collections.deque()
        # Already-encoded frames addressed to ONE viewer, in arrival order, and
        # a SECOND queue rather than a third element on the tuples above. They
        # are not batched and must not be: `_batch` coalesces a session's chunks
        # into one frame per tick, which is right for a stream and wrong for a
        # replay - a replay is one whole frame, sent once, to one browser.
        # Bounded like the other queue and dropped oldest-first, with no
        # accounting: what is lost is a scrollback the viewer can get by
        # reattaching, never a byte of the record.
        self._direct = collections.deque()
        # Already-encoded frames that must not be lost (chat, history): never dropped and
        # never elided. A full queue blocks `send_reliable` instead; cleared on every new
        # connection, whose `on_open` function makes the producer start again.
        self._reliable = collections.deque()
        self._reliable_room = threading.Condition(self._lock)
        self._open_fn = None
        # session -> bytes the bound cost it, until the next frame says so.
        self._dropped = {}
        self._handlers = {}
        self._progress = None
        self._progress_failed = False
        self._stopping = threading.Event()
        self._open = threading.Event()
        self._thread = None
        # How many connect attempts have failed since the last success. Zero is
        # also the damper: only the first failure of an outage is logged, and
        # the count is what the recovery line reports. Written structurally
        # here because there is one condition to damp.
        self._failures = 0
        self._handler_failed = False

    # --- what the rest of the daemon calls -----------------------------------

    def send_frame(self, session, data):
        """Queue a session's bytes. NEVER BLOCKS, NEVER RAISES, MAY DROP.

        This is the whole contract the rule of 2.5 needs from the up direction.
        There is no return value on purpose: a caller that could tell a dropped
        frame from a sent one would eventually branch on it, and the first
        branch anybody writes is a retry, which is a queue that grows, which is
        the stall this bound exists to prevent.
        """
        if not self.url or not data:
            return
        with self._lock:
            while len(self._pending) >= self.queue_limit:
                lost_session, lost = self._pending.popleft()
                self._dropped[lost_session] = (
                    self._dropped.get(lost_session, 0) + len(lost))
            self._pending.append((session, data))

    def send_replay(self, session, viewer, data):
        """Queue one session's tail for ONE viewer. Same contract as
        `send_frame`: never blocks, never raises, may drop.

        Addressed, so the browser that has just attached gets the history and
        the browser that has been watching for an hour does not get it again.
        `viewer` is the id that arrived in the panel's `attach` frame; this side
        never invents one, so an id the panel no longer knows simply reaches
        nobody.

        Sent whole rather than through `send_frame`, because the pump's
        per-session coalescing would merge a replay into the same frame as the
        live output that every viewer is getting - and then the tail would go to
        all of them after all.
        """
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

        THE ONE CALL HERE THAT BLOCKS, and only its caller: while CHAT_QUEUE_MAX_FRAMES
        frames wait, it waits up to `timeout` seconds for room. False when the timeout
        passes or no socket is open - the frame was not taken and the caller still holds
        it. A frame taken before a connection dropped is lost with that connection; the
        `on_open` function is how the producer learns it must start again.
        """
        if not self.url:
            return False
        deadline = time.monotonic() + timeout
        with self._reliable_room:
            while True:
                if not self._open.is_set():
                    return False
                if len(self._reliable) < CHAT_QUEUE_MAX_FRAMES:
                    self._reliable.append(frame)
                    return True
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._reliable_room.wait(left)

    def on_open(self, fn):
        """Register the function this class's own thread calls on every new connection,
        after the reliable queue is cleared; a second registration replaces the first."""
        self._open_fn = fn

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
        """Is there a live socket right now? A hint, never a gate on work: by
        the time a caller reads it the answer may have changed, and nothing
        important may depend on it either way."""
        return self._open.is_set()

    def is_running(self):
        """Is the socket thread alive? A probe for tests: the daemon's alive rule
        watches the channel through its `ExtraThread` progress instead."""
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self):
        """Start the socket thread. False when no panel is configured.

        The thread is a DAEMON thread: this process has to be able to exit on
        launchd's SIGTERM without waiting for a socket to a host that may not resolve.
        """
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
        """Ask the thread to end and wait a moment for it.

        Bounded and then abandoned: the thread may be inside a connect against
        an unreachable host, and a daemon thread does not hold the process open.
        Nothing downstream cares whether it ended before this returned.
        """
        self._stopping.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout)

    # --- the thread ----------------------------------------------------------

    def _run(self):
        """Connect, pump, and come back at a jittered backoff, forever.

        Every exception is swallowed here, including the ones a broken panel
        deploy would raise on every attempt: this thread ending would turn a
        transient outage into a window that stays dark until someone restarts
        the agent.
        """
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
                # The ordinary end of a connection: the peer went away, or the
                # keepalive decided it had. Not an error the first time it
                # happens either, which is why `_note_failure` damps.
                self._note_failure(error)
            finally:
                self._open.clear()
                with self._reliable_room:
                    self._reliable_room.notify_all()
                _close_quietly(conn)
            if time.monotonic() - opened >= HEALTHY_SECONDS:
                # That was a working window, not a flap: start the ladder again
                # so the next real outage reconnects in a second.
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
        """Send what is queued, then wait for a command, and repeat.

        THE RECEIVE TIMEOUT IS THE BATCH TIMER. One thread doing both directions
        needs no lock between them and cannot deadlock with itself, and the
        100ms it spends waiting for a command is exactly the 100ms output is
        meant to accumulate for. A second thread for the reader would buy
        nothing: commands are keystrokes, and a keystroke that waits for the
        current batch to be written has waited for one `send`.
        """
        while not self._stopping.is_set():
            self._tick()
            self._flush(conn)
            try:
                raw = conn.recv(timeout=self.interval)
            except TimeoutError:
                # Nothing was said in that window. The overwhelmingly common
                # case: the panel speaks only when a human types.
                continue
            self._deliver(raw)

    def _flush(self, conn):
        # Reliable frames first: their producer is blocked until there is room.
        for frame in self._reliable_batch():
            conn.send(frame)
        # The replays next, so a viewer that attached during this tick gets the
        # tail BEFORE the live bytes that follow it, rather than reading history
        # spliced in after the present.
        for frame in self._direct_batch():
            conn.send(frame)
        for session, data in self._batch():
            conn.send(encode_out(session, data))

    def _reliable_batch(self):
        with self._reliable_room:
            frames = list(self._reliable)
            self._reliable.clear()
            self._reliable_room.notify_all()
        return frames

    def _direct_batch(self):
        with self._lock:
            frames = list(self._direct)
            self._direct.clear()
        return frames

    def _batch(self):
        """Everything queued, coalesced into one frame per session.

        Per session and in arrival order, because that is what a terminal is: a
        session's bytes are a stream, and two frames for one session in one tick
        would be two messages the browser writes back to back anyway. The
        sessions themselves are unordered relative to each other, which is
        correct - they are different terminals.

        The queue is emptied under the lock and processed outside it, so a
        producer is never waiting on this class's encoding.
        """
        with self._lock:
            pending = list(self._pending)
            self._pending.clear()
            dropped, self._dropped = self._dropped, {}
        merged = {}
        for session, chunk in pending:
            merged.setdefault(session, []).append(chunk)
        for session in dropped:
            # A session whose only news this tick is that it lost bytes still
            # says so. Silence here is what would let a viewer read a splice as
            # continuous output.
            merged.setdefault(session, [])
        batch = []
        for session, chunks in merged.items():
            lost = dropped.get(session, 0)
            note = marker(b"%d bytes dropped" % lost) if lost else b""
            data = elide(b"".join(chunks), max(self.frame_max - len(note), 1))
            batch.append((session, note + data))
        return batch

    def _deliver(self, raw):
        """Hand one down frame to the function registered for its kind.

        Everything unparseable is dropped in silence. The panel rebuilds every
        frame it forwards (`relay._handle_viewer_frame`), so a frame that does
        not parse here is not a browser bug to report, it is noise, and this
        socket has no error channel to report it on anyway.

        A sink that raises is contained: it runs on this thread, and this thread
        is the window. The traceback is logged once per connection so a handler
        that fails on every keystroke does not write one per keystroke.
        """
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
        """One line per outage, not one per attempt.

        At the 30-second cap an undamped line is 2880 a day into
        the agent's error log, and the line that matters - the
        first one, and the recovery - would be buried in them. Damped, never silent.
        """
        if self._failures == 0:
            log.error("panel channel is down (%s): %r", self.url, error)
        self._failures += 1

    def _note_open(self):
        with self._reliable_room:
            self._reliable.clear()
        self._open.set()
        self._handler_failed = False
        if self._failures:
            log.info("panel channel attached after %d failed attempts",
                     self._failures)
        else:
            log.info("panel channel attached to %s", self.url)
        self._failures = 0
        fn = self._open_fn
        if fn is not None:
            try:
                fn()
            except _SWALLOWED:
                log.exception("the channel's open function raised")


def _close_quietly(conn):
    """A close that failed is a socket that was already gone, which is the state
    close was asked for. Nothing here is worth a line, let alone a raise."""
    try:
        conn.close()
    except _SWALLOWED:
        pass
