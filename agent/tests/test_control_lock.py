import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from wm_agent import control_lock, paths

AGENT_DIR = Path(__file__).resolve().parent.parent
NOW = 1_795_323_672.0


def test_hold_writes_the_holder_and_releases():
    with control_lock.hold("restart", now=lambda: NOW):
        written = json.loads(paths.control_lock_path().read_text())
        assert written == {"action": "restart", "pid": os.getpid(),
                           "since": "2026-11-22T05:01:12Z"}
        assert control_lock.holder() == written
    assert control_lock.holder() is None
    with control_lock.hold("stop"):
        assert control_lock.holder()["action"] == "stop"


def test_second_hold_raises_busy_with_the_holder(tmp_path):
    path = tmp_path / "control.lock"
    with control_lock.hold("tools run", path=path, now=lambda: NOW):
        with pytest.raises(control_lock.Busy) as raised, control_lock.hold("restart", path=path):
            pytest.fail("a second holder got in")
        assert raised.value.holder == {"action": "tools run", "pid": os.getpid(),
                                       "since": "2026-11-22T05:01:12Z"}
        assert control_lock.holder(path)["action"] == "tools run"
    with control_lock.hold("restart", path=path):
        pass


def test_holder_is_none_when_free(tmp_path):
    path = tmp_path / "control.lock"
    assert control_lock.holder(path) is None
    assert not path.exists()
    path.write_text(json.dumps({"action": "restart", "pid": 1, "since": "x"}))
    assert control_lock.holder(path) is None


def test_lock_freed_when_the_holding_process_dies(tmp_path):
    path = tmp_path / "control.lock"
    script = ("import sys, time\n"
              "from pathlib import Path\n"
              "from wm_agent import control_lock\n"
              "with control_lock.hold('install', path=Path(sys.argv[1])):\n"
              "    print('held', flush=True)\n"
              "    time.sleep(60)\n")
    child = subprocess.Popen([sys.executable, "-c", script, str(path)], cwd=AGENT_DIR,
                             stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline() == "held\n"
        found = control_lock.holder(path)
        assert found == {"action": "install", "pid": child.pid, "since": found["since"]}
        with pytest.raises(control_lock.Busy), control_lock.hold("restart", path=path):
            pass
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=10)
    finally:
        child.kill()
        child.wait()
        child.stdout.close()
    assert control_lock.holder(path) is None
    with control_lock.hold("restart", path=path):
        assert control_lock.holder(path)["pid"] == os.getpid()


def test_lock_fd_is_not_inheritable(tmp_path):
    path = tmp_path / "control.lock"
    with control_lock.hold("tools run", path=path) as fd:
        assert os.get_inheritable(fd) is False
    script = ("import subprocess, sys, time\n"
              "from pathlib import Path\n"
              "from wm_agent import control_lock\n"
              "with control_lock.hold('tools run', path=Path(sys.argv[1])):\n"
              "    kid = subprocess.Popen(['sleep', '60'], close_fds=False)\n"
              "    print(kid.pid, flush=True)\n"
              "    time.sleep(60)\n")
    child = subprocess.Popen([sys.executable, "-c", script, str(path)], cwd=AGENT_DIR,
                             stdout=subprocess.PIPE, text=True)
    grandchild = None
    try:
        grandchild = int(child.stdout.readline())
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=10)
        os.kill(grandchild, 0)
        assert control_lock.holder(path) is None
    finally:
        child.kill()
        child.wait()
        child.stdout.close()
        if grandchild:
            os.kill(grandchild, signal.SIGKILL)


def _held_by(action: str | None, path: Path, seconds: float) -> threading.Thread:
    """Another holder for `seconds`: named `action`, or flocked with no name written yet."""
    taken = threading.Event()

    def hold():
        if action is None:
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
            taken.set()
            time.sleep(seconds)
            os.close(fd)
            return
        with control_lock.hold(action, path=path):
            taken.set()
            time.sleep(seconds)

    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    assert taken.wait(5)
    return thread


@pytest.mark.parametrize("holder", ["watchdog", None])
def test_a_local_action_waits_out_the_watchdogs_claim(tmp_path, holder):
    path = tmp_path / "control.lock"
    other = _held_by(holder, path, 0.4)
    started = time.monotonic()
    with control_lock.hold("ctl restart", path=path, wait=control_lock.CLAIM_WAIT_SECONDS):
        waited = time.monotonic() - started
        assert control_lock.holder(path)["action"] == "ctl restart"
    other.join(5)
    assert 0.2 < waited < 5


def test_another_local_action_is_busy_at_once(tmp_path):
    path = tmp_path / "control.lock"
    other = _held_by("tools run uv update", path, 1.0)
    started = time.monotonic()
    with pytest.raises(control_lock.Busy) as raised, control_lock.hold(
            "ctl restart", path=path, wait=control_lock.CLAIM_WAIT_SECONDS):
        pytest.fail("got in while another action held the lock")
    assert time.monotonic() - started < 0.5
    assert raised.value.holder["action"] == "tools run uv update"
    other.join(5)


def test_the_wait_for_the_watchdog_is_bounded(tmp_path):
    path = tmp_path / "control.lock"
    other = _held_by("watchdog", path, 1.5)
    clock = iter(range(1000))
    with pytest.raises(control_lock.Busy) as raised, control_lock.hold(
            "ctl restart", path=path, wait=3, mono=lambda: next(clock)):
        pytest.fail("got in while the watchdog held the lock")
    assert raised.value.holder["action"] == "watchdog"
    assert next(clock) == 4, "checked at 1, 2 and 3 s after a start at 0, then gave up"
    other.join(5)


def test_the_watchdog_itself_does_not_wait(tmp_path):
    path = tmp_path / "control.lock"
    other = _held_by("watchdog", path, 1.0)
    started = time.monotonic()
    with pytest.raises(control_lock.Busy), control_lock.hold("watchdog", path=path):
        pass
    assert time.monotonic() - started < 0.5
    other.join(5)
