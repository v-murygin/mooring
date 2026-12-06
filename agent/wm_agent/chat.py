"""The chat window onto a session, and the machine's past conversations.

`on_frame` runs on the channel thread and only queues (an attach gets its buffer of published
updates and the runtime's `snapshot` there, in one step); `publish` and `publish_replay` run on
the runtime's thread and only take the lock; `run`'s loop reads the history and sends frames.
An attachment owns one history reader (`chat_frames.HistoryReader`), made by its session's
agent's kind (`adapters.registry`): the agent the `chat-attach` names, else the session map's,
else Claude's, whose sessions alone are watched through hooks. Claude's reads the transcript
(`chat_claude`), Codex's the thread (`codex_history`), an ACP agent's the adapter's items or a
one-shot `session/load` (`acp_history`), so a replay gives the ids the runtime's live items
have. An attach for an agent the registry does not know is answered as one it cannot
serve.

An attach replays the history as chat items, ending with a frame that carries `replay_done`.
After that, each pass asks the reader for what it still owes; unless it holds them back (it
owes older items first), the updates the runtime published follow, and while the session is
live (`live(session)`) the runtime's `snapshot` of the open requests and facts, as they stood
when the buffer began, goes out before them, once. `facts` ride a frame when they differ from
the last sent by either source: only the keys that changed, null for a cleared one. A history
read the runtime answers (`publish_replay`) replaces what was published before it, which it
holds: the buffer and the snapshot start again from it.

Up frames go through `Channel.send_reliable`: a refused frame stays pending and is sent first next
pass. A frame holds at most CHAT_FRAME_MAX_BYTES; a larger item goes alone. A pass sends at most
FRAMES_PER_PASS frames per attachment, with progress after each; while an attach's replay is
pending, REPLAY_FRAMES_PER_PASS frames up to REPLAY_BYTES_PER_PASS, so the first draw arrives at
once and one replay holds the other attachments for at most that many bytes.

The history list runs on a thread of its own, one at a time, since Codex's threads take a
one-shot app-server per home; a viewer's request while its last is not answered is dropped. Items and facts go only to the viewer: nothing here logs them,
stores them or calls core.
"""
from __future__ import annotations

import collections
import json
import logging
import re
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from wm_agent import history, transcript
from wm_agent.adapters import registry
from wm_agent.argv import Refused
from wm_agent.chat_frames import (
    GONE,
    HOLD,
    REFUSED,
    Attachment,
    History,
    ReaderDeps,
    changed,
    frame,
    pack,
)
from wm_agent.chat_items import FACT_KEYS

if TYPE_CHECKING:
    from wm_agent.channel import Channel
    from wm_agent.external import ExternalTracker
    from wm_agent.session_map import SessionMap

log = logging.getLogger("wm.chat")

CHAT_POLL_SECONDS = 0.25
SEND_TIMEOUT_SECONDS = 5.0
FRAMES_PER_PASS = 8
# The replay is already read and bounded by the reader's budget; this only paces sending it.
REPLAY_FRAMES_PER_PASS = 256
# On a slow uplink the sends block: a whole 4 MiB replay in one pass would hold every other
# attachment's frames that long. A pass always sends at least one frame.
REPLAY_BYTES_PER_PASS = 1024 * 1024
# Published updates an attachment holds unsent; past that they are dropped, but for the latest
# `request_id` patch of each item, and the reader, read from where it stands, brings them
# instead.
PUBLISHED_MAX_UPDATES = 4096
HISTORY_LIMIT = 50
HISTORY_KEYS = ("agent", "agent_session_id", "cwd", "title", "last_at", "account")
MAX_VIEWER_CHARS = 128

_SESSION = re.compile(r"[0-9]{1,18}")


def _no_read(agent: str, account: int | None, conversation: str, after: int,
             folder: str) -> History:
    return History(reason="no reader")


class ChatService:
    def __init__(self, channel: Channel, session_map: SessionMap, external: ExternalTracker,
                 *, live: Callable[[int], bool] = lambda _: False,
                 snapshot: Callable[[int], tuple[list[dict], dict]] = lambda _: ([], {}),
                 tailer_factory: Callable[[Callable[[], Path | None], Callable[[Path], bool]],
                                          transcript.Tailer] = transcript.Tailer,
                 scan: Callable[[int], list[dict]] = history.scan,
                 kinds: Callable[[object], registry.AgentKind] = registry.kind,
                 ask_history: Callable[[int, str, int], None] = lambda *_: None,
                 read_history: Callable[[str, int | None, str, int, str], History] = _no_read
                 ) -> None:
        """`ask_history` and `read_history` are the readers' (`chat_frames.ReaderDeps`): the
        runtime's `history_for`, and the read of a conversation no process runs."""
        self._channel = channel
        self._map = session_map
        self._snapshot = snapshot
        self._scan = scan
        self._kinds = kinds
        self._deps = ReaderDeps(session_map=session_map, external=external, live=live,
                                tailer_factory=tailer_factory, ask_history=ask_history,
                                read_history=read_history)
        self._lock = threading.Lock()
        self._history_lock = threading.Lock()
        # Viewers with a history list asked and not answered yet: one each, duplicates dropped.
        self._history_pending: set[str] = set()
        self._inbox: collections.deque[tuple] = collections.deque()
        self._attachments: dict[tuple[str, str], Attachment] = {}
        # Attachments still in the inbox: what the runtime publishes meanwhile waits in them.
        self._arriving: list[Attachment] = []
        # Bumped by `on_connect`: work taken from the inbox before a reconnect is dropped.
        self._epoch = 0

    # --- the channel thread -------------------------------------------------------------

    def on_frame(self, frame: dict) -> None:
        """Registered for `chat-attach`, `chat-detach` and `history-list`. Never blocks: a
        well-formed frame is queued for the run loop, anything else dropped."""
        item = _request(frame)
        if item is None:
            return
        if item[0] == "chat-attach":
            item = (item[0], item[1], item[2], Attachment(*item[1:]))
        with self._lock:
            self._inbox.append(item)
            if item[0] == "chat-attach":
                # Taken with the buffer's start, so it holds only what was published before
                # it: a later request reaches the buffer after the item it patches.
                item[3].snapshot = self._snapshot(item[3].session_id)
                self._arriving.append(item[3])

    def on_connect(self) -> None:
        """A new panel connection: every attachment and every queued request belongs to
        the old one (the relay asks each chat viewer to attach again)."""
        with self._lock:
            self._epoch += 1
            self._inbox.clear()
            self._attachments.clear()
            self._arriving.clear()

    # --- the runtime's thread -----------------------------------------------------------

    def publish(self, session_id: int, updates: list[dict], facts: dict | None) -> None:
        """The runtime's live updates and facts of a session it runs, for every viewer
        attached to it; dropped when none is. Takes the lock only and never blocks. Past
        PUBLISHED_MAX_UPDATES held, only the latest `request_id` patch of each item stays: the
        transcript brings the rest again, but not the requests."""
        with self._lock:
            for att in [*self._attachments.values(), *self._arriving]:
                if att.session_id != session_id or att.refused:
                    continue
                if len(att.published) + len(updates) > PUBLISHED_MAX_UPDATES:
                    att.published = _request_patches(att.published + updates)
                    att.overflow = True
                else:
                    att.published.extend(updates)
                if facts:
                    att.published_facts.update(
                        (key, value) for key, value in facts.items() if key in FACT_KEYS)

    def publish_replay(self, session_id: int, ack: str, items: list[dict] | None,
                       facts: dict | None, turns: int | None,
                       stream: str | None = None) -> None:
        """The answer to a history read a reader asked the runtime for (`ack`), `items` None
        when it failed; `turns` its position in `stream` (`chat_frames.History`). It holds
        what was published before it, so that attachment's buffer and snapshot start again
        from here. Takes the lock only and never blocks."""
        answer = History(items=items, facts=facts or {}, turns=turns, stream=stream) \
            if items is not None else History(reason="not answered")
        snapshot = self._snapshot(session_id)
        with self._lock:
            for att in self._attachments.values():
                if att.session_id != session_id or att.reader is None \
                        or not att.reader.delivered(ack, answer):
                    continue
                if items is not None:
                    att.published, att.published_facts, att.overflow = [], {}, False
                    att.snapshot, att.snapshotted = snapshot, False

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
            self._history_soon(item[1])
            return
        key = (item[1], item[2])
        if kind == "chat-detach":
            with self._lock:
                self._attachments.pop(key, None)
            return
        att = item[3]
        if att.agent is None:
            entry = self._map.get(att.session_id)
            att.agent = entry.agent if entry is not None else registry.HOOKED_AGENT
        try:
            att.reader = self._kinds(att.agent).history(self._deps)
        except Refused:
            att.reader = None
        # Published to since its frame came, so what the runtime publishes meanwhile waits.
        with self._lock:
            if att in self._arriving:
                self._arriving.remove(att)
            if self._epoch != epoch:
                return
            self._attachments[key] = att
        if att.reader is None:
            self._refuse(att)
            att.pending.append(frame(att, [], replay_done=True))
            return
        if not att.reader.attach(att):
            self._refuse(att)

    def _refuse(self, att: Attachment) -> None:
        """Marks an attachment it cannot serve: it sends what is pending, then leaves."""
        with self._lock:
            att.refused = True
            att.published = []
            att.published_facts = {}

    def _advance(self, key: tuple[str, str], att: Attachment,
                 on_progress: Callable[[], None]) -> bool:
        """Send what is pending, else fill and send: at most FRAMES_PER_PASS frames
        (REPLAY_FRAMES_PER_PASS up to REPLAY_BYTES_PER_PASS while the replay is pending), the
        rest next pass. False when a send was refused."""
        if not att.pending:
            att.replaying = False
            if att.refused or not self._fill(att):
                self._drop(key, att)
                return True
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

    def _fill(self, att: Attachment) -> bool:
        """Queues what the reader still owes, then, unless it holds them back, the published
        updates, after the snapshot once the session is live. False when the history can no
        longer be read."""
        with self._lock:
            overflow, att.overflow = att.overflow, False
        state = att.reader.fill(att, overflow)
        if state == GONE:
            return False
        if state == REFUSED:
            self._refuse(att)
            return True
        if state == HOLD:
            return True
        if att.live and not att.snapshotted:
            att.snapshotted = True
            updates, facts = att.snapshot
            att.pending.extend(pack(att, [(updates, None, 0)], None,
                                    changed(att.sent_facts, facts)))
        with self._lock:
            published, att.published = att.published, []
            facts, att.published_facts = att.published_facts, {}
        att.pending.extend(pack(att, [(published, None, 0)], None,
                                changed(att.sent_facts, facts)))
        return True

    def _drop(self, key: tuple[str, str], att: Attachment) -> None:
        with self._lock:
            if self._attachments.get(key) is att:
                del self._attachments[key]

    def _history_soon(self, viewer: str) -> None:
        with self._lock:
            if viewer in self._history_pending:
                return
            self._history_pending.add(viewer)
        threading.Thread(target=self._history, args=(viewer,), name="chat-history",
                         daemon=True).start()

    def _history(self, viewer: str) -> None:
        """The history list's answer; one list at a time."""
        with self._history_lock:
            try:
                items = [_history_item(item) for item in self._scan(HISTORY_LIMIT)
                         if isinstance(item, dict)][:HISTORY_LIMIT]
            except Exception as error:  # noqa: BLE001 - the panel answers its own timeout
                log.warning("history scan failed: %s", type(error).__name__)
                return
            finally:
                with self._lock:
                    self._history_pending.discard(viewer)
            self._channel.send_reliable(json.dumps({"t": "history", "viewer": viewer,
                                                    "items": items}), SEND_TIMEOUT_SECONDS)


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
    since, cwd, agent_session_id = frame.get("since"), frame.get("cwd"), frame.get(
        "agent_session_id")
    agent, account = frame.get("agent"), frame.get("account")
    if not (_is_since(since) and isinstance(cwd, str)
            and (agent_session_id is None or isinstance(agent_session_id, str))
            and (agent is None or isinstance(agent, str) and registry.AGENT_RX.fullmatch(agent))
            and (account is None or type(account) is int and account >= 1)):
        return None
    return (kind, session, viewer, since, cwd, agent_session_id, agent, account)


def _is_viewer(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_VIEWER_CHARS


def _is_since(value) -> bool:
    if value is None:
        return True
    return isinstance(value, dict) and all(
        isinstance(k, str) and type(v) is int and v >= 0 for k, v in value.items())


def _request_patches(updates: list[dict]) -> list[dict]:
    """The latest `request_id` patch of each item in `updates`, in the order last set."""
    kept: dict[str, dict] = {}
    for update in updates:
        if "request_id" in update:
            kept.pop(update["id"], None)
            kept[update["id"]] = {"op": "completed", "id": update["id"],
                                  "request_id": update["request_id"]}
    return list(kept.values())


def _history_item(item: dict) -> dict:
    out = {key: item.get(key) for key in HISTORY_KEYS}
    if isinstance(out["last_at"], datetime):
        out["last_at"] = out["last_at"].isoformat()
    return out
