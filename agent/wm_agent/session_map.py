"""The sessions this agent runs in tmux, keyed by core's session id.

The agent learns each pane pid from its own `new-session`/`respawn-pane`, so an
event's `claude` pid can be matched to a session with no round trip to core.
Every method takes the map's lock; `lock_for` hands out one more lock per
session id, which start/resume and the dead-pane kill hold across their tmux
calls so a kill never lands between a respawn and its bookkeeping.
"""
import dataclasses
import threading
from dataclasses import dataclass
from datetime import datetime

from wm_agent.tmux import PaneInfo


@dataclass(frozen=True)
class Entry:
    session_id: int
    generation: int
    pane_pid: int
    origin: str
    started_at: datetime
    prompted: bool
    saw_hook: bool
    claude_session_id: str | None
    transcript_path: str | None


class SessionMap:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[int, Entry] = {}
        self._session_locks: dict[int, threading.Lock] = {}

    def put(self, entry: Entry) -> None:
        with self._lock:
            self._entries[entry.session_id] = entry

    def get(self, session_id: int) -> Entry | None:
        with self._lock:
            return self._entries.get(session_id)

    def by_pane_pid(self, pid: int) -> Entry | None:
        with self._lock:
            return next((e for e in self._entries.values() if e.pane_pid == pid), None)

    def contains(self, session_id: int) -> bool:
        with self._lock:
            return session_id in self._entries

    def update(self, session_id: int, **fields) -> Entry | None:
        with self._lock:
            entry = self._entries.get(session_id)
            if entry is None:
                return None
            entry = dataclasses.replace(entry, **fields)
            self._entries[session_id] = entry
            return entry

    def remove(self, session_id: int) -> None:
        with self._lock:
            self._entries.pop(session_id, None)

    def entries(self) -> list[Entry]:
        with self._lock:
            return list(self._entries.values())

    def rebuild(self, panes: list[PaneInfo], now: datetime) -> None:
        """The map after an agent restart: one entry per pane tmux still has.
        Origin and ids are unknown until hooks say otherwise, and `saw_hook` is
        True so no startup timeout fires for a session that started long ago."""
        entries = {
            pane.session_id: Entry(session_id=pane.session_id, generation=pane.generation or 0,
                                   pane_pid=pane.pane_pid, origin="unknown", started_at=now,
                                   prompted=False, saw_hook=True, claude_session_id=None,
                                   transcript_path=None)
            for pane in panes
        }
        with self._lock:
            self._entries = entries

    def lock_for(self, session_id: int) -> threading.Lock:
        with self._lock:
            return self._session_locks.setdefault(session_id, threading.Lock())
