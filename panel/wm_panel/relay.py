"""The terminal relay: one socket in from each machine's agent, many out to browsers.

Each paired machine's agent connects OUT to this panel (`/ws/agent`) and each
browser connects to one session's socket (`/ws/session/<id>`). Nothing here
talks to tmux or to Postgres, and core is read only for a chat attach's session
row: this module moves frames between sockets and remembers, for as long as they
are open, who is attached, who holds the keyboard and which acks and history
answers are still awaited.

**Machines never cross.** An agent's connection is resolved to one machine id
when it opens (`ws.py`), and every frame it sends is routed by THAT id, never by
a field of the frame: an agent can only reach viewers of its own machine's
sessions and resolve acks the relay sent to its own machine.

**On the panel's "no state of its own" rule (platform spec).** That rule forbids the
panel keeping DURABLE state - a second, staler answer to a question core or
tmux already answers. What lives here is the opposite of durable: registrations
are per-connection and vanish on restart, and nothing reads them as truth. The
agent reconnects, the viewers reconnect, tmux never noticed. Losing this table
costs a reconnect, not a fact.

**The channel is a window, never a control path.** A terminal frame that cannot
be delivered is dropped, never queued and never retried. Nothing in the agent's
loop may block on this socket, so nothing here may push back on it. The answers
anyone waits for are an ack, a history list and a query answer, each bounded by a
timeout.

**Chat frames are never dropped silently.** A chat frame (or a `chat-reattach`)
that cannot be sent closes that viewer's socket with 1013, so the browser
reconnects and resumes from its own `since`.

Frames are JSON text.
  up   (agent -> viewers):  {"t": "out", "session": ..., "b64": ...[, "viewer": <id>]}
  up   (agent -> ONE viewer): {"t": "chat", "session": ..., "viewer": <id>, ...}
  up   (agent -> relay):    {"t": "ack", "ack": <id>, "ok": bool[, "reason": ...][, "mode": ...]
                             [, "path": ...]}
                            {"t": "history", "viewer": <id>, "items": [...]}
                            {"t": "answer", "id": <id>, "ok": true, "data": {...}} /
                            {"t": "answer", "id": <id>, "ok": false, "reason": ...}
  down (relay -> agent):    {"t": "attach", "session": ..., "viewer": <id>}
                            {"t": "chat-attach", "session", "viewer", "since", "cwd",
                             "claude_session_id"} / {"t": "chat-detach", "session", "viewer"}
                            {"t": "history-list", "viewer": <id>}
                            {"t": "keys", "session": ..., "text": ...[, "ack", "enter",
                             "guard", "expect"]}
                            {"t": "resize", "session": ..., "cols": ..., "rows": ...}
                            {"t": "query", "id", "op", "session", "cwd", "args"}
                            {"t": "mode", "session", "target", "ack"}
                            {"t": "upload-begin", "id", "session", "name", "mime", "size"},
                            {"t": "upload-chunk", "id", "seq", "b64"}, {"t": "upload-end",
                             "id", "ack"} (a refused begin is acked with `id` as its `ack`)
  browser -> relay:         {"t": "claim"} / {"t": "release"}
                            {"t": "keys", "text": ...[, "ack", "expect" | "enter", "guard"]}
                            {"t": "resize", "cols": ..., "rows": ...}
                            {"t": "chat-resume", "since": null | {<key>: <offset>}}
                            {"t": "mode", "target": <mode>, "ack": <the browser's id>}
  relay -> browser:         {"t": "claim", "writer": bool[, "taken": true]}
                            {"t": "agent", "online": bool}
                            {"t": "ack", "ack": <the browser's id>, "ok": bool[, "reason"]
                             [, "mode"]}
                            {"t": "chat", ...} verbatim / {"t": "chat-reattach"}
                            {"t": "chat-error", "reason": "bad_since"} (a `chat-resume`
                             refused for its `since`; nothing was attached)

`attach` exists because of the one thing only this side knows: a viewer has
just opened a socket onto a session that may have been silent for ten minutes,
and a terminal printing nothing is indistinguishable from a session that has
died. The agent keeps a bounded tail of every session it is streaming and
replays it when this frame arrives, addressed to the `viewer` id it names.

Frame contents are never logged. Terminal output is whatever the session printed,
which includes anything a build or a test happened to echo; chat frames and history
items carry transcript text; query answers carry file names, diffs and file lists;
upload chunks carry the file. Logs say an op, a size, a duration and an outcome code.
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
from typing import Literal

from fastapi.concurrency import run_in_threadpool

from wm_panel import upstream

log = logging.getLogger("wm-panel.relay")

# One keyboard per session. Two on one bypassPermissions session produce garbage
# input, and the second one is usually the same person on a second device.
WRITER_IDLE_SECONDS = 60

# A send that has not completed in this long is a peer that stopped draining.
# Bounded because the agent socket fans out to every viewer of a session in its
# own read loop: without a ceiling, one wedged tab would hold the pane hostage
# for every other viewer of the same session.
SEND_TIMEOUT_SECONDS = 5.0

# A core session id, the only thing a browser names a session by. It arrives in
# a URL path and leaves in a frame the agent resolves to the tmux session
# `cs-<id>`, so this is the last place between a cookie and a `-t` argv.
SESSION_ID = re.compile(r"^[1-9][0-9]{0,9}$")

# Bounds on a resize, for the same reason: cols/rows reach a tmux command.
MAX_TERMINAL_DIMENSION = 1000

# The ceiling on ONE `keys` frame, in characters of the JSON string.
#
# WHY THERE IS A CEILING AT ALL. Whatever a viewer puts in `text` is re-emitted
# on the agent's socket, and that socket has a peer with a limit: the agent's
# `websockets` client takes the default `max_size` of 1 MiB, so a frame past it
# is not truncated - the client closes the connection (1009) and every terminal
# of that machine goes dark until the reconnect ladder brings it back. uvicorn
# accepts up to 16 MiB inbound, so without this an authenticated viewer could
# take the window down on demand, in a loop, with one message.
#
# WHY THIS NUMBER. A keystroke is one character. The only large frame a real
# terminal produces is a bracketed paste, and what a person pastes into a shell
# is a command - 8192 characters is a very long one and still at most 32 KiB of
# UTF-8, three orders of magnitude under the peer's limit, so no legitimate
# paste is refused and no accepted frame can close the channel.
MAX_KEYS_CHARS = 8192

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

# A `chat-resume`'s `since`: at most this many keys of at most this many characters,
# each offset at most MAX_SINCE_OFFSET, and at most MAX_SINCE_JSON_CHARS as the relay
# re-emits it. The browser names one key per transcript file it has seen, and a session
# has one file per subagent: real sessions have had over 500. The JSON bound keeps the
# agent's `chat-attach` under 1 MiB, its client's `max_size` (see MAX_KEYS_CHARS):
# escaped non-ASCII keys would otherwise pass the other bounds and reach 3 MB.
MAX_SINCE_KEYS = 4096
MAX_SINCE_KEY_CHARS = 128
MAX_SINCE_OFFSET = 2**53 - 1
MAX_SINCE_JSON_CHARS = 768 * 1024

# How long `request_history` waits for the agent's answer, and the most items kept.
HISTORY_TIMEOUT_SECONDS = 10.0
HISTORY_MAX_ITEMS = 50
HISTORY_KEYS = ("claude_session_id", "cwd", "title", "last_at")

# A read query (spec 2.1): the agent answers within its own op timeout (at most 10 s), so
# 12 s covers the agent's work and both hops.
QUERY_TIMEOUT_SECONDS = 12.0

# An upload (spec P5): chunks of at most this many raw octets, so one `upload-chunk`
# frame (base64, 4/3) stays near 512 KiB, half the agent client's 1 MiB `max_size`.
UPLOAD_CHUNK_BYTES = 384 * 1024
UPLOAD_TIMEOUT_SECONDS = 30.0

# A `mode` frame's target: a CLI mode name. The agent refuses a name it does not know.
MAX_MODE_CHARS = 32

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
    """One browser connection (or one input-route call, with `ws` None).

    THE WRITER CLAIM IS HELD BY THIS OBJECT, not by a user and not by a cookie.
    Both tabs of a two-device owner carry the same cookie; only the connection
    tells them apart, and telling them apart is the entire point.

    `viewer_id` is the same connection said in a way that survives a round trip
    through another process: the agent cannot hold a reference to this object,
    so the replay it sends back names the viewer by this string. Handed out by
    `Registry.attach_viewer` from a counter and never reused while this process
    lives.
    """

    __slots__ = ("machine_id", "session_id", "streams", "viewer_id", "ws")

    def __init__(self, ws, session_id: str, machine_id: int, streams: frozenset[str],
                 viewer_id: str):
        self.ws = ws
        self.session_id = session_id
        self.machine_id = machine_id
        self.streams = streams
        self.viewer_id = viewer_id


class Registry:
    """Who is attached, who holds the keyboard, which acks are awaited.

    Guarded by a threading.Lock: the sync methods are also called from outside
    the loop (a test registering a fake agent), and every critical section is a
    few dict operations with no await inside. Sends happen outside the lock.
    """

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
        """Newest connection per machine wins.

        An agent that lost its network keeps a half-open socket the panel cannot
        distinguish from a live one; when the real agent reconnects, its socket
        is the one that reaches the Mac. The stale reader's own loop ends on its
        own, and `detach_agent` checks identity so it cannot unregister the
        connection that replaced it.
        """
        with self._lock:
            self.agents[machine_id] = ws
        log.info("agent channel attached for machine %s", machine_id)

    def detach_agent(self, machine_id: int, ws) -> bool:
        """Unregister `ws` if it is still the machine's live socket.

        Then every ack awaited from that machine is answered offline - a route's
        future at once, a viewer's press with an `ack` frame - and the machine's
        viewers are told `agent {online: false}`. True when `ws` was live.
        """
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

    def has_agent(self, machine_id: int) -> bool:
        with self._lock:
            return machine_id in self.agents

    async def send_to_agent(self, machine_id: int, frame: str,
                            timeout: float | None = None) -> bool:
        """`timeout` (default SEND_TIMEOUT_SECONDS) is the most this send may take."""
        with self._lock:
            agent = self.agents.get(machine_id)
        if agent is None:
            # A keystroke with nowhere to go is dropped, not queued. A queue
            # here would replay someone's typing into a session minutes later,
            # against whatever is on screen by then.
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
        """The agent's answer to an acked frame, keyed by the machine it came from.

        A route's future gets the frame itself; a viewer's press is answered to
        that viewer alone, under the browser's own ack id. An id nobody awaits
        (late, foreign, or a viewer that left) reaches nobody.
        """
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
        """Terminal output to the session's terminal viewers ON THIS MACHINE.

        Relayed verbatim: the panel does not decode, re-encode or inspect
        terminal bytes. A replay names the viewer that asked for it and reaches
        it alone - broadcasting a session's tail would repaint the terminal of
        whoever was already watching. Lossy: a viewer whose send fails or times
        out is detached, never buffered for; the agent's ring replays on its next
        attach.
        """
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
        """Grant the keyboard unless someone else is holding it and still active.

        Returns `(granted, displaced)`, where `displaced` is the OTHER
        connection this call took the keyboard from - None in every other case,
        including a re-claim by the holder itself.

        THE DISPLACED VIEWER HAS TO BE TOLD, and that is what the second half of
        the tuple is for. Its tab still shows "you have the keyboard" with stdin
        enabled, so the owner on a laptop goes on typing into a terminal that is
        lying to them: every frame it sends is dropped by `may_write` and
        nothing on screen says so. Told by the CALLER, not from in here: this
        method runs under the lock and a send is an await.

        The claim lapses after WRITER_IDLE_SECONDS of no keystrokes, evaluated
        here rather than on a timer: the lapse is only observable when a second
        viewer asks for the keyboard, and that is exactly this call.
        """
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


# The one live registry. Per-process and per-run: see the module docstring on
# why that is not the durable state the panel's no-state rule forbids.
registry = Registry()

# Route viewers' ids: never handed to a browser and never in `registry.viewers`.
_route_seq = itertools.count(1)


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
    """Text frames until the peer goes away.

    Binary frames are skipped rather than fatal: this protocol is JSON text, and
    a stray binary frame must not tear down a pane someone is watching.
    """
    while True:
        message = await ws.receive()
        if message["type"] == "websocket.disconnect":
            return
        text = message.get("text")
        if text is not None:
            yield text


async def serve_agent(ws, machine_id: int) -> None:
    """An agent's read loop. `ws.py` resolved the machine and accepted the socket.

    On attach every viewer of the machine hears it is online and every terminal
    viewer's `attach` is re-sent, so the agent's ring replays after an agent
    restart. Frames are routed by `machine_id`, never by a field of the frame.
    """
    registry.attach_agent(machine_id, ws)
    try:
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
    """A browser's read loop. `ws.py` authenticated the socket, accepted it,
    read its streams and attached `viewer`.

    THE ATTACH IS TOLD TO THE AGENT, and it is the only thing here that is not
    plumbing: the agent streams a session's new bytes with no idea whether
    anybody is reading them, so a terminal opened onto a session printing
    nothing would stay an empty rectangle - indistinguishable from a dead
    session. The agent answers with the tail it has been keeping, addressed to
    this connection. With no agent connected the attach is dropped: a window
    that cannot be replayed is still a window.
    """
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
            # The claimer is answered FIRST: this second send goes to a
            # connection that has already stopped keeping its claim alive, and a
            # peer that stopped draining would otherwise hold the new writer's
            # own answer for the send timeout. `taken` is the difference between
            # "you released it" and "somebody else has it now".
            await registry.send_to_viewer(displaced, json.dumps(
                {"t": "claim", "writer": False, "taken": True}))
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
        # DROPPED SILENTLY - no error frame, no close. An error reply is a probe
        # oracle: it tells a caller which sessions exist and when one is idle
        # enough to steal. A dropped frame tells it nothing.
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
        await registry.send_to_agent(viewer.machine_id, json.dumps(out))
        return

    # The relay's own id on the agent's socket, never the browser's: a browser
    # must not be able to resolve a route's future by guessing its id.
    ack_id = uuid.uuid4().hex
    out["ack"] = ack_id
    registry.expect_viewer_ack(viewer.machine_id, ack_id, viewer, browser_ack)
    if not await registry.send_to_agent(viewer.machine_id, json.dumps(out)):
        # Not sent: answered offline now (a no-op if a detach already did).
        registry.resolve_ack(viewer.machine_id, ack_id, OFFLINE)


async def _viewer_mode(viewer: Viewer, frame: dict) -> None:
    """A writer's permission-mode switch (spec P2), rebuilt like `keys`: `session` from the
    URL, the relay's own ack id on the agent's socket, the browser's id back on its ack.
    Always acked: a switch nobody answers would leave the chip spinning."""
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
    """One read query to the machine's agent (spec 2.1): the answer's `data`, or
    `QueryUnavailable` (offline / timeout) or `QueryRefused` (the agent's reason).

    `cwd` is the session's folder as core has it - the caller reads it from core, never
    from the browser. The answer is never logged: only the op, the outcome and the time.
    """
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
    """Stream one attachment to the machine's agent (spec P5); the absolute path it wrote.

    `upload-begin`, then `upload-chunk` frames of at most UPLOAD_CHUNK_BYTES in order, then
    `upload-end` with an ack id. A refusal of the begin (acked under the transfer's own `id`)
    stops the chunks early. Raises `QueryUnavailable` (no agent, a send that failed, the
    agent gone mid-transfer: "offline"; no ack by the deadline: "timeout") or `QueryRefused`
    (the agent's reason). `timeout` bounds the whole transfer. The bytes are never logged.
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
    """The agent's keys frame rebuilt from a browser's; None for a shape not taken.

    Plain keys are `{text}`. `ack` asks for the agent's answer, and two acked
    shapes carry more: an answer-button press adds `expect` (the label the agent
    checks is on screen), and the message box adds `enter: true, guard: "prompt"`
    (text and Enter in one frame, refused while a dialog is open, because Enter
    would confirm the dialog's highlighted default). `expect` and `guard` need
    `ack`, so a refusal always reaches the viewer that sent them.
    """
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

    `text` goes with `enter: true, guard: "prompt"`: the agent types it, then
    Enter, then acks, and refuses while a dialog is open (text plus Enter would
    confirm the dialog's highlighted default). `keys` goes as is, with `expect`
    (an answer the agent checks is on screen) or with `enter: true` and no guard
    (the "Other..." free text, typed while its question's marker is still open).

    The route takes the writer claim like a viewer, so it never types over a
    person typing in the panel, and gives it back in `finally`. "sent" only on the
    agent's ack; a timeout or a lost agent is "offline", also when the keys were
    typed and only the ack was lost. `timeout` bounds the whole call: the wait for
    an earlier call on the session, the send and the ack share it.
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
