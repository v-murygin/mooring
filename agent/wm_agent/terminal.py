"""The terminal window onto platform sessions: keys and resizes down, pane bytes up.

THE SESSION MAP IS THE GATE. A down frame names a core session id as a decimal
string; it acts only on a session in this agent's map whose origin is `platform`,
`local` or `unknown` (TYPABLE_ORIGINS), so a viewer can type into exactly the
sessions this agent runs and into nothing else on this Mac. Anything else is dropped, and an acked frame is answered
`not_mapped`.

Keys frames carry optional guards, checked in this order before anything is typed:
- `guard: "prompt"` while a spool waiting marker is open for the pane: Enter would
  confirm the dialog's default, so nothing is typed (`dialog_open`). The marker is
  written by `wm hook` before the dialog is drawn.
- `expect`: the label the answer keys were mapped from must be on the pane's screen,
  or the keys could answer differently from the button pressed (`dialog_changed`).
  The screen is read with `capture-pane -p -e`, dim runs dropped (a dim suggestion in
  the input box is not input) and other escapes stripped; it stays in memory.
Once an answer's keys (a frame with `expect`) are typed, the agent removes the markers
that answer closed (`spool.answered_markers`, read before typing), as core's consume
removed its own: No and Esc fire no hook (spike row 6), so nothing else would reopen
the guard.
An acked frame is acked after the last `send_keys` returns, with its result.

Pane bytes are read from each session's pane log (`pane.log_path`), never logged.
"""
import logging
import re
import subprocess
import threading
import time
from collections.abc import Callable

from wm_agent import channel as channel_mod
from wm_agent import pane, spool, tmux
from wm_agent.channel import Channel
from wm_agent.session_map import SessionMap

log = logging.getLogger("wm.terminal")

# Spike row 20: text then `\r` as two sends submits at 0 ms.
ENTER_GAP_SECONDS = 0.0
STREAM_PERIOD_SECONDS = 0.1
# How often a pass re-checks that every pane is piped to its log (`list-panes` is a
# process, and the pass runs ten times a second) and rotates the logs.
CAPTURE_REPAIR_SECONDS = 3.0
# The relay's bound on a terminal dimension (`panel/wm_panel/relay.py`), re-judged
# here because this side formats the number into a tmux argv.
MAX_TERMINAL_DIMENSION = 1000
# "unknown" is a pane that survived an agent restart (`SessionMap.rebuild`): a
# `cs-<id>` pane on the private socket exists only because the platform or `wm run`
# opened it. External sessions never enter the map.
TYPABLE_ORIGINS = frozenset({"platform", "local", "unknown"})
QUIET_PANE = channel_mod.marker(
    b"attached - this pane has printed nothing since the agent started watching it")

_SESSION = re.compile(r"[0-9]{1,18}")
# One key: a CSI sequence (ESC [ params intermediates final), a lone ESC, or any
# other single character.
_KEY = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|.", re.DOTALL)
_CSI = re.compile(r"\x1b\[([0-?]*)[ -/]*([@-~])")
_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_OTHER_ESCAPE = re.compile(r"\x1b[@-_]?")


def _dimension(value) -> bool:
    """A terminal dimension off the wire: a plain int (a JSON `true` is not 1), in
    range."""
    return type(value) is int and 1 <= value <= MAX_TERMINAL_DIMENSION


def split_keys(text: str) -> list[str]:
    return _KEY.findall(text)


def _sgr_dim(params: str, dim: bool) -> bool:
    """The dim state after one SGR sequence: 2 sets it, 0 (or empty) and 22 clear it.
    The components of an extended colour (38/48/58 with 5;n or 2;r;g;b) are skipped,
    so a colour value of 2 is not read as dim."""
    fields = params.split(";") if params else ["0"]
    i = 0
    while i < len(fields):
        field = fields[i] or "0"
        if field in ("38", "48", "58") and i + 1 < len(fields):
            i += 3 if fields[i + 1] == "5" else 5 if fields[i + 1] == "2" else 2
            continue
        if field == "2":
            dim = True
        elif field in ("0", "22"):
            dim = False
        i += 1
    return dim


def visible_text(screen: str) -> str:
    """The screen's text without escape sequences and without dim runs."""
    screen = _OSC.sub("", screen)
    out: list[str] = []
    dim = False
    at = 0
    for match in _CSI.finditer(screen):
        if not dim:
            out.append(screen[at:match.start()])
        if match.group(2) == "m":
            dim = _sgr_dim(match.group(1), dim)
        at = match.end()
    if not dim:
        out.append(screen[at:])
    return _OTHER_ESCAPE.sub("", "".join(out))


def read_screen(tmux_mod, session_id: int, *, keep_dim: bool = False) -> str | None:
    """A session pane's screen as text, or None when tmux did not answer. Read in memory
    only. Dim runs are dropped (a dim suggestion in the input box is not input) unless
    `keep_dim`, which reads the plain `capture-pane -p` text the spike measured footers on."""
    flags = ("-p",) if keep_dim else ("-p", "-e")
    argv = tmux_mod.tmux_argv("capture-pane", *flags, "-t", tmux.target(session_id))
    result = subprocess.run(argv, check=False, capture_output=True, text=True,
                            errors="replace")
    if result.returncode != 0:
        return None
    return result.stdout if keep_dim else visible_text(result.stdout)


class TerminalService:
    def __init__(self, channel: Channel, session_map: SessionMap, tmux_mod=tmux,
                 pane_mod=pane):
        self._channel = channel
        self._map = session_map
        self._tmux = tmux_mod
        self._pane = pane_mod
        self._lock = threading.Lock()
        self._rings: dict[int, pane.Ring] = {}
        self._offsets: dict[int, int] = {}
        self._repaired_at: float | None = None
        self._rotated_at: float | None = None
        self._uncaptured: set[int] = set()
        self._failures = 0

    # --- down frames (the channel's thread) ----------------------------------------------

    def on_frame(self, frame: dict) -> None:
        """Registered for `keys`, `resize` and `attach`."""
        session_id = self._typable(frame.get("session"))
        if session_id is None:
            if frame.get("t") == "keys":
                self._ack(frame, "not_mapped")
            return
        kind = frame.get("t")
        if kind == "keys":
            self._keys(session_id, frame)
        elif kind == "resize":
            cols, rows = frame.get("cols"), frame.get("rows")
            if _dimension(cols) and _dimension(rows):
                self._tmux.resize_window(self._tmux.session_name(session_id), cols, rows)
        elif kind == "attach":
            viewer = frame.get("viewer")
            if isinstance(viewer, str):
                tail = self.ring_for(session_id).snapshot()
                self._channel.send_replay(str(session_id), viewer, tail or QUIET_PANE)

    def _typable(self, session) -> int | None:
        if not isinstance(session, str) or not _SESSION.fullmatch(session):
            return None
        entry = self._map.get(int(session))
        if entry is None or entry.origin not in TYPABLE_ORIGINS:
            return None
        return entry.session_id

    def _keys(self, session_id: int, frame: dict) -> None:
        text = frame.get("text")
        if not isinstance(text, str):
            return
        entry = self._map.get(session_id)
        if entry is None:
            self._ack(frame, "not_mapped")
            return
        if frame.get("guard") == "prompt" and spool.has_markers(entry.pane_pid):
            self._ack(frame, "dialog_open")
            return
        expect = frame.get("expect")
        answered = []
        if expect is not None:
            screen = self._screen(session_id)
            if not isinstance(expect, str) or screen is None or expect not in screen:
                self._ack(frame, "dialog_changed")
                return
            # read before typing, so a dialog the answer lets claude open next keeps its own
            answered = spool.answered_markers(entry.pane_pid)
        name = self._tmux.session_name(session_id)
        keys = split_keys(text) if expect is not None else [text]
        ok = all(self._tmux.send_keys(name, key) for key in keys)
        if ok and frame.get("enter") is True:
            if ENTER_GAP_SECONDS:
                time.sleep(ENTER_GAP_SECONDS)
            ok = self._tmux.send_keys(name, "\r")
        if ok:
            spool.remove_markers(answered)
        self._ack(frame, None if ok else "tmux_refused")

    def _screen(self, session_id: int) -> str | None:
        return read_screen(self._tmux, session_id)

    def _ack(self, frame: dict, reason: str | None) -> None:
        if "ack" not in frame:
            return
        ack = {"t": "ack", "ack": frame["ack"], "ok": reason is None}
        if reason is not None:
            ack["reason"] = reason
        self._channel.send_control(ack)

    # --- the pane stream (its own thread) ------------------------------------------------

    def ring_for(self, session_id: int) -> pane.Ring:
        with self._lock:
            ring = self._rings.get(session_id)
            if ring is None:
                ring = self._rings[session_id] = self._pane.Ring()
            return ring

    def stream_panes(self, stop: threading.Event, on_progress: Callable[[], None]) -> None:
        """One pass every STREAM_PERIOD_SECONDS until `stop`; progress on every pass,
        open channel or not. The logs are rotated either way, so a panel outage never
        grows a log without bound; the capture repair and the streaming run only
        while the channel is open."""
        while not stop.is_set():
            on_progress()
            try:
                if self._channel.is_open():
                    self.stream_once()
                else:
                    self.rotate_logs(self._live())
            except Exception as error:  # noqa: BLE001 - one failed pass must not end it
                if self._failures == 0:
                    log.error("a pane stream pass raised %s; further failures are "
                              "counted", type(error).__name__)
                self._failures += 1
            else:
                if self._failures:
                    log.info("the pane stream is running again after %d failed passes",
                             self._failures)
                    self._failures = 0
            stop.wait(STREAM_PERIOD_SECONDS)

    def _live(self) -> list[int]:
        return sorted(e.session_id for e in self._map.entries()
                      if e.origin in TYPABLE_ORIGINS)

    def stream_once(self) -> None:
        live = self._live()
        with self._lock:
            for gone in set(self._offsets) - set(live):
                del self._offsets[gone]
            for gone in set(self._rings) - set(live):
                del self._rings[gone]
        now = time.monotonic()
        if self._repaired_at is None or now - self._repaired_at >= CAPTURE_REPAIR_SECONDS:
            self._repaired_at = now
            self._repair_captures(live)
        self.rotate_logs(live)
        for session_id in live:
            self._stream_one(session_id)

    def rotate_logs(self, live: list[int]) -> None:
        """Rotate each live session's oversized log, at most every
        CAPTURE_REPAIR_SECONDS. The stream sees a rotation as a shrunk file."""
        now = time.monotonic()
        if self._rotated_at is not None and now - self._rotated_at < CAPTURE_REPAIR_SECONDS:
            return
        self._rotated_at = now
        for session_id in live:
            self._pane.truncate_if_large(self._pane.log_path(session_id))

    def _repair_captures(self, live: list[int]) -> None:
        """Pipe every live pane that is not piped to its log. A tmux that does not
        answer repairs nothing this time."""
        state = self._pane.pipe_state()
        if state is None:
            return
        uncaptured = set()
        for session_id in live:
            piped = state.get(self._tmux.session_name(session_id))
            if piped is None:
                continue
            path = self._pane.log_path(session_id)
            if not piped and not self._pane.start_capture(self._tmux.session_name(session_id),
                                                          path):
                uncaptured.add(session_id)
        if uncaptured - self._uncaptured:
            log.warning("no pane capture for session(s) %s",
                        ", ".join(str(s) for s in sorted(uncaptured)))
        elif self._uncaptured and not uncaptured:
            log.info("pane capture is running for every session again")
        self._uncaptured = uncaptured

    def _stream_one(self, session_id: int) -> None:
        """New bytes of one session's log as at most one frame. A first sighting
        starts at the end and seeds the ring from the log's tail."""
        path = self._pane.log_path(session_id)
        try:
            size = path.stat().st_size
        except OSError:
            return
        offset = self._offsets.get(session_id)
        if offset is None:
            self._offsets[session_id] = size
            self._seed_ring(session_id, path, size)
            return
        session = str(session_id)
        if size < offset:
            self._offsets[session_id] = size
            note = channel_mod.marker(b"log rotated")
            self.ring_for(session_id).append(note)
            self._channel.send_frame(session, note)
            return
        behind = size - offset
        if behind <= 0:
            return
        limit = channel_mod.FRAME_MAX_BYTES
        note = b""
        if behind > limit:
            note = channel_mod.marker(b"%d bytes skipped" % behind)
            limit -= len(note)
            note = channel_mod.marker(b"%d bytes skipped" % (behind - limit))
            offset = size - limit
        try:
            with open(path, "rb") as handle:
                handle.seek(offset)
                data = handle.read(limit)
        except OSError:
            return
        self._offsets[session_id] = offset + len(data)
        self.ring_for(session_id).append(note + data)
        self._channel.send_frame(session, note + data)

    def _seed_ring(self, session_id: int, path, size: int) -> None:
        if size <= 0:
            return
        try:
            with open(path, "rb") as handle:
                handle.seek(max(0, size - self._pane.RING_BYTES))
                self.ring_for(session_id).append(handle.read())
        except OSError:
            return
