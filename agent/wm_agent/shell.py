"""The machine shell: the owner's login shell on this Mac, typed into from the panel.

The shell runs in the `machine-shell` tmux session on the agent's private socket. The agent
attaches a tmux client to it on a pty of its own: the pty's master is read for output and
written for input, so keys reach the shell only as bytes, never as an argument. One viewer
(a panel socket) at a time; a new open takes the shell over.

Shell bytes live in memory for one frame: nothing here logs, stores or forwards them anywhere
but the channel. A log line carries an op, a reason and a duration.
"""
import base64
import collections
import errno
import fcntl
import json
import logging
import os
import pwd
import re
import select
import signal
import struct
import subprocess
import termios
import threading
import time
from pathlib import Path

from wm_agent import tmux

log = logging.getLogger("wm.shell")

FRAMES = ("shell-open", "shell-in", "shell-resize", "shell-close")
# No `shell-in` for this long ends the shell; output does not count.
IDLE_SECONDS = 900
# How long a session outlives its viewer when the page goes away without a Close.
GRACE_SECONDS = 300
OUT_MAX_BYTES = 32 * 1024
IN_MAX_CHARS = 64 * 1024
MAX_DIMENSION = 1000
VIEWER_MAX_CHARS = 128
SEND_TIMEOUT_SECONDS = 2.0
# Keys waiting for the pty, queued frames included; input past it is dropped.
INPUT_MAX_BYTES = 1024 * 1024
# Frames waiting for the loop; past it a frame is dropped. Resizes merge into the latest.
COMMANDS_MAX = 64
# One loop pass waits this long for output.
PASS_SECONDS = 0.05
# A client asked to stop gets this long before SIGKILL.
KILL_WAIT_SECONDS = 1.0
# How long a client being dropped gets to take the keys it was just handed.
TAKE_WAIT_SECONDS = 0.2
FALLBACK_SHELL = "/bin/zsh"
# What a shell path and the home folder may be before they become tmux arguments.
SAFE_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
# Names the shell never inherits, even from a tmux server started with them: a `claude` typed
# in the shell is an external session.
DROPPED_ENV = ("WM_SESSION_ID", "WM_BRIDGED")


def _passwd_shell() -> str | None:
    try:
        return pwd.getpwuid(os.getuid()).pw_shell
    except KeyError:
        return None


def shell_argv(environ=os.environ) -> list[str]:
    """`<shell> -l`: `$SHELL`, else the passwd shell, else `/bin/zsh`, whichever first is an
    absolute path of safe characters."""
    for candidate in (environ.get("SHELL"), _passwd_shell()):
        if candidate and SAFE_PATH.fullmatch(candidate):
            return [candidate, "-l"]
    return [FALLBACK_SHELL, "-l"]


def shell_home() -> Path:
    """The owner's home, or `/` when its path has a character tmux should not see."""
    home = str(Path.home())
    return Path(home) if SAFE_PATH.fullmatch(home) else Path("/")


def _valid_viewer(frame: dict) -> str | None:
    viewer = frame.get("viewer")
    if isinstance(viewer, str) and 0 < len(viewer) <= VIEWER_MAX_CHARS:
        return viewer
    return None


def _dimension(value) -> int | None:
    if type(value) is int and 1 <= value <= MAX_DIMENSION:
        return value
    return None


def _size(frame: dict) -> tuple[int, int] | None:
    cols, rows = _dimension(frame.get("cols")), _dimension(frame.get("rows"))
    return None if cols is None or rows is None else (cols, rows)


def _set_size(master: int, cols: int, rows: int) -> None:
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _encode(frame: dict) -> str:
    return json.dumps(frame)


class MachineShell:
    """The agent's end of the machine shell. `on_frame` runs on the channel's thread: it checks
    a frame, queues it and returns at once. Everything else (tmux calls, the client, the pty,
    the timers) runs on the loop's own thread, so a hung client or tmux never holds the
    channel. `_lock` guards only the command queue, the count of queued input bytes and the
    write end of the wake pipe."""

    def __init__(self, channel, *, enabled: bool = True, argv: list[str] | None = None,
                 home: Path | None = None, monotonic=time.monotonic):
        self._channel = channel
        self._enabled = enabled
        self._argv = argv
        self._home = home
        self._monotonic = monotonic
        self._lock = threading.Lock()
        # (kind, viewer, payload) in arrival order, run by the loop
        self._commands: collections.deque[tuple[str, str, object]] = collections.deque()
        # input bytes queued or buffered and not yet written to the pty
        self._input_bytes = 0
        # a self-pipe: a queued frame wakes the loop out of its select at once
        self._wake_r: int | None = None
        self._wake_w: int | None = None
        # the loop's own state from here on
        self.viewer: str | None = None
        self.client: subprocess.Popen | None = None
        self.master: int | None = None
        # the client's end of the pty, by name, to see whether it took the last keys
        self._slave_path: str | None = None
        self.last_input = 0.0
        self.grace_until: float | None = None
        self._opened_at = 0.0
        self._input = bytearray()
        # encoded frames up, in order; the head is retried while the channel is open
        self._outbox: collections.deque[str] = collections.deque()

    # --- frames down, on the channel's thread --------------------------------

    def on_frame(self, frame: dict) -> None:
        viewer = _valid_viewer(frame)
        if viewer is None:
            return
        kind = frame.get("t")
        if kind in ("shell-open", "shell-resize"):
            size = _size(frame)
            if size is not None:
                self._queue(kind, viewer, size)
        elif kind == "shell-in":
            data = frame.get("data")
            if isinstance(data, str) and len(data) <= IN_MAX_CHARS:
                self._queue_input(viewer, data.encode("utf-8"))
        elif kind == "shell-close":
            linger = frame.get("linger")
            if isinstance(linger, bool):
                self._queue(kind, viewer, linger)

    def _queue(self, kind: str, viewer: str, payload: object) -> None:
        with self._lock:
            if kind == "shell-resize":
                # only this viewer's latest size matters
                kept = [c for c in self._commands if c[:2] != (kind, viewer)]
                if len(kept) != len(self._commands):
                    self._commands = collections.deque(kept)
            queued = self._push((kind, viewer, payload))
        if not queued:
            log.warning("shell frame dropped: %d frames queued", COMMANDS_MAX)

    def _queue_input(self, viewer: str, data: bytes) -> None:
        with self._lock:
            over = self._input_bytes + len(data) > INPUT_MAX_BYTES
            queued = not over and self._push(("shell-in", viewer, data))
            if queued:
                self._input_bytes += len(data)
        if over:
            log.warning("shell input dropped: %d bytes over the buffer", len(data))
        elif not queued:
            log.warning("shell frame dropped: %d frames queued", COMMANDS_MAX)

    def _push(self, command: tuple[str, str, object]) -> bool:
        """Under `_lock`: queue one command and wake the loop; False when the queue is full."""
        if len(self._commands) >= COMMANDS_MAX:
            return False
        self._commands.append(command)
        if self._wake_w is not None:
            try:
                os.write(self._wake_w, b"\0")
            except BlockingIOError:
                # the pipe is full, so the loop is already awake
                pass
        return True

    # --- commands, on the loop's thread --------------------------------------

    def _run_commands(self, on_progress) -> None:
        """Every queued command, in order, with a progress call after each: a burst of
        takeovers, each with its wait for the old client, is progress."""
        while True:
            with self._lock:
                if not self._commands:
                    return
                kind, viewer, payload = self._commands.popleft()
            if kind == "shell-open":
                self._open(viewer, *payload)
            elif kind == "shell-in":
                self._take_input(viewer, payload)
            elif kind == "shell-resize":
                self._resize(viewer, *payload)
            elif kind == "shell-close":
                self._close(viewer, payload)
            on_progress()

    def _open(self, viewer: str, cols: int, rows: int) -> None:
        if not self._enabled:
            self._closed(viewer, "disabled")
            log.info("shell refused disabled")
            return
        if self.viewer is not None and self.viewer != viewer:
            self._closed(self.viewer, "taken")
        self._drop_client()
        self.viewer = None
        try:
            if not tmux.has_shell():
                tmux.new_shell(self._wrapped_argv(), self._home or shell_home(), cols, rows)
            self._start_client(cols, rows)
        except (tmux.TmuxRefused, OSError) as error:
            # no session is left without a client and a timer
            self.grace_until = None
            self._kill_shell()
            self._closed(viewer, "failed")
            log.warning("shell refused failed (%s)", type(error).__name__)
            return
        self.viewer = viewer
        self.last_input = self._monotonic()
        self.grace_until = None
        self._opened_at = time.monotonic()
        self._outbox.append(_encode({"t": "shell-opened", "viewer": viewer}))
        log.info("shell open")

    def _wrapped_argv(self) -> list[str]:
        argv = self._argv or shell_argv()
        unset = [item for name in DROPPED_ENV for item in ("-u", name)]
        return ["/usr/bin/env", *unset, *argv]

    def _start_client(self, cols: int, rows: int) -> None:
        master, slave = os.openpty()
        try:
            self._slave_path = os.ttyname(slave)
            _set_size(master, cols, rows)
            os.set_blocking(master, False)
            client = subprocess.Popen(
                tmux.shell_attach_argv(), stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True, close_fds=True,
                env=tmux.client_env() | {"TERM": "xterm-256color"})
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        self.client, self.master = client, master

    def _take_input(self, viewer: str, data: bytes) -> None:
        if viewer != self.viewer or self.master is None:
            self._release(len(data))
            return
        self.last_input = self._monotonic()
        self._input += data

    def _release(self, count: int) -> None:
        with self._lock:
            self._input_bytes -= count

    def _resize(self, viewer: str, cols: int, rows: int) -> None:
        if viewer != self.viewer or self.master is None or self.client is None:
            return
        try:
            _set_size(self.master, cols, rows)
            # the pty is no controlling terminal, so the client gets no signal of its own
            os.kill(self.client.pid, signal.SIGWINCH)
        except OSError:
            pass

    def _close(self, viewer: str, linger: bool) -> None:
        if viewer != self.viewer:
            return
        self._drop_client()
        self.viewer = None
        if linger:
            self.grace_until = self._monotonic() + GRACE_SECONDS
            log.info("shell closed detached after %.0f s", self._held())
            return
        self.grace_until = None
        self._kill_shell()
        self._closed(viewer, "closed")
        log.info("shell closed closed after %.0f s", self._held())

    # --- helpers --------------------------------------------------------------

    def _closed(self, viewer: str, reason: str) -> None:
        self._outbox.append(_encode({"t": "shell-closed", "viewer": viewer, "reason": reason}))

    def _held(self) -> float:
        return time.monotonic() - self._opened_at

    def _kill_shell(self) -> None:
        """`tmux.kill_shell`, where a tmux that does not run is a failed kill, not the end of
        the loop."""
        try:
            tmux.kill_shell()
        except OSError as error:
            log.warning("shell tmux kill failed (%s)", type(error).__name__)

    def _has_shell(self) -> bool:
        try:
            return tmux.has_shell()
        except OSError as error:
            log.warning("shell tmux check failed (%s)", type(error).__name__)
            return False

    def _drop_client(self) -> None:
        """Stop the client (SIGTERM, then SIGKILL after a second), close its master and drop
        the keys it had not taken. The session stays."""
        if self.master is not None and self._input:
            # keys typed just before a close or a takeover: one last write that never blocks,
            # and a moment for the client to read them before it is stopped
            self._write_some()
            self._await_taken()
        client, master = self.client, self.master
        self.client = self.master = None
        if self._input:
            self._release(len(self._input))
            self._input.clear()
        if client is not None and client.poll() is None:
            client.terminate()
            try:
                client.wait(KILL_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                client.kill()
                client.wait()
        if master is not None:
            os.close(master)

    def _await_taken(self) -> None:
        """Wait up to TAKE_WAIT_SECONDS until the client has read every byte on its end of
        the pty; a stopped or gone client costs that time at most."""
        if self._slave_path is None or self.client is None or self.client.poll() is not None:
            return
        try:
            fd = os.open(self._slave_path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError:
            return
        try:
            deadline = time.monotonic() + TAKE_WAIT_SECONDS
            while time.monotonic() < deadline:
                pending = fcntl.ioctl(fd, termios.FIONREAD, struct.pack("i", 0))
                if struct.unpack("i", pending)[0] == 0:
                    return
                time.sleep(0.005)
        except OSError:
            return
        finally:
            os.close(fd)

    def _detach(self) -> None:
        """The page went away without a Close: keep the session for the grace."""
        if self.client is None:
            return
        self._drop_client()
        self.viewer = None
        self.grace_until = self._monotonic() + GRACE_SECONDS
        self._outbox.clear()
        log.info("shell closed offline after %.0f s", self._held())

    def _end(self, reason: str) -> None:
        """The shell is over: no client, no session, and the viewer told why."""
        viewer = self.viewer
        self._drop_client()
        self.viewer = None
        self.grace_until = None
        if self._has_shell():
            self._kill_shell()
        if viewer is not None:
            self._closed(viewer, reason)
        log.info("shell closed %s after %.0f s", reason, self._held())

    # --- the loop, on its own thread -----------------------------------------

    def run(self, stop: threading.Event, on_progress) -> None:
        try:
            wake_r, wake_w = os.pipe()
            # held before anything else can fail, so `close_all` closes both
            with self._lock:
                self._wake_r, self._wake_w = wake_r, wake_w
            os.set_blocking(wake_r, False)
            os.set_blocking(wake_w, False)
            while not stop.is_set():
                on_progress()
                self._pass(on_progress)
        finally:
            self.close_all()

    def _pass(self, on_progress) -> None:
        self._run_commands(on_progress)
        if self.client is not None and not self._channel.is_open():
            self._detach()
        self._check_timers()
        if not self._flush() or self.master is None or self.client is None:
            self._wait([], [])
            return
        master = self.master
        readable, writable = self._wait([master], [master] if self._input else [])
        if writable:
            self._write_some()
        if self.master is None:
            return
        if not readable:
            if self.client.poll() is not None:
                self._end("exited")
            return
        try:
            data = os.read(master, OUT_MAX_BYTES)
        except BlockingIOError:
            return
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            data = b""
        if not data:
            self._end("exited")
            return
        self._outbox.append(_encode({"t": "shell-out", "viewer": self.viewer,
                                     "b64": base64.b64encode(data).decode("ascii")}))
        self._flush()

    def _wait(self, reads: list[int], writes: list[int]) -> tuple[list[int], list[int]]:
        """Up to PASS_SECONDS for the pty or a queued frame; the wake pipe is drained."""
        wake = self._wake_r
        readable, writable, _ = select.select([*reads, *([wake] if wake is not None else [])],
                                              writes, [], PASS_SECONDS)
        if wake is not None and wake in readable:
            try:
                while os.read(wake, 4096):
                    pass
            except BlockingIOError:
                pass
            readable = [fd for fd in readable if fd != wake]
        return readable, writable

    def _write_some(self) -> None:
        """As many buffered keys as the pty takes now, without blocking."""
        try:
            written = os.write(self.master, self._input)
        except BlockingIOError:
            return
        except OSError:
            # the client is going away; the read side sees it end
            written = len(self._input)
        del self._input[:written]
        self._release(written)

    def _check_timers(self) -> None:
        now = self._monotonic()
        if self.grace_until is not None and now >= self.grace_until:
            self.grace_until = None
            self._kill_shell()
            log.info("shell closed grace after %.0f s", self._held())
        if self.client is not None and now - self.last_input >= IDLE_SECONDS:
            self._end("idle")

    def _flush(self) -> bool:
        """Send the outbox in order; False when a frame could not go and waits for the next
        pass. A refusal with the channel down detaches instead."""
        while self._outbox:
            text = self._outbox.popleft()
            if self._channel.send_reliable(text, SEND_TIMEOUT_SECONDS):
                continue
            if self._channel.is_open():
                self._outbox.appendleft(text)
            else:
                self._outbox.clear()
                self._detach()
            return False
        return True

    # --- start and stop ------------------------------------------------------

    def kill_leftover(self) -> None:
        """A `machine-shell` an earlier agent left has no viewer and no timer."""
        self._kill_shell()

    def close_all(self) -> None:
        """The agent stops: no client, no session."""
        self._drop_client()
        self.viewer = None
        self.grace_until = None
        self._outbox.clear()
        with self._lock:
            self._commands.clear()
            self._input_bytes = 0
            wake = (self._wake_r, self._wake_w)
            self._wake_r = self._wake_w = None
        for fd in wake:
            if fd is not None:
                os.close(fd)
        self._kill_shell()
