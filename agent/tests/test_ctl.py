"""`wm ctl` against the fake launchctl and fake uv of the watchdog tests: `watchdog.run` is
swapped for the fake, so nothing here runs launchctl or uv for real."""
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from tests import test_watchdog
from tests.contract import assert_shape, load
from tests.test_watchdog import DOMAIN, LABEL, SERVICE
from wm_agent import cliout, ctl, fuse, http, install, paths, watchdog

fake_tools, launchd, receipt = test_watchdog.fake_tools, test_watchdog.launchd, test_watchdog.receipt

WATCHDOG_SERVICE = f"gui/{os.getuid()}/{install.WATCHDOG_LABEL}"
NOW = 1_795_323_672.0
# What launchctl is expected to print for an item switched off in Login Items.
DISABLED_OUTPUT = "Bootstrap failed: 119: Service is disabled"


@pytest.fixture(autouse=True)
def fake_run(launchd, monkeypatch):
    monkeypatch.setattr(watchdog, "run", launchd)
    monkeypatch.setattr(watchdog.os, "execv", lambda *a: pytest.fail("wm ctl never execs"))
    return launchd


def answer(capsys, argv, exit_code):
    assert ctl.main(argv) == exit_code
    out = capsys.readouterr().out
    assert out.endswith("\n") and out.count("\n") == 1
    return json.loads(out)


def failed(capsys, argv, code, exit_code=1):
    got = answer(capsys, argv, exit_code)
    assert got["ok"] is False and got["error"]["code"] == code
    return got


def lines(text):
    return [line.rstrip() for line in text.splitlines()]


def marker():
    path = paths.owner_marker_path()
    return float(path.read_text()) if path.exists() else None


def test_start_runs_watchdog_start_and_writes_the_owner_marker(launchd, capsys, monkeypatch):
    launchd.loaded, launchd.pid, launchd.disabled = False, None, True
    fuse.crashloop_path().parent.mkdir(parents=True, exist_ok=True)
    fuse.crashloop_path().write_text("5 starts")
    monkeypatch.setattr(ctl.time, "time", lambda: NOW)
    got = answer(capsys, ["start", "--json"], 0)
    assert got == {"v": 1, "ok": True, "action": "start", "detail": got["detail"]}
    assert ["launchctl", "enable", SERVICE] in launchd.calls
    assert launchd.verbs().index("enable") < launchd.verbs().index("bootstrap")
    assert ["launchctl", "bootstrap", DOMAIN,
            str(Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist")] in launchd.calls
    assert lines(got["detail"]) == ["removed agent.crashloop: 5 starts",
                                          "enable: rc=0", "bootstrap: rc=0"]
    assert not fuse.crashloop_path().exists() and fuse.commanded_path().exists()
    assert marker() == NOW


def test_stop_disables_and_boots_out(launchd, capsys):
    got = answer(capsys, ["stop", "--json"], 0)
    assert got["action"] == "stop"
    assert launchd.verbs().index("disable") < launchd.verbs().index("bootout")
    assert ["launchctl", "bootout", SERVICE] in launchd.calls
    assert not launchd.loaded and launchd.disabled
    assert marker() is None, "a stop is no fresh start for the watchdog"


def test_restart_not_loaded_is_not_loaded(launchd, capsys):
    launchd.loaded, launchd.pid = False, None
    got = failed(capsys, ["restart", "--json"], "not_loaded")
    assert got["error"]["message"] == "The agent is not loaded - use Start"
    assert launchd.kicks() == []
    assert marker() is None


def test_restart_clears_the_fuse_and_kicks(launchd, capsys):
    fuse.crashloop_path().parent.mkdir(parents=True, exist_ok=True)
    fuse.crashloop_path().write_text("5 starts")
    got = answer(capsys, ["restart", "--json"], 0)
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]
    assert not fuse.crashloop_path().exists() and fuse.commanded_path().exists()
    assert lines(got["detail"]) == ["removed agent.crashloop: 5 starts", "kickstart -k: rc=0"]
    assert marker() is not None


def test_ctl_busy_exits_4(launchd, capsys):
    with ctl.control_lock.hold("tools run", now=lambda: NOW):
        got = failed(capsys, ["restart", "--json"], "busy", exit_code=4)
    since = datetime.fromtimestamp(NOW).strftime("%H:%M")
    assert got["error"]["message"] == f"Another wm action is running: tools run since {since}"
    assert launchd.calls == []
    assert marker() is None


def test_ctl_holds_the_lock_while_it_acts(launchd, capsys):
    seen = []
    launchd.on_call = lambda argv: seen.append(ctl.control_lock.holder()["action"])
    answer(capsys, ["restart", "--json"], 0)
    assert seen and set(seen) == {"ctl restart"}
    assert ctl.control_lock.holder() is None


@pytest.mark.parametrize(("action", "verb", "setup"), [
    ("restart", "kickstart -k", lambda fake: fake.fail.add("kickstart")),
    ("start", "bootstrap", lambda fake: setattr(fake, "loaded", False) or fake.fail.add("bootstrap")),
    ("stop", "disable", lambda fake: fake.fail.add("disable")),
])
def test_failing_step_maps_to_launchctl_failed(launchd, capsys, action, verb, setup):
    setup(launchd)
    got = failed(capsys, [action, "--json"], "launchctl_failed")
    name = verb.split()[0]
    assert got["error"]["message"] == f"launchctl {verb} failed (exit 5): {name} failed"
    assert f"rc=5 {name} failed" in got["detail"]


def test_disabled_item_output_maps_to_background_disabled(launchd, capsys, monkeypatch):
    assert ctl.DISABLED_PATTERN.search(DISABLED_OUTPUT)
    launchd.loaded, launchd.pid = False, None

    def disabled(argv, timeout=None, env=None):
        if argv[:2] == ["launchctl", "bootstrap"]:
            launchd.calls.append(list(argv))
            return 5, DISABLED_OUTPUT + "\n"
        return launchd(argv, timeout, env)

    monkeypatch.setattr(watchdog, "run", disabled)
    got = failed(capsys, ["start", "--json"], "background_disabled")
    assert got["error"]["message"] == cliout.message("background_disabled")
    assert DISABLED_OUTPUT in got["detail"]


@pytest.mark.parametrize("tag", ["main", "v1.2", "1.2.3", "v1.2.3-rc1", "v1.2.3@evil"])
def test_update_refuses_a_bad_tag(launchd, receipt, capsys, tag):
    got = failed(capsys, ["update", tag, "--json"], "bad_tag")
    assert got["error"]["message"] == f"Not a release tag: {tag} (expected vX.Y.Z)"
    assert launchd.calls == []
    assert marker() is None


def test_update_installs_then_kicks_the_watchdog_job(launchd, receipt, capsys):
    got = answer(capsys, ["update", "v0.5.0", "--json"], 0)
    assert got["action"] == "update"
    install_call = ["uv", "tool", "install", "--force",
                    "git+file:///scratch/repo@v0.5.0#subdirectory=pkg"]
    assert install_call in launchd.calls
    kicks = launchd.kicks()
    assert kicks == [["launchctl", "kickstart", "-k", SERVICE],
                     ["launchctl", "kickstart", "-k", WATCHDOG_SERVICE]]
    assert launchd.calls.index(install_call) < launchd.calls.index(kicks[0])
    assert "uv tool install rc=0" in got["detail"]
    assert lines(got["detail"])[-1] == "watchdog kickstart -k: rc=0"
    assert marker() is not None


def test_update_leaves_an_unloaded_watchdog_alone(launchd, receipt, capsys, monkeypatch):
    def no_watchdog(argv, timeout=None, env=None):
        if argv[:2] == ["launchctl", "print"] and argv[2] == WATCHDOG_SERVICE:
            launchd.calls.append(list(argv))
            return 113, "Could not find service"
        return launchd(argv, timeout, env)

    monkeypatch.setattr(watchdog, "run", no_watchdog)
    got = answer(capsys, ["update", "v0.5.0", "--json"], 0)
    assert launchd.kicks() == [["launchctl", "kickstart", "-k", SERVICE]]
    assert lines(got["detail"])[-1] == "the watchdog is not loaded"


def test_update_without_a_receipt_is_no_install_source(launchd, capsys):
    got = failed(capsys, ["update", "v0.5.0", "--json"], "no_install_source")
    message = got["error"]["message"]
    assert message.startswith("Cannot find the install source: no git requirement in ")
    assert "install source: no git" in got["detail"]
    assert [c for c in launchd.of("uv") if c[1:3] == ["tool", "install"]] == []
    assert launchd.kicks() == [] and marker() is None


def test_update_uv_failure_is_install_failed(launchd, receipt, capsys):
    launchd.uv_rc = 2
    got = failed(capsys, ["update", "v0.5.0", "--json"], "install_failed")
    assert got["error"]["message"] == "uv tool install failed (exit 2)"
    assert "uv exploded" in got["detail"]
    assert launchd.kicks() == [] and marker() is None


def test_detail_carries_the_full_step_log_2000(launchd, capsys, monkeypatch):
    noise = "n" * 5000 + "the end"

    def noisy(argv, timeout=None, env=None):
        if argv[:2] == ["launchctl", "kickstart"]:
            launchd.calls.append(list(argv))
            return 9, noise
        return launchd(argv, timeout, env)

    monkeypatch.setattr(watchdog, "run", noisy)
    got = failed(capsys, ["restart", "--json"], "launchctl_failed")
    assert len(got["detail"]) == watchdog.DETAIL_CHARS + 3
    assert got["detail"].startswith("...") and got["detail"].endswith("the end")
    assert got["error"]["message"] == "launchctl kickstart -k failed (exit 9): " + "n" * 300


def test_answers_match_the_contract(launchd, receipt, capsys):
    fixture, failure = load("wm-ctl-v1.json"), load("wm-failure-v1.json")
    for argv in (["start"], ["restart"], ["update", "v0.5.0"], ["stop"]):
        got = answer(capsys, argv + ["--json"], 0)
        assert list(got)[:2] == ["v", "ok"]
        assert_shape(got, fixture)
    launchd.loaded = False
    for argv, code in ((["restart"], "not_loaded"), (["update", "main"], "bad_tag")):
        got = failed(capsys, argv + ["--json"], code)
        assert_shape(got["error"], failure["error"])
        assert_shape({k: v for k, v in got.items() if k != "error"}, fixture)
    with ctl.control_lock.hold("tools run"):
        got = failed(capsys, ["stop", "--json"], "busy", exit_code=4)
    assert_shape(got["error"], failure["error"])
    assert_shape({k: v for k, v in got.items() if k != "error"}, fixture)


def test_ctl_makes_no_core_call(launchd, receipt, capsys, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("wm ctl must not reach core")

    monkeypatch.setattr(http.CoreClient, "__init__", refuse)
    monkeypatch.setattr(http.CoreClient, "request", refuse)
    for argv in (["start"], ["restart"], ["update", "v0.5.0"], ["stop"]):
        assert answer(capsys, argv + ["--json"], 0)["ok"] is True
    assert not (paths.state_dir() / "watchdog.results.json").exists()


def test_human_form(launchd, capsys):
    assert ctl.main(["restart"]) == 0
    out, err = capsys.readouterr()
    assert lines(out) == ["wm ctl restart: done", "kickstart -k: rc=0"] and err == ""
    launchd.loaded = False
    assert ctl.main(["restart"]) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.splitlines()[0] == "The agent is not loaded - use Start"
    with ctl.control_lock.hold("tools run"):
        assert ctl.main(["start"]) == 4
    assert capsys.readouterr().err.startswith("Another wm action is running: tools run since ")


@pytest.mark.parametrize("argv", [[], ["reboot"], ["update"], ["restart", "v0.5.0"]])
def test_usage_errors_exit_2(argv, capsys, launchd):
    with pytest.raises(SystemExit) as raised:
        ctl.main(argv)
    assert raised.value.code == 2
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("usage: wm ctl")
    assert launchd.calls == []
