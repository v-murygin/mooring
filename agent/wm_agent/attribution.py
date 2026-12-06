"""Which session a spool record belongs to, decided here before it is forwarded.

1. A record the agent wrote itself (`wm.ended`, `wm.startup_timeout`) keeps its ids.
2. A `wm_session_id` in the map counts ONLY when `agent_pid` is that session's pane pid or
   agent pid, or a direct child of the agent pid (a `claude` under a forking `cswap run`):
   `WM_SESSION_ID` is inherited by a nested `claude -p` too, which is the agent's grandchild
   or deeper and in its process group, so neither the group nor the env is proof.
3. Everything else is external, keyed by `(agent_pid, agent_pid_start)`; a `SessionStart` from
   a known key (`/clear`, `/resume`, compaction) stays on the same row. Its items carry the
   generation core's registration answered: a run core attached to a handed-off row is that
   row's next generation, and `on_attached` hears of it once.

A `claude --resume` from another folder under the same git root names a transcript that does not
exist in its `SessionStart`; later events carry the real path, so a differing path updates it.
"""
import logging
from collections.abc import Callable

from wm_agent import procs
from wm_agent.external import ExternalTracker, parse_start
from wm_agent.http import CoreClient, CoreUnreachable
from wm_agent.session_map import Entry, SessionMap

log = logging.getLogger("wm-agent.attribution")

SESSIONS = "/api/machine/sessions"


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _transcript(record: dict) -> str | None:
    fields = record.get("fields")
    path = fields.get("transcript_path") if isinstance(fields, dict) else None
    return path if isinstance(path, str) else None


def _item(record: dict, session_id: int, generation: int) -> dict:
    return {"event_id": record.get("event_id"), "session_id": session_id,
            "generation": generation, "type": record.get("type"), "at": record.get("at"),
            "agent_session_id": record.get("agent_session_id"),
            "fields": record.get("fields")}


class Attributor:
    def __init__(self, client: CoreClient, session_map: SessionMap, external: ExternalTracker,
                 procs_mod=procs, *, on_attached: Callable[[int], None] = lambda _: None):
        self._client = client
        self._map = session_map
        self._external = external
        self._procs = procs_mod
        self._on_attached = on_attached

    def attribute(self, record: dict) -> dict | None:
        """The events-batch item for `record`, or None to skip it. Raises
        `CoreUnreachable` when an external registration cannot reach core."""
        session_id = _int(record.get("session_id"))
        if session_id is not None:
            return _item(record, session_id, _int(record.get("generation")) or 0)
        pid = _int(record.get("agent_pid"))
        if pid is None:
            return None
        platform = self._platform(record, pid)
        if platform is not None:
            return platform
        start = parse_start(record.get("agent_pid_start"))
        if start is None:
            return None
        return self._external_item(record, pid, start)

    def _runs(self, entry: Entry | None, pid: int) -> bool:
        """`pid` is the session's pane, its agent or the agent's direct child: under a forking
        `cswap run` the bridge's child is cswap and claude is its child."""
        if entry is None:
            return False
        if pid in (entry.pane_pid, entry.agent_pid):
            return True
        return entry.agent_pid is not None and self._procs.parent(pid) == entry.agent_pid

    def _platform(self, record: dict, pid: int) -> dict | None:
        wm_session_id = _int(record.get("wm_session_id"))
        if wm_session_id is None:
            return None
        entry = self._map.get(wm_session_id)
        if not self._runs(entry, pid):
            # A start or resume in flight holds this lock until its entry is put: wait it
            # out before calling the record external. Without one this is a nested claude.
            with self._map.lock_for(wm_session_id):
                entry = self._map.get(wm_session_id)
        if not self._runs(entry, pid):
            return None
        updates: dict = {"identified": True}
        path = _transcript(record)
        if record.get("type") == "SessionStart":
            if isinstance(record.get("agent_session_id"), str):
                updates["agent_session_id"] = record["agent_session_id"]
            if path is not None:
                updates["transcript_path"] = path
        elif path is not None and path != entry.transcript_path:
            updates["transcript_path"] = path
        self._map.update(entry.session_id, **updates)
        return _item(record, entry.session_id, entry.generation)

    def _external_item(self, record: dict, pid: int, start) -> dict | None:
        path = _transcript(record)
        known = self._external.lookup(pid, start)
        if known is not None:
            session_id, generation = known
            if path is not None and path != self._external.transcript_path(session_id):
                self._external.set_transcript(session_id, path)
            return _item(record, session_id, generation)
        registered = self._register(record, pid)
        if registered is None:
            return None
        session_id, generation, attached = registered
        self._external.track(session_id, generation, pid, start, path)
        if attached:
            try:
                self._on_attached(session_id)
            except Exception as error:  # noqa: BLE001 - the record is forwarded regardless
                log.warning("on_attached failed for %s: %s", session_id, type(error).__name__)
        return _item(record, session_id, generation)

    def _register(self, record: dict, pid: int) -> tuple[int, int, bool] | None:
        body = {"origin": "external", "cwd": record.get("cwd"), "agent_pid": pid,
                "agent_pid_start": record.get("agent_pid_start"),
                "agent_session_id": record.get("agent_session_id"),
                "transcript_path": _transcript(record)}
        status, answer = self._client.request("POST", SESSIONS, body, retry=False)
        if status in (401, 403) or status >= 500:
            raise CoreUnreachable(f"HTTP {status}")
        session_id = _int(answer.get("session_id"))
        generation = _int(answer.get("generation"))
        # Either way retrying the record cannot help.
        if not 200 <= status < 300:
            log.warning("external registration refused: HTTP %s for %s %s", status,
                        record.get("event_id"), record.get("type"))
            return None
        if session_id is None or generation is None:
            log.warning("external registration answer malformed: HTTP %s for %s %s", status,
                        record.get("event_id"), record.get("type"))
            return None
        return session_id, generation, answer.get("attached") is True
