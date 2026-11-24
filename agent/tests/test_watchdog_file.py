"""`watchdog.json`, the `watchdog.owner` marker and the control lock around the command claim,
against the fake launchctl and fake core of the watchdog tests."""
import json
import os
import stat
import threading
import time

import pytest

from tests import test_watchdog
from tests.contract import assert_shape, load
from tests.test_watchdog import SERVICE, _hung, _result, alive, make, settled
from wm_agent import control_lock, ctl, fuse, paths, statefile, watchdog

fake_tools, launchd, core, clock, wd = (test_watchdog.fake_tools, test_watchdog.launchd,
                                        test_watchdog.core, test_watchdog.clock, test_watchdog.wd)
receipt, execs = test_watchdog.receipt, test_watchdog.execs

# The wall clock sits this far ahead of the monotonic one, so a test can tell them apart.
EPOCH = 1_795_300_000.0


def written():
    return json.loads(paths.watchdog_status_path().read_text())


def test_watchdog_json_each_pass_matches_the_contract(wd, core, clock):
    fixture = load("watchdog-v1.json")
    alive(3, clock)
    wd.run_pass()
    first = written()
    assert next(iter(first)) == "v" and first["v"] == 1
    assert first["last_action"] is None
    assert_shape(first, fixture)
    assert stat.S_IMODE(paths.watchdog_status_path().stat().st_mode) == 0o600

    core.commands.append({"id": 1, "command": "restart"})
    clock.advance(10)
    wd.run_pass()
    second = written()
    assert_shape(second, fixture)
    assert second["written_at"] == statefile.utc(clock.mono)
    assert second["written_at"] != first["written_at"]
    assert second["pid"] == os.getpid()
    assert second["version"] == watchdog.agent_version()
    agent = second["agent"]
    assert agent["loaded"] and agent["running"] and agent["enabled"]
    assert agent["crashloop"] is False and agent["alive_age_seconds"] == 13
    assert second["restarts_last_hour"] == 0 and second["gave_up"] is False
    assert second["last_action"]["action"] == "restart"
    assert second["last_action"]["actor"] == "owner"
    assert second["last_action"]["at"] == statefile.utc(clock.mono)


def test_core_answering_since_is_wall_time_or_null(launchd, core, clock):
    dog = watchdog.Watchdog(core, watchdog.install.AGENT_LABEL, paths.state_dir(),
                            monotonic=lambda: clock.mono, wall=lambda: clock.mono + EPOCH,
                            run=launchd)
    core.health = 503
    dog.run_pass()
    assert written()["core_answering_since"] is None
    core.health = {"ok": True}
    clock.advance(10)
    dog.run_pass()
    since = statefile.utc(clock.mono + EPOCH)
    assert written()["core_answering_since"] == since
    clock.advance(10)
    dog.run_pass()
    assert written()["core_answering_since"] == since
    core.health = 502
    clock.advance(10)
    dog.run_pass()
    assert written()["core_answering_since"] is None

    local = make(clock, launchd, core, client=False)
    local.run_pass()
    assert written()["core_answering_since"] is None


def test_owner_marker_resets_budget_and_give_up_then_is_deleted(launchd, core, clock):
    dog = settled(core, clock, launchd)
    _hung(dog, core, clock)
    for _ in range(5):
        dog.run_pass()
        clock.advance(watchdog.RESTART_GRACE_SECONDS + 1)
    assert len(launchd.kicks()) == 3
    assert written()["gave_up"] is True and written()["restarts_last_hour"] == 3

    paths.owner_marker_path().write_text(str(clock.mono))
    dog.run_pass()
    assert not paths.owner_marker_path().exists()
    assert written()["gave_up"] is False and written()["restarts_last_hour"] == 0
    assert len(launchd.kicks()) == 3, "a marker gives the new start its grace time first"
    clock.advance(watchdog.RESTART_GRACE_SECONDS + 1)
    dog.run_pass()
    assert len(launchd.kicks()) == 4


def test_claim_skipped_while_control_lock_held(wd, core, clock):
    core.commands.append({"id": 2, "command": "restart"})
    claim = "/api/machine/watchdog/commands/claim"
    with control_lock.hold("ctl stop"):
        wd.run_pass()
        assert core.posted(claim) == []
        assert core.commands, "the command stays queued in core"
        assert written()["last_action"] is None
    clock.advance(10)
    wd.run_pass()
    assert len(core.posted(claim)) == 1
    assert _result(core, 2)[0]["status"] == "done"


def test_command_runs_under_the_lock(wd, launchd, core):
    seen = []

    def check(argv):
        if argv[:2] == ["launchctl", "kickstart"]:
            seen.append(control_lock.holder())

    launchd.on_call = check
    core.commands.append({"id": 3, "command": "restart"})
    wd.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]
    assert [holder["action"] for holder in seen] == ["watchdog"]
    assert seen[0]["pid"] == os.getpid()
    assert control_lock.holder() is None


def test_last_action_cut_to_500(wd, launchd, core):
    long = "x" * 3000 + "the end"

    def noisy(argv, timeout=None, env=None):
        if argv[:2] == ["launchctl", "kickstart"]:
            launchd.calls.append(list(argv))
            return 0, long
        return launchd(argv, timeout, env)

    wd.run = noisy
    core.commands.append({"id": 4, "command": "restart"})
    wd.run_pass()
    detail = written()["last_action"]["detail"]
    assert len(detail) == 503
    assert detail.startswith("...") and detail.endswith("the end")


@pytest.mark.parametrize("fuse_tripped", [False, True])
def test_a_local_restart_mid_pass_gets_no_second_kick_that_pass(
        launchd, core, clock, monkeypatch, capsys, fuse_tripped):
    dog = settled(core, clock, launchd)
    _hung(dog, core, clock)
    if fuse_tripped:
        fuse.crashloop_path().write_text("5 starts")
    monkeypatch.setattr(watchdog, "run", launchd)
    real_request = core.request

    def owner_restarts_during_health(method, path, body=None, **kwargs):
        if path == "/api/health":
            assert ctl.main(["restart", "--json"]) == 0
        return real_request(method, path, body, **kwargs)

    core.request = owner_restarts_during_health
    dog.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]
    assert not paths.owner_marker_path().exists()
    assert written()["restarts_last_hour"] == 0


def test_watchdog_json_is_written_while_a_long_update_runs(launchd, receipt, core, clock, wd,
                                                           execs, monkeypatch):
    monkeypatch.setattr(watchdog, "PERIOD_SECONDS", 0.05)
    seen = []

    def slow_install(argv):
        if argv[:3] == ["uv", "tool", "install"]:
            path = paths.watchdog_status_path()
            before = path.exists()
            time.sleep(0.5)
            seen.append((before, statefile.read_json(path)))

    launchd.on_call = slow_install
    core.commands.append({"id": 7, "command": "update", "args": {"tag": "v0.5.0"}})
    wd.run_pass()
    assert execs, "the update re-executed the watchdog"
    [(before, during)] = seen
    assert before is False, "no pass had written the file yet"
    assert_shape(during, load("watchdog-v1.json"))
    assert during["agent"]["loaded"] is True
    assert not [t for t in threading.enumerate() if t.name == "wm-watchdog-status"]


def test_a_quick_command_leaves_no_writer_behind(core, clock, wd):
    core.commands.append({"id": 8, "command": "restart"})
    wd.run_pass()
    assert not [t for t in threading.enumerate() if t.name == "wm-watchdog-status"]


def test_the_writer_survives_a_raising_probe_and_logs_it_once(launchd, core, wd, monkeypatch,
                                                              caplog):
    monkeypatch.setattr(watchdog, "PERIOD_SECONDS", 0.01)
    real_probe = wd.probe
    raised = []

    def probe():
        if threading.current_thread().name == "wm-watchdog-status" and len(raised) < 3:
            raised.append(1)
            raise PermissionError("crashloop file unreadable")
        return real_probe()

    wd.probe = probe

    def slow_restart(argv):
        if argv[:2] == ["launchctl", "kickstart"]:
            deadline = time.monotonic() + 5
            while not paths.watchdog_status_path().exists() and time.monotonic() < deadline:
                time.sleep(0.01)

    launchd.on_call = slow_restart
    core.commands.append({"id": 9, "command": "restart"})
    with caplog.at_level("WARNING", logger="wm-watchdog"):
        wd.take_command()
    assert len(raised) == 3
    assert_shape(written(), load("watchdog-v1.json"))
    logged = [r.getMessage() for r in caplog.records if "PermissionError" in r.getMessage()]
    assert len(logged) == 1


def test_an_update_stops_the_writer_before_it_execs(launchd, receipt, core, wd, monkeypatch):
    monkeypatch.setattr(watchdog, "PERIOD_SECONDS", 0.01)
    writing = threading.Event()
    real_replace = os.replace

    def slow_replace(src, dst):
        if threading.current_thread().name == "wm-watchdog-status":
            writing.set()
            time.sleep(0.3)
        real_replace(src, dst)

    monkeypatch.setattr(statefile.os, "replace", slow_replace)

    def install_while_a_write_is_in_flight(argv):
        if argv[:3] == ["uv", "tool", "install"]:
            assert writing.wait(5)

    launchd.on_call = install_while_a_write_is_in_flight
    at_exec = []

    def fake_exec(path, argv):
        status = paths.watchdog_status_path()
        at_exec.append((
            [t for t in threading.enumerate() if t.name == "wm-watchdog-status"],
            sorted(p.name for p in status.parent.glob(f".{status.name}.*.tmp"))))

    monkeypatch.setattr(watchdog.os, "execv", fake_exec)
    core.commands.append({"id": 10, "command": "update", "args": {"tag": "v0.5.0"}})
    wd.take_command()
    assert at_exec == [([], [])]
    assert _result(core, 10)[0]["status"] == "done"


# A writer killed between the temp's mkstemp and its `os.replace`: SIGKILL runs no cleanup.
_KILLED_WRITE = """
import os, signal
from wm_agent import paths, statefile
statefile.os.replace = lambda src, dst: os.kill(os.getpid(), signal.SIGKILL)
statefile.write_json(paths.watchdog_status_path(), {"v": 1, "torn": True})
"""


def test_main_sweeps_the_temp_a_killed_write_left_before_the_first_pass(monkeypatch):
    import signal
    import subprocess
    import sys

    path = paths.watchdog_status_path()
    statefile.write_json(path, {"v": 1})
    child = subprocess.run([sys.executable, "-c", _KILLED_WRITE], check=False)
    assert child.returncode == -signal.SIGKILL
    leftovers = sorted(path.parent.glob(f".{path.name}.*.tmp"))
    assert len(leftovers) == 1
    other = path.parent / ".status.json.abc.tmp"
    other.write_text("not the watchdog's")
    seen = []

    class Recorder:
        def __init__(self, client, label, state_dir, *, launcher_pid=None):
            pass

        def run_forever(self):
            seen.append(sorted(p.name for p in path.parent.glob(f".{path.name}.*.tmp")))

    monkeypatch.setattr(watchdog, "Watchdog", Recorder)
    assert watchdog.main([]) == 0
    assert seen == [[]]
    assert statefile.read_json(path) == {"v": 1}
    assert other.exists()
