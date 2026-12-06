"""Process identity: which process is the `claude` a hook runs under, and is a
recorded `(pid, start time)` still that same process.

A pid alone is not an identity - macOS reuses pids - so every record carries the
pid's start time beside it, and `is_alive` compares both.
"""
import os
from datetime import UTC, datetime

import psutil

_INTERPRETERS = ("node", "sh", "bash", "zsh")
# How far apart two readings of one process's start time may be.
_START_SLACK_SECONDS = 1.0


def _is_interpreter(name: str) -> bool:
    # A framework build of Python on macOS runs as `.../Python.app/Contents/MacOS/Python`,
    # so the python prefix is compared without case.
    return name in _INTERPRETERS or name.lower().startswith("python")


def is_claude(proc: psutil.Process) -> bool:
    """True when `proc` runs `claude`: its own argv[0] is named `claude`, or an
    interpreter runs a script named `claude` (an npm install runs as `node .../claude`)."""
    try:
        argv = proc.cmdline()
    except (psutil.Error, OSError):
        return False
    if not argv:
        return False
    first = os.path.basename(argv[0])
    if first == "claude":
        return True
    return len(argv) > 1 and _is_interpreter(first) and os.path.basename(argv[1]) == "claude"


def runs_claude(pid: int) -> bool:
    """True when `pid` exists and `is_claude`."""
    try:
        return is_claude(psutil.Process(pid))
    except (psutil.Error, OSError):
        return False


def claude_ancestor(start_pid: int | None = None, max_depth: int = 16) -> int | None:
    """The pid of the first `claude` process from `start_pid` (default: this
    process's parent) upward, or None when there is none within `max_depth` levels."""
    pid = os.getppid() if start_pid is None else start_pid
    for _ in range(max_depth):
        if pid <= 0:
            return None
        try:
            proc = psutil.Process(pid)
            if is_claude(proc):
                return pid
            pid = proc.ppid()
        except (psutil.Error, OSError):
            return None
    return None


def parent(pid: int) -> int | None:
    """The parent pid of `pid`; None when it does not exist or cannot be read."""
    try:
        return psutil.Process(pid).ppid()
    except (psutil.Error, OSError):
        return None


def start_time(pid: int) -> datetime | None:
    """When `pid` started, UTC; None when it does not exist or cannot be read."""
    try:
        return datetime.fromtimestamp(psutil.Process(pid).create_time(), UTC)
    except (psutil.Error, OSError):
        return None


def boot_time() -> datetime:
    return datetime.fromtimestamp(psutil.boot_time(), UTC)


def is_alive(pid: int, start: datetime) -> bool:
    """True when `pid` exists, is not a zombie, and started within a second of `start`
    (a reused pid started later)."""
    try:
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return False
        created = proc.create_time()
    except (psutil.Error, OSError):
        return False
    return abs(created - start.timestamp()) <= _START_SLACK_SECONDS
