"""External sessions: a `claude` this agent did not start, known to core by
`(claude pid, pid start time)`.

A pid alone is not an identity (macOS reuses pids), so every tracked session keeps
the start time core registered it with, and "gone" means the pid is dead OR now
belongs to a process that started at another time. A gone session is reported by
spooling `wm.ended {pid_gone: true}` on the generation core registered or listed the
row with, which reaches core through the forwarder like
every other event, so its order against the session's hooks is the spool's order.
"""
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import hook, procs, spool
from wm_agent.http import CoreClient, CoreUnreachable

log = logging.getLogger("wm-agent.external")

POLL_SECONDS = 3.0
EXTERNAL_SESSIONS = "/api/machine/external-sessions"


class ExternalTracker:
    def __init__(self, client: CoreClient, procs_mod=procs, spool_dir: Path | None = None):
        self._client = client
        self._procs = procs_mod
        self._spool = spool_dir
        self._lock = threading.Lock()
        # (pid, start) -> (session id, generation): the generation core gave the row, so a
        # hand-started process core already moved on from reports only on its own generation.
        self._sessions: dict[tuple[int, datetime], tuple[int, int]] = {}
        self._transcripts: dict[int, str] = {}
        # (pid, start, generation) already reported ended by this process: core keeps listing a
        # row until its `wm.ended` arrives, and a re-check before that must not spool a second
        # one. A row core put back at a newer generation (a Continue in panel that did not take)
        # is a new key, so its dead pid is reported again on that generation.
        self._ended: set[tuple[int, datetime, int]] = set()

    def lookup(self, pid: int, start: datetime) -> tuple[int, int] | None:
        with self._lock:
            return self._sessions.get((pid, start))

    def track(self, session_id: int, generation: int, pid: int, start: datetime,
              transcript_path: str | None) -> None:
        with self._lock:
            self._sessions[(pid, start)] = (session_id, generation)
            if transcript_path is not None:
                self._transcripts[session_id] = transcript_path

    def set_transcript(self, session_id: int, path: str) -> None:
        with self._lock:
            self._transcripts[session_id] = path

    def transcript_path(self, session_id: int) -> str | None:
        with self._lock:
            return self._transcripts.get(session_id)

    def recheck_on_connect(self) -> None:
        """Core's non-ended external rows of this machine: alive ones are tracked,
        gone ones reported ended. Raises `CoreUnreachable` when the list cannot be read,
        so the caller keeps the re-check pending."""
        status, body = self._client.request("GET", EXTERNAL_SESSIONS, retry=False)
        if not 200 <= status < 300:
            raise CoreUnreachable(f"HTTP {status}")
        rows = body.get("sessions")
        for row in rows if isinstance(rows, list) else []:
            key = _row_key(row)
            if key is None:
                log.warning("external row ignored: malformed")
                continue
            session_id, generation, pid, start = key
            if self._procs.is_alive(pid, start):
                self.track(session_id, generation, pid, start, None)
            else:
                self._end(session_id, generation, pid, start)

    def poll(self) -> None:
        """Report every tracked session whose pid is gone."""
        with self._lock:
            tracked = list(self._sessions.items())
        for (pid, start), (session_id, generation) in tracked:
            if not self._procs.is_alive(pid, start):
                self._end(session_id, generation, pid, start)

    def run(self, stop: threading.Event, on_progress: Callable[[], None] | None = None) -> None:
        while not stop.is_set():
            try:
                self.poll()
            except Exception as error:  # noqa: BLE001 - the thread must outlive any one pass
                log.warning("external poll failed: %s", type(error).__name__)
            if on_progress is not None:
                on_progress()
            stop.wait(POLL_SECONDS)

    def _end(self, session_id: int, generation: int, pid: int, start: datetime) -> None:
        with self._lock:
            self._sessions.pop((pid, start), None)
            if (pid, start, generation) in self._ended:
                return
            self._ended.add((pid, start, generation))
        record = hook.base_record("wm.ended", agent_pid=pid, agent_pid_start=start, cwd=None,
                                  agent_session_id=None, wm_session_id=None,
                                  fields={"pid_gone": True}, now=datetime.now(UTC),
                                  session_id=session_id, generation=generation)
        spool.append(record, self._spool)
        for kind in spool.MARKER_KINDS:
            spool.clear_marker(pid, kind, None, self._spool)
        log.info("external session %s ended: pid gone", session_id)


def _row_key(row: object) -> tuple[int, int, int, datetime] | None:
    if not isinstance(row, dict):
        return None
    session_id, generation = row.get("session_id"), row.get("generation")
    pid, start = row.get("agent_pid"), row.get("agent_pid_start")
    if not (_is_int(session_id) and _is_int(generation) and _is_int(pid)
            and isinstance(start, str)):
        return None
    moment = parse_start(start)
    return None if moment is None else (session_id, generation, pid, moment)


def parse_start(value: object) -> datetime | None:
    """A pid start time as an aware UTC datetime, or None when it is not one."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(UTC)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
