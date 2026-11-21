"""Which session a spool record belongs to, decided here before it is forwarded.

Three rules, in order:

1. A record the agent wrote itself (`wm.ended`, `wm.startup_timeout`) names its
   `session_id` and `generation`; it keeps them.
2. A record whose `wm_session_id` names a session in the map belongs to it ONLY when
   its `claude_pid` is that session's pane pid. `WM_SESSION_ID` is inherited by every
   process below the pane, so a `claude -p` started from a Bash tool carries it too;
   the pane pid is what tells the session's own `claude` from a nested one.
3. Everything else is an external session, keyed by `(claude_pid, claude_pid_start)`:
   the first record of a key registers it with core, later ones reuse the id. A
   `SessionStart` from a known key (`/clear`, `/resume`, compaction) is forwarded on
   the same row - core re-keys its `claude_session_id` - and never registers another.

A `SessionStart`'s `transcript_path` cannot be trusted alone: a `claude --resume`
run from another folder under the same git root names a file in the new folder's
project dir that does not exist, while it appends to the original one. Later events
carry the real path, so any record whose path differs from the stored one updates it.
"""
import logging

from wm_agent import procs
from wm_agent.external import ExternalTracker, parse_start
from wm_agent.http import CoreClient, CoreUnreachable
from wm_agent.session_map import SessionMap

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
            "claude_session_id": record.get("claude_session_id"),
            "fields": record.get("fields")}


class Attributor:
    def __init__(self, client: CoreClient, session_map: SessionMap, external: ExternalTracker,
                 procs_mod=procs):
        self._client = client
        self._map = session_map
        self._external = external
        self._procs = procs_mod

    def attribute(self, record: dict) -> dict | None:
        """The events-batch item for `record`, or None to skip it. Raises
        `CoreUnreachable` when an external registration cannot reach core."""
        session_id = _int(record.get("session_id"))
        if session_id is not None:
            return _item(record, session_id, _int(record.get("generation")) or 0)
        pid = _int(record.get("claude_pid"))
        if pid is None:
            return None
        platform = self._platform(record, pid)
        if platform is not None:
            return platform
        start = parse_start(record.get("claude_pid_start"))
        if start is None:
            return None
        return self._external_item(record, pid, start)

    def _platform(self, record: dict, pid: int) -> dict | None:
        wm_session_id = _int(record.get("wm_session_id"))
        if wm_session_id is None:
            return None
        entry = self._map.get(wm_session_id)
        if entry is None or entry.pane_pid != pid:
            # A start or resume in flight holds this lock until its entry is put: wait it
            # out before calling the record external. Without one this is a nested claude.
            with self._map.lock_for(wm_session_id):
                entry = self._map.get(wm_session_id)
        if entry is None or entry.pane_pid != pid:
            return None
        updates: dict = {"saw_hook": True}
        path = _transcript(record)
        if record.get("type") == "SessionStart":
            if isinstance(record.get("claude_session_id"), str):
                updates["claude_session_id"] = record["claude_session_id"]
            if path is not None:
                updates["transcript_path"] = path
        elif path is not None and path != entry.transcript_path:
            updates["transcript_path"] = path
        self._map.update(entry.session_id, **updates)
        return _item(record, entry.session_id, entry.generation)

    def _external_item(self, record: dict, pid: int, start) -> dict | None:
        path = _transcript(record)
        session_id = self._external.lookup(pid, start)
        if session_id is not None:
            if path is not None and path != self._external.transcript_path(session_id):
                self._external.set_transcript(session_id, path)
            return _item(record, session_id, 0)
        session_id = self._register(record, pid)
        if session_id is None:
            return None
        self._external.track(session_id, pid, start, path)
        return _item(record, session_id, 0)

    def _register(self, record: dict, pid: int) -> int | None:
        body = {"origin": "external", "cwd": record.get("cwd"), "claude_pid": pid,
                "claude_pid_start": record.get("claude_pid_start"),
                "claude_session_id": record.get("claude_session_id"),
                "transcript_path": _transcript(record)}
        status, answer = self._client.request("POST", SESSIONS, body, retry=False)
        if status in (401, 403) or status >= 500:
            raise CoreUnreachable(f"HTTP {status}")
        session_id = _int(answer.get("session_id"))
        if not 200 <= status < 300 or session_id is None:
            # Core refused this registration as data: retrying the record cannot help.
            log.warning("external registration refused: HTTP %s for %s %s", status,
                        record.get("event_id"), record.get("type"))
            return None
        return session_id
