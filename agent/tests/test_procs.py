"""Process identity. Every test process here runs under a real Claude Code a few
levels up, so "no claude above" is only ever asserted from a process launchd has
adopted (a double fork), never from the test process itself."""
import json
import os
import subprocess
import sys
import time
from datetime import timedelta

from wm_agent import procs

_PROBE = "from wm_agent.procs import claude_ancestor; print(claude_ancestor())"


def _write_fake_claude(path):
    """A python script named `claude` that runs a probe under an sh wrapper and
    prints its own pid, then the probe's answer."""
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import os, subprocess, sys\n"
        "print(os.getpid(), flush=True)\n"
        "inner = sys.argv[1] + ' -c ' + repr(sys.argv[2])\n"
        # `; exit $?` keeps the sh alive as the probe's parent instead of exec'ing it
        "subprocess.run(['sh', '-c', inner + '; exit $?'], check=True)\n"
    )
    path.chmod(0o755)


def test_claude_ancestor_walks_through_sh_wrappers(tmp_path):
    fake = tmp_path / "fakebin" / "claude"
    fake.parent.mkdir()
    _write_fake_claude(fake)
    done = subprocess.run([str(fake), sys.executable, _PROBE],
                          capture_output=True, text=True, timeout=20, check=True)
    fake_pid, found = done.stdout.split()
    assert int(found) == int(fake_pid)


_ORPHAN = """
import json, os, sys, time
out = sys.argv[1]
if os.fork() == 0:
    if os.fork() == 0:
        deadline = time.monotonic() + 5
        while os.getppid() != 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        from wm_agent.procs import claude_ancestor
        body = json.dumps({"ppid": os.getppid(), "found": claude_ancestor()})
        with open(out + ".tmp", "w") as f:
            f.write(body)
        os.replace(out + ".tmp", out)
        os._exit(0)
    os._exit(0)
os.wait()
"""


def test_claude_ancestor_is_none_outside_any_claude(tmp_path):
    out = tmp_path / "orphan.json"
    subprocess.run([sys.executable, "-c", _ORPHAN, str(out)], check=True, timeout=10)
    deadline = time.monotonic() + 10
    while not out.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    answer = json.loads(out.read_text())
    assert answer == {"ppid": 1, "found": None}


def test_is_claude_reads_argv_and_interpreters():
    class _Proc:
        def __init__(self, argv):
            self.argv = argv

        def cmdline(self):
            if isinstance(self.argv, Exception):
                raise self.argv
            return self.argv

    import psutil

    assert procs.is_claude(_Proc(["/Users/x/.local/bin/claude", "--resume", "id"]))
    assert procs.is_claude(_Proc(["claude"]))
    assert procs.is_claude(_Proc(["node", "/opt/lib/node_modules/.bin/claude"]))
    assert procs.is_claude(_Proc(["/usr/bin/python3.13", "/tmp/bin/claude"]))
    assert procs.is_claude(_Proc(["/Library/Frameworks/Python.framework/Python", "/x/claude"]))
    assert not procs.is_claude(_Proc(["/bin/zsh", "-c", "claude"]))
    assert not procs.is_claude(_Proc(["vim", "claude"]))
    assert not procs.is_claude(_Proc(["claude-swap"]))
    assert not procs.is_claude(_Proc([]))
    assert not procs.is_claude(_Proc(psutil.AccessDenied(1)))


def test_is_alive_tells_a_reused_pid_from_the_original():
    me = os.getpid()
    start = procs.start_time(me)
    assert procs.is_alive(me, start)
    assert not procs.is_alive(me, start - timedelta(seconds=5))

    child = subprocess.Popen(["sleep", "30"])
    child_start = procs.start_time(child.pid)
    assert procs.is_alive(child.pid, child_start)
    child.kill()
    child.wait()
    assert not procs.is_alive(child.pid, child_start)


def test_start_and_boot_time_are_utc():
    start = procs.start_time(os.getpid())
    boot = procs.boot_time()
    assert start.utcoffset() == timedelta(0) and boot.utcoffset() == timedelta(0)
    assert boot < start
    assert procs.start_time(2**22 + 12345) is None


def test_runs_claude_reads_the_pid_s_own_argv():
    assert procs.runs_claude(os.getpid()) is False   # pytest is not a claude
    assert procs.runs_claude(2**22 + 12345) is False  # no such pid
