"""The crash-loop fuse. The agent's launchd job restarts on any non-zero exit, so a
crashing agent cannot raise its way out of a loop: `wm agent` asks `record_start`
for permission before it does anything else and returns 0 when the answer is no.
The watchdog reads `crashloop_path()` and never restarts a job the fuse stopped."""
import json
from pathlib import Path

from wm_agent.paths import state_dir

MAX_STARTS = 5
START_WINDOW_SECONDS = 600
# A commanded-start marker older than this is stale: the start it announced never came.
COMMANDED_TTL_SECONDS = 60


def crashloop_path() -> Path:
    return state_dir() / "agent.crashloop"


def starts_path() -> Path:
    return state_dir() / "agent.starts"


def commanded_path() -> Path:
    return state_dir() / "agent.commanded"


def mark_commanded(now: float) -> None:
    """The watchdog is about to start the agent for an owner command (restart, start,
    update): the next `record_start` is not a crash and is not counted."""
    path = commanded_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(now))


def clear() -> str | None:
    """Remove the tripped-fuse breadcrumb and the start window. Returns the
    breadcrumb's text when it was present."""
    note = None
    try:
        note = crashloop_path().read_text(errors="replace")
        crashloop_path().unlink()
    except OSError:
        pass
    starts_path().unlink(missing_ok=True)
    return note


def _consume_commanded(now: float) -> bool:
    path = commanded_path()
    try:
        marked = float(path.read_text())
    except (OSError, ValueError):
        return False
    path.unlink(missing_ok=True)
    return 0 <= now - marked < COMMANDED_TTL_SECONDS


def record_start(now: float) -> bool:
    """Append this start, prune the window, and answer whether the agent may run.

    A corrupt or missing starts file is no history, not a reason to refuse: the fuse
    stops an agent that is actively crashing and must never be the reason it is down.
    """
    if _consume_commanded(now):
        return True
    path = starts_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        starts = [float(s) for s in json.loads(path.read_text())]
    except (OSError, ValueError, TypeError):
        starts = []
    starts = [s for s in starts if now - s < START_WINDOW_SECONDS]
    starts.append(now)
    path.write_text(json.dumps(starts))
    if len(starts) > MAX_STARTS:
        crashloop_path().write_text(
            f"{len(starts)} starts inside {START_WINDOW_SECONDS}s; "
            f"mooring agent stopped itself. Fix the cause, delete this file, "
            f"then: launchctl kickstart -k gui/$(id -u)/com.murygin.workflow-murygin.agent\n"
        )
        # The window is cleared as the fuse trips, so deleting the breadcrumb is the
        # whole recovery its message promises: left as written, the next start would
        # append one more to a full window and trip again. While the breadcrumb is
        # present it is the memory, and `wm agent` records no starts at all.
        path.write_text(json.dumps([]))
        return False
    return True
