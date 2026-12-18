"""The watchdog against a fake launchctl, a fake uv, a fake docker and a fake core client.

Nothing here runs launchctl, uv or docker for real: `run` is the only door the watchdog
has to a subprocess (injected), and the client its only door to core. As a second guard
the fake `uv` and `docker` recorders sit first on PATH for every test in this file.
"""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from tests import fakes
from wm_agent import control_lock, fuse, install, launcher, paths, statefile, watchdog
from wm_agent.cli import agent_version
from wm_agent.config import Credentials, save_credentials
from wm_agent.http import CoreUnreachable

LABEL = install.AGENT_LABEL
SERVICE = f"gui/{os.getuid()}/{LABEL}"
DOMAIN = f"gui/{os.getuid()}"
SOURCE = "git+file:///scratch/repo@{tag}#subdirectory=pkg"
RECEIPT = Path(__file__).parent / "fixtures" / "uv-receipt.toml"


class FakeLaunchd:
    """The slice of launchctl, uv and docker the watchdog speaks, over three facts."""

    def __init__(self, tools: Path):
        self.loaded = True
        self.pid = 4242
        self.disabled = False
        self.tools = tools
        self.calls: list[list[str]] = []
        self.timeouts: list[tuple[list[str], float | None]] = []
        self.fail: set[str] = set()      # launchctl verbs that answer non-zero
        self.uv_rc = 0
        self.codesign_rc = 0
        self.on_call = None              # hook(argv) run before answering

    def __call__(self, argv, timeout=None, env=None):
        self.calls.append(list(argv))
        self.timeouts.append((list(argv), timeout))
        if self.on_call:
            self.on_call(argv)
        if argv[0] == launcher.CODESIGN:
            return self.codesign_rc, "" if self.codesign_rc == 0 else "code failed to satisfy\n"
        if argv[0] == "uv":
            if argv[1:3] == ["tool", "dir"]:
                return 0, str(self.tools) + "\n"
            return self.uv_rc, "Installed 1 package" if self.uv_rc == 0 else "uv exploded"
        verb = argv[1]
        if verb in self.fail:
            return 5, f"{verb} failed"
        if verb == "print":
            if not self.loaded:
                return 113, f'Could not find service "{LABEL}" in domain for user gui'
            body = f"{SERVICE} = {{\n\tactive count = 1\n"
            body += (f"\tstate = running\n\tpid = {self.pid}\n" if self.pid
                     else "\tstate = not running\n")
            return 0, body + "\tlast exit code = 0\n}\n"
        if verb == "print-disabled":
            mark = "disabled" if self.disabled else "enabled"
            return 0, f'disabled services = {{\n\t"com.apple.x" => enabled\n\t"{LABEL}" => {mark}\n}}\n'
        if verb == "kickstart":
            self.pid = 5000 + len(self.calls)
            return 0, ""
        if verb == "enable":
            self.disabled = False
        elif verb == "disable":
            self.disabled = True
        elif verb == "bootout":
            if not self.loaded:
                return 3, "Boot-out failed: 3: No such process"
            self.loaded, self.pid = False, None
        elif verb == "bootstrap":
            if self.loaded:
                return 5, "Bootstrap failed: 5: Input/output error"
            self.loaded, self.pid = True, 6000
        return 0, ""

    def verbs(self):
        return [c[1] for c in self.calls if c[0] == "launchctl"]

    def kicks(self):
        return [c for c in self.calls if c[:2] == ["launchctl", "kickstart"]]

    def of(self, name):
        return [c for c in self.calls if c[0] == name]


class FakeCore:
    """A core client as a dict of path -> answer. An int answer is that HTTP status with
    no body; an exception is raised the way the real client raises it."""

    def __init__(self):
        self.calls = []
        self.health = {"ok": True}
        self.agent_age = 5           # None: the heartbeat answer carries no age
        self.commands = []
        self.routes = {}

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        assert retry is False, "the watchdog tries a core call once"
        assert timeout == watchdog.REQUEST_TIMEOUT_SECONDS
        self.calls.append((method, path, body))
        answer = self.routes.get(path)
        if answer is None:
            if path == "/api/health":
                answer = self.health
            elif path == "/api/machine/watchdog/commands/claim":
                answer = {"command": self.commands.pop(0) if self.commands else None}
            elif path == "/api/machine/watchdog/heartbeat":
                answer = {"ok": True}
                if self.agent_age is not None:
                    answer["agent_age_seconds"] = self.agent_age
            else:
                answer = {"ok": True}
        if isinstance(answer, int):
            return answer, {}
        if isinstance(answer, BaseException):
            raise answer
        return 200, answer

    def posted(self, path):
        return [body for method, p, body in self.calls if method == "POST" and p == path]


class Clock:
    def __init__(self):
        self.mono = 10_000.0

    def advance(self, seconds):
        self.mono += seconds


@pytest.fixture(autouse=True)
def fake_tools(agent_env):
    """`uv` and `docker` recorders on PATH, beside the shared launchctl one."""
    fakes.install(agent_env.bin_dir, agent_env.fake_log, names=("uv", "docker"))


@pytest.fixture
def launchd(tmp_path):
    return FakeLaunchd(tmp_path / "uv-tools")


@pytest.fixture
def receipt(tmp_path):
    target = tmp_path / "uv-tools" / "mooring" / "uv-receipt.toml"
    target.parent.mkdir(parents=True)
    shutil.copy(RECEIPT, target)
    return target


@pytest.fixture
def core():
    return FakeCore()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def execs(monkeypatch):
    seen = []
    monkeypatch.setattr(watchdog.os, "execv", lambda path, argv: seen.append((path, list(argv))))
    return seen


def make(clock, launchd, core, *, client=True):
    return watchdog.Watchdog(core if client else None, LABEL, paths.state_dir(),
                             monotonic=lambda: clock.mono, wall=lambda: clock.mono,
                             run=launchd)


@pytest.fixture
def wd(clock, launchd, core):
    return make(clock, launchd, core)


def alive(age, clock):
    path = paths.alive_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    os.utime(path, (clock.mono - age, clock.mono - age))


def settled(core, clock, launchd):
    """A watchdog core has answered for the whole settle window, over a healthy agent -
    the only kind a staleness rule is believed from."""
    health, core.health = core.health, {"ok": True}
    dog = make(clock, launchd, core)
    alive(2, clock)
    dog.run_pass()
    clock.advance(watchdog.CORE_SETTLE_SECONDS)
    core.health = health
    return dog


def go_stale_remote(dog, core, clock, age):
    """Core now reports `age` for this machine; the watchdog reads it from the answer to
    its own beat, so one pass learns it and the next one acts on it."""
    core.agent_age = age
    alive(2, clock)
    dog.run_pass()
    clock.advance(10)
    alive(2, clock)


# --- the restart matrix -------------------------------------------------------

def test_a_healthy_agent_is_left_alone(wd, launchd, clock):
    alive(3, clock)
    for _ in range(3):
        wd.run_pass()
        clock.advance(10)
    assert launchd.kicks() == []


def test_a_loaded_job_with_no_process_is_restarted_once_it_stays_gone(wd, launchd, clock):
    """launchd itself restarts a crashed agent within its 30-second throttle, so the
    watchdog waits that out before it spends a restart on it."""
    launchd.pid = None
    wd.run_pass()
    assert launchd.kicks() == []
    clock.advance(30)
    wd.run_pass()
    assert launchd.kicks() == []
    clock.advance(31)
    wd.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]


def test_a_stale_alive_file_restarts_only_on_the_second_consecutive_check(
        launchd, core, clock):
    dog = settled(core, clock, launchd)
    alive(301, clock)
    dog.run_pass()
    assert launchd.kicks() == []
    clock.advance(10)
    alive(311, clock)
    dog.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]


def test_hung_agent_alive_file_triggers_kickstart(launchd, core, clock):
    """Core has answered for 300 s and the alive file is 400 s old on two checks."""
    dog = settled(core, clock, launchd)
    for _ in range(2):
        alive(400, clock)
        dog.run_pass()
        clock.advance(10)
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]


def test_a_fresh_check_in_between_resets_the_stale_count(launchd, core, clock):
    dog = settled(core, clock, launchd)
    alive(301, clock)
    dog.run_pass()
    clock.advance(10)
    alive(1, clock)
    dog.run_pass()
    clock.advance(10)
    alive(400, clock)
    dog.run_pass()
    assert launchd.kicks() == []


def test_a_core_outage_does_not_make_a_slow_agent_look_hung(launchd, core, clock):
    """Against a core that drops packets every agent call waits out its retries, so a
    healthy loop comes round every ~9 minutes and its alive file goes past 300 s. The
    watchdog's own health read failing is the tell: the slowness is the outage's, and a
    restart would only buy a new agent the same wait."""
    dog = settled(core, clock, launchd)
    core.routes["/api/health"] = CoreUnreachable("TimeoutError")
    for age in range(400, 1400, 60):
        alive(age, clock)
        dog.run_pass()
        clock.advance(60)
    assert launchd.kicks() == []


def test_a_5xx_health_read_is_an_unsettled_core(launchd, core, clock):
    dog = settled(core, clock, launchd)
    core.routes["/api/health"] = 503
    for age in range(400, 1000, 60):
        alive(age, clock)
        dog.run_pass()
        clock.advance(60)
    assert launchd.kicks() == []


def test_after_an_outage_the_alive_rule_waits_for_the_core_to_settle(launchd, core, clock):
    """The agent's loop may still be inside calls it started during the outage; it gets
    the settle window to come round before it is judged. One that stays stale past it is
    still restarted."""
    dog = settled(core, clock, launchd)
    core.routes["/api/health"] = CoreUnreachable("TimeoutError")
    alive(600, clock)
    dog.run_pass()
    del core.routes["/api/health"]
    for _ in range(watchdog.CORE_SETTLE_SECONDS // 10):
        clock.advance(10)
        alive(700, clock)
        dog.run_pass()
    assert launchd.kicks() == []
    for _ in range(2):      # settled now, and two stale checks in a row
        clock.advance(10)
        alive(700, clock)
        dog.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]


def test_a_stale_remote_heartbeat_restarts_a_locally_fresh_agent(launchd, core, clock):
    """The loop comes round but the beat never lands: the alive file alone would call
    this agent healthy for ever."""
    dog = settled(core, clock, launchd)
    go_stale_remote(dog, core, clock, 901)
    dog.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]


def test_remote_staleness_uses_the_heartbeat_answer(launchd, core, clock):
    dog = settled(core, clock, launchd)
    go_stale_remote(dog, core, clock, 1000)
    dog.run_pass()
    assert len(launchd.kicks()) == 1
    # A core whose heartbeat answer has no age leaves the rule inactive.
    core.agent_age = None
    other = settled(core, clock, launchd)
    for _ in range(3):
        alive(2, clock)
        other.run_pass()
        clock.advance(10)
    assert len(launchd.kicks()) == 1


def test_the_health_read_alone_never_says_the_remote_beat_is_stale(launchd, core, clock):
    dog = settled(core, clock, launchd)
    core.agent_age = None
    core.health = {"ok": True, "agent_age_seconds": 5000}
    for _ in range(3):
        alive(2, clock)
        dog.run_pass()
        clock.advance(10)
    assert launchd.kicks() == []


def test_a_watchdog_that_just_started_does_not_trust_an_old_remote_heartbeat(
        launchd, core, clock):
    """Both jobs start at login. After the Mac was off for more than 15 minutes, the age
    core holds is that old until the new agent's first beat lands - after its handshake,
    reconcile and resume calls. A restart then kills it mid-start and spends one of the
    hour's three."""
    alive(2, clock)
    core.agent_age = 5000
    dog = make(clock, launchd, core)
    for _ in range(watchdog.CORE_SETTLE_SECONDS // 10):
        dog.run_pass()
        clock.advance(10)
        alive(2, clock)
    assert launchd.kicks() == []
    dog.run_pass()       # a beat that never lands at all is still a hang
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]


def test_a_core_back_from_an_outage_is_not_read_as_a_hung_agent(launchd, core, clock):
    """The age core reports after a long outage is the outage's, and the agent's next
    beat is up to a beat period away - the 10-second poll usually reads the stale age
    first."""
    dog = settled(core, clock, launchd)
    core.routes["/api/health"] = CoreUnreachable("TimeoutError")
    alive(2, clock)
    dog.run_pass()
    del core.routes["/api/health"]
    core.agent_age = 1200
    for _ in range(3):
        clock.advance(10)
        alive(2, clock)
        dog.run_pass()
    assert launchd.kicks() == []


def test_a_stale_remote_heartbeat_is_not_trusted_when_the_core_is_unreachable(
        wd, launchd, core, clock):
    alive(2, clock)
    core.agent_age = 5000
    core.routes["/api/health"] = CoreUnreachable("TimeoutError")
    for _ in range(3):
        wd.run_pass()
        clock.advance(10)
    assert launchd.kicks() == []


def test_a_heartbeat_that_never_existed_is_not_stale(wd, launchd, core, clock):
    alive(2, clock)
    core.agent_age = None
    for _ in range(3):
        wd.run_pass()
        clock.advance(10)
    assert launchd.kicks() == []


@pytest.mark.parametrize("condition", ["disabled", "crashloop", "unloaded"])
def test_an_agent_the_owner_stopped_or_the_fuse_stopped_is_never_restarted(
        wd, launchd, core, clock, condition):
    if condition == "disabled":
        launchd.disabled = True
    elif condition == "crashloop":
        fuse.crashloop_path().parent.mkdir(parents=True, exist_ok=True)
        fuse.crashloop_path().write_text("5 starts")
        launchd.pid = None
    else:
        launchd.loaded, launchd.pid = False, None
    core.agent_age = 5000
    alive(5000, clock)
    for _ in range(10):
        wd.run_pass()
        clock.advance(60)
    assert launchd.kicks() == []


def test_a_restart_is_given_time_to_land_before_another(launchd, core, clock):
    """The age core reports stays stale until the new agent's first beat arrives, and a
    second restart in that gap would kill it mid-start."""
    dog = settled(core, clock, launchd)
    go_stale_remote(dog, core, clock, 901)
    dog.run_pass()
    for _ in range(5):
        clock.advance(10)
        dog.run_pass()
    assert len(launchd.kicks()) == 1
    clock.advance(watchdog.RESTART_GRACE_SECONDS)
    dog.run_pass()
    assert len(launchd.kicks()) == 2


def test_each_restart_is_recorded_as_an_event(launchd, core, clock):
    dog = settled(core, clock, launchd)
    go_stale_remote(dog, core, clock, 901)
    dog.run_pass()
    events = core.posted("/api/machine/watchdog/events")
    assert [e["type"] for e in events] == ["restarted"]
    assert "901" in events[0]["payload"]["reason"]


# --- the budget -------------------------------------------------------------

def _hung(dog, core, clock):
    go_stale_remote(dog, core, clock, 5000)


def test_three_restarts_an_hour_then_it_gives_up_once(launchd, core, clock):
    dog = settled(core, clock, launchd)
    _hung(dog, core, clock)
    for _ in range(20):
        dog.run_pass()
        clock.advance(watchdog.RESTART_GRACE_SECONDS + 1)
        alive(2, clock)
    assert len(launchd.kicks()) == watchdog.RESTART_BUDGET == 3
    gave_up = [e for e in core.posted("/api/machine/watchdog/events") if e["type"] == "gave_up"]
    assert len(gave_up) == 1
    assert core.posted("/api/machine/watchdog/heartbeat")[-1]["state"]["gave_up"] is True


def test_crash_loop_fuse_stops_after_three_restarts_in_an_hour(launchd, core, clock):
    dog = settled(core, clock, launchd)
    _hung(dog, core, clock)
    for _ in range(3):
        dog.run_pass()
        clock.advance(watchdog.RESTART_GRACE_SECONDS + 1)
        alive(2, clock)
    assert len(launchd.kicks()) == 3
    for _ in range(3):      # the fourth needed restart
        dog.run_pass()
        clock.advance(watchdog.RESTART_GRACE_SECONDS + 1)
        alive(2, clock)
    assert len(launchd.kicks()) == 3
    events = core.posted("/api/machine/watchdog/events")
    assert [e["type"] for e in events].count("gave_up") == 1


def test_having_given_up_it_stays_given_up_after_the_hour(launchd, core, clock):
    dog = settled(core, clock, launchd)
    _hung(dog, core, clock)
    for _ in range(5):
        dog.run_pass()
        clock.advance(watchdog.RESTART_GRACE_SECONDS + 1)
    clock.advance(2 * watchdog.RESTART_WINDOW_SECONDS)
    alive(2, clock)
    dog.run_pass()
    assert len(launchd.kicks()) == 3


def test_an_owner_start_gives_the_budget_back(launchd, core, clock):
    dog = settled(core, clock, launchd)
    _hung(dog, core, clock)
    for _ in range(5):
        dog.run_pass()
        clock.advance(watchdog.RESTART_GRACE_SECONDS + 1)
    assert len(launchd.kicks()) == 3
    core.commands.append({"id": 9, "command": "start"})
    dog.run_pass()
    clock.advance(watchdog.RESTART_GRACE_SECONDS + 1)
    alive(2, clock)
    dog.run_pass()
    assert len(launchd.kicks()) == 5      # the start's own kick + one automatic


# --- owner commands -----------------------------------------------------------

def _result(core, command_id):
    return core.posted(f"/api/machine/watchdog/commands/{command_id}/result")


def test_start_enables_clears_the_fuse_and_bootstraps(wd, launchd, core):
    launchd.loaded, launchd.pid, launchd.disabled = False, None, True
    breadcrumb = fuse.crashloop_path()
    breadcrumb.parent.mkdir(parents=True, exist_ok=True)
    breadcrumb.write_text("5 starts")
    seen_fuse = []

    def check(argv):
        if argv[:2] == ["launchctl", "bootstrap"]:
            seen_fuse.append(breadcrumb.exists())

    launchd.on_call = check
    core.commands.append({"id": 1, "command": "start"})
    wd.run_pass()
    assert ["launchctl", "enable", SERVICE] in launchd.calls
    bootstrap = [c for c in launchd.calls if c[:2] == ["launchctl", "bootstrap"]]
    assert bootstrap == [["launchctl", "bootstrap", DOMAIN,
                          str(Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist")]]
    assert seen_fuse == [False], "the fuse must be gone before the agent starts"
    assert launchd.verbs().index("enable") < launchd.verbs().index("bootstrap")
    result = _result(core, 1)
    assert result[0]["status"] == "done"
    assert "agent.crashloop" in result[0]["detail"]


def test_start_on_a_loaded_job_kicks_it_without_killing_it(wd, launchd, core):
    launchd.pid = None
    core.commands.append({"id": 2, "command": "start"})
    wd.run_pass()
    assert ["launchctl", "kickstart", SERVICE] in launchd.calls
    assert _result(core, 2)[0]["status"] == "done"


def test_stop_disables_then_boots_out(wd, launchd, core, clock):
    core.commands.append({"id": 3, "command": "stop"})
    wd.run_pass()
    verbs = launchd.verbs()
    assert verbs.index("disable") < verbs.index("bootout")
    assert ["launchctl", "bootout", SERVICE] in launchd.calls
    assert _result(core, 3)[0]["status"] == "done"
    # and a stopped agent stays stopped
    core.agent_age = 5000
    clock.advance(600)
    wd.run_pass()
    assert launchd.kicks() == []


def test_stop_of_a_job_that_is_not_loaded_is_still_done(wd, launchd, core):
    launchd.loaded, launchd.pid = False, None
    core.commands.append({"id": 4, "command": "stop"})
    wd.run_pass()
    assert _result(core, 4)[0]["status"] == "done"


def test_restart_kicks_with_kill(wd, launchd, core):
    core.commands.append({"id": 5, "command": "restart"})
    wd.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]
    assert _result(core, 5)[0]["status"] == "done"


def test_restart_clears_a_blown_fuse_and_marks_the_start_commanded(wd, launchd, core):
    fuse.crashloop_path().parent.mkdir(parents=True, exist_ok=True)
    fuse.crashloop_path().write_text("5 starts")
    core.commands.append({"id": 6, "command": "restart"})
    wd.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]
    assert not fuse.crashloop_path().exists()
    assert fuse.commanded_path().exists()
    assert _result(core, 6)[0]["status"] == "done"


def test_an_unknown_command_fails_rather_than_guessing(wd, core):
    core.commands.append({"id": 7, "command": "reboot"})
    wd.run_pass()
    assert _result(core, 7)[0]["status"] == "failed"


def test_a_command_that_raises_still_gets_a_failed_result(wd, core, monkeypatch):
    def boom(self):
        raise PermissionError("agent.crashloop: operation not permitted")

    monkeypatch.setattr(watchdog.Watchdog, "start", boom)
    core.commands.append({"id": 12, "command": "start"})
    wd.run_pass()
    result = _result(core, 12)[0]
    assert result["status"] == "failed"
    assert "operation not permitted" in result["detail"]


# --- update -----------------------------------------------------------------------

def test_install_source_reads_the_mooring_receipt(wd, receipt):
    assert wd.install_source() == SOURCE


def test_install_source_without_a_receipt_raises(wd, launchd):
    with pytest.raises(RuntimeError):
        wd.install_source()


def test_update_installs_the_named_tag_restarts_the_agent_and_reexecs(
        wd, launchd, core, receipt, monkeypatch, agent_env):
    for name in ("mooring", "wm"):
        cli = agent_env.bin_dir / name
        cli.write_text("#!/bin/sh\n")
        cli.chmod(0o755)
    wm = agent_env.bin_dir / "mooring"
    order = []

    def note(argv):
        if argv[:3] == ["uv", "tool", "install"]:
            order.append("install")
        elif argv[1:3] == ["kickstart", "-k"]:
            order.append("kick")

    launchd.on_call = note
    real_request = core.request

    def recording(method, path, body=None, **kwargs):
        if path == "/api/machine/watchdog/commands/8/result":
            order.append("result")
        return real_request(method, path, body, **kwargs)

    core.request = recording
    monkeypatch.setattr(watchdog.os, "execv",
                        lambda path, argv: order.append(("exec", path, argv)))
    core.commands.append({"id": 8, "command": "update", "args": {"tag": "v0.2.0"}})
    wd.run_pass()
    installs = launchd.of("uv")
    assert ["uv", "tool", "install", "--force", "git+file:///scratch/repo@v0.2.0#subdirectory=pkg"] \
        in installs
    timeouts = {tuple(a): t for a, t in launchd.timeouts}
    assert timeouts[tuple(installs[-1])] == watchdog.INSTALL_TIMEOUT_SECONDS
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]
    assert order == ["install", "kick", "result", ("exec", str(wm), [str(wm), "watchdog"])]
    result = _result(core, 8)[0]
    assert result["status"] == "done"
    assert not (paths.state_dir() / "watchdog.results.json").exists()


@pytest.mark.parametrize("tag", ["main", "v1.2", "v1.2.3-rc1", "1.2.3", "v1.2.3\n", "v1.2.3 ",
                                 "v١.2.3", "", "v1.2.3@evil"])
def test_update_refuses_a_non_tag_ref(wd, launchd, core, receipt, execs, tag):
    core.commands.append({"id": 20, "command": "update", "args": {"tag": tag}})
    wd.run_pass()
    result = _result(core, 20)[0]
    assert result["status"] == "failed"
    assert "not a release tag" in result["detail"]
    assert launchd.of("uv") == []
    assert execs == []


def test_update_without_a_tag_argument_is_refused(wd, launchd, core, receipt, execs):
    core.commands.append({"id": 21, "command": "update"})
    wd.run_pass()
    assert _result(core, 21)[0]["status"] == "failed"
    assert launchd.of("uv") == [] and execs == []


def test_an_update_with_no_readable_install_source_installs_nothing(
        wd, launchd, core, execs):
    core.commands.append({"id": 22, "command": "update", "args": {"tag": "v0.2.0"}})
    wd.run_pass()
    result = _result(core, 22)[0]
    assert result["status"] == "failed"
    assert [c for c in launchd.of("uv") if c[1:3] == ["tool", "install"]] == []
    assert execs == []


def test_a_failed_install_is_reported_failed_and_restarts_nothing(
        wd, launchd, core, receipt, execs):
    launchd.uv_rc = 2
    core.commands.append({"id": 10, "command": "update", "args": {"tag": "v0.2.0"}})
    wd.run_pass()
    result = _result(core, 10)[0]
    assert result["status"] == "failed"
    assert "uv exploded" in result["detail"]
    assert launchd.kicks() == []
    assert execs == []


def test_a_result_the_network_lost_is_posted_again_on_the_next_pass(wd, core, clock):
    """Core never expires a claimed row, so a result POST lost to a 502 must be posted again
    or the command shows as running for ever."""
    path = "/api/machine/watchdog/commands/15/result"
    core.routes[path] = 502
    core.commands.append({"id": 15, "command": "restart"})
    wd.run_pass()
    assert len(_result(core, 15)) == 1
    del core.routes[path]
    clock.advance(10)
    wd.run_pass()
    assert [r["status"] for r in _result(core, 15)] == ["done", "done"]
    clock.advance(10)
    wd.run_pass()
    assert len(_result(core, 15)) == 2       # delivered, so never again


def test_a_lost_update_result_survives_the_re_exec(
        wd, launchd, core, receipt, execs, clock):
    """Update re-executes the watchdog straight after posting its result, so a result
    kept only in memory would die with the process that lost it."""
    path = "/api/machine/watchdog/commands/16/result"
    core.routes[path] = CoreUnreachable("TimeoutError")
    core.commands.append({"id": 16, "command": "update", "args": {"tag": "v0.2.0"}})
    wd.run_pass()
    assert len(execs) == 1
    del core.routes[path]
    make(clock, launchd, core).run_pass()                   # the re-executed process
    assert [r["status"] for r in _result(core, 16)] == ["done", "done"]


def test_a_result_core_refuses_is_not_posted_again(wd, core, clock):
    """A 4xx is core's answer about that command, not a lost post."""
    core.routes["/api/machine/watchdog/commands/17/result"] = 409
    core.commands.append({"id": 17, "command": "restart"})
    wd.run_pass()
    clock.advance(10)
    wd.run_pass()
    assert len(_result(core, 17)) == 1


def _install_unloads(launchd, rc):
    """`uv tool install` as it leaves the job unloaded."""
    def fake(argv, timeout=None, env=None):
        if argv[:3] == ["uv", "tool", "install"]:
            launchd.calls.append(list(argv))
            launchd.loaded, launchd.pid = False, None
            return rc, "installed"
        return launchd(argv, timeout, env)
    return fake


def test_an_install_that_left_an_enabled_agent_unloaded_is_loaded_again(
        launchd, core, clock, receipt, execs):
    """Not loaded reads as an owner's stop to `restart_reason`, so nothing after this
    Update would ever have brought the agent back."""
    dog = make(clock, launchd, core)
    dog.run = _install_unloads(launchd, 0)
    core.commands.append({"id": 13, "command": "update", "args": {"tag": "v0.2.0"}})
    dog.run_pass()
    assert launchd.loaded and launchd.pid
    assert "bootstrap" in launchd.verbs()
    assert launchd.kicks() == []
    result = _result(core, 13)[0]
    assert result["status"] == "done"
    assert "bootstrap: rc=0" in result["detail"]


def test_an_update_leaves_a_stopped_agent_stopped(launchd, core, clock, receipt, execs):
    launchd.disabled = True
    dog = make(clock, launchd, core)
    dog.run = _install_unloads(launchd, 0)
    core.commands.append({"id": 14, "command": "update", "args": {"tag": "v0.2.0"}})
    dog.run_pass()
    assert not launchd.loaded
    assert "bootstrap" not in launchd.verbs()
    assert launchd.kicks() == []


def test_an_update_over_an_unanswered_launchd_neither_loads_nor_kicks_and_says_so(
        launchd, core, clock, receipt, execs):
    dog = make(clock, launchd, core)
    unloads = _install_unloads(launchd, 0)
    installed = []

    def run(argv, timeout=None, env=None):
        if installed and argv[:2] == ["launchctl", "print"]:
            launchd.calls.append(list(argv))
            return watchdog.TIMED_OUT, f"timed out after {timeout}s"
        if argv[:3] == ["uv", "tool", "install"]:
            installed.append(True)
        return unloads(argv, timeout, env)

    dog.run = run
    core.commands.append({"id": 15, "command": "update", "args": {"tag": "v0.2.0"}})
    dog.run_pass()
    assert "bootstrap" not in launchd.verbs()
    assert launchd.kicks() == []
    result = _result(core, 15)[0]
    assert result["status"] == "done"
    assert "the agent was neither loaded nor restarted: launchctl did not answer in time" in (
        result["detail"])


def test_an_unknown_launchd_reading_is_never_acted_on_and_is_written_as_null(
        launchd, core, clock):
    dog = make(clock, launchd, core)
    dog.run = hung(launchd, "print", "print-disabled")
    launchd.pid = None
    core.agent_age = 5000
    alive(5000, clock)
    for _ in range(10):
        dog.run_pass()
        clock.advance(60)
    assert launchd.kicks() == []
    written = json.loads(paths.watchdog_status_path().read_text())["agent"]
    assert {key: written[key] for key in ("loaded", "running", "pid", "enabled")} == {
        "loaded": None, "running": None, "pid": None, "enabled": None}


def test_an_unknown_pass_holds_the_no_process_clock(launchd, core, clock):
    """A pass launchd did not fully answer neither starts nor resets the 60 s wait."""
    dog = make(clock, launchd, core)
    launchd.pid = None
    dog.run_pass()
    clock.advance(30)
    dog.run = hung(launchd, "print-disabled")
    dog.run_pass()
    dog.run = launchd
    clock.advance(31)
    dog.run_pass()
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]


def test_reexec_prefers_mooring_then_wm(wd, execs, monkeypatch, tmp_path):
    clis = {}
    for name in ("mooring", "wm"):
        clis[name] = tmp_path / f"{name}-bin" / name
        clis[name].parent.mkdir()
        clis[name].write_text("#!/bin/sh\n")
        clis[name].chmod(0o755)
    monkeypatch.setenv("PATH", f"{clis['wm'].parent}{os.pathsep}{clis['mooring'].parent}")
    wd.reexec()
    monkeypatch.setenv("PATH", str(clis["wm"].parent))
    wd.reexec()
    assert execs == [(str(clis["mooring"]), [str(clis["mooring"]), "watchdog"]),
                     (str(clis["wm"]), [str(clis["wm"]), "watchdog"])]


def test_a_reexec_through_the_launcher_hands_its_pid_to_the_new_watchdog(wd, monkeypatch):
    # set, then removed, so that the test's environment is restored afterwards
    monkeypatch.setenv(launcher.PID_ENV, "0")
    monkeypatch.delenv(launcher.PID_ENV)
    seen = []
    monkeypatch.setattr(watchdog.os, "execv",
                        lambda path, argv: seen.append(os.environ.get(launcher.PID_ENV)))
    wd.reexec()
    wd.launcher_pid = 4320
    wd.reexec()
    assert seen == [None, "4320"]
    new = watchdog.Watchdog(None, LABEL, paths.state_dir(), launcher_pid=launcher.take_pid())
    assert new.launcher_pid == 4320


def test_reexec_without_wm_on_the_path_uses_argv0(wd, execs, monkeypatch):
    monkeypatch.setattr(watchdog.shutil, "which", lambda name: None)
    wd.reexec()
    wm = str(Path(sys.argv[0]).resolve())
    assert execs == [(wm, [wm, "watchdog"])]


# --- a core that does not have the routes yet -----------------------------------

def test_a_core_without_the_watchdog_routes_is_tolerated(launchd, core, clock):
    for path in ("commands/claim", "heartbeat", "events"):
        core.routes[f"/api/machine/watchdog/{path}"] = 404
    dog = settled(core, clock, launchd)
    alive(2, clock)
    launchd.pid = None
    dog.run_pass()
    clock.advance(61)
    dog.run_pass()
    assert len(launchd.kicks()) == 1    # local duty goes on regardless


def test_a_mac_without_credentials_still_watches_locally(launchd, core, clock):
    dog = make(clock, launchd, core, client=False)
    launchd.pid = None
    dog.run_pass()
    clock.advance(61)
    dog.run_pass()
    assert len(launchd.kicks()) == 1
    assert core.calls == []


# --- the heartbeat --------------------------------------------------------------

def test_every_pass_beats_with_what_it_saw(wd, core, clock):
    alive(7, clock)
    wd.run_pass()
    clock.advance(10)
    wd.run_pass()
    beats = core.posted("/api/machine/watchdog/heartbeat")
    assert len(beats) == 2
    beat = beats[-1]
    assert set(beat) == {"version", "pid", "state"}
    assert beat["version"] and beat["pid"] == os.getpid()
    agent = beat["state"]["agent"]
    assert agent["loaded"] is True and agent["running"] is True
    assert agent["pid"] == 4242 and agent["enabled"] is True
    assert agent["crashloop"] is False
    assert agent["alive_age_seconds"] == 17
    for key in ("last_action", "gave_up", "restarts_last_hour"):
        assert key in beat["state"]


def test_the_heartbeat_carries_the_last_action(wd, core):
    core.commands.append({"id": 11, "command": "restart"})
    wd.run_pass()
    last = core.posted("/api/machine/watchdog/heartbeat")[-1]["state"]["last_action"]
    assert last["action"] == "restart" and last["ok"] is True
    assert last["actor"] == "owner"


# --- no docker ----------------------------------------------------------------------

def test_a_full_pass_never_calls_docker(wd, launchd, core, clock, agent_env):
    for _ in range(3):
        wd.run_pass()
    assert launchd.of("docker") == []
    assert fakes.calls(agent_env.fake_log, "docker") == []
    assert "last_prune" not in core.posted("/api/machine/watchdog/heartbeat")[-1]["state"]


# --- reading launchctl, running commands -------------------------------------------

def test_print_disabled_is_read_in_both_spellings():
    assert watchdog.is_disabled(f'\t"{LABEL}" => disabled\n')
    assert watchdog.is_disabled(f'\t"{LABEL}" => true\n')
    assert not watchdog.is_disabled(f'\t"{LABEL}" => enabled\n')
    assert not watchdog.is_disabled(f'\t"{LABEL}" => false\n')
    assert not watchdog.is_disabled(f'\t"{LABEL}.x" => disabled\n')
    assert not watchdog.is_disabled("")


def test_job_state_reads_loaded_pid_and_disabled(launchd):
    assert watchdog.job_state(LABEL, run=launchd) == {
        "loaded": True, "running": True, "pid": 4242, "enabled": True}
    launchd.pid, launchd.disabled = None, True
    assert watchdog.job_state(LABEL, run=launchd) == {
        "loaded": True, "running": False, "pid": None, "enabled": False}
    assert launchd.calls == [["launchctl", "print", SERVICE],
                             ["launchctl", "print-disabled", DOMAIN]] * 2


def test_job_state_not_loaded(launchd):
    launchd.loaded, launchd.pid = False, None
    assert watchdog.job_state(LABEL, run=launchd) == {
        "loaded": False, "running": False, "pid": None, "enabled": True}
    other = "com.example.other"
    assert watchdog.job_state(other, run=launchd)["enabled"] is True
    assert launchd.calls[-2] == ["launchctl", "print", f"{DOMAIN}/{other}"]


def hung(launchd, *verbs):
    """`launchd`, with these launchctl verbs timing out."""
    def run(argv, timeout=None, env=None):
        if argv[0] == "launchctl" and argv[1] in verbs:
            launchd.calls.append(list(argv))
            return watchdog.TIMED_OUT, f"timed out after {timeout}s"
        return launchd(argv, timeout, env)
    return run


def test_job_state_reads_a_launchctl_timeout_as_unknown_never_false(launchd):
    assert watchdog.job_state(LABEL, run=hung(launchd, "print", "print-disabled")) == {
        "loaded": None, "running": None, "pid": None, "enabled": None}
    assert watchdog.job_state(LABEL, run=hung(launchd, "print")) == {
        "loaded": None, "running": None, "pid": None, "enabled": True}
    assert watchdog.job_state(LABEL, run=hung(launchd, "print-disabled")) == {
        "loaded": True, "running": True, "pid": 4242, "enabled": None}


def test_the_pid_is_read_from_the_service_block():
    assert watchdog.parse_pid("\tstate = running\n\tpid = 812\n") == 812
    assert watchdog.parse_pid("\tstate = not running\n") is None


def test_run_never_raises():
    assert watchdog.run(["wm-no-such-binary-xyz"])[0] == 127
    assert watchdog.run(["sleep", "5"], timeout=0.2)[0] == 124
    assert watchdog.run(["echo", "hi"]) == (0, "hi\n")


# --- main -------------------------------------------------------------------------

def test_main_builds_a_client_with_the_request_timeout(monkeypatch):
    save_credentials(Credentials("https://core.example", 3, "tok"))
    built = []

    class Recorder:
        def __init__(self, client, label, state_dir, *, launcher_pid=None):
            built.append((client, label, state_dir))

        def run_forever(self):
            pass

    monkeypatch.setattr(watchdog, "Watchdog", Recorder)
    assert watchdog.main([]) == 0
    client, label, state_dir = built[0]
    assert client.server == "https://core.example"
    assert client.timeout == watchdog.REQUEST_TIMEOUT_SECONDS
    assert label == LABEL and state_dir == paths.state_dir()


def test_main_without_credentials_watches_locally(monkeypatch):
    built = []

    class Recorder:
        def __init__(self, client, label, state_dir, *, launcher_pid=None):
            built.append(client)

        def run_forever(self):
            pass

    monkeypatch.setattr(watchdog, "Watchdog", Recorder)
    assert watchdog.main([]) == 0
    assert built == [None]


def test_a_start_command_on_a_tripped_fuse_lets_the_agent_start(wd, launchd, core):
    for i in range(fuse.MAX_STARTS + 1):
        fuse.record_start(1000.0 + i)
    assert fuse.crashloop_path().exists()
    core.commands.append({"id": 20, "command": "start"})
    wd.run_pass()
    assert not fuse.crashloop_path().exists()
    assert fuse.record_start(wd.wall()) is True      # the agent's own start is allowed
    assert not fuse.crashloop_path().exists()


def test_six_commanded_restarts_in_ten_minutes_never_trip_the_fuse(wd, launchd, core, clock):
    for n in range(6):
        core.commands.append({"id": 30 + n, "command": "restart"})
        wd.run_pass()
        assert fuse.record_start(wd.wall()) is True   # what the restarted agent asks
        clock.advance(60)
    assert not fuse.crashloop_path().exists()


# --- failure summaries -----------------------------------------------------------------------

def _named(name="MacBook"):
    statefile.write_json(paths.status_path(), {"machine_name": name})


def _bad_tag(launchd, core, receipt):
    core.commands.append({"id": 30, "command": "update", "args": {"tag": "main"}})


def _no_source(launchd, core, receipt):
    receipt.unlink()
    core.commands.append({"id": 30, "command": "update", "args": {"tag": "v0.2.0"}})


def _install_fails(launchd, core, receipt):
    launchd.uv_rc = 2
    core.commands.append({"id": 30, "command": "update", "args": {"tag": "v0.2.0"}})


def _restart_unloaded(launchd, core, receipt):
    launchd.loaded, launchd.pid = False, None
    core.commands.append({"id": 30, "command": "restart"})


def _launchd_silent(launchd, core, receipt):
    core.commands.append({"id": 30, "command": "restart"})


def _refused(command, verb):
    def arrange(launchd, core, receipt):
        launchd.fail = {verb}
        core.commands.append({"id": 30, "command": command})
    return arrange


def _step_hangs(command, verb, *, loaded=True, disabled=False):
    def arrange(launchd, core, receipt):
        launchd.loaded, launchd.disabled = loaded, disabled
        launchd.pid = 4242 if loaded else None
        launchd.hang = verb
        core.commands.append({"id": 30, "command": command})
    return arrange


FAILURES = [
    pytest.param(_bad_tag, "That is not a release tag.", id="bad_tag"),
    pytest.param(_no_source, "The Mac cannot tell where the agent was installed from.",
                 id="no_install_source"),
    pytest.param(_install_fails,
                 f"Installing the release failed. MacBook still runs {agent_version()}.",
                 id="install_failed"),
    pytest.param(_restart_unloaded, "The agent is not loaded - start it instead.",
                 id="not_loaded"),
    pytest.param(_launchd_silent, "launchd on MacBook did not answer.", id="launchd_unanswered"),
    pytest.param(_refused("restart", "kickstart"), "macOS refused to restart the agent.",
                 id="restart_refused"),
    pytest.param(_refused("stop", "disable"), "macOS refused to stop the agent.",
                 id="stop_refused"),
    pytest.param(_refused("start", "kickstart"), "macOS refused to start the agent.",
                 id="start_refused"),
    pytest.param(_step_hangs("restart", "kickstart"), "launchd on MacBook did not answer.",
                 id="hung_kickstart"),
    pytest.param(_step_hangs("start", "bootstrap", loaded=False), "launchd on MacBook did not answer.",
                 id="hung_bootstrap"),
    pytest.param(_step_hangs("stop", "bootout"), "launchd on MacBook did not answer.",
                 id="hung_bootout"),
]


@pytest.mark.parametrize(("arrange", "expected"), FAILURES)
def test_summary_for_each_failure(launchd, core, clock, receipt, execs, arrange, expected):
    _named()
    arrange(launchd, core, receipt)
    dog = make(clock, launchd, core)
    if expected == "launchd on MacBook did not answer.":
        dog.run = hung(launchd, getattr(launchd, "hang", "print"))
    dog.run_pass()
    result = _result(core, 30)[0]
    assert result["status"] == "failed"
    assert result["summary"] == expected
    assert len(result["summary"]) <= 160


def test_the_summary_names_this_mac_when_the_agent_never_wrote_a_name(
        wd, launchd, core, receipt, execs):
    wd.run = hung(launchd, "print")
    core.commands.append({"id": 30, "command": "restart"})
    wd.run_pass()
    assert _result(core, 30)[0]["summary"] == "launchd on This Mac did not answer."


def test_the_summary_is_capped():
    line = watchdog.failure_summary("launchd_unanswered", command="start",
                                    old_version="0.5.0", machine="M" * 300)
    assert len(line) == 160


def test_a_failure_with_no_sentence_has_no_summary(wd, core):
    core.commands.append({"id": 30, "command": "reboot"})
    wd.run_pass()
    assert _result(core, 30)[0]["summary"] is None
    assert watchdog.failure_summary(None, command="start", old_version="1", machine="M") is None


def test_no_summary_on_success(wd, launchd, core, receipt, execs):
    core.commands.append({"id": 31, "command": "restart"})
    wd.run_pass()
    assert _result(core, 31)[0] == {"status": "done", "detail": _result(core, 31)[0]["detail"],
                                    "summary": None}


def test_a_lost_result_keeps_its_summary(wd, core, clock):
    core.routes["/api/machine/watchdog/commands/33/result"] = 502
    core.commands.append({"id": 33, "command": "reboot"})
    wd.run_pass()
    stored = json.loads((paths.state_dir() / "watchdog.results.json").read_text())
    assert [row["id"] for row in stored] == [33]
    assert "summary" in stored[0]


# --- the launcher -------------------------------------------------------------------------

WM = "/Users/owner/.local/bin/mooring"


def _installed_app(folder: Path | None = None, name: str = "Mooring.app") -> Path:
    path = Path(str((folder or launcher.SYSTEM_APPLICATIONS) / name) + launcher.SUFFIX)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def _through(path: Path | None, *labels: str) -> None:
    for label in labels or (install.AGENT_LABEL, install.WATCHDOG_LABEL):
        install.write_plist(label, WM, path)


def _program(label: str) -> list[str]:
    return launcher.program_arguments(install.plist_path(label))


def _remove_app(path: Path) -> None:
    shutil.rmtree(path.parents[2])


def _heal(dog):
    """The heal acts on the second pass in a row that finds the launcher gone."""
    for _ in range(watchdog.HEAL_PASSES - 1):
        assert dog.heal_launcher() is None
    return dog.heal_launcher()


def test_self_heal_rewrites_both_plists_and_reloads_the_agent(wd, launchd, clock):
    path = _installed_app()
    _through(path)
    alive(2, clock)
    wd.run_pass()
    assert launchd.of(launcher.CODESIGN) == []
    _remove_app(path)
    launchd.calls.clear()
    alive(2, clock)
    wd.run_pass()
    assert _program(install.AGENT_LABEL)[0] == str(path)       # one pass is not enough
    assert "bootout" not in launchd.verbs()
    alive(2, clock)
    wd.run_pass()
    assert _program(install.AGENT_LABEL) == [WM, "agent"]
    assert _program(install.WATCHDOG_LABEL) == [WM, "watchdog"]
    assert [c for c in launchd.calls if c[1] in ("bootout", "bootstrap")] == [
        ["launchctl", "bootout", SERVICE],
        ["launchctl", "bootstrap", DOMAIN, str(install.plist_path(LABEL))]]
    assert wd._last_action == {"at": statefile.utc(clock.mono), "action": "launcher_fallback",
                               "ok": True, "actor": "watchdog",
                               "detail": f"{path} is gone; the jobs start mooring directly"}
    assert launchd.kicks() == []           # the reload is not followed by a restart
    assert launcher.turned_off() is False  # a fallback is not the owner's choice
    launchd.calls.clear()
    assert wd.heal_launcher() is None
    assert launchd.calls == []


def test_present_launcher_does_nothing(wd, launchd, clock):
    path = _installed_app()
    _through(path)
    before = {label: install.plist_path(label).read_bytes()
              for label in (install.AGENT_LABEL, install.WATCHDOG_LABEL)}
    for _ in range(3):
        assert wd.heal_launcher() is None
    assert launchd.calls == []
    assert {label: install.plist_path(label).read_bytes() for label in before} == before
    _through(None)
    assert wd.heal_launcher() is None and launchd.calls == []


def test_a_launcher_back_on_the_next_pass_is_not_healed(wd, launchd):
    path = _installed_app()
    _through(path)
    assert wd.heal_launcher() is None
    _remove_app(path)
    assert wd.heal_launcher() is None
    _installed_app()
    assert wd.heal_launcher() is None           # a Finder replace: back on the second pass
    _remove_app(path)
    assert wd.heal_launcher() is None           # the count starts again
    assert _program(install.AGENT_LABEL)[0] == str(path)
    assert launchd.verbs() == []


def test_a_replaced_launcher_that_still_verifies_is_kept(wd, launchd):
    path = _installed_app()
    _through(path)
    assert wd.heal_launcher() is None
    _remove_app(path)
    _installed_app()
    assert wd.heal_launcher() is None and wd.heal_launcher() is None
    assert launchd.of(launcher.CODESIGN) == [[launcher.CODESIGN, "--verify", "--strict",
                                              f"-R={launcher.REQUIREMENT}", str(path)]]
    assert _program(install.AGENT_LABEL)[0] == str(path)


def test_changed_inode_that_no_longer_verifies_heals(wd, launchd):
    path = _installed_app()
    _through(path)
    assert wd.heal_launcher() is None
    _remove_app(path)
    _installed_app()
    launchd.codesign_rc = 3
    action = _heal(wd)
    assert (action["action"], action["ok"]) == ("launcher_fallback", True)
    assert _program(install.AGENT_LABEL) == [WM, "agent"]


def test_one_failed_signature_check_is_not_a_heal(wd, launchd):
    path = _installed_app()
    _through(path)
    assert wd.heal_launcher() is None
    _remove_app(path)
    _installed_app()
    launchd.codesign_rc = 3
    assert wd.heal_launcher() is None
    launchd.codesign_rc = 0
    assert wd.heal_launcher() is None and wd.heal_launcher() is None
    assert _program(install.AGENT_LABEL)[0] == str(path)


def test_self_heal_when_the_app_was_renamed_falls_back_to_wm(wd, launchd):
    path = _installed_app()
    _through(path)
    path.parents[2].rename(launcher.SYSTEM_APPLICATIONS / "Mooring old.app")
    assert _heal(wd)["detail"] == f"{path} is gone; the jobs start mooring directly"
    assert _program(install.AGENT_LABEL) == [WM, "agent"]
    assert _program(install.WATCHDOG_LABEL) == [WM, "watchdog"]


def test_self_heal_moves_to_another_installed_copy(wd, launchd, agent_env):
    path = _installed_app()
    other = _installed_app(agent_env.home / "Applications")
    _through(path)
    _remove_app(path)
    assert _heal(wd)["detail"] == f"{path} is gone; the jobs start through {other}"
    assert _program(install.WATCHDOG_LABEL) == [str(other), WM, "watchdog"]


def test_a_watchdog_plist_naming_a_deleted_launcher_is_healed(wd, launchd):
    path = _installed_app()
    _through(None, install.AGENT_LABEL)
    _through(path, install.WATCHDOG_LABEL)
    _remove_app(path)
    assert _heal(wd)["detail"] == f"{path} is gone; the jobs start mooring directly"
    assert _program(install.WATCHDOG_LABEL) == [WM, "watchdog"]
    assert _program(install.AGENT_LABEL) == [WM, "agent"]
    assert "bootout" not in launchd.verbs()     # the agent's plist did not change


def test_self_heal_leaves_a_stopped_agent_stopped(wd, launchd):
    path = _installed_app()
    _through(path)
    launchd.loaded, launchd.pid, launchd.disabled = False, None, True
    _remove_app(path)
    assert _heal(wd)["ok"] is True
    assert _program(install.AGENT_LABEL) == [WM, "agent"]
    assert "bootstrap" not in launchd.verbs() and "bootout" not in launchd.verbs()


def test_self_heal_rewrites_only_the_plists_that_exist(wd, launchd):
    path = _installed_app()
    _through(path, install.AGENT_LABEL)
    _remove_app(path)
    _heal(wd)
    assert _program(install.AGENT_LABEL) == [WM, "agent"]
    assert not install.plist_path(install.WATCHDOG_LABEL).exists()


def test_a_failed_reload_is_recorded_failed(wd, launchd):
    path = _installed_app()
    _through(path)
    _remove_app(path)
    launchd.fail = {"bootstrap"}
    action = _heal(wd)
    assert action["ok"] is False
    assert action["detail"].startswith(f"{path} is gone; the jobs start mooring directly; ")
    assert "bootstrap: rc=5 bootstrap failed" in action["detail"]


def test_self_heal_waits_while_a_local_action_holds_the_control_lock(wd, launchd, clock):
    path = _installed_app()
    _through(path)
    _remove_app(path)
    with control_lock.hold("install"):
        wd.run_pass()
        wd.run_pass()
    assert _program(install.AGENT_LABEL)[0] == str(path)
    wd.run_pass()
    wd.run_pass()
    assert _program(install.AGENT_LABEL) == [WM, "agent"]


def test_watchdog_pass_exits_clean_when_orphaned(launchd, core, clock, monkeypatch, caplog):
    dog = watchdog.Watchdog(core, LABEL, paths.state_dir(), monotonic=lambda: clock.mono,
                            wall=lambda: clock.mono, run=launchd,
                            launcher_pid=os.getppid() + 100_000)
    with caplog.at_level("WARNING", logger="wm-watchdog"):
        assert dog.run_pass() is False
    assert "launcher gone, exiting" in caplog.text
    assert launchd.calls == [] and core.calls == []
    monkeypatch.setattr(watchdog.time, "sleep", lambda seconds: pytest.fail("looped again"))
    dog.run_forever()


def test_a_pass_under_its_own_launcher_goes_on(launchd, core, clock):
    dog = watchdog.Watchdog(core, LABEL, paths.state_dir(), monotonic=lambda: clock.mono,
                            wall=lambda: clock.mono, run=launchd, launcher_pid=os.getppid())
    alive(2, clock)
    assert dog.run_pass() is True


def test_main_takes_the_launcher_pid_out_of_the_environment(monkeypatch):
    built = []

    class Recorder:
        def __init__(self, client, label, state_dir, *, launcher_pid=None):
            built.append(launcher_pid)

        def run_forever(self):
            built.append(os.environ.get("WM_LAUNCHER_PID"))

    monkeypatch.setenv("WM_LAUNCHER_PID", "4320")
    monkeypatch.setattr(watchdog, "Watchdog", Recorder)
    assert watchdog.main([]) == 0
    assert built == [4320, None]


# --- remote access -------------------------------------------------------------


def test_an_agent_that_died_holding_remote_access_lets_the_mac_sleep(wd, launchd):
    from wm_agent import lidguard
    marker = paths.state_dir() / lidguard.MARKER
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    launchd.pid = 4242                                    # the agent runs: the flag stays
    wd.run_pass()
    assert launchd.of(lidguard.SUDO) == [] and marker.exists()
    launchd.pid = None                                    # gone
    wd.run_pass()
    assert launchd.of(lidguard.SUDO)[0][-3:] == ["-a", "disablesleep", "0"]
    assert not marker.exists()
    wd.run_pass()
    assert len(launchd.of(lidguard.SUDO)) == 1           # nothing of ours is left to clear
