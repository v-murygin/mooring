"""The machine shell's relay: one browser tab per machine on `/ws/shell/<machine_id>`, to and
from that machine's agent.

`ws.py` authenticates the socket, asks core to admit the open, and hands it to `serve_shell`
under a viewer id of its own. Every frame is rebuilt, never forwarded: the browser's `open`,
`in`, `resize` and `close` become the agent's `shell-open`, `shell-in`, `shell-resize` and
`shell-close` under the panel's viewer id, and the agent's `shell-opened`, `shell-out` and
`shell-closed` reach the browser only when they come from that machine's live socket and name
its current viewer. A new open takes the shell over: the old tab is told `taken` and closed.

Output and keys exist here for one frame only. A log line carries an op, the machine id, a
reason code and a duration, never data, `b64` or a size per key.
"""
import asyncio
import contextlib
import json
import logging
import re
import threading
import time

from wm_panel import relay

log = logging.getLogger("wm-panel.shell")

# The browser's `open` must come this soon after the accept.
OPEN_FRAME_TIMEOUT_SECONDS = 5.0
# The agent's `shell-opened` must come this soon after `shell-open`.
OPEN_TIMEOUT_SECONDS = 10.0
# One `in` at most, the agent's own limit.
IN_MAX_CHARS = 64 * 1024
MAX_DIMENSION = 1000
AGENT_FRAMES = ("shell-opened", "shell-out", "shell-closed")
# The agent's reasons a browser hears as they are; any other reads `failed`.
AGENT_REASONS = frozenset({"taken", "idle", "exited", "closed", "offline", "failed", "disabled"})

MACHINE_ID = re.compile(r"[1-9][0-9]{0,9}")

CLOSED = 1000     # the shell is over; the reason went in the `closed` frame
POLICY = 1008     # the first frame was not an `open`


class ShellViewer:
    """One browser tab's shell socket. `viewer_id` is the panel's own, `uuid4().hex`; the
    browser never sees it. `opened` is set once the agent attached; `started` is monotonic."""

    __slots__ = ("machine_id", "opened", "started", "viewer_id", "ws")

    def __init__(self, ws, machine_id: int, viewer_id: str):
        self.ws = ws
        self.machine_id = machine_id
        self.viewer_id = viewer_id
        self.opened = False
        self.started = time.monotonic()


# The current viewer of each machine. Guarded by `_lock`, with no await inside.
viewers: dict[int, ShellViewer] = {}
_lock = threading.Lock()
_tasks: set[asyncio.Task] = set()


def is_machine_id(value: str) -> bool:
    return MACHINE_ID.fullmatch(value) is not None


def log_line(op: str, machine_id: int, reason: str, started: float) -> None:
    """The one shell log line; `started` is monotonic."""
    log.info("shell %s machine=%s %s in %.0f ms", op, machine_id, reason,
             (time.monotonic() - started) * 1000)


def _log(op: str, viewer: ShellViewer, reason: str) -> None:
    log_line(op, viewer.machine_id, reason, viewer.started)


def _take(viewer: ShellViewer) -> ShellViewer | None:
    """Register `viewer` as its machine's current one; the viewer it replaced, if any."""
    with _lock:
        old = viewers.get(viewer.machine_id)
        viewers[viewer.machine_id] = viewer
    return old


def _release(viewer: ShellViewer) -> bool:
    """Unregister `viewer` if it is still current; True when it was."""
    with _lock:
        if viewers.get(viewer.machine_id) is not viewer:
            return False
        del viewers[viewer.machine_id]
        return True


def _is_current(viewer: ShellViewer) -> bool:
    with _lock:
        return viewers.get(viewer.machine_id) is viewer


def _spawn(coro) -> None:
    # The loop keeps only a weak reference to a task: the set holds it until it ends.
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _send(ws, frame: dict) -> bool:
    try:
        await asyncio.wait_for(ws.send_text(json.dumps(frame)), relay.SEND_TIMEOUT_SECONDS)
        return True
    except Exception:  # noqa: BLE001 - any send failure is a tab gone or wedged
        return False


async def close_with(ws, reason: str, code: int = CLOSED) -> None:
    """`closed {reason}`, then the socket closes; a tab already gone is left alone."""
    await _send(ws, {"t": "closed", "reason": reason})
    await _close(ws, code)


async def _close(ws, code: int = CLOSED) -> None:
    # A socket that will not close is already gone.
    with contextlib.suppress(Exception):
        await asyncio.wait_for(ws.close(code=code), relay.SEND_TIMEOUT_SECONDS)


async def _to_agent(viewer: ShellViewer, kind: str, **fields) -> bool:
    return await relay.registry.send_to_agent(
        viewer.machine_id, json.dumps({"t": kind, "viewer": viewer.viewer_id, **fields}))


def _dimension(value) -> int | None:
    return value if type(value) is int and 1 <= value <= MAX_DIMENSION else None


def _size(frame: dict) -> dict | None:
    cols, rows = _dimension(frame.get("cols")), _dimension(frame.get("rows"))
    return None if cols is None or rows is None else {"cols": cols, "rows": rows}


async def _open_frame(ws) -> dict | None:
    """The first frame, exactly `{t: "open", cols, rows}`, as its size; None for anything else
    or for silence."""
    try:
        message = await asyncio.wait_for(ws.receive(), OPEN_FRAME_TIMEOUT_SECONDS)
    except TimeoutError:
        return None
    if message["type"] != "websocket.receive" or message.get("text") is None:
        return None
    frame = relay._parse(message["text"])
    if frame is None or set(frame) != {"t", "cols", "rows"} or frame["t"] != "open":
        return None
    return _size(frame)


async def serve_shell(ws, machine_id: int, viewer_id: str) -> None:
    """A shell socket, accepted, under the viewer id core was told. It ends when the browser
    goes, sends `close`, or the shell ends on the agent's side."""
    viewer = ShellViewer(ws, machine_id, viewer_id)
    size = await _open_frame(ws)
    if size is None:
        _log("refused", viewer, "bad_frame")
        await close_with(ws, "bad_frame", POLICY)
        return
    old = _take(viewer)
    if old is not None:
        _log("closed", old, "taken")
        # Spawned: a wedged old tab must not delay the new viewer's open.
        _spawn(close_with(old.ws, "taken"))

    timer = asyncio.get_running_loop().call_later(
        OPEN_TIMEOUT_SECONDS, lambda: _spawn(_open_timed_out(viewer)))
    try:
        if not await _to_agent(viewer, "shell-open", **size):
            if _release(viewer):
                _log("refused", viewer, "offline")
                await close_with(ws, "offline")
            return
        async for raw in relay._text_frames(ws):
            if not await _browser_frame(viewer, raw):
                break
    finally:
        timer.cancel()
        if _release(viewer):
            _log("closed", viewer, "detached")
            await _to_agent(viewer, "shell-close", linger=True)


async def _open_timed_out(viewer: ShellViewer) -> None:
    # The socket is closed and stays registered: its read loop ends and sends the linger close.
    if not viewer.opened and _is_current(viewer):
        _log("refused", viewer, "timeout")
        await close_with(viewer.ws, "timeout")


async def _browser_frame(viewer: ShellViewer, raw: str) -> bool:
    """One browser frame after the open, rebuilt for the agent; False once the socket is done.
    A viewer that lost the shell reaches nothing."""
    frame = relay._parse(raw)
    kind = frame.get("t") if frame is not None else None
    if kind == "in":
        data = frame.get("data")
        if not isinstance(data, str):
            await _send(viewer.ws, {"t": "error", "reason": "bad_frame"})
        elif len(data) > IN_MAX_CHARS:
            await _send(viewer.ws, {"t": "error", "reason": "too_long"})
        elif _is_current(viewer):
            await _to_agent(viewer, "shell-in", data=data)
        return True
    if kind == "resize":
        size = _size(frame)
        if size is None:
            await _send(viewer.ws, {"t": "error", "reason": "bad_frame"})
        elif _is_current(viewer):
            await _to_agent(viewer, "shell-resize", **size)
        return True
    if kind == "close":
        if _release(viewer):
            _log("closed", viewer, "closed")
            await _to_agent(viewer, "shell-close", linger=False)
        await _close(viewer.ws)
        return False
    await _send(viewer.ws, {"t": "error", "reason": "bad_frame"})
    return True


async def on_agent_frame(machine_id: int, frame: dict) -> None:
    """An agent's shell frame from `machine_id`'s live socket. It reaches a browser only when
    its `viewer` names that machine's current viewer."""
    with _lock:
        viewer = viewers.get(machine_id)
    if viewer is None or frame.get("viewer") != viewer.viewer_id:
        return
    kind = frame["t"]
    if kind == "shell-closed":
        reason = frame.get("reason")
        reason = reason if reason in AGENT_REASONS else "failed"
        if _release(viewer):
            _log("closed" if viewer.opened else "refused", viewer, reason)
            # Spawned: a wedged tab must not hold the agent's reader.
            _spawn(close_with(viewer.ws, reason))
        return
    if kind == "shell-opened":
        viewer.opened = True
        _log("open", viewer, "opened")
        out = {"t": "opened"}
    else:
        b64 = frame.get("b64")
        if not isinstance(b64, str):
            return
        out = {"t": "out", "b64": b64}
    if not await _send(viewer.ws, out) and _release(viewer):
        # A tab that cannot take the screen is gone: the shell waits out its grace.
        _log("closed", viewer, "slow")
        _spawn(_close(viewer.ws))
        await _to_agent(viewer, "shell-close", linger=True)


def agent_gone(machine_id: int) -> None:
    """The machine's agent socket was unregistered: its tab hears `offline` and is closed."""
    with _lock:
        viewer = viewers.pop(machine_id, None)
    if viewer is not None:
        _log("closed", viewer, "offline")
        _spawn(close_with(viewer.ws, "offline"))


for _kind in AGENT_FRAMES:
    relay.AGENT_FRAME_HANDLERS[_kind] = on_agent_frame
relay.registry.on_detach(agent_gone)
