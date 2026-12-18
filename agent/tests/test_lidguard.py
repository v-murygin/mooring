"""Remote access: sudo and pmset are fakes; the marker lives in a temp folder."""
from pathlib import Path
from types import SimpleNamespace

from wm_agent import lidguard, power
from wm_agent.config import KeepAwakeConfig
from wm_agent.lidguard import LidGuard

FIXTURES = Path(__file__).parent / "fixtures" / "ioreg"
ALWAYS = KeepAwakeConfig(lid="always")
SESSIONS = KeepAwakeConfig(lid="sessions")


class Run:
    """The commands lidguard runs: sudo answers `sudo_rc`, `pmset -g therm` prints `therm`,
    ioreg prints the fixture named by `lid`."""

    def __init__(self, sudo_rc=0, therm="Note: No thermal warning level has been recorded",
                 lid="rootdomain-awake-lid-open.txt"):
        self.sudo_rc, self.therm, self.lid = sudo_rc, therm, lid
        self.calls: list[list[str]] = []

    def __call__(self, argv, timeout=None, env=None):
        self.calls.append(list(argv))
        if argv[0] == lidguard.SUDO:
            return self.sudo_rc, "" if self.sudo_rc == 0 else "sudo: a password is required"
        if argv[0] == power.IOREG:
            return 0, (FIXTURES / self.lid).read_text()
        if argv[1:] == ["-g", "therm"]:
            return 0, self.therm
        return 0, ""

    def sudo(self):
        return [c[-1] for c in self.calls if c[0] == lidguard.SUDO]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def battery(percent=80, plugged=False):
    return lambda: SimpleNamespace(percent=percent, power_plugged=plugged, secsleft=3600)


def guard(tmp_path, run, clock=None, power_source=None):
    return LidGuard(run=run, battery=power_source or battery(plugged=True), mono=clock or Clock(),
                    marker=tmp_path / lidguard.MARKER)


def test_the_commands_are_the_two_the_sudoers_rule_allows(tmp_path):
    run = Run()
    g = guard(tmp_path, run)
    g.tick(0, ALWAYS)
    g.stop()
    assert [c for c in run.calls if c[0] == lidguard.SUDO] == [
        [lidguard.SUDO, "-n", power.PMSET, "-a", "disablesleep", "1"],
        [lidguard.SUDO, "-n", power.PMSET, "-a", "disablesleep", "0"]]


def test_off_does_nothing_and_never_touches_an_owner_set_flag(tmp_path):
    run = Run()
    state = guard(tmp_path, run).tick(0, KeepAwakeConfig())
    assert state == {"mode": "off", "battery_floor": 20, "state": "off"}
    assert run.sudo() == []


def test_always_holds_the_flag_once_and_marks_it_ours(tmp_path):
    run = Run()
    g = guard(tmp_path, run)
    assert g.tick(0, ALWAYS)["state"] == "on"
    assert g.tick(0, ALWAYS)["state"] == "on"
    assert run.sudo() == ["1"]
    assert (tmp_path / lidguard.MARKER).exists()


def test_turning_it_off_releases_only_a_flag_mooring_set(tmp_path):
    run = Run()
    g = guard(tmp_path, run)
    g.tick(0, ALWAYS)
    assert g.tick(0, KeepAwakeConfig())["state"] == "off"
    assert run.sudo() == ["1", "0"]
    assert not (tmp_path / lidguard.MARKER).exists()


def test_while_sessions_run_waits_then_holds_and_lingers_three_minutes(tmp_path):
    run, clock = Run(), Clock()
    g = guard(tmp_path, run, clock)
    assert g.tick(0, SESSIONS)["state"] == "waiting"
    assert g.tick(1, SESSIONS)["state"] == "on"
    clock.t += lidguard.LINGER_SECONDS
    assert g.tick(0, SESSIONS)["state"] == "on"
    clock.t += 1
    assert g.tick(0, SESSIONS)["state"] == "waiting"
    assert run.sudo() == ["1", "0"]


def test_under_the_battery_floor_it_pauses_and_releases(tmp_path):
    run = Run()
    level = {"pct": 25}
    g = guard(tmp_path, run, power_source=lambda: SimpleNamespace(
        percent=level["pct"], power_plugged=False, secsleft=600))
    assert g.tick(0, ALWAYS)["state"] == "on"
    level["pct"] = 19
    assert g.tick(0, ALWAYS)["state"] == "paused_battery"
    assert run.sudo() == ["1", "0"]
    assert g.tick(0, KeepAwakeConfig(lid="always", battery_floor="10"))["state"] == "on"


def test_on_power_the_floor_does_not_apply(tmp_path):
    g = guard(tmp_path, Run(), power_source=battery(percent=5, plugged=True))
    assert g.tick(0, ALWAYS)["state"] == "on"


def test_a_thermal_warning_pauses_it(tmp_path):
    run = Run(therm="Thermal warning level set to 2.")
    assert guard(tmp_path, run).tick(0, ALWAYS)["state"] == "paused_hot"
    assert run.sudo() == []


def test_without_the_sudoers_rule_it_needs_permission_and_retries_once_a_minute(tmp_path):
    run, clock = Run(sudo_rc=1), Clock()
    g = guard(tmp_path, run, clock)
    assert g.tick(0, ALWAYS)["state"] == "needs_permission"
    clock.t += 30
    assert g.tick(0, ALWAYS)["state"] == "needs_permission"
    assert len(run.sudo()) == 1
    clock.t += lidguard.RETRY_SECONDS
    run.sudo_rc = 0
    assert g.tick(0, ALWAYS)["state"] == "on"
    assert not (tmp_path / lidguard.MARKER).exists() or run.sudo()[-1] == "1"


def test_the_display_goes_dark_once_each_time_the_lid_closes(tmp_path):
    run = Run(lid="rootdomain-darkwake-lid-closed.txt")
    g = guard(tmp_path, run)
    g.tick(0, ALWAYS)
    g.tick(0, ALWAYS)
    darken = [power.PMSET, "displaysleepnow"]
    assert run.calls.count(darken) == 1
    run.lid = "rootdomain-awake-lid-open.txt"
    g.tick(0, ALWAYS)
    run.lid = "rootdomain-darkwake-lid-closed.txt"
    g.tick(0, ALWAYS)
    assert run.calls.count(darken) == 2


def test_stop_and_release_clear_only_our_marker(tmp_path):
    run = Run()
    marker = tmp_path / lidguard.MARKER
    assert lidguard.release(run, marker) is True and run.sudo() == []
    marker.touch()
    assert lidguard.release(run, marker) is True
    assert run.sudo() == ["0"] and not marker.exists()
    marker.touch()
    run.sudo_rc = 1
    assert lidguard.release(run, marker) is False and marker.exists()


def test_the_state_matches_the_status_contract(tmp_path):
    from tests import contract
    state = guard(tmp_path, Run()).tick(0, KeepAwakeConfig())
    contract.assert_shape(state, contract.load("status-v1.json")["keep_awake"]["remote"])
