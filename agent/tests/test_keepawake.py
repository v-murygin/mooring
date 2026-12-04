"""Keep-awake: a `caffeinate` child of the agent, wanted by the setting, the sessions and power."""
import ast
import logging
import os
import subprocess
import time
from collections import namedtuple
from pathlib import Path

import psutil
import pytest

from tests import contract, fakes
from wm_agent import keepawake
from wm_agent.config import KeepAwakeConfig
from wm_agent.keepawake import KeepAwake

AGENT_PID = 4321
Battery = namedtuple("Battery", "percent secsleft power_plugged")
PLUGGED = Battery(100, -2, True)
UNPLUGGED = Battery(80, 3600, False)
DEFAULT = KeepAwakeConfig()


class FakeProc:
    def __init__(self, argv, pid, *, hangs=False):
        self.argv = argv
        self.pid = pid
        self.returncode = None
        self.hangs = hangs
        self.calls = []

    def poll(self):
        return self.returncode

    def terminate(self):
        self.calls.append("terminate")
        if not self.hangs:
            self.returncode = -15

    def kill(self):
        self.calls.append("kill")
        self.returncode = -9

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        if self.returncode is None:
            raise subprocess.TimeoutExpired("caffeinate", timeout)
        return self.returncode


class FakeSpawn:
    def __init__(self, *, missing=False, hangs=False):
        self.procs: list[FakeProc] = []
        self.kwargs = []
        self.missing = missing
        self.hangs = hangs

    def __call__(self, argv, **kwargs):
        if self.missing:
            raise FileNotFoundError(2, "No such file or directory")
        proc = FakeProc(list(argv), 5120 + len(self.procs), hangs=self.hangs)
        self.procs.append(proc)
        self.kwargs.append(kwargs)
        return proc

    @property
    def last(self):
        return self.procs[-1]


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Power:
    def __init__(self, value=PLUGGED):
        self.value = value

    def __call__(self):
        return self.value


def make(*, spawn=None, power=None, clock=None, caffeinate="/fake/caffeinate"):
    spawn = spawn or FakeSpawn()
    clock = clock or Clock()
    awake = KeepAwake(agent_pid=AGENT_PID, spawn=spawn, battery=power or Power(),
                      mono=clock, wall=lambda: 1_795_000_000.0 + clock.t, caffeinate=caffeinate)
    return awake, spawn, clock


def test_sessions_mode_starts_with_a_live_session():
    awake, spawn, _ = make()
    off = awake.tick(0, DEFAULT)
    assert off["active"] is False and off["pid"] is None and off["reason"] == "off: no live session"
    assert spawn.procs == []
    on = awake.tick(1, DEFAULT)
    assert on["active"] is True and on["pid"] == spawn.last.pid
    assert on["reason"] == "1 live session, on power"
    assert len(spawn.procs) == 1
    awake.tick(2, DEFAULT)
    assert len(spawn.procs) == 1                             # one child, not one per tick
    assert awake.tick(2, DEFAULT)["reason"] == "2 live sessions, on power"


def test_a_waiting_session_counts_as_live():
    """The live count is every open pane, the ones waiting for the owner's reply included:
    the status file counts a waiting row as alive, and keep-awake takes that count."""
    from wm_agent.config import AgentConfig, Credentials
    from wm_agent.localstatus import LocalStatus
    from wm_agent.tmux import PaneInfo

    status = LocalStatus(Credentials("https://x", 3, "t"),
                         AgentConfig(roots=(), models=(), forbidden_modes=()))
    pane = PaneInfo(session_id=42, dead=False, dead_status=None, dead_signal=None,
                    pane_pid=777, generation=1)
    status.note_panes([pane], waiting=lambda pid: True)
    assert status.snapshot([])["sessions"][0]["waiting"] is True
    awake, _, _ = make()
    state = awake.tick(status.sessions_live(), DEFAULT)
    assert state["active"] is True and state["reason"] == "1 live session, on power"
    status.remove()


def test_linger_120s_after_the_last_session():
    awake, spawn, clock = make()
    awake.tick(1, DEFAULT)
    clock.t += 5
    lingering = awake.tick(0, DEFAULT)                       # the count reaches 0 here
    assert lingering["active"] is True and lingering["reason"] == "0 live sessions, on power"
    clock.t += 119
    assert awake.tick(0, DEFAULT)["active"] is True
    assert spawn.last.calls == []
    clock.t += 1
    gone = awake.tick(0, DEFAULT)
    assert gone["active"] is False and gone["reason"] == "off: no live session"
    assert spawn.last.calls[0] == "terminate"
    clock.t += 5
    awake.tick(1, DEFAULT)                                    # back-to-back: a new child
    assert len(spawn.procs) == 2


def test_a_session_inside_the_linger_keeps_the_same_child():
    awake, spawn, clock = make()
    awake.tick(1, DEFAULT)
    clock.t += 5
    awake.tick(0, DEFAULT)
    clock.t += 60
    awake.tick(1, DEFAULT)
    clock.t += 5
    awake.tick(0, DEFAULT)
    clock.t += 119
    assert awake.tick(0, DEFAULT)["active"] is True          # the linger starts again
    assert len(spawn.procs) == 1 and spawn.last.calls == []


def test_ac_only_stops_on_unplug_and_starts_on_plug():
    power = Power(PLUGGED)
    awake, spawn, _ = make(power=power)
    assert awake.tick(1, DEFAULT)["active"] is True
    power.value = UNPLUGGED
    off = awake.tick(1, DEFAULT)
    assert off["active"] is False and off["pid"] is None
    assert off["reason"] == "off: on battery (set to power adapter only)"
    assert spawn.procs[0].calls[:2] == ["terminate", ("wait", 2.0)]
    power.value = PLUGGED
    on = awake.tick(1, DEFAULT)
    assert on["active"] is True and len(spawn.procs) == 2


def test_any_power_keeps_it_on_battery():
    power = Power(UNPLUGGED)
    awake, _, _ = make(power=power)
    state = awake.tick(1, KeepAwakeConfig(power="any"))
    assert state["active"] is True and state["reason"] == "1 live session, on battery"
    assert awake.tick(3, KeepAwakeConfig(power="any"))["reason"] == "3 live sessions, on battery"
    always = awake.tick(0, KeepAwakeConfig(when="always", power="any"))
    assert always["active"] is True and always["reason"] == "always, on battery"


def test_always_mode():
    power = Power(PLUGGED)
    awake, _, _ = make(power=power)
    state = awake.tick(0, KeepAwakeConfig(when="always"))
    assert state["active"] is True and state["reason"] == "always, on power"
    assert state["when"] == "always"
    power.value = UNPLUGGED
    off = awake.tick(0, KeepAwakeConfig(when="always"))
    assert off["active"] is False and off["reason"] == "off: on battery (set to power adapter only)"


def test_off_mode():
    awake, spawn, _ = make()
    awake.tick(1, DEFAULT)
    off = awake.tick(1, KeepAwakeConfig(when="off"))
    assert off == {"when": "off", "power": "ac", "display": "allow", "active": False,
                   "since": off["since"], "pid": None, "reason": "off: setting is Off"}
    assert spawn.last.calls[0] == "terminate"
    awake.tick(5, KeepAwakeConfig(when="off"))
    assert len(spawn.procs) == 1


def test_no_battery_counts_as_power():
    awake, _, _ = make(power=Power(None))
    state = awake.tick(1, DEFAULT)
    assert state["active"] is True and state["reason"] == "1 live session, on power"


def test_display_on_adds_the_display_flag():
    awake, spawn, _ = make()
    awake.tick(1, KeepAwakeConfig(display="on"))
    assert spawn.last.argv == ["/fake/caffeinate", "-i", "-d", "-w", str(AGENT_PID)]


def test_argv_waits_on_the_agent_pid():
    awake, spawn, _ = make()
    awake.tick(1, DEFAULT)
    assert spawn.last.argv == ["/fake/caffeinate", "-i", "-w", str(AGENT_PID)]
    assert spawn.kwargs[0] == {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                               "stderr": subprocess.DEVNULL}


def test_the_default_path_is_read_when_the_child_starts(monkeypatch):
    monkeypatch.setattr(keepawake, "CAFFEINATE", "/elsewhere/caffeinate")
    awake, spawn, _ = make(caffeinate=None)
    awake.tick(1, DEFAULT)
    assert spawn.last.argv[0] == "/elsewhere/caffeinate"


def test_the_system_caffeinate_is_the_default_and_the_suite_runs_a_fake(agent_env):
    assert keepawake.CAFFEINATE == str(agent_env.bin_dir / "caffeinate")
    tree = ast.parse(Path(keepawake.__file__).read_text())
    constants = {target.id: node.value.value for node in tree.body
                 if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                 for target in node.targets if isinstance(target, ast.Name)}
    assert constants["CAFFEINATE"] == "/usr/bin/caffeinate"


def test_dead_child_restarted_at_most_every_30s(caplog):
    awake, spawn, clock = make()
    awake.tick(1, DEFAULT)                                    # started at t
    spawn.last.returncode = 0                                 # a wrong -w pid exits 0 at once
    clock.t += 5
    with caplog.at_level(logging.WARNING, logger="wm.keepawake"):
        waiting = awake.tick(1, DEFAULT)
    assert waiting["active"] is False and waiting["pid"] is None
    assert len(spawn.procs) == 1
    assert any("caffeinate exited" in r.message for r in caplog.records)
    clock.t += 24
    assert awake.tick(1, DEFAULT)["active"] is False         # t + 29: not yet
    assert len(spawn.procs) == 1
    clock.t += 1
    again = awake.tick(1, DEFAULT)                            # t + 30
    assert again["active"] is True and len(spawn.procs) == 2

    clock.t += 3600                                           # a long life, then a death:
    spawn.last.returncode = -9                                # started again on that tick
    assert awake.tick(1, DEFAULT)["active"] is True
    assert len(spawn.procs) == 3


def test_three_deaths_in_10_min_give_the_failed_reason():
    awake, spawn, clock = make()
    awake.tick(1, DEFAULT)
    for _ in range(2):
        spawn.last.returncode = 1
        clock.t += 30
        assert awake.tick(1, DEFAULT)["active"] is True      # died and started again
    spawn.last.returncode = 1
    clock.t += 30
    failed = awake.tick(1, DEFAULT)
    assert failed["active"] is False and failed["reason"] == "failed: caffeinate keeps exiting"
    clock.t += 3600
    assert awake.tick(1, DEFAULT)["reason"] == "failed: caffeinate keeps exiting"
    assert len(spawn.procs) == 3                              # no more tries
    retried = awake.tick(1, KeepAwakeConfig(display="on"))   # a setting change tries again
    assert retried["active"] is True and len(spawn.procs) == 4


def test_deaths_spread_over_more_than_10_min_never_give_up():
    awake, spawn, clock = make()
    awake.tick(1, DEFAULT)
    for _ in range(5):
        spawn.last.returncode = 1
        clock.t += 301
        assert awake.tick(1, DEFAULT)["active"] is True
    assert len(spawn.procs) == 6


def test_caffeinate_missing_reason():
    spawn = FakeSpawn(missing=True)
    awake, _, clock = make(spawn=spawn)
    state = awake.tick(1, DEFAULT)
    assert state["active"] is False and state["reason"] == "failed: caffeinate not found"
    clock.t += 5
    assert awake.tick(1, DEFAULT)["reason"] == "failed: caffeinate not found"
    assert awake.tick(0, KeepAwakeConfig(when="off"))["reason"] == "off: setting is Off"
    spawn.missing = False
    clock.t += 30
    assert awake.tick(1, DEFAULT)["active"] is True


def test_setting_change_applies_on_the_next_tick():
    awake, spawn, _ = make()
    awake.tick(1, DEFAULT)
    first = spawn.last
    state = awake.tick(1, KeepAwakeConfig(display="on"))
    assert first.calls[:2] == ["terminate", ("wait", 2.0)]
    assert spawn.last.argv == ["/fake/caffeinate", "-i", "-d", "-w", str(AGENT_PID)]
    assert state["active"] is True and state["display"] == "on"
    assert state["pid"] == spawn.last.pid != first.pid
    awake.tick(1, KeepAwakeConfig(display="on", power="any"))
    assert len(spawn.procs) == 2                              # the same flags keep the child


def test_stop_terminates_and_waits_2s():
    awake, spawn, _ = make()
    awake.tick(1, DEFAULT)
    awake.stop()
    assert spawn.last.calls == ["terminate", ("wait", 2.0)]
    assert awake.tick(1, DEFAULT)["active"] is False         # nothing starts after a stop
    assert len(spawn.procs) == 1
    awake.stop()                                              # twice is harmless


def test_a_child_that_ignores_sigterm_is_killed_after_2s():
    awake, spawn, _ = make(spawn=FakeSpawn(hangs=True))
    awake.tick(1, DEFAULT)
    awake.stop()
    assert spawn.last.calls == ["terminate", ("wait", 2.0), "kill", ("wait", None)]


def test_reason_strings():
    power = Power(PLUGGED)
    awake, _, clock = make(power=power)
    seen = [awake.tick(1, DEFAULT)["reason"], awake.tick(2, DEFAULT)["reason"],
            awake.tick(0, KeepAwakeConfig(when="always"))["reason"],
            awake.tick(0, KeepAwakeConfig(when="off"))["reason"]]
    clock.t += 1000
    seen.append(awake.tick(0, DEFAULT)["reason"])
    power.value = UNPLUGGED
    seen += [awake.tick(1, DEFAULT)["reason"],
             awake.tick(1, KeepAwakeConfig(power="any"))["reason"]]
    missing, _, _ = make(spawn=FakeSpawn(missing=True))
    seen.append(missing.tick(1, DEFAULT)["reason"])
    assert seen == [
        "1 live session, on power",
        "2 live sessions, on power",
        "always, on power",
        "off: setting is Off",
        "off: no live session",
        "off: on battery (set to power adapter only)",
        "1 live session, on battery",
        "failed: caffeinate not found",
    ]
    assert keepawake.KEEPS_EXITING == "failed: caffeinate keeps exiting"


def test_one_log_line_per_state_change(caplog):
    power = Power(PLUGGED)
    awake, _, clock = make(power=power)
    with caplog.at_level(logging.INFO, logger="wm.keepawake"):
        for _ in range(3):
            awake.tick(1, DEFAULT)
            clock.t += 5
        power.value = UNPLUGGED
        for _ in range(3):
            awake.tick(1, DEFAULT)
            clock.t += 5
    lines = [r.message for r in caplog.records if r.levelno == logging.INFO]
    assert lines == ["keep awake on: 1 live session, on power",
                     "keep awake off: on battery (set to power adapter only)"]


def test_state_matches_the_status_contract():
    awake, _, _ = make()
    state = awake.tick(1, DEFAULT)
    fixture = dict(contract.load("status-v1.json")["keep_awake"])
    del fixture["remote"]                         # remote access adds it (test_lidguard)
    contract.assert_shape(state, fixture)
    assert list(state) == ["when", "power", "display", "active", "since", "pid", "reason"]
    assert state["since"] == "2026-11-18T11:23:20Z"


def test_since_is_when_active_last_changed():
    awake, _, clock = make()
    first = awake.tick(1, DEFAULT)["since"]
    clock.t += 60
    assert awake.tick(1, DEFAULT)["since"] == first
    clock.t += 60
    assert awake.tick(1, KeepAwakeConfig(when="off"))["since"] != first


@pytest.mark.parametrize("plugged", [None, True])
def test_an_unknown_plug_state_counts_as_power(plugged):
    awake, _, _ = make(power=Power(Battery(50, -1, plugged)))
    assert awake.tick(1, DEFAULT)["reason"] == "1 live session, on power"


def test_a_battery_read_that_raises_counts_as_power():
    def broken():
        raise OSError(5, "IOKit failed")

    awake, spawn, _ = make(power=broken)
    state = awake.tick(1, DEFAULT)
    assert state["active"] is True and state["reason"] == "1 live session, on power"
    assert len(spawn.procs) == 1


def test_the_default_battery_is_read_at_each_tick(monkeypatch):
    awake = KeepAwake(agent_pid=AGENT_PID, spawn=FakeSpawn(), caffeinate="/fake/caffeinate")
    monkeypatch.setattr(psutil, "sensors_battery", lambda: UNPLUGGED)
    assert awake.tick(1, DEFAULT)["reason"] == keepawake.ON_BATTERY
    monkeypatch.setattr(psutil, "sensors_battery", lambda: PLUGGED)
    assert awake.tick(1, DEFAULT)["reason"] == "1 live session, on power"


def test_the_default_spawn_runs_the_fake_and_stop_ends_it(agent_env):
    awake = KeepAwake(agent_pid=os.getpid(), battery=lambda: None)
    state = awake.tick(1, DEFAULT)
    assert state["active"] is True
    child = psutil.Process(state["pid"])
    try:
        assert wait_for(lambda: fakes.calls(agent_env.fake_log, "caffeinate"))
        assert fakes.calls(agent_env.fake_log, "caffeinate") == [["-i", "-w", str(os.getpid())]]
    finally:
        awake.stop()
    assert not child.is_running() or child.status() == psutil.STATUS_ZOMBIE


def wait_for(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()
