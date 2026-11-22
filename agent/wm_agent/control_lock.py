"""`control.lock`: one owner action at a time across `wm ctl`, `wm tools run`, `wm install`
and the watchdog's command claim. A `flock` on the file, so it frees itself when its holder
dies; the holder writes `{"action", "pid", "since"}` into it for whoever finds it held."""
import fcntl
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from wm_agent import paths, statefile

# Held, but the holder has not finished writing its name yet.
_UNNAMED = {"action": None, "pid": None, "since": None}
# The watchdog holds the lock across its claim call to core (up to its 10 s timeout) AND the
# command it claimed (an Update may take 900 s). A local action waits out the claim call
# instead of answering busy; the wait is deliberately not meant to cover a claimed command.
WATCHDOG = "watchdog"
CLAIM_WAIT_SECONDS = 12.0
_RETRY_SECONDS = 0.1


class Busy(Exception):
    def __init__(self, holder: dict | None):
        super().__init__(f"control lock held by {holder}")
        self.holder = holder


def _read(fd: int) -> dict | None:
    os.lseek(fd, 0, os.SEEK_SET)
    text = os.read(fd, 4096)
    if not text.strip():
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return dict(_UNNAMED)
    return data if isinstance(data, dict) else dict(_UNNAMED)


def _take(fd: int, wait: float, mono) -> None:
    """flock the fd; while the watchdog (or a holder not named yet) holds it, try again for up
    to `wait` seconds. Raises Busy."""
    deadline = mono() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            found = _read(fd) or dict(_UNNAMED)
        if found.get("action") not in (WATCHDOG, None) or mono() >= deadline:
            raise Busy(found)
        time.sleep(_RETRY_SECONDS)


@contextmanager
def hold(action: str, *, path: Path | None = None, now=time.time, wait: float = 0.0,
         mono=time.monotonic) -> Iterator[int]:
    """Hold the lock for the block; raises Busy when someone else holds it, after waiting up to
    `wait` seconds while that is the watchdog's claim."""
    path = path or paths.control_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        _take(fd, wait, mono)
        os.ftruncate(fd, 0)
        os.pwrite(fd, json.dumps({"action": action, "pid": os.getpid(),
                                  "since": statefile.utc(now())}).encode(), 0)
        try:
            yield fd
        finally:
            os.ftruncate(fd, 0)
    finally:
        os.close(fd)


def holder(path: Path | None = None) -> dict | None:
    """Who holds the lock, or None when it is free. Reads without taking it: a probe lock is
    tried only over a name left by a holder that died without clearing it."""
    path = path or paths.control_lock_path()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        found = _read(fd)
        if found is None:
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return found
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)
