import json
import os
import signal
import subprocess
import sys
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
