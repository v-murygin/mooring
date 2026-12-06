"""The startup check: a platform session whose Claude has not answered the runtime's
`initialize` (`Entry.identified`) `STARTUP_SECONDS` after its start or resume did not start,
most often because it is not signed in. One `wm.startup_timeout` per `(session_id,
generation)` goes through the spool, and none once the session is identified: core would add
the startup marker again.
"""
import logging
import threading
from datetime import datetime

from wm_agent import hook, spool
from wm_agent.session_map import SessionMap

log = logging.getLogger("wm-agent.startup")

STARTUP_SECONDS = 30

_fired: set[tuple[int, int]] = set()
_fired_lock = threading.Lock()


def check(session_map: SessionMap, now: datetime, seconds: int = STARTUP_SECONDS) -> None:
    for entry in session_map.entries():
        if entry.identified or (now - entry.started_at).total_seconds() < seconds:
            continue
        key = (entry.session_id, entry.generation)
        with _fired_lock:
            if key in _fired:
                continue
            _fired.add(key)
        spool.append(hook.base_record(
            "wm.startup_timeout", agent_pid=entry.pane_pid, agent_pid_start=None, cwd=None,
            agent_session_id=None, wm_session_id=entry.session_id, fields={}, now=now,
            session_id=entry.session_id, generation=entry.generation))
        log.info("startup timeout: session %s generation %s", entry.session_id, entry.generation)
