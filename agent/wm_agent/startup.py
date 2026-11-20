"""The startup check: a platform or local session whose `claude` has fired no hook
`STARTUP_SECONDS` after its start or resume is waiting at a screen no hook reports,
such as the folder-trust dialog, which draws before the first hook. One
`wm.startup_timeout` per `(session_id, generation)` goes through the spool; core
ignores it when a hook event of that generation already arrived.
"""
import logging
import threading
from datetime import datetime

from wm_agent import hook, spool
from wm_agent.session_map import SessionMap

log = logging.getLogger("wm-agent.startup")

STARTUP_SECONDS = 20

_fired: set[tuple[int, int]] = set()
_fired_lock = threading.Lock()


def check(session_map: SessionMap, now: datetime, seconds: int = STARTUP_SECONDS) -> None:
    for entry in session_map.entries():
        if entry.saw_hook or (now - entry.started_at).total_seconds() < seconds:
            continue
        key = (entry.session_id, entry.generation)
        with _fired_lock:
            if key in _fired:
                continue
            _fired.add(key)
        spool.append(hook.base_record(
            "wm.startup_timeout", claude_pid=entry.pane_pid, claude_pid_start=None, cwd=None,
            claude_session_id=None, wm_session_id=entry.session_id, fields={}, now=now,
            session_id=entry.session_id, generation=entry.generation))
        log.info("startup timeout: session %s generation %s", entry.session_id, entry.generation)
