"""The terminal relay: one socket in from the daemon, many out to browsers.

A copy kept as the base that task P2 rewrites into the multi-machine relay; no
route mounts it until then (P2 adds the routes in `ws.py` and `internal.py`).

The daemon connects OUT to this panel (`/ws/agent`) and each browser connects
to one session's socket. Nothing here talks to tmux, to Postgres or to
core: this module moves frames between two sockets and remembers, for as
long as they are open, who is attached and who holds the keyboard.

**On the panel's "no state of its own" rule (platform spec).** That rule forbids the
panel keeping DURABLE state - a second, staler answer to a question core or
tmux already answers. What lives here is the opposite of durable: registrations
are per-connection and vanish on restart, and nothing reads them as truth. The
daemon reconnects, the viewers reconnect, tmux never noticed. Losing this table
costs a reconnect, not a fact.

**The channel is a window, never a control path.** A frame that cannot be
delivered is dropped, never queued and never retried. Nothing in the daemon's
loop may block on this socket, so nothing here may push back on it.

Frames are JSON text.
  up   (daemon -> viewers): {"t": "out", "session": ..., "b64": ...}
  up   (daemon -> ONE viewer): the same, plus "viewer": <id>
  down (viewer -> daemon):  {"t": "keys", "session": ..., "text": ...}
                            {"t": "resize", "session": ..., "cols": ..., "rows": ...}
  down (panel -> daemon):   {"t": "attach", "session": ..., "viewer": <id>}
  local (viewer -> panel):  {"t": "claim"} / {"t": "release"}
  local (panel -> viewer):  {"t": "claim", "writer": true|false[, "taken": true]}

`attach` is the second frame no browser can produce, and it exists because of
the one thing only this side knows: a viewer has just opened a socket onto a
session that may have been silent for ten minutes, and a terminal printing
nothing is indistinguishable from a session that has died. The daemon keeps a
bounded tail of every session it is streaming and
replays it when this frame arrives. The `viewer` id is this process's own handle
for the connection, echoed back on the reply so the tail reaches the browser
that just attached rather than the one that has been watching all along.

Frame contents are never logged. Terminal output is whatever the session printed,
which includes anything a build or a test happened to echo.
"""
import asyncio
import json
import logging
import re
import threading
import time

log = logging.getLogger("wm-panel.relay")

# One keyboard per session. Two on one bypassPermissions session produce garbage
# input, and the second one is usually the same person on a second device.
WRITER_IDLE_SECONDS = 60

# A send that has not completed in this long is a peer that stopped draining.
# Bounded because the agent socket fans out to every viewer of a session in its
# own read loop: without a ceiling, one wedged tab would hold the pane hostage
# for every other viewer of the same session.
SEND_TIMEOUT_SECONDS = 5.0

# What the agent's tmux session naming can produce, and nothing else. The
# name arrives in a URL path from the browser and leaves in a frame the daemon
# resolves to a tmux target, so this is the last place between a cookie and a
# `-t <name>` argv. A leading "-" alone would be read by tmux as a flag.
SESSION_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

# Bounds on a resize, for the same reason: cols/rows reach a tmux command.
MAX_TERMINAL_DIMENSION = 1000

# The ceiling on ONE `keys` frame, in characters of the JSON string.
#
# WHY THERE IS A CEILING AT ALL. Whatever a viewer puts in `text` is re-emitted
# on the daemon's socket, and that socket has a peer with a limit:
# `channel._connect` takes the `websockets` default `max_size` of 1 MiB, so a
# frame past it is not truncated - the daemon's client closes the connection
# (1009) and every terminal on this panel goes dark until the reconnect ladder
# brings it back. uvicorn accepts up to 16 MiB inbound, so without this an
# authenticated viewer could take the window down on demand, in a loop, with one
# message. The resize path was already bounded; this is the same door.
#
# WHY THIS NUMBER. A keystroke is one character. The only large frame a real
# terminal produces is a bracketed paste, and what a person pastes into a shell
# is a command - 8192 characters is a very long one and still at most 32 KiB of
# UTF-8, three orders of magnitude under the peer's limit, so no legitimate
# paste is refused and no accepted frame can close the channel.
MAX_KEYS_CHARS = 8192


def is_session_name(name) -> bool:
    return isinstance(name, str) and bool(SESSION_NAME.match(name))


class Viewer:
    """One browser connection.

    THE WRITER CLAIM IS HELD BY THIS OBJECT, not by a user and not by a cookie.
    Both tabs of a two-device owner carry the same cookie; only the connection
    tells them apart, and telling them apart is the entire point.

    `vid` is the same connection said in a way that survives a round trip
    through another process: the daemon cannot hold a reference to this object,
    so the replay it sends back names the viewer by this string. Handed out by
    `Registry.attach_viewer` from a counter and never reused while this process
    lives - `id(self)` would be reused as soon as a closed tab's Viewer is
    collected, and a late frame would then be delivered to whoever inherited the
    address.
    """

    __slots__ = ("session", "vid", "ws")

    def __init__(self, session: str, ws, vid: str):
        self.session = session
        self.ws = ws
        self.vid = vid


class Registry:
    """Who is attached, and who holds the keyboard.

    Guarded by a threading.Lock rather than an asyncio primitive: production
    runs one uvicorn worker and one event loop, where the lock is free, while
    the tests drive each socket from its own portal thread. An asyncio.Lock
    would be bound to whichever loop created it and would be wrong in the second
    case for no gain in the first.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._agent = None                  # the daemon's socket, or None
        self._viewers: dict[str, set] = {}  # session -> {Viewer}
        self._writers: dict[str, tuple] = {}  # session -> (Viewer, last activity)
        # The source of `Viewer.vid`. A plain counter under the same lock: it
        # only has to be unique among the connections this process currently
        # holds, because nothing outside it ever stores one.
        self._viewer_seq = 0

    # --- the daemon side -----------------------------------------------------

    def attach_agent(self, ws) -> None:
        """Newest connection wins.

        A daemon that lost its network keeps a half-open socket the panel cannot
        distinguish from a live one; when the real daemon reconnects, its socket
        is the one that reaches a Mac. The stale reader's own loop ends on its
        own, and `detach_agent` checks identity so it cannot unregister the
        connection that replaced it.
        """
        with self._lock:
            self._agent = ws
        log.info("agent channel attached")

    def detach_agent(self, ws) -> None:
        with self._lock:
            if self._agent is ws:
                self._agent = None
                log.info("agent channel detached")

    def has_agent(self) -> bool:
        with self._lock:
            return self._agent is not None

    async def send_to_agent(self, frame: str) -> bool:
        with self._lock:
            agent = self._agent
        if agent is None:
            # A keystroke with nowhere to go is dropped, not queued. A queue
            # here would replay someone's typing into a session minutes later,
            # against whatever is on screen by then.
            return False
        try:
            await asyncio.wait_for(agent.send_text(frame), SEND_TIMEOUT_SECONDS)
            return True
        except Exception:  # noqa: BLE001 - any send failure drops the peer
            self.detach_agent(agent)
            return False

    # --- the browser side ----------------------------------------------------

    def attach_viewer(self, session: str, ws) -> Viewer:
        with self._lock:
            self._viewer_seq += 1
            viewer = Viewer(session, ws, str(self._viewer_seq))
            self._viewers.setdefault(session, set()).add(viewer)
        return viewer

    def detach_viewer(self, viewer: Viewer) -> None:
        """A closed tab takes its keyboard with it. That is the release path
        that always runs, whatever the browser did or failed to send."""
        with self._lock:
            watching = self._viewers.get(viewer.session)
            if watching is not None:
                watching.discard(viewer)
                if not watching:
                    del self._viewers[viewer.session]
            self._release_locked(viewer)

    def viewer_count(self, session: str) -> int:
        with self._lock:
            return len(self._viewers.get(session, ()))

    async def broadcast(self, session: str, frame: str) -> None:
        with self._lock:
            targets = list(self._viewers.get(session, ()))
        for viewer in targets:
            try:
                await asyncio.wait_for(viewer.ws.send_text(frame), SEND_TIMEOUT_SECONDS)
            except Exception:  # noqa: BLE001 - any send failure drops the peer
                # Drop it from the fan-out and release whatever it held; its own
                # read loop owns the socket and will close it. Frames are not
                # buffered for it: the ring buffer that replays a session lives in
                # the daemon, and a viewer that comes back gets it from there.
                self.detach_viewer(viewer)

    async def send_to_viewer(self, session: str, vid: str, frame: str) -> None:
        """One frame to ONE attached connection, or nowhere.

        The other half of the replay: the daemon answers an `attach` with a
        frame carrying the same `vid`, and it must reach that browser alone -
        broadcasting a session's tail would repaint the terminal of whoever was
        already watching it, at the moment a second device opened the same session.

        A `vid` this process no longer knows reaches nobody and says nothing.
        That is the ordinary case rather than an error: a tab that closed while
        the replay was in flight is exactly the tab whose scrollback no longer
        matters.
        """
        with self._lock:
            target = next((v for v in self._viewers.get(session, ())
                           if v.vid == vid), None)
        if target is None:
            return
        try:
            await asyncio.wait_for(target.ws.send_text(frame), SEND_TIMEOUT_SECONDS)
        except Exception:  # noqa: BLE001 - any send failure drops the peer
            self.detach_viewer(target)

    # --- the keyboard --------------------------------------------------------

    def claim_writer(self, session: str, viewer: Viewer,
                     now: float | None = None) -> tuple[bool, "Viewer | None"]:
        """Grant the keyboard unless someone else is holding it and still active.

        Returns `(granted, displaced)`, where `displaced` is the OTHER
        connection this call took the keyboard from - None in every other case,
        including a re-claim by the holder itself.

        THE DISPLACED VIEWER HAS TO BE TOLD, and that is what the second half of
        the tuple is for. Its tab still shows "you have the keyboard" with stdin
        enabled, so the owner on a laptop goes on typing into a terminal that is
        lying to them: every frame it sends is dropped by `may_write` and
        nothing on screen says so. A terminal that lies about being live is the
        one failure this component is built to rule out.

        Told by the CALLER, not from in here: this method runs under a
        threading.Lock and sending on a socket is an await that can block for
        the send timeout. The registry never touches a socket.

        The claim lapses after WRITER_IDLE_SECONDS of no keystrokes, evaluated
        here rather than on a timer: the lapse is only observable when a second
        viewer asks for the keyboard, and that is exactly this call. A holder
        nobody is contending with keeps typing instead of losing the first
        keystroke after every pause.
        """
        now = time.monotonic() if now is None else now
        with self._lock:
            held = self._writers.get(session)
            if held is not None and held[0] is not viewer and now - held[1] < WRITER_IDLE_SECONDS:
                return False, None
            self._writers[session] = (viewer, now)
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
        held = self._writers.get(viewer.session)
        if held is not None and held[0] is viewer:
            del self._writers[viewer.session]

    def may_write(self, session: str, viewer: Viewer, now: float | None = None) -> bool:
        """Does this connection hold the keyboard? Typing counts as activity."""
        now = time.monotonic() if now is None else now
        with self._lock:
            held = self._writers.get(session)
            if held is None or held[0] is not viewer:
                return False
            self._writers[session] = (viewer, now)
            return True


# The one live registry. Per-process and per-run: see the module docstring on
# why that is not the durable state the panel's no-state rule forbids.
registry = Registry()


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


async def serve_agent(ws) -> None:
    """The daemon's read loop. Authentication happened in the route."""
    await ws.accept()
    registry.attach_agent(ws)
    try:
        async for raw in _text_frames(ws):
            frame = _parse(raw)
            if frame is None:
                continue
            session = frame.get("session")
            if not is_session_name(session):
                continue
            # Relayed verbatim either way: the panel does not decode, re-encode
            # or inspect terminal bytes. A re-encode is a chance to mangle the
            # escape sequences the browser needs to draw the screen. The one
            # field read out of the frame is the address - a replay names the
            # viewer that asked for it, live output names none and goes to
            # everyone watching.
            vid = frame.get("viewer")
            if isinstance(vid, str):
                await registry.send_to_viewer(session, vid, raw)
            else:
                await registry.broadcast(session, raw)
    finally:
        registry.detach_agent(ws)


async def serve_viewer(session: str, ws) -> None:
    """A browser's read loop. The route that calls it (P2) authenticates the socket first.

    THE ATTACH IS TOLD TO THE DAEMON, and it is the only thing this function
    does that is not plumbing. Only this side knows a viewer just arrived: the
    daemon streams a session's new bytes and has no idea whether anybody is
    reading them, so a terminal opened onto a session that is mid-`swift build`
    and printing nothing would stay an empty black rectangle - the state that is
    indistinguishable from a dead session. The daemon answers with the tail it
    has been keeping, addressed to this connection.

    Its answer is dropped, deliberately: `send_to_agent` is False when no daemon
    is connected, and a window that cannot be replayed is still a window. The
    window-not-control-path rule runs in this direction too - nothing here may
    fail because the Mac is offline.
    """
    await ws.accept()
    viewer = registry.attach_viewer(session, ws)
    try:
        await registry.send_to_agent(json.dumps(
            {"t": "attach", "session": session, "viewer": viewer.vid}))
        async for raw in _text_frames(ws):
            await _handle_viewer_frame(viewer, raw)
    finally:
        registry.detach_viewer(viewer)


async def _handle_viewer_frame(viewer: Viewer, raw: str) -> None:
    frame = _parse(raw)
    if frame is None:
        return
    kind = frame.get("t")

    if kind == "claim":
        granted, displaced = registry.claim_writer(viewer.session, viewer)
        await _reply(viewer, json.dumps({"t": "claim", "writer": granted}))
        if displaced is not None:
            # The claimer is answered FIRST: this second send goes to a
            # connection that has already stopped keeping its claim alive, and a
            # peer that stopped draining would otherwise hold the new writer's
            # own answer for the send timeout.
            #
            # Same frame the viewer already knows, with one field added rather
            # than a second vocabulary: `taken` is the difference between "you
            # released it" and "somebody else has it now", which is the only
            # thing the displaced tab cannot work out for itself.
            await _reply(displaced, json.dumps(
                {"t": "claim", "writer": False, "taken": True}))
        return

    if kind == "release":
        registry.release_writer(viewer)
        await _reply(viewer, json.dumps({"t": "claim", "writer": False}))
        return

    if kind not in ("keys", "resize"):
        return

    if not registry.may_write(viewer.session, viewer):
        # DROPPED SILENTLY - no error frame, no close. An error reply is a probe
        # oracle: it tells a caller which sessions exist and when one is idle
        # enough to steal. A dropped frame tells it nothing.
        return

    # Rebuilt, never forwarded: what the browser contributes is the payload,
    # not the shape. In particular `session` comes from the URL this socket was
    # opened on - a viewer must not be able to type into a session it did not
    # open by naming it in a frame.
    if kind == "keys":
        text = frame.get("text")
        if not isinstance(text, str) or len(text) > MAX_KEYS_CHARS:
            # See MAX_KEYS_CHARS: an oversized frame is not merely useless
            # typing, it is a frame the daemon's own client would close the
            # channel over. Dropped here, at the door, and silently like every
            # other refusal on this socket.
            return
        out = {"t": "keys", "session": viewer.session, "text": text}
    else:
        cols, rows = frame.get("cols"), frame.get("rows")
        if not _dimension(cols) or not _dimension(rows):
            return
        out = {"t": "resize", "session": viewer.session, "cols": cols, "rows": rows}
    await registry.send_to_agent(json.dumps(out))


def _dimension(value) -> bool:
    # `is True/False` because bool is an int in Python and a JSON `true` must
    # not reach a tmux geometry argument as 1.
    return isinstance(value, int) and value is not True and value is not False \
        and 1 <= value <= MAX_TERMINAL_DIMENSION


async def _reply(viewer: Viewer, frame: str) -> None:
    try:
        await asyncio.wait_for(viewer.ws.send_text(frame), SEND_TIMEOUT_SECONDS)
    except Exception:  # noqa: BLE001 - any send failure drops the peer
        registry.detach_viewer(viewer)
