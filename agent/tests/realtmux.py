"""A real tmux server on a lane's own socket, and a fake `claude` to run in it.

`use_real_tmux` runs on the socket `WM_TEST_TMUX_SOCKET` names, so every run (a lane,
a reviewer, a fix agent) brings its own. It refuses to run unless the variable is set
and names a `wm-test-*` socket, because its teardown runs `kill-server` on that socket.
Each test gets a fresh server: tmux keeps the environment it started with, so a
server left over from one test would run the next test's panes with the old PATH.
"""
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from wm_agent import tmux

_REAL_TMUX_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin"


class _OnUndo:
    """Runs `fn` when monkeypatch restores its `armed` attribute at teardown."""

    def __init__(self, fn):
        object.__setattr__(self, "_fn", fn)
        object.__setattr__(self, "armed", False)

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name == "armed" and not value:
            self._fn()


def use_real_tmux(monkeypatch) -> str:
    """Point `tmux` at a fresh real server on `$WM_TEST_TMUX_SOCKET`; the socket name."""
    socket = os.environ.get("WM_TEST_TMUX_SOCKET")
    if not socket:
        pytest.fail("WM_TEST_TMUX_SOCKET is not set: name this lane's own tmux socket")
    if socket in ("wm", "default") or not socket.startswith("wm-test-"):
        pytest.fail(f"refusing tmux socket {socket!r}: only wm-test-* sockets are test sockets")
    real = shutil.which("tmux", path=_REAL_TMUX_PATH)
    if real is None:
        pytest.fail("no real tmux found")
    bin_dir = Path(tempfile.mkdtemp(prefix="wm-realtmux-"))
    (bin_dir / "tmux").symlink_to(real)

    def teardown():
        subprocess.run([real, "-L", socket, "kill-server"], check=False, capture_output=True)
        shutil.rmtree(bin_dir, ignore_errors=True)

    # Registered first, so monkeypatch undoes it last, after PATH is restored.
    monkeypatch.setattr(_OnUndo(teardown), "armed", True)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setattr(tmux, "SOCKET", socket)
    monkeypatch.setenv("WM_TMUX_SOCKET", socket)
    return socket


def fake_bin_on_path(monkeypatch, tmp_path: Path) -> Path:
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    return bin_dir


_FAKE_CLAUDE = '''#!/usr/bin/env python3
import json, os, sys, time
record = {{"argv": sys.argv, "cwd": os.getcwd(), "pid": os.getpid(),
          "env": {{k: os.environ.get(k) for k in ("WM_SESSION_ID", "WM_SPOOL")}}}}
with open({log!r}, "a") as log:
    log.write(json.dumps(record) + "\\n")
code = os.environ.get("WM_FAKE_EXIT")
if code:
    sys.exit(int(code))
time.sleep(float(os.environ.get("WM_FAKE_SLEEP", "60")))
'''


def write_fake_claude(bin_dir: Path, log: Path) -> Path:
    path = bin_dir / "claude"
    path.write_text(_FAKE_CLAUDE.format(log=str(log)))
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def read_log(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]


def wait_for(predicate, timeout=5.0):
    """The first truthy value `predicate` returns; fails after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"condition not met in {timeout} s")
        time.sleep(0.02)
