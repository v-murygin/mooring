"""The machine shell: a tmux client on a pty the agent owns, attached to `machine-shell` on the
agent's private socket. A real tmux runs on this run's socket with `/bin/sh` in the scratch
HOME; the channel is a fake that records every frame up."""
import base64
import json
import logging
import os
import pwd
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from tests.realtmux import use_real_tmux, wait_for
from wm_agent import shell as shell_mod
from wm_agent import tmux
from wm_agent.shell import GRACE_SECONDS, IDLE_SECONDS, IN_MAX_CHARS, MachineShell


class FakeChannel:
    def __init__(self):
        self.frames: list[dict] = []
        self.open = True
        self._lock = threading.Lock()

    def is_open(self):
        return self.open

    def send_reliable(self, text, timeout):
        if not self.open:
            return False
        with self._lock:
            self.frames.append(json.loads(text))
        return True

    def sent(self):
        with self._lock:
            return list(self.frames)

    def has(self, frame):
        return frame in self.sent()

    def output(self, viewer, since=0):
        return b"".join(base64.b64decode(f["b64"]) for f in self.sent()[since:]
                        if f["t"] == "shell-out" and f["viewer"] == viewer)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Running:
    def __init__(self, shell, channel, clock, stop, thread):
        self.shell, self.channel, self.clock = shell, channel, clock
        self.stop, self.thread = stop, thread

    def frame(self, t, **fields):
        self.shell.on_frame({"t": t, **fields})

    def open(self, viewer="a", cols=80, rows=24):
        self.frame("shell-open", viewer=viewer, cols=cols, rows=rows)

    def type(self, viewer, data):
        self.frame("shell-in", viewer=viewer, data=data)


@pytest.fixture
def start(agent_env, monkeypatch):
    use_real_tmux(monkeypatch)
    monkeypatch.setenv("SHELL", "/bin/sh")
    started = []

    def make(enabled=True):
        channel, clock, stop = FakeChannel(), Clock(), threading.Event()
        machine = MachineShell(channel, enabled=enabled, monotonic=clock)
        thread = threading.Thread(target=machine.run, args=(stop, lambda: None), daemon=True)
        thread.start()
        running = Running(machine, channel, clock, stop, thread)
        started.append(running)
        return running

    yield make
    for running in started:
        running.stop.set()
        running.thread.join(10)


def clients():
    result = subprocess.run(tmux.tmux_argv("list-clients", "-t", "=machine-shell", "-F",
                                           "#{client_width}x#{client_height}"),
                            capture_output=True, text=True, check=False)
    return result.stdout.split() if result.returncode == 0 else []


def created():
    return subprocess.run(tmux.tmux_argv("display-message", "-p", "-t", "=machine-shell:",
                                         "#{session_created}"),
                          capture_output=True, text=True, check=True).stdout.strip()


def opened(run, viewer="a"):
    run.open(viewer)
    wait_for(lambda: run.channel.has({"t": "shell-opened", "viewer": viewer}))


def spy_tmux(monkeypatch):
    calls = []
    real_run, real_popen = subprocess.run, subprocess.Popen

    def run(argv, *args, **kwargs):
        calls.append(argv)
        return real_run(argv, *args, **kwargs)

    def popen(argv, *args, **kwargs):
        calls.append(argv)
        return real_popen(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", popen)
    return calls


def test_open_starts_session_and_attaches(start):
    run = start()
    opened(run)
    assert tmux.has_shell()
    assert clients() == ["80x24"]


def test_input_reaches_shell_and_output_returns(start):
    run = start()
    opened(run)
    run.type("a", "echo $((6*7))\r")
    wait_for(lambda: b"42" in run.channel.output("a"))


def test_resize_changes_client_size(start):
    run = start()
    opened(run)
    run.frame("shell-resize", viewer="a", cols=100, rows=30)
    wait_for(lambda: clients() == ["100x30"], timeout=2)


def test_second_open_takes_over(start):
    run = start()
    opened(run, "a")
    opened(run, "b")
    taken = {"t": "shell-closed", "viewer": "a", "reason": "taken"}
    assert run.channel.has(taken)
    after = run.channel.sent().index(taken) + 1
    run.type("a", "echo $((1000+337))\r")
    run.type("b", "echo $((2000+468))\r")
    wait_for(lambda: b"2468" in run.channel.output("b", after))
    assert b"1337" not in run.channel.output("b", after)
    assert run.channel.output("a", after) == b""
    assert clients() == ["80x24"]


def test_close_linger_keeps_then_kills(start):
    run = start()
    opened(run)
    run.frame("shell-close", viewer="a", linger=True)
    wait_for(lambda: clients() == [])
    assert tmux.has_shell()
    run.clock.now += GRACE_SECONDS + 1
    wait_for(lambda: not tmux.has_shell())


def test_reopen_within_grace_reattaches(start):
    run = start()
    opened(run)
    run.type("a", "X=mooring7\r")
    wait_for(lambda: b"X=mooring7" in run.channel.output("a"))
    before = created()
    run.frame("shell-close", viewer="a", linger=True)
    wait_for(lambda: clients() == [])
    run.clock.now += GRACE_SECONDS - 10
    opened(run, "c")
    # the repaint shows `X=mooring7` again; only the shell's answer doubles it
    run.type("c", "echo $X$X\r")
    wait_for(lambda: b"mooring7mooring7" in run.channel.output("c"))
    assert created() == before


def test_close_now_kills(start):
    run = start()
    opened(run)
    run.frame("shell-close", viewer="a", linger=False)
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "a", "reason": "closed"}))
    assert not tmux.has_shell()


def test_idle_closes(start):
    run = start()
    opened(run)
    run.type("a", "while :; do echo tick; sleep 0.1; done\r")
    wait_for(lambda: run.channel.output("a").count(b"tick") > 3)
    run.clock.now += IDLE_SECONDS - 5
    time.sleep(0.5)
    assert tmux.has_shell()
    run.clock.now += 10
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "a", "reason": "idle"}))
    assert not tmux.has_shell()


def test_exit_reports_exited(start):
    run = start()
    opened(run)
    run.type("a", "exit\r")
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "a", "reason": "exited"}))
    assert not tmux.has_shell()


def test_channel_down_detaches(start):
    run = start()
    opened(run)
    run.channel.open = False
    wait_for(lambda: clients() == [])
    assert tmux.has_shell()
    assert run.shell.grace_until == run.clock.now + GRACE_SECONDS
    run.clock.now += GRACE_SECONDS + 1
    wait_for(lambda: not tmux.has_shell())


@pytest.mark.parametrize("frame", [
    {"t": "shell-open", "cols": 80, "rows": 24},
    {"t": "shell-open", "viewer": 7, "cols": 80, "rows": 24},
    {"t": "shell-open", "viewer": "v" * 129, "cols": 80, "rows": 24},
    {"t": "shell-open", "viewer": "a", "cols": 0, "rows": 24},
    {"t": "shell-open", "viewer": "a", "cols": 1001, "rows": 24},
    {"t": "shell-open", "viewer": "a", "cols": True, "rows": 24},
    {"t": "shell-open", "viewer": "a", "cols": "80", "rows": 24},
    {"t": "shell-resize", "viewer": "a", "cols": 80, "rows": 0},
    {"t": "shell-in", "viewer": "a", "data": 5},
    {"t": "shell-in", "viewer": "a", "data": "x" * (IN_MAX_CHARS + 1)},
    {"t": "shell-close", "viewer": "a", "linger": "yes"},
    {"t": "shell-close", "viewer": "a", "linger": 0},
])
def test_bad_frames_dropped(start, monkeypatch, frame):
    run = start()
    calls = spy_tmux(monkeypatch)
    run.shell.on_frame(frame)
    time.sleep(0.2)
    assert calls == []
    assert run.channel.sent() == []


def test_bad_frames_change_nothing_on_an_open_shell(start, monkeypatch):
    run = start()
    opened(run)
    calls = spy_tmux(monkeypatch)
    run.frame("shell-resize", viewer="a", cols=1001, rows=30)
    run.frame("shell-close", viewer="a", linger="no")
    time.sleep(0.2)
    assert calls == []
    assert clients() == ["80x24"]


def test_stop_kills_everything(start):
    run = start()
    opened(run)
    run.stop.set()
    run.thread.join(10)
    assert not run.thread.is_alive()
    assert not tmux.has_shell()
    assert clients() == []


def test_leftover_killed(start, agent_env):
    run = start()
    tmux.new_shell(["/bin/sh"], agent_env.home, 80, 24)
    assert tmux.has_shell()
    run.shell.kill_leftover()
    assert not tmux.has_shell()


def test_shell_env(start, monkeypatch):
    monkeypatch.setenv("WM_SESSION_ID", "42")
    monkeypatch.setenv("CLAUDECODE", "1")
    run = start()
    opened(run)
    run.type("a", "echo ${WM_SESSION_ID-unset} ${CLAUDECODE-unset}\r")
    wait_for(lambda: b"unset unset" in run.channel.output("a"))


def test_disabled_refuses_open(start, monkeypatch):
    run = start(enabled=False)
    calls = spy_tmux(monkeypatch)
    run.open("a")
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "a",
                                      "reason": "disabled"}))
    run.type("a", "echo hi\r")
    time.sleep(0.2)
    assert calls == []
    assert run.shell.client is None
    assert [f["t"] for f in run.channel.sent()] == ["shell-closed"]


def test_shell_argv_checks(monkeypatch):
    assert shell_mod.shell_argv({"SHELL": "/bin/sh"}) == ["/bin/sh", "-l"]
    passwd = pwd.getpwuid(os.getuid()).pw_shell
    fallbacks = ({passwd, "/bin/zsh"} if shell_mod.SAFE_PATH.fullmatch(passwd or "")
                 else {"/bin/zsh"})
    for bad in ("sh", "/bin/s h;x"):
        argv = shell_mod.shell_argv({"SHELL": bad})
        assert argv[1:] == ["-l"] and argv[0] in fallbacks
    assert shell_mod.shell_argv({})[0] in fallbacks


def test_shell_home(monkeypatch, tmp_path):
    good = tmp_path / "home"
    monkeypatch.setenv("HOME", str(good))
    assert shell_mod.shell_home() == good
    monkeypatch.setenv("HOME", str(tmp_path / "a b;c"))
    assert str(shell_mod.shell_home()) == "/"


def test_no_shell_bytes_logged(start, caplog):
    caplog.set_level(logging.DEBUG)
    run = start()
    opened(run)
    run.type("a", "echo mooring-marker-$((1+1))\r")
    wait_for(lambda: b"mooring-marker-2" in run.channel.output("a"))
    run.frame("shell-close", viewer="a", linger=False)
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "a", "reason": "closed"}))
    text = "\n".join(record.getMessage() for record in caplog.records)
    assert "shell open" in text
    assert "mooring-marker" not in text


def test_a_stopped_client_never_holds_the_channel_thread(start, caplog):
    run = start()
    opened(run)
    pid = run.shell.client.pid
    os.kill(pid, signal.SIGSTOP)
    try:
        chunk = "x" * IN_MAX_CHARS
        slowest = 0.0
        for _ in range(40):
            began = time.monotonic()
            run.type("a", chunk)
            slowest = max(slowest, time.monotonic() - began)
        assert slowest < 0.05
        dropped = [r.getMessage() for r in caplog.records if "dropped" in r.getMessage()]
        assert dropped and all("xxx" not in message for message in dropped)
        # the loop is not stuck in a write either: a close still goes through
        run.frame("shell-close", viewer="a", linger=False)
        wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "a",
                                          "reason": "closed"}))
        assert not tmux.has_shell()
    finally:
        try:
            os.kill(pid, signal.SIGCONT)
        except ProcessLookupError:
            pass


def test_a_hung_tmux_never_holds_the_channel_thread(start, monkeypatch):
    run = start()
    real = tmux.has_shell

    def slow():
        time.sleep(1.5)
        return real()

    monkeypatch.setattr(tmux, "has_shell", slow)
    began = time.monotonic()
    run.open("a")
    run.frame("shell-close", viewer="a", linger=False)
    assert time.monotonic() - began < 0.05
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "a", "reason": "closed"}))
    assert [f["t"] for f in run.channel.sent()] == ["shell-opened", "shell-closed"]


def refuse_popen(monkeypatch):
    """Only the attach client fails to start; `subprocess.run` also goes through Popen."""
    real = subprocess.Popen

    def refuse(argv, *args, **kwargs):
        if "attach-session" in argv:
            raise OSError("no client")
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", refuse)


def test_a_client_that_does_not_start_leaves_no_session(start, monkeypatch):
    run = start()
    refuse_popen(monkeypatch)
    run.open("a")
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "a", "reason": "failed"}))
    assert not tmux.has_shell()
    assert run.shell.viewer is None and run.shell.grace_until is None


def test_a_failed_takeover_leaves_no_session(start, monkeypatch):
    run = start()
    opened(run, "a")
    refuse_popen(monkeypatch)
    run.open("b")
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "b", "reason": "failed"}))
    assert run.channel.has({"t": "shell-closed", "viewer": "a", "reason": "taken"})
    assert not tmux.has_shell()
    assert clients() == []
    assert run.shell.viewer is None


def test_a_takeover_right_after_input_keeps_the_keys(start):
    run = start()
    opened(run, "a")
    run.type("a", "Y=kept9\r")
    run.open("b")
    wait_for(lambda: run.channel.has({"t": "shell-opened", "viewer": "b"}))
    run.type("b", "echo $Y$Y\r")
    wait_for(lambda: b"kept9kept9" in run.channel.output("b"))


def test_a_linger_close_right_after_input_keeps_the_keys(start):
    run = start()
    opened(run, "a")
    run.type("a", "Z=kept8\r")
    run.frame("shell-close", viewer="a", linger=True)
    opened(run, "c")
    run.type("c", "echo $Z$Z\r")
    wait_for(lambda: b"kept8kept8" in run.channel.output("c"))


def test_the_command_queue_is_bounded(caplog):
    machine = MachineShell(FakeChannel())
    for cols in range(1, 1001):
        machine.on_frame({"t": "shell-resize", "viewer": "a", "cols": cols, "rows": 24})
    assert list(machine._commands) == [("shell-resize", "a", (1000, 24))]
    for _ in range(200):
        machine.on_frame({"t": "shell-in", "viewer": "a", "data": "k"})
    assert len(machine._commands) == shell_mod.COMMANDS_MAX
    assert machine._input_bytes == shell_mod.COMMANDS_MAX - 1
    machine.on_frame({"t": "shell-resize", "viewer": "a", "cols": 5, "rows": 5})
    assert ("shell-resize", "a", (5, 5)) == machine._commands[-1]
    assert len(machine._commands) == shell_mod.COMMANDS_MAX
    dropped = [r.getMessage() for r in caplog.records if "dropped" in r.getMessage()]
    assert dropped and all(" k" not in message for message in dropped)


def test_a_stale_viewers_resize_never_replaces_the_current_ones():
    machine = MachineShell(FakeChannel())
    machine.on_frame({"t": "shell-resize", "viewer": "b", "cols": 120, "rows": 40})
    machine.on_frame({"t": "shell-resize", "viewer": "a", "cols": 10, "rows": 10})
    machine.on_frame({"t": "shell-resize", "viewer": "b", "cols": 130, "rows": 45})
    assert list(machine._commands) == [("shell-resize", "a", (10, 10)),
                                       ("shell-resize", "b", (130, 45))]


def test_a_failed_start_leaks_no_wake_pipe(monkeypatch):
    made = []
    real_pipe = os.pipe

    def pipe():
        fds = real_pipe()
        made.extend(fds)
        return fds

    def refuse(fd, blocking):
        raise OSError("no")

    monkeypatch.setattr(os, "pipe", pipe)
    monkeypatch.setattr(os, "set_blocking", refuse)
    machine = MachineShell(FakeChannel())
    with pytest.raises(OSError):
        machine.run(threading.Event(), lambda: None)
    # the first pair is the wake pipe; later ones are subprocess pipes of `close_all`
    for fd in made[:2]:
        with pytest.raises(OSError):
            os.fstat(fd)


def test_progress_after_every_command():
    machine = MachineShell(FakeChannel(), enabled=False)
    for n in range(10):
        machine.on_frame({"t": "shell-open", "viewer": f"v{n}", "cols": 80, "rows": 24})
    beats = []
    machine._run_commands(lambda: beats.append(1))
    assert len(beats) == 10


def test_a_key_wakes_the_loop(start, monkeypatch):
    monkeypatch.setattr(shell_mod, "PASS_SECONDS", 5.0)
    run = start()
    opened(run)
    wait_for(lambda: run.channel.output("a"))
    time.sleep(0.3)
    began = time.monotonic()
    run.type("a", "echo $((3*111))\r")
    wait_for(lambda: b"333" in run.channel.output("a"), timeout=2)
    # a full round trip through tmux; without the wakeup the key waits for a 5 s pass
    assert time.monotonic() - began < 1.0


def test_a_missing_tmux_keeps_the_loop_running(start, monkeypatch, tmp_path):
    run = start()
    opened(run, "a")
    run.frame("shell-close", viewer="a", linger=True)
    wait_for(lambda: clients() == [])
    path = os.environ["PATH"]
    empty = tmp_path / "no-tmux"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    run.open("b")
    wait_for(lambda: run.channel.has({"t": "shell-closed", "viewer": "b", "reason": "failed"}))
    run.clock.now += GRACE_SECONDS + 1
    time.sleep(0.3)
    assert run.thread.is_alive()
    monkeypatch.setenv("PATH", path)
    opened(run, "c")
    assert run.thread.is_alive()


def test_build_wires_the_shell(monkeypatch):
    from wm_agent import assemble, channel
    from wm_agent.config import AgentConfig, Credentials

    built, killed = [], []

    class Recording(channel.Channel):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(channel, "Channel", Recording)
    monkeypatch.setattr(tmux, "list_panes", list)
    monkeypatch.setattr(tmux, "kill_shell", lambda: killed.append(True))
    config = AgentConfig(roots=(Path.home(),), forbidden_modes=(),
                         machine_shell=False)
    daemon = assemble.build(config, Credentials("http://127.0.0.1:9", 1, "token"))
    assert killed == [True]
    handlers = {built[0]._handlers[kind].__self__ for kind in shell_mod.FRAMES}
    [machine] = handlers
    assert isinstance(machine, MachineShell) and machine._enabled is False
    [thread] = [t for t in daemon._c.extra_threads if t.name == "shell"]
    assert thread.bound == assemble.SHELL_BOUND_SECONDS and thread.run == machine.run
