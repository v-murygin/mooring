"""The first process in a platform session's pane: `python -I -m wm_agent.bridge <spec>`.

It reads and removes the 0600 launch spec `{argv, cwd, env, session_id, unset}`, starts the
agent process with pipes, in a process group of its own, and serves its stdio on
`<state>/b/<session id>.sock`, one client at a time. The wire is JSON lines. Each line the
child writes gets the next sequence number and stays until the client acknowledges it, up to
`REPLAY_MAX_BYTES`; a client that connects gets a `hello`, a `gap` if unacknowledged lines were
lost, and every unacknowledged line again. The child's stderr
goes to the pane. The bridge moves lines and knows one thing of the protocols: the ids of the
answers a client wrote (Claude's `control_response` lines, JSON-RPC responses), while the line
before each is unacknowledged, which the `hello` names as `answered`, so a client that replays a
request knows it was answered. It
exits with the child's status, so the pane pid and the dead pane's status stay the session's
identity and end. Every signal it sends or passes on goes to the child's process group, so it
also reaches a `claude` that `cswap run` started as its own child.
"""
import collections
import json
import os
import selectors
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import psutil

from wm_agent.argv import Refused
from wm_agent.hook import BRIDGED_ENV
from wm_agent.paths import state_dir

# What Claude Code, its hooks and an IDE's terminal set for a child, and Mooring's launcher for the
# agent: one session's identity, never configuration. The tmux server keeps the environment of
# whatever started it, and one started from inside a Claude Code shell would hand these to every
# pane's child. A denylist, so what the owner sets on purpose (ANTHROPIC_BASE_URL,
# CLAUDE_CODE_USE_BEDROCK, a proxy, a CA, GIT_EDITOR) still reaches the child.
SESSION_SCOPED = (
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID",
    "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_VERSION", "CLAUDE_EFFORT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "CLAUDE_ENV_FILE", "CLAUDE_CODE_SSE_PORT", "AI_AGENT",
    "WM_LAUNCHER_PID",
)

# macOS's `sun_path` is 104 bytes with its closing NUL.
SOCKET_PATH_MAX = 104
REPLAY_MAX_BYTES = 8 * 1024 * 1024
LINE_MAX_BYTES = 8 * 1024 * 1024
EXIT_LINGER_SECONDS = 60
# After the client's `close`: SIGTERM to the child, then SIGKILL, counted from the close.
TERM_AFTER_SECONDS = 5
KILL_AFTER_SECONDS = 15
# A client that takes no byte of its pending output for this long is dropped; it replays on
# reconnect.
SEND_TIMEOUT_SECONDS = 10
# Each unacknowledged line counts this much more than its bytes against `REPLAY_MAX_BYTES`: the
# window bounds memory, and many short lines cost more than their text.
LINE_OVERHEAD = 64
# The bridge moves the next message into a client's out-buffer only while it holds less than this.
HIGH_WATER_BYTES = 64 * 1024
# A client's out-buffer never holds more than the high-water mark and one longest framed line (a
# byte of the child's output is at most six bytes once JSON-escaped). The check is the guard; past
# it the client is dropped and replays from its acknowledgement on reconnect.
OUT_MAX_BYTES = HIGH_WATER_BYTES + 6 * LINE_MAX_BYTES + 1024
# What a client may have pending at the bridge: one line it has not finished, and the stdin bytes
# the child has not taken. Past it the client is dropped.
CLIENT_MAX_BYTES = 4 * 1024 * 1024
# Reads of the old client's remaining data before a new connection is turned away or taken.
DRAIN_MAX_READS = 16
# The most answered request ids kept, the oldest dropped first, and the longest one kept.
ANSWERED_MAX = 1024
ANSWERED_ID_MAX = 256
_TICK = 0.1


def answer_id(message: object) -> str | None:
    """The id of the request a line a client wrote answers, as the adapters look it up: Claude's
    `control_response` by its request id, a JSON-RPC response (an `id` with a `result` or an
    `error`, no `method`) by its id as JSON. None for any other line."""
    if not isinstance(message, dict):
        return None
    if message.get("type") == "control_response":
        response = message.get("response")
        request_id = response.get("request_id") if isinstance(response, dict) else None
        return request_id if isinstance(request_id, str) else None
    rpc_id = message.get("id")
    if "method" in message or not ("result" in message or "error" in message) \
            or isinstance(rpc_id, bool) or not isinstance(rpc_id, str | int):
        return None
    return json.dumps(rpc_id)


def _socket_file(session_id: int) -> Path:
    return state_dir() / "b" / f"{session_id}.sock"


def socket_path(session_id: int) -> Path:
    """The socket's path, with its 0700 folder made."""
    path = _socket_file(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    return path


def check_socket_path(session_id: int) -> None:
    """Refuses a path too long for the socket; changes nothing on disk."""
    if len(os.fsencode(_socket_file(session_id))) >= SOCKET_PATH_MAX:
        raise Refused("socket_path_too_long")


def _encode(message: dict) -> bytes:
    return (json.dumps(message) + "\n").encode()


class _Bridge:
    def __init__(self, child: subprocess.Popen, listener: socket.socket):
        self.child = child
        try:
            self.child_start = psutil.Process(child.pid).create_time()
        except psutil.Error:
            self.child_start = time.time()
        self.listener = listener
        self.client: socket.socket | None = None
        self.client_buf = b""
        self.client_out = bytearray()
        self.client_writing = False
        self.out_since: float | None = None
        # What the client has not been sent yet, in order: lines (the `unacked` entries) and the
        # gap and exit messages between and after them. `sent_seq` is the last line sent to it.
        self.pending: collections.deque[tuple | dict] = collections.deque()
        self.sent_seq = 0
        self.out_buf = bytearray()
        self.dropping = False
        self.in_buf = b""
        self.stdin_closing = False
        self.next_seq = 1
        self.acked = 0
        self.lost_through = 0
        self.unacked: collections.deque[tuple[int, str, int]] = collections.deque()
        self.unacked_bytes = 0
        # A request id a client answered, to the last line the child had written then: the
        # request's line is at or before it, so once that line is acknowledged or lost the
        # request is replayed no more and its id goes.
        self.answered: dict[str, int] = {}
        self.term_at: float | None = None
        self.kill_at: float | None = None
        self.status: int | None = None
        self.signal: int | None = None
        self.exited_at: float | None = None
        self.stop = False
        self.hangup = False
        self.sel = selectors.DefaultSelector()
        os.set_blocking(child.stdout.fileno(), False)
        os.set_blocking(child.stdin.fileno(), False)
        self.sel.register(child.stdout, selectors.EVENT_READ, self._read_child)
        self.sel.register(listener, selectors.EVENT_READ, self._accept)

    # The child.

    def _read_child(self) -> None:
        while True:
            try:
                data = os.read(self.child.stdout.fileno(), 65536)
            except BlockingIOError:
                return
            if not data:
                self.sel.unregister(self.child.stdout)
                self.child.stdout.close()
                return
            self._take(data)

    def _take(self, data: bytes) -> None:
        self.out_buf += data
        if b"\n" not in data:
            # A long line arrives in many reads: only the new bytes are searched.
            if len(self.out_buf) > LINE_MAX_BYTES:
                self.out_buf.clear()
                self.dropping = True
            return
        *raws, rest = self.out_buf.split(b"\n")
        self.out_buf = bytearray(rest)
        for raw in raws:
            if self.dropping or len(raw) > min(LINE_MAX_BYTES, REPLAY_MAX_BYTES - LINE_OVERHEAD):
                self.dropping = False
                self._lose(self.next_seq)
                self.next_seq += 1
                self._enqueue({"gap": {"lost_through": self.lost_through}})
                continue
            self._line(raw.decode(errors="replace"), len(raw))

    def _line(self, line: str, size: int) -> None:
        seq, self.next_seq = self.next_seq, self.next_seq + 1
        entry = (seq, line, size + LINE_OVERHEAD)
        self.unacked.append(entry)
        self.unacked_bytes += entry[2]
        while self.unacked_bytes > REPLAY_MAX_BYTES:
            lost, _, cost = self.unacked.popleft()
            self.unacked_bytes -= cost
            self._lose(lost)
            if self.client is not None and lost > self.sent_seq:
                # The client is further behind than the window reaches: it replays, with a gap.
                self._drop_client()
        self._enqueue(entry)

    def _lose(self, seq: int) -> None:
        self.lost_through = max(self.lost_through, seq)
        self._forget_answered()

    def _forget_answered(self) -> None:
        gone = max(self.acked, self.lost_through)
        for request_id, mark in list(self.answered.items()):
            if mark <= gone:
                del self.answered[request_id]

    def _note_answer(self, line: str) -> None:
        """An answer the client wrote (`answer_id`): its id, while its request may be replayed.
        Nothing else of the line is kept."""
        if '"control_response"' not in line and '"result"' not in line \
                and '"error"' not in line:
            return
        try:
            message = json.loads(line)
        except ValueError:
            return
        request_id = answer_id(message)
        if request_id is None or len(request_id) > ANSWERED_ID_MAX:
            return
        mark = self.next_seq - 1
        if mark <= max(self.acked, self.lost_through):
            return
        self.answered.pop(request_id, None)
        self.answered[request_id] = mark
        while len(self.answered) > ANSWERED_MAX:
            del self.answered[next(iter(self.answered))]

    def _write_child(self) -> None:
        try:
            written = os.write(self.child.stdin.fileno(), self.in_buf)
        except BlockingIOError:
            return
        except BrokenPipeError:
            written = len(self.in_buf)
        self.in_buf = self.in_buf[written:]
        if not self.in_buf:
            self.sel.unregister(self.child.stdin)
            if self.stdin_closing:
                self._close_stdin()

    def _queue_stdin(self, data: bytes) -> None:
        if self.child.stdin.closed or self.stdin_closing:
            return
        if len(self.in_buf) + len(data) > CLIENT_MAX_BYTES:
            self._drop_client()
            return
        if not self.in_buf:
            self.sel.register(self.child.stdin, selectors.EVENT_WRITE, self._write_child)
        self.in_buf += data

    def _close_stdin(self) -> None:
        try:
            self.child.stdin.close()
        except BrokenPipeError:
            pass

    def _close_child(self) -> None:
        if self.term_at is None:
            now = time.monotonic()
            self.term_at = now + TERM_AFTER_SECONDS
            self.kill_at = now + KILL_AFTER_SECONDS
        self.stdin_closing = True
        if not self.in_buf and not self.child.stdin.closed:
            self._close_stdin()

    def _escalate(self) -> None:
        now = time.monotonic()
        if self.term_at is not None and now >= self.term_at:
            self.term_at = None
            self._signal_child(signal.SIGTERM)
        if self.kill_at is not None and now >= self.kill_at:
            self.kill_at = None
            self._signal_child(signal.SIGKILL)

    def _signal_child(self, sig: int) -> None:
        """`sig` to the child's process group, while the child is not reaped: until then its pid,
        and so the group's id, cannot be reused."""
        if self.child.returncode is None:
            try:
                os.killpg(self.child.pid, sig)
            except ProcessLookupError:
                pass

    def _reap(self) -> None:
        code = self.child.poll()
        if code is None:
            return
        if not self.child.stdout.closed:
            # What the child wrote before it ended is still in the pipe; a grandchild that keeps
            # the pipe open does not hold the exit.
            self._read_child()
            if not self.child.stdout.closed:
                self.sel.unregister(self.child.stdout)
                self.child.stdout.close()
        if self.in_buf:
            self.sel.unregister(self.child.stdin)
            self.in_buf = b""
        if not self.child.stdin.closed:
            self._close_stdin()
        self.term_at = self.kill_at = None
        self.status, self.signal = (128 - code, -code) if code < 0 else (code, None)
        self.exited_at = time.monotonic()
        self._enqueue(self._exit_message())

    def _exit_message(self) -> dict:
        return {"exit": {"status": self.status, "signal": self.signal}}

    def on_signal(self, sig: int, _frame) -> None:
        """SIGINT, SIGTERM and SIGHUP to the pane pid reach the child; to a bridge whose child
        has ended, they end the linger. SIGHUP is the pane going away: no linger after it."""
        if self.status is not None or sig == signal.SIGHUP:
            self.stop = True
        if sig == signal.SIGHUP:
            self.hangup = True
        self._signal_child(sig)

    # The client.

    def _accept(self) -> None:
        conn, _ = self.listener.accept()
        # The old client may have gone while the new one connected: what it sent, then its EOF.
        # A bounded look; the rest of it is read on later turns of the loop.
        for _ in range(DRAIN_MAX_READS):
            if self.client is None or not self._read_client():
                break
        if self.client is not None:
            conn.close()
            return
        conn.setblocking(False)
        self.client, self.client_buf = conn, b""
        self.client_out.clear()
        self.pending.clear()
        self.sent_seq = 0
        self.sel.register(conn, selectors.EVENT_READ, self._client_ready)
        self._emit({"hello": {"child_pid": self.child.pid, "child_start": self.child_start,
                              "next_seq": self.next_seq, "answered": list(self.answered)}})
        if self.lost_through > self.acked:
            self._emit({"gap": {"lost_through": self.lost_through}})
        # The replay is not encoded at once: the pump takes one line at a time as the socket does.
        self.pending.extend(self.unacked)
        if self.status is not None:
            self.pending.append(self._exit_message())
        self._pump()

    def _client_ready(self) -> None:
        self._pump()
        if self.client is not None:
            self._read_client()

    def _read_client(self) -> bool:
        """One read from the client; True if it took data."""
        conn = self.client
        try:
            data = conn.recv(65536)
        except BlockingIOError:
            return False
        except OSError:
            data = b""
        if not data:
            self._drop_client()
            return False
        self.client_buf += data
        *lines, self.client_buf = self.client_buf.split(b"\n")
        for raw in lines:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if isinstance(message, dict):
                self._handle(message)
            if self.client is not conn:
                return False
        if len(self.client_buf) > CLIENT_MAX_BYTES:
            self._drop_client()
            return False
        return True

    def _handle(self, message: dict) -> None:
        if isinstance(message.get("write"), str):
            # One stdin line: a raw line break would split it into two.
            if "\n" not in message["write"] and "\r" not in message["write"]:
                self._queue_stdin(message["write"].encode() + b"\n")
                self._note_answer(message["write"])
        elif type(message.get("ack")) is int:
            self.acked = max(self.acked, message["ack"])
            while self.unacked and self.unacked[0][0] <= self.acked:
                _, _, size = self.unacked.popleft()
                self.unacked_bytes -= size
            self._forget_answered()
        elif message.get("close") is True:
            self._close_child()

    def _emit(self, message: dict) -> None:
        """Append one message to the client's out-buffer."""
        data = _encode(message)
        if len(self.client_out) + len(data) > OUT_MAX_BYTES:
            self._drop_client()
            return
        self.client_out += data

    def _enqueue(self, item: tuple | dict) -> None:
        if self.client is None:
            return
        self.pending.append(item)
        if not self.client_writing:
            self._pump()

    def _pump(self) -> None:
        """Move pending messages into the out-buffer while it is below the high-water mark and
        send what the socket takes; the rest waits for a writable event."""
        while self.client is not None:
            while self.pending and len(self.client_out) < HIGH_WATER_BYTES:
                item = self.pending.popleft()
                if isinstance(item, tuple):
                    seq, line, _ = item
                    if seq <= self.acked:
                        continue
                    self.sent_seq = seq
                    item = {"seq": seq, "line": line}
                self._emit(item)
                if self.client is None:
                    return
            self._flush_client()
            if (self.client is None or not self.pending
                    or len(self.client_out) >= HIGH_WATER_BYTES):
                return

    def _flush_client(self) -> None:
        """Send what the socket takes now; the rest waits for a writable event."""
        conn = self.client
        if conn is None:
            return
        progressed = False
        while self.client_out:
            try:
                sent = conn.send(self.client_out)
            except BlockingIOError:
                break
            except OSError:
                self._drop_client()
                return
            del self.client_out[:sent]
            progressed = True
        waiting = bool(self.client_out)
        if not waiting:
            self.out_since = None
        elif progressed or self.out_since is None:
            self.out_since = time.monotonic()
        if waiting != self.client_writing:
            self.client_writing = waiting
            events = selectors.EVENT_READ | (selectors.EVENT_WRITE if waiting else 0)
            self.sel.modify(conn, events, self._client_ready)

    def _drop_stalled(self) -> None:
        if self.out_since is not None and time.monotonic() - self.out_since > SEND_TIMEOUT_SECONDS:
            self._drop_client()

    def _drop_client(self) -> None:
        if self.client is None:
            return
        self.sel.unregister(self.client)
        self.client.close()
        self.client = None
        self.client_buf = b""
        self.client_out.clear()
        self.pending.clear()
        self.client_writing = False
        self.out_since = None

    # The loop.

    def _done(self) -> bool:
        if self.status is None:
            return False
        if self.stop or not self.unacked:
            return True
        return time.monotonic() - self.exited_at >= EXIT_LINGER_SECONDS

    def _dispatch(self, ready: list) -> None:
        """Run each ready key's callback, unless an earlier callback in the same batch
        unregistered its file: a dropped client, or a new client on the same descriptor."""
        for key, _ in ready:
            if self.sel.get_map().get(key.fd) is key:
                key.data()

    def run(self) -> int:
        while not self._done():
            self._dispatch(self.sel.select(_TICK))
            self._drop_stalled()
            self._escalate()
            if self.status is None:
                self._reap()
        # The exit message and the lines before it, for a client that is still taking them.
        while (self.client is not None and (self.client_out or self.pending)
               and not self.hangup):
            self._dispatch(self.sel.select(_TICK))
            self._drop_stalled()
        self._drop_client()
        return self.status


def main(argv: list[str]) -> int:
    # Installed before the child starts, so a signal at startup is never lost: it waits for the
    # child and is passed on to it.
    bridge: _Bridge | None = None
    pending: list[int] = []

    def on_signal(sig: int, frame) -> None:
        if bridge is None:
            pending.append(sig)
        else:
            bridge.on_signal(sig, frame)

    previous = {sig: signal.signal(sig, on_signal)
                for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        (spec_path,) = argv
        try:
            with open(spec_path) as handle:
                spec = json.load(handle)
        finally:
            Path(spec_path).unlink(missing_ok=True)
        command, cwd, env, session_id = spec["argv"], spec["cwd"], spec["env"], spec["session_id"]
        child_env = {k: v for k, v in os.environ.items() if k not in SESSION_SCOPED}
        child_env.update(env)
        # the agent's own denylist, after every merge: the server's and the spec's values both
        for name in spec["unset"]:
            child_env.pop(name, None)
        child_env[BRIDGED_ENV] = "1"
        path = socket_path(session_id)
        path.unlink(missing_ok=True)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            listener.bind(str(path))
        finally:
            os.umask(old)
        os.chmod(path, 0o600)
        listener.listen(4)
        child = subprocess.Popen(command, cwd=cwd, env=child_env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, start_new_session=True)
    except Exception as exc:  # noqa: BLE001 - any failure is a dead pane with status 127
        message = " ".join(f"mooring bridge: {type(exc).__name__}: {exc}".split())
        print(message, file=sys.stderr, flush=True)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        return 127
    bridge = _Bridge(child, listener)
    for sig in pending:
        bridge.on_signal(sig, None)
    try:
        return bridge.run()
    finally:
        listener.close()
        path.unlink(missing_ok=True)


class BridgeClient:
    """One connection to a session's bridge."""

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self._buf = b""

    @classmethod
    def connect(cls, session_id: int) -> "BridgeClient":
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(str(_socket_file(session_id)))
        return cls(sock)

    def lines(self) -> Iterator[dict]:
        """Each message from the bridge until it closes the connection."""
        with self.sock.makefile("rb") as reader:
            for raw in reader:
                if not raw.endswith(b"\n"):
                    # The bridge dropped this client mid-line: no message.
                    return
                yield json.loads(raw)

    def fileno(self) -> int:
        return self.sock.fileno()

    def receive(self) -> list[dict] | None:
        """For a caller that selects on `fileno`: one read, and the whole messages it completed;
        None once the bridge closed the connection."""
        data = self.sock.recv(65536)
        if not data:
            return None
        self._buf += data
        *raws, self._buf = self._buf.split(b"\n")
        return [json.loads(raw) for raw in raws if raw.strip()]

    def write(self, line: str) -> None:
        self._send({"write": line})

    def ack(self, seq: int) -> None:
        self._send({"ack": seq})

    def close_child(self) -> None:
        self._send({"close": True})

    def close(self) -> None:
        # A reader `lines()` left open keeps the descriptor alive past `close`; the shutdown
        # ends the connection for the bridge at once.
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    def _send(self, message: dict) -> None:
        self.sock.sendall(_encode(message))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
