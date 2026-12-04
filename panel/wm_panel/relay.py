"""The terminal relay: one socket in from each machine's agent, many out to browsers.

Agents connect OUT to `/ws/agent`, browsers to `/ws/session/<id>`. Nothing here talks to tmux or
Postgres; core is read only for a chat attach's session row. The registrations live per
connection and vanish on restart, so losing them costs a reconnect, not a fact.

Every agent frame is routed by the machine id its connection resolved to, never by a field of the
frame, and only while that connection is the machine's registered one: a replaced socket's frames
are dropped. Removing a machine closes its socket at once, and a socket that registers while the
machine is being removed is closed once `still_paired` says so. A terminal frame that cannot be
delivered is dropped, never queued; a chat frame that cannot be sent closes its viewer with 1013, so
the browser resumes from its own `since`. The awaited answers (an ack, a history list, a query
answer) are each bounded by a timeout. `attach` asks the agent to replay a session's tail to the
viewer that just opened it. A viewer's `presence` frame says whether its tab is active;
`presence.py` reports the sessions watched that way to core. Frame contents are never logged:
only an op, a size, a duration and an outcome code.
"""
import asyncio
import base64
import contextlib
import itertools
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi.concurrency import run_in_threadpool

from wm_panel import upstream

log = logging.getLogger("wm-panel.relay")

# One keyboard per session. Two on one bypassPermissions session produce garbage
# input, and the second one is usually the same person on a second device.
WRITER_IDLE_SECONDS = 60

# A send that has not completed in this long is a peer that stopped draining: one wedged tab
# must not hold the pane for every other viewer.
SEND_TIMEOUT_SECONDS = 5.0

# A core session id, the only thing a browser names a session by: the last check between a
# cookie and a tmux `-t` argv.
SESSION_ID = re.compile(r"^[1-9][0-9]{0,9}$")

# Bounds on a resize, for the same reason: cols/rows reach a tmux command.
MAX_TERMINAL_DIMENSION = 1000

# The ceiling on ONE `keys` frame, in characters of the JSON string. The agent's `websockets`
# client closes the whole channel (1009) on a frame past its 1 MiB `max_size`, while uvicorn
# takes 16 MiB; 8192 characters is a very long pasted command and at most 32 KiB of UTF-8.
MAX_KEYS_CHARS = 8192
# Browser keys that reached an agent are reported to core's `POST /api/sessions/<id>/typed` at
# most this often per session; core notices the first input after its own quiet stretch.
TYPED_REPORT_SECONDS = 60.0

# An answer-button press: the option label the agent checks is on screen, and
# the browser's own id for the ack it waits for.
MAX_EXPECT_CHARS = 200
MAX_BROWSER_ACK_CHARS = 64

# How long a viewer's acked frame waits for the agent's ack. The browser gives up
# after the same time; an ack lost on the agent's side must not keep the entry
# until the tab closes.
VIEWER_ACK_SECONDS = 10.0

OFFLINE = {"ok": False, "reason": "offline"}

# The close code that tells a chat browser to reconnect and resume with its `since`.
RESUME_CLOSE = 1013

# The close code for the socket of a machine that was just removed: policy, like a refused
# handshake. The agent reconnects as after any close, and its handshake is refused.
REMOVED_CLOSE = 1008

# A `chat-resume`'s `since`: bounded per key, per offset and as re-emitted JSON, which keeps the
# agent's `chat-attach` under its client's 1 MiB `max_size`. A session has one key per subagent
# file, and real sessions have had over 500.
MAX_SINCE_KEYS = 4096
MAX_SINCE_KEY_CHARS = 128
MAX_SINCE_OFFSET = 2**53 - 1
MAX_SINCE_JSON_CHARS = 768 * 1024

# How long `request_history` waits for the agent's answer, and the most items kept.
HISTORY_TIMEOUT_SECONDS = 10.0
HISTORY_MAX_ITEMS = 50
HISTORY_KEYS = ("claude_session_id", "cwd", "title", "last_at")

# A read query: the agent answers within its own op timeout (at most 10 s), so 12 s covers the
# agent's work and both hops.
QUERY_TIMEOUT_SECONDS = 12.0

# An upload: chunks of at most this many raw octets, so one `upload-chunk` frame (base64, 4/3)
# stays near 512 KiB, half the agent client's 1 MiB `max_size`.
UPLOAD_CHUNK_BYTES = 384 * 1024
UPLOAD_TIMEOUT_SECONDS = 30.0

# A `mode` frame's target: a CLI mode name. The agent refuses a name it does not know.
MAX_MODE_CHARS = 32

# A viewer's `presence` frame counts this long: the browser repeats it every 15 s while it is
# active, so a tab that froze with its socket open stops counting after two missed beats.
PRESENCE_STALE_SECONDS = 40.0

# An agent's refusal code, as it may be logged. Anything else is logged as "other": a
# reason that is not a code could be a message, and a message could name a path.
_REASON_CODE = re.compile(r"[a-z_]{1,32}")


class HistoryUnavailable(Exception):
    """No history from the machine: `offline` (no agent) or `timeout` (no answer)."""

    def __init__(self, reason: Literal["offline", "timeout"]):
        super().__init__(reason)
        self.reason = reason


class QueryUnavailable(Exception):
    """No answer from the machine: `offline` (no agent, or it went away) or `timeout`."""

    def __init__(self, reason: Literal["offline", "timeout"]):
        super().__init__(reason)
        self.reason = reason


class QueryRefused(Exception):
    """The agent answered and refused; `reason` is its code."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason

# An agent ack's `reason` -> what `route_input` answers. Any other refusal is
# "offline": the keys did not provably arrive.
_REFUSALS = {
    "not_mapped": "not_typable",
    "dialog_open": "dialog_open",
    "dialog_changed": "dialog_changed",
}


def is_session_id(value) -> bool:
    # fullmatch: `$` alone also matches before a trailing newline.
    return isinstance(value, str) and SESSION_ID.fullmatch(value) is not None


class Viewer:
    """One browser connection (or one input-route call, with `ws` None). The writer claim is
    held by the connection, not the cookie: two tabs of one owner share a cookie. `viewer_id`
    names it across processes, from a counter never reused while this process lives.
    `active` is the browser's last `presence` frame and `active_at` when it came (monotonic)."""

    __slots__ = ("active", "active_at", "machine_id", "session_id", "streams", "viewer_id", "ws")

    def __init__(self, ws, session_id: str, machine_id: int, streams: frozenset[str],
                 viewer_id: str):
        self.ws = ws
        self.session_id = session_id
        self.machine_id = machine_id
        self.streams = streams
        self.viewer_id = viewer_id
        self.active = False
        self.active_at = 0.0


class Registry:
    """Who is attached, who holds the keyboard, which acks are awaited. Guarded by a
    threading.Lock with no await inside; sends happen outside the lock."""

    def __init__(self):
        self._lock = threading.Lock()
        self.agents: dict[int, object] = {}          # machine id -> the agent's socket
        self.viewers: dict[str, set[Viewer]] = {}    # session id -> attached viewers
        self._writers: dict[str, tuple[Viewer, float]] = {}  # session id -> (holder, activity)
        self._acks: dict[tuple[int, str], asyncio.Future] = {}
        self._viewer_acks: dict[tuple[int, str], tuple[Viewer, str]] = {}
        self._history: dict[tuple[int, str], asyncio.Future] = {}
        self._queries: dict[tuple[int, str], asyncio.Future] = {}
        self._viewer_seq = 0
        self._tasks: set[asyncio.Task] = set()

    # --- the agent side ------------------------------------------------------

    def attach_agent(self, machine_id: int, ws) -> None:
        """Newest connection per machine wins: a half-open socket from a lost network looks
        live. `detach_agent` checks identity, so a stale reader cannot unregister its
        replacement."""
        with self._lock:
            self.agents[machine_id] = ws
        log.info("agent channel attached for machine %s", machine_id)

    def detach_agent(self, machine_id: int, ws) -> bool:
        """Unregister `ws` if it is still the machine's live socket; then every ack awaited from
        that machine is answered offline and its viewers hear `agent {online: false}`. True when
        `ws` was live."""
        with self._lock:
            if self.agents.get(machine_id) is not ws:
                return False
            del self.agents[machine_id]
            futures = [self._acks.pop(k) for k in [k for k in self._acks if k[0] == machine_id]]
            presses = [self._viewer_acks.pop(k)
                       for k in [k for k in self._viewer_acks if k[0] == machine_id]]
            futures += [self._history.pop(k)
                        for k in [k for k in self._history if k[0] == machine_id]]
            futures += [self._queries.pop(k)
                        for k in [k for k in self._queries if k[0] == machine_id]]
            watching = self._viewers_of_machine_locked(machine_id)
        log.info("agent channel detached for machine %s", machine_id)
        for future in futures:
            if not future.done():
                # A history request and a query read OFFLINE as "offline" too.
                future.set_result(OFFLINE)
        sends = [(v, _ack_frame(browser_ack, OFFLINE)) for v, browser_ack in presses]
        sends += [(v, json.dumps({"t": "agent", "online": False})) for v in watching]
        if sends:
            self._spawn(self._send_each(sends))
        return True

    def is_live_agent(self, machine_id: int, ws) -> bool:
        with self._lock:
            return self.agents.get(machine_id) is ws

    async def close_agent(self, machine_id: int) -> None:
        """Unregister the machine's socket, as `detach_agent` does, and close it with
        REMOVED_CLOSE. Nothing happens when the machine has no socket."""
        with self._lock:
            ws = self.agents.get(machine_id)
        if ws is None or not self.detach_agent(machine_id, ws):
            return
        with contextlib.suppress(Exception):
            await asyncio.wait_for(ws.close(code=REMOVED_CLOSE), SEND_TIMEOUT_SECONDS)

    def has_agent(self, machine_id: int) -> bool:
        with self._lock:
            return machine_id in self.agents

    async def send_to_agent(self, machine_id: int, frame: str,
                            timeout: float | None = None) -> bool:
        """`timeout` (default SEND_TIMEOUT_SECONDS) is the most this send may take."""
        with self._lock:
            agent = self.agents.get(machine_id)
        if agent is None:
            # a keystroke with nowhere to go is dropped, never queued and replayed later
            return False
        try:
            await asyncio.wait_for(agent.send_text(frame),
                                   SEND_TIMEOUT_SECONDS if timeout is None else timeout)
            return True
        except Exception:  # noqa: BLE001 - any send failure drops the peer
            self.detach_agent(machine_id, agent)
            return False

    # --- acks ----------------------------------------------------------------

    def expect_ack(self, machine_id: int, ack_id: str) -> asyncio.Future:
        future = asyncio.get_running_loop().create_future()
        with self._lock:
            self._acks[(machine_id, ack_id)] = future
        return future

    def forget_ack(self, machine_id: int, ack_id: str) -> None:
        with self._lock:
            self._acks.pop((machine_id, ack_id), None)

    def expect_viewer_ack(self, machine_id: int, ack_id: str, viewer: Viewer,
                          browser_ack: str) -> None:
        key = (machine_id, ack_id)
        with self._lock:
            self._viewer_acks[key] = (viewer, browser_ack)
        asyncio.get_running_loop().call_later(VIEWER_ACK_SECONDS, self._forget_viewer_ack, key)

    def _forget_viewer_ack(self, key: tuple[int, str]) -> None:
        # The browser has settled "not sent" by now; nothing is sent to it.
        with self._lock:
            self._viewer_acks.pop(key, None)

    def resolve_ack(self, machine_id: int, ack_id: str, frame: dict) -> None:
        """The agent's answer to an acked frame, keyed by the machine it came from. An id nobody
        awaits (late, foreign, or a viewer that left) reaches nobody."""
        key = (machine_id, ack_id)
        with self._lock:
            future = self._acks.pop(key, None)
            press = self._viewer_acks.pop(key, None)
        if future is not None and not future.done():
            future.set_result(frame)
        if press is not None:
            viewer, browser_ack = press
            self._spawn(self._send_each([(viewer, _ack_frame(browser_ack, frame))]))

    # --- history -------------------------------------------------------------

    def expect_history(self, machine_id: int, viewer_id: str) -> asyncio.Future:
        future = asyncio.get_running_loop().create_future()
        with self._lock:
            self._history[(machine_id, viewer_id)] = future
        return future

    def forget_history(self, machine_id: int, viewer_id: str) -> None:
        with self._lock:
            self._history.pop((machine_id, viewer_id), None)

    def resolve_history(self, machine_id: int, viewer_id: str, items: list[dict]) -> None:
        """The agent's history answer, keyed by the machine it came from."""
        with self._lock:
            future = self._history.pop((machine_id, viewer_id), None)
        if future is not None and not future.done():
            future.set_result(items)

    # --- queries -------------------------------------------------------------

    def expect_query(self, machine_id: int, query_id: str) -> asyncio.Future:
        future = asyncio.get_running_loop().create_future()
        with self._lock:
            self._queries[(machine_id, query_id)] = future
        return future

    def forget_query(self, machine_id: int, query_id: str) -> None:
        with self._lock:
            self._queries.pop((machine_id, query_id), None)

    def resolve_query(self, machine_id: int, query_id: str, frame: dict) -> None:
        """The agent's answer to a query, keyed by the machine it came from: an answer
        from another machine with the same id reaches nobody."""
        with self._lock:
            future = self._queries.pop((machine_id, query_id), None)
        if future is not None and not future.done():
            future.set_result(frame)

    # --- the browser side ----------------------------------------------------

    def attach_viewer(self, ws, session_id: str, machine_id: int,
                      streams: frozenset[str]) -> Viewer:
        with self._lock:
            self._viewer_seq += 1
            viewer = Viewer(ws, session_id, machine_id, streams, str(self._viewer_seq))
            self.viewers.setdefault(session_id, set()).add(viewer)
        return viewer

    def detach_viewer(self, viewer: Viewer) -> None:
        """A closed tab takes its keyboard and its awaited acks with it. That is
        the release path that always runs, whatever the browser did or failed to
        send."""
        with self._lock:
            watching = self.viewers.get(viewer.session_id)
            if watching is not None:
                watching.discard(viewer)
                if not watching:
                    del self.viewers[viewer.session_id]
            self._release_locked(viewer)
            for key in [k for k, (v, _) in self._viewer_acks.items() if v is viewer]:
                del self._viewer_acks[key]

    def set_presence(self, viewer: Viewer, active: bool, now: float | None = None) -> None:
        with self._lock:
            viewer.active = active
            viewer.active_at = time.monotonic() if now is None else now

    def watched_sessions(self, now: float | None = None) -> list[int]:
        """The session ids, sorted, that an attached viewer is active on: its last `presence`
        frame said so less than PRESENCE_STALE_SECONDS ago."""
        now = time.monotonic() if now is None else now
        with self._lock:
            return sorted(int(sid) for sid, watching in self.viewers.items()
                          if any(v.active and now - v.active_at < PRESENCE_STALE_SECONDS
                                 for v in watching))

    def terminal_viewers(self, machine_id: int) -> list[Viewer]:
        with self._lock:
            return [v for v in self._viewers_of_machine_locked(machine_id)
                    if "terminal" in v.streams]

    def chat_viewers(self, machine_id: int) -> list[Viewer]:
        with self._lock:
            return [v for v in self._viewers_of_machine_locked(machine_id)
                    if "chat" in v.streams]

    def viewers_of_machine(self, machine_id: int) -> list[Viewer]:
        with self._lock:
            return self._viewers_of_machine_locked(machine_id)

    def _viewers_of_machine_locked(self, machine_id: int) -> list[Viewer]:
        return [v for watching in self.viewers.values() for v in watching
                if v.machine_id == machine_id]

    async def relay_out(self, machine_id: int, session_id: str, viewer_id: str | None,
                        raw: str) -> None:
        """Terminal output to the session's terminal viewers ON THIS MACHINE, relayed verbatim.
        A replay reaches only the viewer it names. A viewer whose send fails or times out is
        detached, never buffered for."""
        with self._lock:
            targets = [v for v in self.viewers.get(session_id, ())
                       if v.machine_id == machine_id and "terminal" in v.streams
                       and (viewer_id is None or v.viewer_id == viewer_id)]
        await self._send_each([(v, raw) for v in targets])

    async def relay_chat(self, machine_id: int, session_id: str, viewer_id: str,
                         raw: str) -> None:
        """A chat frame to the ONE viewer it names, if that viewer reads chat. Verbatim,
        and never dropped silently: a failed send closes that viewer (`send_chat`)."""
        with self._lock:
            targets = [v for v in self.viewers.get(session_id, ())
                       if v.machine_id == machine_id and "chat" in v.streams
                       and v.viewer_id == viewer_id]
        for v in targets:
            await self.send_chat(v, raw)

    async def send_chat(self, viewer: Viewer, frame: str) -> None:
        """A chat-stream frame to one viewer. A send that fails or times out closes the
        viewer with RESUME_CLOSE: its browser reconnects and resumes with its `since`,
        so the frame lost here is read again."""
        if viewer.ws is None:
            return
        try:
            await asyncio.wait_for(viewer.ws.send_text(frame), SEND_TIMEOUT_SECONDS)
        except Exception:  # noqa: BLE001 - any send failure closes the peer
            await self.close_for_resume(viewer)

    async def close_for_resume(self, viewer: Viewer) -> None:
        """Close a chat viewer with RESUME_CLOSE, and tell the agent now: its read loop
        sends `chat-detach` again when it ends, which the agent ignores."""
        self.detach_viewer(viewer)
        # A socket that will not close is already gone.
        with contextlib.suppress(Exception):
            await asyncio.wait_for(viewer.ws.close(code=RESUME_CLOSE), SEND_TIMEOUT_SECONDS)
        await self.send_to_agent(viewer.machine_id, _chat_detach(viewer))

    async def send_to_viewer(self, viewer: Viewer, frame: str) -> None:
        await self._send_each([(viewer, frame)])

    async def _send_each(self, sends) -> None:
        for viewer, frame in sends:
            if viewer.ws is None:
                continue
            try:
                await asyncio.wait_for(viewer.ws.send_text(frame), SEND_TIMEOUT_SECONDS)
            except Exception:  # noqa: BLE001 - any send failure drops the peer
                # Its own read loop owns the socket and will close it.
                self.detach_viewer(viewer)

    def _spawn(self, coro) -> None:
        # Sends started from a sync method. The set holds the task until it ends:
        # the loop keeps only a weak reference.
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # --- the keyboard --------------------------------------------------------

    def claim_writer(self, session_id: str, viewer: Viewer,
                     now: float | None = None) -> tuple[bool, "Viewer | None"]:
        """Grant the keyboard unless someone else holds it and is still active:
        `(granted, displaced)`. The CALLER tells the displaced viewer (a send is an await, and
        this runs under the lock), or its tab keeps typing into dropped frames. The claim lapses
        after WRITER_IDLE_SECONDS without keystrokes, judged here."""
        now = time.monotonic() if now is None else now
        with self._lock:
            held = self._writers.get(session_id)
            if held is not None and held[0] is not viewer and now - held[1] < WRITER_IDLE_SECONDS:
                return False, None
            self._writers[session_id] = (viewer, now)
            displaced = held[0] if held is not None and held[0] is not viewer else None
            return True, displaced

    def release_writer(self, viewer: Viewer) -> None:
        """Hand the keyboard back before the idle clock runs out, so the second
        device does not have to wait sixty seconds for a deliberate handover."""
        with self._lock:
            self._release_locked(viewer)

    def _release_locked(self, viewer: Viewer) -> None:
        # Callers hold the lock. threading.Lock is not reentrant, so the two
        # release paths share this body rather than calling one another.
        held = self._writers.get(viewer.session_id)
        if held is not None and held[0] is viewer:
            del self._writers[viewer.session_id]

    def may_write(self, session_id: str, viewer: Viewer, now: float | None = None) -> bool:
        """Does this connection hold the keyboard? Typing counts as activity."""
        now = time.monotonic() if now is None else now
        with self._lock:
            held = self._writers.get(session_id)
            if held is None or held[0] is not viewer:
                return False
            self._writers[session_id] = (viewer, now)
            return True


# The one live registry, per process.
registry = Registry()

# Route viewers' ids: never handed to a browser and never in `registry.viewers`.
_route_seq = itertools.count(1)
# Session id -> when its browser keys were last reported to core (monotonic).
_typed_at: dict[str, float] = {}
_typed_tasks: set[asyncio.Task] = set()
_typed_clock = time.monotonic


def _note_typed(session_id: str) -> None:
    """Report browser keys to core, at most once per TYPED_REPORT_SECONDS per session, in the
    background: a slow or absent core never holds the keys."""
    now = _typed_clock()
    last = _typed_at.get(session_id)
    if last is not None and now - last < TYPED_REPORT_SECONDS:
        return
    _typed_at[session_id] = now
    task = asyncio.create_task(_report_typed(session_id))
    _typed_tasks.add(task)
    task.add_done_callback(_typed_tasks.discard)


async def _report_typed(session_id: str) -> None:
    try:
        await run_in_threadpool(upstream.call, "POST", f"/api/sessions/{session_id}/typed", {})
    except Exception as exc:  # noqa: BLE001 - a lost report only loses one quiet notice
        log.warning("typed report for session %s failed: %s", session_id, type(exc).__name__)


def _ack_frame(browser_ack: str, answer: dict) -> str:
    out = {"t": "ack", "ack": browser_ack, "ok": answer.get("ok") is True}
    reason = answer.get("reason")
    if isinstance(reason, str):
        out["reason"] = reason
    mode = answer.get("mode")
    if isinstance(mode, str):
        # A `mode` ack: the mode on screen after the switch, in every outcome.
        out["mode"] = mode
    return json.dumps(out)


def _loggable(reason) -> str:
    return reason if isinstance(reason, str) and _REASON_CODE.fullmatch(reason) else "other"


def _parse(raw: str):
    try:
        frame = json.loads(raw)
    except ValueError:
        return None
    return frame if isinstance(frame, dict) else None


async def _text_frames(ws):
    """Text frames until the peer goes away; a stray binary frame is skipped, never fatal."""
    while True:
        message = await ws.receive()
        if message["type"] == "websocket.disconnect":
            return
        text = message.get("text")
        if text is not None:
            yield text


async def serve_agent(ws, machine_id: int,
                      still_paired: Callable[[], Awaitable[bool]] | None = None) -> None:
    """An agent's read loop. On attach every viewer of the machine hears it is online and every
    terminal viewer's `attach` is re-sent, so the agent's ring replays after an agent restart.
    `still_paired` runs once the socket is registered: a removal that ran between the handshake
    and the attach found no socket to close, so a False closes it here with REMOVED_CLOSE."""
    registry.attach_agent(machine_id, ws)
    try:
        if still_paired is not None and not await still_paired():
            with contextlib.suppress(Exception):
                await asyncio.wait_for(ws.close(code=REMOVED_CLOSE), SEND_TIMEOUT_SECONDS)
            return
        online = json.dumps({"t": "agent", "online": True})
        for v in registry.viewers_of_machine(machine_id):
            await registry.send_to_viewer(v, online)
        for v in registry.terminal_viewers(machine_id):
            await registry.send_to_agent(machine_id, json.dumps(
                {"t": "attach", "session": v.session_id, "viewer": v.viewer_id}))
        # The agent's attachments died with its last connection: each chat viewer
        # attaches again with its own `since`.
        reattach = json.dumps({"t": "chat-reattach"})
        for v in registry.chat_viewers(machine_id):
            await registry.send_chat(v, reattach)
        async for raw in _text_frames(ws):
            # A socket that was replaced or closed speaks for the machine no more: re-pairing
            # keeps the machine id, so a removed Mac's open socket would reach the new Mac's
            # viewers and answer its acks and queries.
            if not registry.is_live_agent(machine_id, ws):
                continue
            frame = _parse(raw)
            if frame is None:
                continue
            kind = frame.get("t")
            if kind == "out":
                session_id, viewer_id = frame.get("session"), frame.get("viewer")
                if is_session_id(session_id) and (viewer_id is None or isinstance(viewer_id, str)):
                    await registry.relay_out(machine_id, session_id, viewer_id, raw)
            elif kind == "chat":
                session_id, viewer_id = frame.get("session"), frame.get("viewer")
                if is_session_id(session_id) and isinstance(viewer_id, str):
                    await registry.relay_chat(machine_id, session_id, viewer_id, raw)
            elif kind == "ack":
                ack_id = frame.get("ack")
                if isinstance(ack_id, str):
                    registry.resolve_ack(machine_id, ack_id, frame)
            elif kind == "history":
                viewer_id = frame.get("viewer")
                if isinstance(viewer_id, str):
                    registry.resolve_history(machine_id, viewer_id,
                                             _history_items(frame.get("items")))
            elif kind == "answer":
                query_id = frame.get("id")
                if isinstance(query_id, str):
                    registry.resolve_query(machine_id, query_id, frame)
            # Anything else is dropped silently.
    finally:
        registry.detach_agent(machine_id, ws)


async def serve_viewer(ws, viewer: Viewer) -> None:
    """A browser's read loop. `ws.py` authenticated, accepted and attached `viewer`. The attach
    is told to the agent, which replays the session's tail to this connection; with no agent the
    attach is dropped."""
    try:
        online = registry.has_agent(viewer.machine_id)
        await registry.send_to_viewer(viewer, json.dumps({"t": "agent", "online": online}))
        if "terminal" in viewer.streams:
            await registry.send_to_agent(viewer.machine_id, json.dumps(
                {"t": "attach", "session": viewer.session_id, "viewer": viewer.viewer_id}))
        async for raw in _text_frames(ws):
            await _handle_viewer_frame(viewer, raw)
    finally:
        registry.detach_viewer(viewer)
        if "chat" in viewer.streams:
            await registry.send_to_agent(viewer.machine_id, _chat_detach(viewer))


async def _handle_viewer_frame(viewer: Viewer, raw: str) -> None:
    frame = _parse(raw)
    if frame is None:
        return
    kind = frame.get("t")

    if kind == "claim":
        if "terminal" not in viewer.streams:
            # Keys and resizes need the terminal stream, so a keyboard held here
            # could type nothing and would only keep the input route out.
            await registry.send_to_viewer(viewer, json.dumps({"t": "claim", "writer": False}))
            return
        granted, displaced = registry.claim_writer(viewer.session_id, viewer)
        await registry.send_to_viewer(viewer, json.dumps({"t": "claim", "writer": granted}))
        if displaced is not None:
            # The claimer is answered FIRST: the displaced connection may have stopped draining.
            # `taken` tells "you released it" from "somebody else has it now".
            await registry.send_to_viewer(displaced, json.dumps(
                {"t": "claim", "writer": False, "taken": True}))
        return

    if kind == "presence":
        # Any stream may say it: watching the chat is watching the session.
        if isinstance(frame.get("active"), bool):
            registry.set_presence(viewer, frame["active"])
        return

    if kind == "release":
        registry.release_writer(viewer)
        await registry.send_to_viewer(viewer, json.dumps({"t": "claim", "writer": False}))
        return

    if kind == "chat-resume":
        if "chat" not in viewer.streams:
            return
        if "since" in frame and _is_since(frame["since"]):
            await _chat_attach(viewer, frame["since"])
        else:
            # Said, not dropped: a chat that silently never attaches looks like a quiet
            # session. The browser says so and the owner reloads.
            await registry.send_to_viewer(viewer, json.dumps(
                {"t": "chat-error", "reason": "bad_since"}))
        return

    # Unknown kinds are dropped here.
    if kind not in ("keys", "resize", "mode"):
        return

    if "terminal" not in viewer.streams or not registry.may_write(viewer.session_id, viewer):
        # DROPPED SILENTLY: an error reply would tell a caller which sessions exist and when
        # one is idle enough to steal.
        return

    # Rebuilt, never forwarded: what the browser contributes is the payload,
    # not the shape. `session` comes from the URL this socket was opened on.
    if kind == "resize":
        cols, rows = frame.get("cols"), frame.get("rows")
        if not _dimension(cols) or not _dimension(rows):
            return
        await registry.send_to_agent(viewer.machine_id, json.dumps(
            {"t": "resize", "session": viewer.session_id, "cols": cols, "rows": rows}))
        return

    if kind == "mode":
        await _viewer_mode(viewer, frame)
        return

    text = frame.get("text")
    if not isinstance(text, str) or len(text) > MAX_KEYS_CHARS:
        # See MAX_KEYS_CHARS: an oversized frame is a frame the agent's own
        # client would close the channel over. Dropped at the door.
        return
    out = _browser_keys(viewer.session_id, text, frame)
    if out is None:
        return
    browser_ack = frame.get("ack")
    if browser_ack is None:
        if await registry.send_to_agent(viewer.machine_id, json.dumps(out)):
            _note_typed(viewer.session_id)
        return

    # The relay's own id on the agent's socket, never the browser's: a browser
    # must not be able to resolve a route's future by guessing its id.
    ack_id = uuid.uuid4().hex
    out["ack"] = ack_id
    registry.expect_viewer_ack(viewer.machine_id, ack_id, viewer, browser_ack)
    if not await registry.send_to_agent(viewer.machine_id, json.dumps(out)):
        # Not sent: answered offline now (a no-op if a detach already did).
        registry.resolve_ack(viewer.machine_id, ack_id, OFFLINE)
        return
    _note_typed(viewer.session_id)


async def _viewer_mode(viewer: Viewer, frame: dict) -> None:
    """A writer's permission-mode switch, rebuilt like `keys`: `session` from the URL, the
    relay's own ack id on the agent's socket, the browser's id back on its ack. Always acked:
    a switch nobody answers would leave the chip spinning."""
    target, browser_ack = frame.get("target"), frame.get("ack")
    if not (isinstance(target, str) and 0 < len(target) <= MAX_MODE_CHARS
            and isinstance(browser_ack, str) and len(browser_ack) <= MAX_BROWSER_ACK_CHARS):
        return
    ack_id = uuid.uuid4().hex
    registry.expect_viewer_ack(viewer.machine_id, ack_id, viewer, browser_ack)
    if not await registry.send_to_agent(viewer.machine_id, json.dumps(
            {"t": "mode", "session": viewer.session_id, "target": target, "ack": ack_id})):
        registry.resolve_ack(viewer.machine_id, ack_id, OFFLINE)


def _chat_detach(viewer: Viewer) -> str:
    return json.dumps({"t": "chat-detach", "session": viewer.session_id,
                       "viewer": viewer.viewer_id})


def _is_since(since) -> bool:
    if since is None:
        return True
    return (isinstance(since, dict) and len(since) <= MAX_SINCE_KEYS
            and all(len(key) <= MAX_SINCE_KEY_CHARS and type(offset) is int
                    and 0 <= offset <= MAX_SINCE_OFFSET for key, offset in since.items())
            and len(json.dumps(since)) <= MAX_SINCE_JSON_CHARS)


async def _chat_attach(viewer: Viewer, since: dict | None) -> None:
    """A browser's `chat-resume` as the agent's `chat-attach`, with the session's cwd and
    latest `claude_session_id` read from core NOW: a `/clear`, a resume or a fork since
    the socket opened changes the id. A failed read closes the viewer, which resumes on
    reconnect. Reading is not typing: no writer claim."""
    try:
        status, body = await run_in_threadpool(
            upstream.call, "GET", f"/api/sessions/{viewer.session_id}")
    except (upstream.UpstreamDown, upstream.UpstreamMisconfigured):
        status, body = None, None
    session = body.get("session") if isinstance(body, dict) else None
    if status != 200 or not isinstance(session, dict):
        await registry.close_for_resume(viewer)
        return
    await registry.send_to_agent(viewer.machine_id, json.dumps({
        "t": "chat-attach", "session": viewer.session_id, "viewer": viewer.viewer_id,
        "since": since, "cwd": session.get("cwd"),
        "claude_session_id": session.get("claude_session_id")}))


def _history_items(items) -> list[dict]:
    """At most HISTORY_MAX_ITEMS items, each rebuilt with the four keys only."""
    if not isinstance(items, list):
        return []
    return [{key: item.get(key) for key in HISTORY_KEYS}
            for item in items if isinstance(item, dict)][:HISTORY_MAX_ITEMS]


async def request_history(machine_id: int, timeout: float = HISTORY_TIMEOUT_SECONDS) -> list[dict]:
    """The machine's past conversations from its agent, or `HistoryUnavailable`."""
    deadline = time.monotonic() + timeout
    if not registry.has_agent(machine_id):
        raise HistoryUnavailable("offline")
    viewer_id = uuid.uuid4().hex
    future = registry.expect_history(machine_id, viewer_id)
    try:
        if not await registry.send_to_agent(
                machine_id, json.dumps({"t": "history-list", "viewer": viewer_id}),
                timeout=min(SEND_TIMEOUT_SECONDS, timeout)):
            raise HistoryUnavailable("offline")
        try:
            items = await asyncio.wait_for(future, max(0.0, deadline - time.monotonic()))
        except TimeoutError:
            raise HistoryUnavailable("timeout") from None
    finally:
        registry.forget_history(machine_id, viewer_id)
    if not isinstance(items, list):
        raise HistoryUnavailable("offline")    # the agent went away while asked
    return items


async def request_query(machine_id: int, session_id: str, cwd: str, op: str, args: dict,
                        timeout: float = QUERY_TIMEOUT_SECONDS) -> dict:
    """One read query to the machine's agent: the answer's `data`, or `QueryUnavailable`
    (offline / timeout) or `QueryRefused` (the agent's reason). `cwd` comes from core, never
    from the browser. The answer is never logged."""
    started = time.monotonic()
    deadline = started + timeout
    outcome = "offline"
    try:
        if not registry.has_agent(machine_id):
            raise QueryUnavailable("offline")
        query_id = uuid.uuid4().hex
        future = registry.expect_query(machine_id, query_id)
        try:
            if not await registry.send_to_agent(machine_id, json.dumps(
                    {"t": "query", "id": query_id, "op": op, "session": session_id,
                     "cwd": cwd, "args": args}),
                    timeout=min(SEND_TIMEOUT_SECONDS, timeout)):
                raise QueryUnavailable("offline")
            try:
                answer = await asyncio.wait_for(future, max(0.0, deadline - time.monotonic()))
            except TimeoutError:
                outcome = "timeout"
                raise QueryUnavailable("timeout") from None
        finally:
            registry.forget_query(machine_id, query_id)
        if answer is OFFLINE:
            raise QueryUnavailable("offline")        # the agent went away while asked
        if answer.get("ok") is not True:
            reason = answer.get("reason")
            outcome = _loggable(reason)
            raise QueryRefused(reason if isinstance(reason, str) else "refused")
        outcome = "ok"
        data = answer.get("data")
        return data if isinstance(data, dict) else {}
    finally:
        log.info("query %s %s in %.0f ms", op, outcome, (time.monotonic() - started) * 1000)


async def upload(machine_id: int, session_id: str, name: str, mime: str, data: bytes,
                 timeout: float = UPLOAD_TIMEOUT_SECONDS) -> str:
    """Stream one attachment to the machine's agent; the absolute path it wrote.

    `upload-begin`, ordered `upload-chunk` frames, then `upload-end` with an ack id; a refused
    begin stops the chunks. Raises `QueryUnavailable` ("offline" / "timeout") or
    `QueryRefused`. `timeout` bounds the whole transfer.
    """
    started = time.monotonic()
    deadline = started + timeout
    outcome = "offline"
    transfer_id, end_ack = uuid.uuid4().hex, uuid.uuid4().hex
    try:
        if not registry.has_agent(machine_id):
            raise QueryUnavailable("offline")
        refused = registry.expect_ack(machine_id, transfer_id)
        done = registry.expect_ack(machine_id, end_ack)
        try:
            answer = await _transfer(machine_id, session_id, name, mime, data, transfer_id,
                                     end_ack, refused, done, deadline)
        except QueryUnavailable as exc:
            outcome = exc.reason
            raise
        finally:
            registry.forget_ack(machine_id, transfer_id)
            registry.forget_ack(machine_id, end_ack)
        if answer is OFFLINE:
            raise QueryUnavailable("offline")
        path = answer.get("path")
        if answer.get("ok") is not True or not isinstance(path, str):
            reason = answer.get("reason")
            outcome = _loggable(reason)
            raise QueryRefused(reason if isinstance(reason, str) else "refused")
        outcome = "ok"
        return path
    finally:
        log.info("upload %s octets %s: %s in %.0f ms", len(data), _loggable_mime(mime), outcome,
                 (time.monotonic() - started) * 1000)


async def _transfer(machine_id: int, session_id: str, name: str, mime: str, data: bytes,
                    transfer_id: str, end_ack: str, refused: asyncio.Future,
                    done: asyncio.Future, deadline: float) -> dict:
    """The frames of one upload, and the first answer that settles it."""
    def frames():
        # One at a time: a 20 MB upload is never held twice over as base64 text.
        yield json.dumps({"t": "upload-begin", "id": transfer_id, "session": session_id,
                          "name": name, "mime": mime, "size": len(data)})
        for seq, at in enumerate(range(0, len(data), UPLOAD_CHUNK_BYTES)):
            chunk = base64.b64encode(data[at:at + UPLOAD_CHUNK_BYTES]).decode()
            yield json.dumps({"t": "upload-chunk", "id": transfer_id, "seq": seq, "b64": chunk})
        yield json.dumps({"t": "upload-end", "id": transfer_id, "ack": end_ack})

    for frame in frames():
        if refused.done():
            return refused.result()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise QueryUnavailable("timeout")
        if not await registry.send_to_agent(machine_id, frame,
                                            timeout=min(SEND_TIMEOUT_SECONDS, remaining)):
            raise QueryUnavailable("offline")
        # A send that never blocks never yields: the agent's read loop gets its turn here,
        # so a refusal already on the wire stops the chunks.
        await asyncio.sleep(0)
    finished, _ = await asyncio.wait({refused, done},
                                     timeout=max(0.0, deadline - time.monotonic()),
                                     return_when=asyncio.FIRST_COMPLETED)
    if done in finished:
        return done.result()
    if refused in finished:
        return refused.result()
    raise QueryUnavailable("timeout")


def _loggable_mime(mime: str) -> str:
    return mime if re.fullmatch(r"[a-z]+/[a-z0-9.+-]{1,40}", mime) else "other"


def _browser_keys(session_id: str, text: str, frame: dict) -> dict | None:
    """The agent's keys frame rebuilt from a browser's; None for a shape not taken. An
    answer-button press adds `expect`; the message box adds `enter: true, guard: "prompt"`
    (refused while a dialog is open: Enter would confirm its default). Both need `ack`."""
    out = {"t": "keys", "session": session_id, "text": text}
    ack, expect = frame.get("ack"), frame.get("expect")
    enter, guard = frame.get("enter"), frame.get("guard")
    if ack is not None and not (isinstance(ack, str) and len(ack) <= MAX_BROWSER_ACK_CHARS):
        return None
    if expect is not None:
        if (ack is None or enter is not None or guard is not None
                or not isinstance(expect, str) or len(expect) > MAX_EXPECT_CHARS):
            return None
        out["expect"] = expect
    if enter is not None:
        if enter is not True:
            return None
        out["enter"] = True
    if guard is not None:
        if guard != "prompt" or ack is None:
            return None
        out["guard"] = "prompt"
    return out


def _dimension(value) -> bool:
    # `is True/False` because bool is an int in Python and a JSON `true` must
    # not reach a tmux geometry argument as 1.
    return isinstance(value, int) and value is not True and value is not False \
        and 1 <= value <= MAX_TERMINAL_DIMENSION


# Route calls on one session run one at a time: a second call waits for the first
# instead of meeting its writer claim and answering `panel_typing`. Session id ->
# [lock, calls holding or waiting for it]; the entry goes with its last call.
_route_locks: dict[str, list] = {}


async def route_input(session_id: str, machine_id: int, *, text: str | None = None,
                      keys: str | None = None, expect: str | None = None, enter: bool = False,
                      timeout: float = 10.0) -> str:
    """Type into a session for the internal input route (Telegram). ONE acked frame.

    `text` goes with `enter: true, guard: "prompt"`; `keys` go as is, with `expect` or with
    `enter: true` and no guard (the "Other..." free text, typed while its marker is open). The
    route takes the writer claim like a viewer and gives it back in `finally`. "sent" only on the
    agent's ack; `timeout` bounds the wait for an earlier call, the send and the ack together.
    """
    deadline = time.monotonic() + timeout
    if not registry.has_agent(machine_id):
        return "offline"
    entry = _route_locks.setdefault(session_id, [asyncio.Lock(), 0])
    entry[1] += 1
    try:
        try:
            await asyncio.wait_for(entry[0].acquire(), timeout)
        except TimeoutError:
            return "offline"
        try:
            return await _route(session_id, machine_id, deadline, text, keys, expect, enter)
        finally:
            entry[0].release()
    finally:
        entry[1] -= 1
        if entry[1] == 0:
            del _route_locks[session_id]


async def _route(session_id: str, machine_id: int, deadline: float, text: str | None,
                 keys: str | None, expect: str | None, enter: bool) -> str:
    viewer = Viewer(None, session_id, machine_id, frozenset({"terminal"}),
                    f"route-{next(_route_seq)}")
    granted, displaced = registry.claim_writer(session_id, viewer)
    if not granted:
        return "panel_typing"
    ack_id = uuid.uuid4().hex
    try:
        if displaced is not None:
            await registry.send_to_viewer(displaced, json.dumps(
                {"t": "claim", "writer": False, "taken": True}))
        if text is not None:
            frame = {"t": "keys", "session": session_id, "text": text, "enter": True,
                     "guard": "prompt", "ack": ack_id}
        else:
            frame = {"t": "keys", "session": session_id, "text": keys, "ack": ack_id}
            if expect is not None:
                frame["expect"] = expect
            elif enter:
                frame["enter"] = True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "offline"
        future = registry.expect_ack(machine_id, ack_id)
        if not await registry.send_to_agent(machine_id, json.dumps(frame),
                                            timeout=min(SEND_TIMEOUT_SECONDS, remaining)):
            return "offline"
        try:
            answer = await asyncio.wait_for(future, max(0.0, deadline - time.monotonic()))
        except TimeoutError:
            return "offline"
        if answer.get("ok") is True:
            return "sent"
        return _REFUSALS.get(answer.get("reason"), "offline")
    finally:
        registry.forget_ack(machine_id, ack_id)
        registry.release_writer(viewer)
