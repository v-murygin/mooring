"""Power facts from recorded pmset outputs and a fake battery; pmset itself is a fake."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import fakes
from wm_agent import power, watchdog

FIXTURES = Path(__file__).parent / "fixtures" / "pmset"
AGENT_PID = 73685
OUR_CAFFEINATE = 73686


def text(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode("utf-8", errors="replace")


def battery(percent=81.4, plugged=True):
    return lambda: SimpleNamespace(percent=percent, secsleft=3600, power_plugged=plugged)


class Pmset:
    """`run` answering each pmset reading from a fixture, or failing it."""

    def __init__(self, custom="custom-laptop.txt", assertions="assertions.txt",
                 settings="g-sleep-disabled-0.txt", fail=()):
        self.outputs = {("-g", "custom"): custom, ("-g", "assertions"): assertions,
                        ("-g",): settings}
        self.fail = set(fail)
        self.calls: list[tuple[list[str], float | None]] = []

    def __call__(self, argv, timeout=None, env=None):
        self.calls.append((list(argv), timeout))
        assert argv[0] == power.PMSET
        args = tuple(argv[1:])
        if args in self.fail:
            return 1, "pmset: failed"
        return 0, text(self.outputs[args])


def test_laptop_on_power_and_on_battery():
    on_power = power.facts(run=Pmset(), battery=battery(81.4, True))
    assert (on_power["source"], on_power["battery_percent"], on_power["is_laptop"]) == (
        "ac", 81, True)
    on_battery = power.facts(run=Pmset(), battery=battery(100, False))
    assert (on_battery["source"], on_battery["battery_percent"], on_battery["is_laptop"]) == (
        "battery", 100, True)


def test_desktop_has_no_battery():
    got = power.facts(run=Pmset(custom="custom-desktop.txt"), battery=lambda: None)
    assert (got["source"], got["battery_percent"], got["is_laptop"]) == ("ac", None, False)
    assert got["system_sleep_minutes"] == {"ac": 1, "battery": None}
    assert got["display_sleep_minutes"] == {"ac": 10, "battery": None}


def test_an_unreadable_battery_is_unknown():
    def broken():
        raise OSError("no power source")
    got = power.facts(run=Pmset(), battery=broken)
    assert (got["source"], got["battery_percent"], got["is_laptop"]) == (None, None, None)


def test_sleep_and_display_minutes_per_source():
    assert power.parse_custom(text("custom-laptop.txt")) == {
        "system_sleep_minutes": {"ac": 0, "battery": 0},
        "display_sleep_minutes": {"ac": 5, "battery": 2}}
    assert power.parse_custom("") == {
        "system_sleep_minutes": {"ac": None, "battery": None},
        "display_sleep_minutes": {"ac": None, "battery": None}}


OTHERS = [{"pid": 67204, "name": "caffeinate", "assertion": "PreventUserIdleSystemSleep",
           "named": "caffeinate command-line tool"},
          {"pid": 88150, "name": "PixelDancer", "assertion": "PreventUserIdleSystemSleep",
           "named": "PixelDancer Dancer Mode \ufffd preventing sleep during mouse jiggle"},
          {"pid": 359, "name": "powerd", "assertion": "PreventUserIdleSystemSleep",
           "named": "Powerd - Prevent sleep while display is on"}]
OURS = {"pid": OUR_CAFFEINATE, "name": "caffeinate", "assertion": "PreventUserIdleSystemSleep",
        "named": "caffeinate command-line tool"}


def test_holders_exclude_our_caffeinate():
    recorded = text("assertions.txt")
    assert power.parse_assertions(recorded, frozenset()) == [OTHERS[0], OURS, *OTHERS[1:]]
    # by the agent pid it asserts on behalf of, or by its own pid
    assert power.parse_assertions(recorded, frozenset({AGENT_PID})) == OTHERS
    assert power.parse_assertions(recorded, frozenset({OUR_CAFFEINATE})) == OTHERS
    assert power.facts(run=Pmset(), battery=battery(),
                       exclude_pids=frozenset({AGENT_PID, OUR_CAFFEINATE}))["holders"] == OTHERS


def test_assertions_that_are_not_utf8_are_read(agent_env, monkeypatch):
    raw = (FIXTURES / "assertions.txt").read_bytes()
    with pytest.raises(UnicodeDecodeError):
        raw.decode()
    monkeypatch.setenv("WM_FAKE_PMSET_STDOUT", str(FIXTURES / "assertions.txt"))
    got = power.facts(run=watchdog.run, battery=battery(), exclude_pids=frozenset({AGENT_PID}))
    assert got["holders"] == OTHERS
    assert fakes.calls(agent_env.fake_log, "pmset") == [["-g", "custom"], ["-g", "assertions"],
                                                        ["-g"]]


def test_sleep_disabled_1_0_and_absent():
    assert power.parse_sleep_disabled(text("g-sleep-disabled-1.txt")) is True
    assert power.parse_sleep_disabled(text("g-sleep-disabled-0.txt")) is False
    assert power.parse_sleep_disabled(text("g-no-sleep-disabled.txt")) is None
    for name, want in [("g-sleep-disabled-1.txt", True), ("g-sleep-disabled-0.txt", False),
                       ("g-no-sleep-disabled.txt", None)]:
        assert power.facts(run=Pmset(settings=name), battery=battery())["sleep_disabled"] is want


@pytest.mark.parametrize(("failing", "nulls"), [
    (("-g", "custom"), ["system_sleep_minutes", "display_sleep_minutes"]),
    (("-g", "assertions"), ["holders"]),
    (("-g",), ["sleep_disabled"]),
])
def test_a_pmset_failure_leaves_that_field_null(failing, nulls):
    got = power.facts(run=Pmset(fail={failing}), battery=battery())
    readings = ["system_sleep_minutes", "display_sleep_minutes", "holders", "sleep_disabled"]
    assert [key for key in readings if got[key] is None] == nulls
    assert got["source"] == "ac"


def test_each_pmset_call_has_a_5s_timeout():
    pmset = Pmset()
    power.facts(run=pmset, battery=battery())
    assert pmset.calls == [([power.PMSET, "-g", "custom"], 5),
                           ([power.PMSET, "-g", "assertions"], 5), ([power.PMSET, "-g"], 5)]


IOREG = Path(__file__).parent / "fixtures" / "ioreg"


def ioreg(name: str, rc: int = 0):
    calls = []

    def run(argv, timeout=None, env=None):
        calls.append(list(argv))
        return rc, (IOREG / name).read_text() if rc == 0 else "ioreg: failed"
    run.calls = calls
    return run


@pytest.mark.parametrize(("fixture", "expected"), [
    ("rootdomain-awake-lid-open.txt", {"lid": "open", "sleep_disabled": False, "dark_wake": False}),
    ("rootdomain-darkwake-lid-closed.txt",
     {"lid": "closed", "sleep_disabled": False, "dark_wake": True}),
    ("rootdomain-lid-closed-sleep-disabled.txt",
     {"lid": "closed", "sleep_disabled": True, "dark_wake": False}),
    ("rootdomain-desktop.txt", {"lid": None, "sleep_disabled": False, "dark_wake": False}),
])
def test_sleep_state_reads_the_root_domain(fixture, expected):
    run = ioreg(fixture)
    assert power.sleep_state(run=run) == expected
    assert run.calls == [[power.IOREG, "-n", "IOPMrootDomain", "-r", "-d", "1"]]


def test_sleep_state_is_none_when_ioreg_fails():
    assert power.sleep_state(run=ioreg("rootdomain-desktop.txt", rc=1)) is None


def test_sleep_state_keys_missing_are_unknown():
    assert power.parse_sleep_state("") == {"lid": None, "sleep_disabled": None, "dark_wake": None}
