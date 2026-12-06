"""The sessions this agent runs in tmux, keyed by core's session id.

The agent learns each pane pid from its own `new-session`/`respawn-pane`, so an
event's agent pid can be matched to a session with no round trip to core.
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
    # The pid of the pane's first process: the bridge, once sessions run through it.
    pane_pid: int | None
    origin: str
    started_at: datetime
    prompted: bool
    # The agent reported the session (its first hook today), so no startup timeout fires.
    identified: bool
    agent_session_id: str | None
    transcript_path: str | None
    # The agent the session runs (`adapters.registry`), as its pane names it; empty for a pane
    # that names none, which no adapter runs.
    agent: str
    # The agent process's pid when it is not the pane pid (the bridge's child), and its start
    # time in epoch seconds as the bridge read it.
    agent_pid: int | None = None
    agent_start: float | None = None


def rebuilt(pane: PaneInfo, now: datetime) -> Entry:
    """The entry of a pane the agent finds running, as `rebuild` makes it."""
    return Entry(session_id=pane.session_id, generation=pane.generation or 0,
                 pane_pid=pane.pane_pid, origin="platform", started_at=now,
                 prompted=pane.prompted,
                 identified=True, agent_session_id=None, transcript_path=None,
                 agent=pane.agent)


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
        """The map after an agent restart: one entry per pane tmux still has. Every
        `cs-<id>` pane on the agent's own socket is a platform session this agent started;
        its ids are unknown, and `identified` is True so no startup timeout fires for a
        session that started long ago."""
        entries = {pane.session_id: rebuilt(pane, now) for pane in panes}
        with self._lock:
            self._entries = entries

    def lock_for(self, session_id: int) -> threading.Lock:
        with self._lock:
            return self._session_locks.setdefault(session_id, threading.Lock())
