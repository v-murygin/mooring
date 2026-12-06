"""A short-lived JSON-RPC child: start it, run the handshake and the requests one after another,
stop it. It reads what no session process holds, such as a Codex home's models, account, rate
limits and threads.

Every request the child makes of us gets an error answer, and nothing waits on one; its
notifications go to `notified` when given (an ACP agent's `session/load` replay), else nowhere,
and with `linger` the child is read that long past the last answer, for the notifications that
follow it. When done the
child's stdin is closed, then SIGTERM and SIGKILL go to its process group, as the bridge does;
the call returns within `timeout` whatever the child does. Only the methods, the duration and the
outcome are logged, never a line."""
import logging
import os
import selectors
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from wm_agent.adapters.jsonrpc import Codec, JsonRpcError, Notification, Request, Result

log = logging.getLogger(__name__)

# One at a time on a Mac: each starts a whole agent process.
ONESHOT_LOCK = threading.Lock()

NOT_SUPPORTED = -32601
TIMED_OUT = JsonRpcError(None, -32001, "timeout")
EXITED = JsonRpcError(None, -32002, "exited")
NOT_STARTED = JsonRpcError(None, -32003, "not started")
LINE_TOO_LONG = JsonRpcError(None, -32004, "line too long")

# The longest stop: stdin closed, then SIGTERM a third in, then SIGKILL two thirds in. Never more
# than a quarter of the call's timeout.
STOP_SECONDS = 3.0
# Room for a long thread's `thread/read` with its turns.
LINE_MAX_BYTES = 64 * 1024 * 1024

# `(method, params)` of a notification the child wrote.
Notified = Callable[[str, object], None]


class _Child:
    def __init__(self, proc: subprocess.Popen, deadline: float):
        self.proc = proc
        self.deadline = deadline
        self.buf = bytearray()
        self.sel = selectors.DefaultSelector()
        os.set_blocking(proc.stdout.fileno(), False)
        self.sel.register(proc.stdout, selectors.EVENT_READ)
        self.eof = False
        self.too_long = False

    def send(self, line: str) -> bool:
        try:
            self.proc.stdin.write(line.encode() + b"\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            return False
        return True

    def next_line(self, until: float | None = None) -> str | None:
        """The next line, or `None` at EOF, at the deadline (or `until`, when sooner) or past
        `LINE_MAX_BYTES`."""
        deadline = self.deadline if until is None else min(until, self.deadline)
        while True:
            cut = self.buf.find(b"\n")
            if 0 <= cut <= LINE_MAX_BYTES:
                line = bytes(self.buf[:cut])
                del self.buf[:cut + 1]
                return line.decode(errors="replace")
            if len(self.buf) > LINE_MAX_BYTES:
                self.too_long = True
                return None
            if self.eof:
                return None
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            if self.sel.select(left):
                chunk = self.proc.stdout.read(65536)
                if chunk:
                    self.buf += chunk
                elif chunk is not None:
                    self.eof = True

    def _signal(self, sig: int) -> None:
        try:
            os.killpg(self.proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def stop(self, budget: float) -> None:
        """Stdin closed, then SIGTERM and SIGKILL to the group while the child lives, as the
        bridge does; after the child exits the group gets SIGKILL once more, for a grandchild
        that ignored SIGTERM."""
        start = time.monotonic()
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        for share, sig in ((1 / 3, signal.SIGTERM), (2 / 3, signal.SIGKILL)):
            try:
                self.proc.wait(max(0.0, start + budget * share - time.monotonic()))
                break
            except subprocess.TimeoutExpired:
                self._signal(sig)
        try:
            self.proc.wait(max(0.0, start + budget - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
        self._signal(signal.SIGKILL)
        self.sel.close()
        self.proc.stdout.close()


def _take(child: _Child, codec: Codec, raw: str, notified: Notified | None):
    """One line of the child: its own request answered with an error, a notification given to
    `notified`; the parsed message."""
    message = codec.parse(raw)
    if isinstance(message, Request):
        child.send(codec.error(message.id, NOT_SUPPORTED, "not supported by this client"))
    elif isinstance(message, Notification) and notified is not None:
        notified(message.method, message.params)
    return message


def _call(child: _Child, codec: Codec, method: str, params: dict | None,
          notified: Notified | None = None) -> dict | JsonRpcError:
    """Sends one request and waits for its answer, taking the child's own lines on the way."""
    request_id, line = codec.request(method, params)
    if not child.send(line):
        return EXITED
    while True:
        raw = child.next_line()
        if raw is None:
            return LINE_TOO_LONG if child.too_long else EXITED if child.eof else TIMED_OUT
        message = _take(child, codec, raw, notified)
        if isinstance(message, (Result, JsonRpcError)) and message.id == request_id:
            return message.value if isinstance(message, Result) else message


def _linger(child: _Child, codec: Codec, seconds: float, notified: Notified | None) -> None:
    """Reads the child until it is quiet for `seconds`, or the deadline."""
    while (raw := child.next_line(time.monotonic() + seconds)) is not None:
        _take(child, codec, raw, notified)


def _outcome(results: list) -> str:
    if not results:
        return "ok"
    worst = next((r for r in results if isinstance(r, JsonRpcError)), None)
    return "ok" if worst is None else f"error {worst.code}"


def run(argv: list[str], *, env: dict, cwd: Path, handshake: list[tuple[str, dict | None]],
        requests: list[tuple[str, dict | None]], timeout: float = 20.0,
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
        with_version: bool = False, notified: Notified | None = None,
        linger: float = 0.0) -> list[dict | JsonRpcError]:
    """One answer per request: its result, its error, or `TIMED_OUT`, `EXITED`, `NOT_STARTED` or
    `LINE_TOO_LONG`.
    A handshake entry with params `None` is a notification; a failed handshake request is every
    request's answer. `env` is the child's whole environment. `with_version` speaks JSON-RPC 2.0
    with its `"jsonrpc"` field, as ACP agents do; Codex leaves it out. `notified` takes each
    notification the child writes; `linger` reads the child after the last answer until it is
    quiet that long."""
    started = time.monotonic()
    deadline = started + timeout
    ops = ",".join(method for method, _ in requests) or "-"
    if not ONESHOT_LOCK.acquire(timeout=timeout):
        log.info("oneshot %s: busy after %.1fs", ops, time.monotonic() - started)
        return [TIMED_OUT] * len(requests)
    try:
        results = _run(argv, env, cwd, handshake, requests, deadline, popen, with_version,
                       notified, linger)
    finally:
        ONESHOT_LOCK.release()
    log.info("oneshot %s: %s in %.1fs", ops, _outcome(results), time.monotonic() - started)
    return results


def _run(argv, env, cwd, handshake, requests, deadline, popen, with_version, notified,
         linger) -> list[dict | JsonRpcError]:
    stop_budget = min(STOP_SECONDS, max(0.0, deadline - time.monotonic()) / 4)
    try:
        proc = popen(argv, env=dict(env), cwd=cwd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return [NOT_STARTED] * len(requests)
    child = _Child(proc, deadline - stop_budget)
    codec = Codec(with_version=with_version)
    results: list[dict | JsonRpcError] = []
    try:
        for method, params in handshake:
            if params is None:
                if not child.send(codec.notify(method, None)):
                    return [EXITED] * len(requests)
                continue
            answer = _call(child, codec, method, params, notified)
            if isinstance(answer, JsonRpcError):
                return [answer] * len(requests)
        for method, params in requests:
            answer = _call(child, codec, method, params, notified)
            results.append(answer)
            if answer in (TIMED_OUT, EXITED, LINE_TOO_LONG):
                results += [answer] * (len(requests) - len(results))
                return results
        if linger > 0:
            _linger(child, codec, linger, notified)
        return results
    finally:
        child.stop(stop_budget)
