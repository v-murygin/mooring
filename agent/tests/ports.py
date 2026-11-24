"""Ports for the integration tests: handed out by the OS, so parallel runs never share one, and
the checks that a server answering on one is the process a fixture started."""

import re
import socket
import subprocess
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

_handed_out: set[int] = set()


def free_port() -> int:
    """A port nothing listens on, never the same twice in one process. Pick it just before the
    process that binds it starts: until then another run may be handed it too."""
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port not in _handed_out:
            _handed_out.add(port)
            return port


def _logged(log: Path, pattern: str) -> re.Match | None:
    try:
        return re.search(pattern, log.read_text(errors="replace"), re.MULTILINE)
    except FileNotFoundError:
        return None


def logged_port(proc: subprocess.Popen, log: Path, pattern: str, what: str,
                seconds: float = 20) -> int:
    """The port `pattern`'s first group names in the process's own `log`, once it is there:
    a process started on port 0 says where it bound."""
    deadline = time.monotonic() + seconds
    while True:
        found = _logged(log, pattern)
        if found is not None:
            return int(found[1])
        if proc.poll() is not None:
            raise RuntimeError(f"{what} exited during boot; see {log}")
        if time.monotonic() > deadline:
            raise RuntimeError(f"{what} logged no port in {seconds:g} s; see {log}")
        time.sleep(0.1)


def wait_serving(proc: subprocess.Popen, log: Path, url: str, what: str, *,
                 says: tuple[str, ...] = (), ready: Callable[[], bool] | None = None,
                 seconds: float = 20) -> None:
    """Returns once `url` answers 200 while `proc` is alive, its `log` matches every pattern in
    `says` and `ready()` holds. A 200 alone may come from another run's server on the port, while
    this process failed to bind it and exits; its own log line says the port is its."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                answered = response.status == 200
        except OSError:
            answered = False
        if proc.poll() is not None:
            raise RuntimeError(f"{what} exited during boot; see {log}")
        if (answered and all(_logged(log, line) for line in says)
                and (ready is None or ready())):
            return
        if time.monotonic() > deadline:
            raise RuntimeError(f"{what} did not come up in {seconds:g} s; see {log}")
        time.sleep(0.1)


# Core's one line once its API socket is bound (`wm_core.main`); the group is the port.
CORE_STARTED = r"wm-core starting: api on 127\.0\.0\.1:(\d+) "


def uvicorn_says(port: int) -> str:
    """The line uvicorn logs once it listens on `port` on every interface."""
    return rf"Uvicorn running on http://0\.0\.0\.0:{port}\b"
