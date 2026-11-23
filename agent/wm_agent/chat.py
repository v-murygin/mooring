"""The chat window onto a session's transcript, and the machine's past conversations.

`on_frame` runs on the channel thread and only queues; `run`'s loop reads transcripts and history.
Up frames go through `Channel.send_reliable`: a refused frame stays pending and is sent first next
pass. A pass sends at most FRAMES_PER_PASS frames per attachment, with progress after each; while
an attach's replay is pending, REPLAY_FRAMES_PER_PASS frames up to REPLAY_BYTES_PER_PASS, so the
first draw arrives at once and one replay holds the other attachments for at most that many
bytes. The replay ends with a frame for the main file with no entries: the viewer's "replay done".

An attachment needs a UUID `claude_session_id` whose main file lies, after `realpath`, under
`<config dir>/projects`; its tailer reads only what `_readable` accepts. Nothing here logs
transcript content or calls core.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import re
import stat
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from wm_agent import claude_paths, history, transcript

if TYPE_CHECKING:
    from wm_agent.channel import Channel
    from wm_agent.external import ExternalTracker
    from wm_agent.session_map import SessionMap

log = logging.getLogger("wm.chat")

CHAT_POLL_SECONDS = 0.25
CHAT_FRAME_MAX_BYTES = 256 * 1024
SEND_TIMEOUT_SECONDS = 5.0
FRAMES_PER_PASS = 8
# The replay is already read and bounded by the tailer's pass budget; this only paces sending it.
REPLAY_FRAMES_PER_PASS = 256
# On a slow uplink the sends block: a whole 4 MiB replay in one pass would hold every other
# attachment's frames that long. A pass always sends at least one frame.
REPLAY_BYTES_PER_PASS = 1024 * 1024
HISTORY_LIMIT = 50
HISTORY_KEYS = ("claude_session_id", "cwd", "title", "last_at")
MAX_VIEWER_CHARS = 128

_SESSION = re.compile(r"[0-9]{1,18}")
_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class _Attachment:
    """One viewer's window onto one session: its tailer and the frames not yet taken."""

    def __init__(self, session: str, viewer: str, cwd: str, claude_session_id: str):
        self.session = session
        self.viewer = viewer
        self.session_id = int(session)
        self.cwd = cwd
        self.claude_session_id = claude_session_id
        self.path: Path | None = None
        self.tailer: transcript.Tailer | None = None
        self.pending: collections.deque[str] = collections.deque()
        self.replaying = False


class ChatService:
    def __init__(self, channel: Channel, session_map: SessionMap, external: ExternalTracker,
                 tailer_factory: Callable[[Callable[[], Path | None], Callable[[Path], bool]],
                                          transcript.Tailer] = transcript.Tailer,
                 scan: Callable[[int], list[dict]] = history.scan) -> None:
        self._channel = channel
        self._map = session_map
        self._external = external
        self._tailer_factory = tailer_factory
        self._scan = scan
        self._lock = threading.Lock()
        self._inbox: collections.deque[tuple] = collections.deque()
        self._attachments: dict[tuple[str, str], _Attachment] = {}
        # Bumped by `on_connect`: work taken from the inbox before a reconnect is dropped.
        self._epoch = 0

    # --- the channel thread -------------------------------------------------------------

    def on_frame(self, frame: dict) -> None:
        """Registered for `chat-attach`, `chat-detach` and `history-list`. Never blocks: a
        well-formed frame is queued for the run loop, anything else dropped."""
        item = _request(frame)
        if item is not None:
            with self._lock:
                self._inbox.append(item)

    def on_connect(self) -> None:
        """A new panel connection: every attachment and every queued request belongs to
        the old one (the relay asks each chat viewer to attach again)."""
        with self._lock:
            self._epoch += 1
            self._inbox.clear()
            self._attachments.clear()

    # --- the run loop -------------------------------------------------------------------

    def run(self, stop: threading.Event, on_progress: Callable[[], None]) -> None:
        while not stop.is_set():
            try:
                self.tick(on_progress)
            except Exception as error:  # noqa: BLE001 - one failed pass must not end it
                log.error("a chat pass raised %s", type(error).__name__)
            on_progress()
            stop.wait(CHAT_POLL_SECONDS)

    def tick(self, on_progress: Callable[[], None] = lambda: None) -> None:
        """One pass: the queued requests, then every attachment. `on_progress` runs after
        each request and each frame sent."""
        with self._lock:
            work = list(self._inbox)
            self._inbox.clear()
            epoch = self._epoch
        for item in work:
            self._handle(item, epoch)
            on_progress()
        with self._lock:
            attached = list(self._attachments.items())
        for key, att in attached:
            try:
                if not self._advance(key, att, on_progress):
                    return
            except Exception as error:  # noqa: BLE001 - one attachment must not stop the rest
                log.warning("chat for session %s dropped: %s", att.session_id,
                            type(error).__name__)
                self._drop(key, att)

    def _handle(self, item: tuple, epoch: int) -> None:
        kind = item[0]
        if kind == "history-list":
            self._history(item[1])
            return
        key = (item[1], item[2])
        if kind == "chat-detach":
            with self._lock:
                self._attachments.pop(key, None)
            return
        _, session, viewer, since, cwd, claude_session_id = item
        att = _Attachment(session, viewer, cwd, claude_session_id)
        try:
            att.path = self._resolve(att)
            if att.path is not None:
                att.tailer = self._tailer_factory(lambda: att.path, _readable)
                att.pending.extend(_frames(session, viewer, att.tailer.replay(since)))
                att.pending.append(_frame(session, viewer, {"main": att.path.stem}, []))
                att.replaying = True
        except Exception as error:  # noqa: BLE001 - a failed attach drops only itself
            log.warning("chat attach for session %s failed: %s", att.session_id,
                        type(error).__name__)
            att.path = None
        with self._lock:
            if self._epoch != epoch:
                return
            if att.path is None:
                self._attachments.pop(key, None)
            else:
                self._attachments[key] = att

    def _advance(self, key: tuple[str, str], att: _Attachment,
                 on_progress: Callable[[], None]) -> bool:
        """Send what is pending, else poll and send: at most FRAMES_PER_PASS frames
        (REPLAY_FRAMES_PER_PASS up to REPLAY_BYTES_PER_PASS while the replay is pending), the
        rest next pass. False when a send was refused."""
        if not att.pending:
            att.replaying = False
            path = self._resolve(att)
            if path is None:
                self._drop(key, att)
                return True
            att.path = path
            att.pending.extend(_frames(att.session, att.viewer,
                                       att.tailer.poll(CHAT_FRAME_MAX_BYTES)))
        sent = 0
        for _ in range(REPLAY_FRAMES_PER_PASS if att.replaying else FRAMES_PER_PASS):
            if not att.pending or (att.replaying and sent >= REPLAY_BYTES_PER_PASS):
                break
            with self._lock:
                if self._attachments.get(key) is not att:
                    return True
            if not self._channel.send_reliable(att.pending[0], SEND_TIMEOUT_SECONDS):
                return False
            sent += len(att.pending.popleft())
            on_progress()
        return True

    def _drop(self, key: tuple[str, str], att: _Attachment) -> None:
        with self._lock:
            if self._attachments.get(key) is att:
                del self._attachments[key]

    def _resolve(self, att: _Attachment) -> Path | None:
        """The session's main transcript: the session map's path, else the external
        tracker's, else the one computed from the cwd and id - the first that exists.
        None, logged, when the result is outside the projects dir or the id is no UUID."""
        if not _UUID.fullmatch(att.claude_session_id):
            log.info("chat attach refused for session %s", att.session_id)
            return None
        entry = self._map.get(att.session_id)
        path = None
        for candidate in (entry.transcript_path if entry is not None else None,
                          self._external.transcript_path(att.session_id)):
            if candidate and os.path.exists(candidate):
                path = candidate
                break
        if path is None:
            path = claude_paths.transcript_for(att.cwd, att.claude_session_id)
        confined = _confined(path)
        if confined is None:
            log.info("chat attach refused for session %s", att.session_id)
        return confined

    def _history(self, viewer: str) -> None:
        try:
            items = [_history_item(item) for item in self._scan(HISTORY_LIMIT)
                     if isinstance(item, dict)][:HISTORY_LIMIT]
        except Exception as error:  # noqa: BLE001 - the panel answers its own timeout
            log.warning("history scan failed: %s", type(error).__name__)
            return
        self._channel.send_reliable(json.dumps({"t": "history", "viewer": viewer,
                                                "items": items}), SEND_TIMEOUT_SECONDS)


def _confined(path: str | Path, suffixes: tuple[str, ...] = (".jsonl",)) -> Path | None:
    """The realpath of `path` when it lies under `<config dir>/projects` and ends in one
    of `suffixes`, else None."""
    root = os.path.realpath(claude_paths.config_dir() / "projects")
    real = os.path.realpath(path)
    if not real.endswith(suffixes) or os.path.commonpath([root, real]) != root:
        return None
    return Path(real)


def _readable(path: Path) -> bool:
    """THE rule for every file a chat tailer opens: confined as above (a transcript or a
    subagent's meta file) and, after realpath, a regular file. A planted symlink out of
    the projects dir, a FIFO or a directory is never read."""
    real = _confined(path, (".jsonl", ".meta.json"))
    if real is None:
        return False
    try:
        return stat.S_ISREG(os.stat(real).st_mode)
    except OSError:
        return False


def _request(frame: dict) -> tuple | None:
    kind = frame.get("t")
    if kind == "history-list":
        viewer = frame.get("viewer")
        return (kind, viewer) if _is_viewer(viewer) else None
    session, viewer = frame.get("session"), frame.get("viewer")
    if not (isinstance(session, str) and _SESSION.fullmatch(session) and _is_viewer(viewer)):
        return None
    if kind == "chat-detach":
        return (kind, session, viewer)
    if kind != "chat-attach":
        return None
    since, cwd, claude_session_id = frame.get("since"), frame.get("cwd"), frame.get(
        "claude_session_id")
    if not (_is_since(since) and isinstance(cwd, str) and isinstance(claude_session_id, str)):
        return None
    return (kind, session, viewer, since, cwd, claude_session_id)


def _is_viewer(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_VIEWER_CHARS


def _is_since(value) -> bool:
    if value is None:
        return True
    return isinstance(value, dict) and all(
        isinstance(k, str) and type(v) is int and v >= 0 for k, v in value.items())


def _frames(session: str, viewer: str, batch: transcript.Batch) -> list[str]:
    """Chat frames per file, each at most CHAT_FRAME_MAX_BYTES of line text (a larger
    entry goes alone)."""
    out = []
    for descriptor, entries in batch:
        chunk: list[transcript.Entry] = []
        size = 0
        for entry in entries:
            n = len(entry.line.encode("utf-8", "surrogatepass"))
            if chunk and size + n > CHAT_FRAME_MAX_BYTES:
                out.append(_frame(session, viewer, descriptor, chunk))
                chunk, size = [], 0
            chunk.append(entry)
            size += n
        if chunk:
            out.append(_frame(session, viewer, descriptor, chunk))
    return out


def _frame(session: str, viewer: str, descriptor: dict,
           entries: list[transcript.Entry]) -> str:
    return json.dumps({"t": "chat", "session": session, "viewer": viewer, "file": descriptor,
                       "entries": [{"start": e.start, "end": e.end, "line": e.line}
                                   for e in entries]})


def _history_item(item: dict) -> dict:
    out = {key: item.get(key) for key in HISTORY_KEYS}
    if isinstance(out["last_at"], datetime):
        out["last_at"] = out["last_at"].isoformat()
    return out
