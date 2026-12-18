"""`wm status` on a scratch HOME: a fake launchctl and pmset behind `run`, a fake battery, and
the state files written from the contract's examples. Nothing reaches launchd or the network."""
import functools
import json
import os
import shlex
import socket
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import contract, fakes
from tests.test_power import FIXTURES
from wm_agent import (
    cli,
    control_lock,
    fuse,
    install,
    launcher,
    paths,
    power,
    statefile,
    status_cli,
)
from wm_agent.config import Credentials, save_credentials

NOW = datetime.fromisoformat("2026-11-22T05:01:12Z").timestamp()
TOKEN = "wm-secret-token-9f3a"
UID = os.getuid()


class Mac:
    """A healthy Mac: paired, both jobs loaded and running from current plists, fresh state
    files, hooks and fast hook in place. Tests break one fact at a time."""

    def __init__(self, env):
        self.env = env
        self.jobs = {install.AGENT_LABEL: {"loaded": True, "pid": 4321, "disabled": False},
                     install.WATCHDOG_LABEL: {"loaded": True, "pid": 811, "disabled": False}}
        self.managername = "Aqua"
        self.pmset = {("-g", "custom"): "custom-laptop.txt", ("-g", "assertions"): "assertions.txt",
                      ("-g",): "g-sleep-disabled-0.txt"}
        self.pmset_fails = False
        self.hung: set[str] = set()      # launchctl verbs that time out
        self.codesign_rc = 0
        self.codesign_hangs = False
        self.calls: list[list[str]] = []
        self.battery = SimpleNamespace(percent=81, secsleft=3600, power_plugged=True)
        fakes.install(env.bin_dir, env.fake_log, names=("mooring", "wm"))
        self.wm = str(env.bin_dir / "mooring")
        self.root = env.home / "Development"
        self.root.mkdir()
        paths.config_dir().mkdir(parents=True, exist_ok=True)
        paths.config_path().write_text(f"roots = [{json.dumps(str(self.root))}]\n")
        save_credentials(Credentials("https://agents.murygin.app", 3, TOKEN))
        for label in self.jobs:
            self.write_plist(label, self.wm)
        self.write_status()
        self.write_watchdog()
        self.touch(paths.alive_path(), 3)
        self.write_hooks()

    # -- run -------------------------------------------------------------------------------

    def __call__(self, argv, timeout=None, env=None):
        self.calls.append(list(argv))
        if argv[0] == power.PMSET:
            if self.pmset_fails:
                return 1, "pmset: failed"
            return 0, (FIXTURES / self.pmset[tuple(argv[1:])]).read_bytes().decode(
                errors="replace")
        if argv[0] == launcher.CODESIGN:
            if self.codesign_hangs:
                time.sleep(timeout)
                return 124, f"timed out after {timeout}s"
            return self.codesign_rc, "" if self.codesign_rc == 0 else "code failed to satisfy"
        assert argv[0] == "launchctl", argv
        verb = argv[1]
        if verb in self.hung:
            return 124, f"timed out after {timeout}s"
        if verb == "managername":
            return 0, self.managername + "\n"
        if verb == "print-disabled":
            assert argv[2] == f"gui/{UID}"
            rows = "".join(f'\t"{label}" => {"disabled" if job["disabled"] else "enabled"}\n'
                           for label, job in self.jobs.items())
            return 0, "disabled services = {\n" + rows + "}\n"
        if verb == "print":
            label = argv[2].removeprefix(f"gui/{UID}/")
            job = self.jobs[label]
            if not job["loaded"]:
                return 113, f'Could not find service "{label}" in domain for user gui: {UID}'
            body = f"\tpid = {job['pid']}\n" if job["pid"] else "\tstate = not running\n"
            return 0, f"{argv[2]} = {{\n\tactive count = 1\n{body}}}\n"
        raise AssertionError(f"wm status must not run launchctl {verb}")

    # -- files -----------------------------------------------------------------------------

    @staticmethod
    def touch(path: Path, age: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("")
        os.utime(path, (NOW - age, NOW - age))

    def write_plist(self, label: str, wm: str, launcher: Path | None = None) -> None:
        plist = status_cli.plist_path(label)
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(install.render_plist(label, install.job_argv(label, wm, launcher),
                                               install.launchd_path_env()))

    def install_app(self, folder: Path | None = None) -> Path:
        """An installed Mooring whose launcher the fake codesign passes."""
        path = Path(str((folder or launcher.SYSTEM_APPLICATIONS) / "Mooring.app")
                    + launcher.SUFFIX)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n")
        path.chmod(0o755)
        return path

    def use_launcher(self, path: Path) -> None:
        for label in self.jobs:
            self.write_plist(label, self.wm, path)

    def write_status(self, age: float = 2, **changes) -> dict:
        status = contract.load("status-v1.json")
        status.update(agent_version=cli.agent_version(), roots=[str(self.root)])
        status["keep_awake"]["pid"] = os.getpid()
        status.update(changes)
        statefile.write_json(paths.status_path(), status)
        self.touch(paths.status_path(), age)
        return status

    def write_watchdog(self, age: float = 6, **changes) -> dict:
        snapshot = {**contract.load("watchdog-v1.json"), "version": cli.agent_version(),
                    **changes}
        statefile.write_json(paths.watchdog_status_path(), snapshot)
        self.touch(paths.watchdog_status_path(), age)
        return snapshot

    def fast_hook(self) -> Path:
        return paths.state_dir() / "bin" / "wm-hook-fast"

    def write_hooks(self) -> None:
        fast = self.fast_hook()
        fast.parent.mkdir(parents=True, exist_ok=True)
        fast.write_text(install.render_fast_hook(install.fast_hook_source().read_text(), self.wm,
                                                 str(paths.spool_dir())))
        fast.chmod(0o755)
        settings = install.merge_guard(install.merge_hooks(
            {"model": "opus"}, shlex.quote(self.wm) + " hook", shlex.quote(str(fast))))
        path = self.env.home / ".claude" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, indent=2))

    def collect(self) -> dict:
        return status_cli.collect(run=self, battery=lambda: self.battery, now=lambda: NOW)

    def patch_main(self, monkeypatch) -> None:
        """`wm status` through `main`, reading this Mac."""
        monkeypatch.setattr(status_cli, "collect", functools.partial(
            status_cli.collect, run=self, battery=lambda: self.battery, now=lambda: NOW))


@pytest.fixture
def mac(agent_env) -> Mac:
    return Mac(agent_env)


def run_json(capsys, argv=("--json",)) -> dict:
    assert status_cli.main(list(argv)) == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    return json.loads(out)


def test_status_json_matches_the_contract(mac, capsys, monkeypatch):
    mac.patch_main(monkeypatch)
    got = run_json(capsys)
    fixture = contract.load("wm-status-v1.json")
    contract.assert_shape(got, fixture)
    assert got["v"] == 1 and got["ok"] is True
    assert (got["wm_version"], got["paired"], got["server"], got["machine_id"]) == (
        cli.agent_version(), True, "https://agents.murygin.app", 3)
    # every part the shape rule could skip as null is filled here
    assert got["agent"] is not None and got["watchdog"] is not None
    assert None not in (got["power"]["holders"], got["power"]["system_sleep_minutes"],
                        got["power"]["sleep_disabled"])
    assert (got["alive_age_seconds"], got["agent_age_seconds"], got["watchdog_age_seconds"]) == (
        3, 2, 6)
    assert got["power"]["holders"][0] == {"pid": 67204, "name": "caffeinate",
                                          "assertion": "PreventUserIdleSystemSleep",
                                          "named": "caffeinate command-line tool"}
    assert got["restart_needed"] is False and got["busy"] is None


def test_status_lists_the_added_commands(mac, capsys, monkeypatch):
    mac.patch_main(monkeypatch)
    got = run_json(capsys)
    assert got["commands"] == list(cli.ADDED_COMMANDS)
    # Only what this wm runs: a subset of the full list the contract fixture holds.
    assert set(got["commands"]) <= set(contract.load("wm-status-v1.json")["commands"])


def test_an_empty_mac_still_matches_the_contract(agent_env, capsys, monkeypatch):
    mac = Mac(agent_env)
    for path in [paths.credentials_path(), paths.status_path(), paths.watchdog_status_path(),
                 paths.alive_path(), *map(status_cli.plist_path, mac.jobs)]:
        path.unlink()
    for job in mac.jobs.values():
        job.update(loaded=False, pid=None)
    mac.pmset_fails = True
    mac.patch_main(monkeypatch)
    got = run_json(capsys)
    contract.assert_shape(got, contract.load("wm-status-v1.json"))
    assert (got["paired"], got["server"], got["machine_id"], got["agent"], got["watchdog"]) == (
        False, None, None, None, None)
    assert got["jobs"]["agent"] == {"label": install.AGENT_LABEL, "plist": False,
                                    "plist_current": None, "loaded": False, "running": False,
                                    "pid": None, "enabled": True, "program": None,
                                    "launcher": None, "launcher_ok": None}


LAUNCHER_KEYS = ("program", "launcher", "launcher_ok")


def launchd_part(job: dict) -> dict:
    return {key: value for key, value in job.items() if key not in LAUNCHER_KEYS}


def test_jobs_loaded_running_and_disabled(mac):
    agent = mac.jobs[install.AGENT_LABEL]
    assert launchd_part(mac.collect()["jobs"]["agent"]) == {
        "label": install.AGENT_LABEL, "plist": True, "plist_current": True, "loaded": True,
        "running": True, "pid": 4321, "enabled": True}
    agent["pid"] = None
    assert {k: mac.collect()["jobs"]["agent"][k] for k in ("loaded", "running", "pid")} == {
        "loaded": True, "running": False, "pid": None}
    agent.update(loaded=False, disabled=True)
    job = mac.collect()["jobs"]["agent"]
    assert (job["loaded"], job["running"], job["enabled"]) == (False, False, False)
    assert mac.collect()["jobs"]["watchdog"]["pid"] == 811
    assert {tuple(call[:2]) for call in mac.calls if call[0] == "launchctl"} == {
        ("launchctl", "print"), ("launchctl", "print-disabled")}


def test_fuse_note_and_its_mtime(mac):
    assert mac.collect()["fuse"] == {"tripped": False, "since": None, "note": None}
    note = "6 starts inside 600s; wm agent stopped itself. " + "x" * 600
    fuse.crashloop_path().write_text(note)
    Mac.touch(fuse.crashloop_path(), 90)
    assert mac.collect()["fuse"] == {"tripped": True, "since": statefile.utc(NOW - 90),
                                     "note": note[:500]}


def test_plist_current_true_then_false(mac):
    jobs = mac.collect()["jobs"]
    assert (jobs["agent"]["plist_current"], jobs["watchdog"]["plist_current"]) == (True, True)
    mac.write_plist(install.WATCHDOG_LABEL, "/Users/owner/.local/share/old/bin/wm")
    jobs = mac.collect()["jobs"]
    assert (jobs["agent"]["plist_current"], jobs["watchdog"]["plist_current"]) == (True, False)
    plist = status_cli.plist_path(install.AGENT_LABEL)
    plist.write_bytes(plist.read_bytes().replace(install.APP_BUNDLE_ID.encode(), b"x.y"))
    assert mac.collect()["jobs"]["agent"]["plist_current"] is False
    plist.unlink()
    job = mac.collect()["jobs"]["agent"]
    assert (job["plist"], job["plist_current"]) == (False, None)


def test_status_while_plists_name_wm_is_readable(mac, capsys, monkeypatch):
    for label in mac.jobs:
        mac.write_plist(label, str(mac.env.bin_dir / "wm"))
    mac.patch_main(monkeypatch)
    got = run_json(capsys)
    assert (got["jobs"]["agent"]["plist_current"], got["jobs"]["watchdog"]["plist_current"]) == (
        False, False)
    assert status_cli.main([]) == 0
    assert capsys.readouterr().out


def test_jobs_carry_program_launcher_and_launcher_ok(mac):
    jobs = mac.collect()["jobs"]
    assert {name: (job["program"], job["launcher"], job["launcher_ok"])
            for name, job in jobs.items()} == {"agent": ("wm", None, None),
                                               "watchdog": ("wm", None, None)}
    path = mac.install_app()
    mac.use_launcher(path)
    job = mac.collect()["jobs"]["agent"]
    assert (job["program"], job["launcher"], job["launcher_ok"]) == ("launcher", str(path), True)
    path.chmod(0o644)
    assert mac.collect()["jobs"]["agent"]["launcher_ok"] is False
    path.unlink()
    assert mac.collect()["jobs"]["watchdog"]["launcher_ok"] is False
    status_cli.plist_path(install.AGENT_LABEL).unlink()
    job = mac.collect()["jobs"]["agent"]
    assert (job["program"], job["launcher"], job["launcher_ok"]) == (None, None, None)


def test_status_runs_no_signature_check_while_nothing_is_installed(mac):
    mac.collect()
    assert [call for call in mac.calls if call[0] == launcher.CODESIGN] == []


def test_plist_current_uses_the_chooser(mac):
    def current():
        jobs = mac.collect()["jobs"]
        return jobs["agent"]["plist_current"], jobs["watchdog"]["plist_current"]

    assert current() == (True, True)
    path = mac.install_app()
    assert current() == (False, False)          # mooring install would switch to the launcher
    mac.use_launcher(path)
    assert current() == (True, True)
    mac.codesign_rc = 3
    assert current() == (False, False)          # it would fall back to mooring directly
    for label in mac.jobs:
        mac.write_plist(label, mac.wm)
    assert current() == (True, True)
    mac.codesign_rc = 0
    personal = mac.install_app(mac.env.home / "Applications")
    path.unlink()
    mac.use_launcher(personal)
    assert current() == (True, True)


def test_a_saved_no_launcher_is_current_and_shown(mac, capsys, monkeypatch):
    mac.install_app()
    jobs = mac.collect()["jobs"]
    assert (jobs["agent"]["plist_current"], jobs["watchdog"]["plist_current"]) == (False, False)
    launcher.save_choice(off=True)
    mac.calls.clear()
    status = mac.collect()
    assert status["launcher_off"] is True
    assert (status["jobs"]["agent"]["plist_current"],
            status["jobs"]["watchdog"]["plist_current"]) == (True, True)
    assert [call for call in mac.calls if call[0] == launcher.CODESIGN] == []
    mac.patch_main(monkeypatch)
    assert run_json(capsys)["launcher_off"] is True
    launcher.save_choice(off=False)
    assert mac.collect()["launcher_off"] is False


def test_a_hung_signature_check_never_hides_the_jobs(mac, monkeypatch):
    monkeypatch.setattr(launcher, "VERIFY_TIMEOUT_SECONDS", 0.3)
    path = mac.install_app()
    other = mac.install_app(mac.env.home / "Applications")
    mac.use_launcher(path)
    mac.codesign_hangs = True
    started = time.monotonic()
    status = mac.collect()
    assert time.monotonic() - started < 2
    jobs = status["jobs"]
    assert (jobs["agent"]["loaded"], jobs["agent"]["pid"], jobs["watchdog"]["pid"]) == (
        True, 4321, 811)
    assert jobs["agent"]["plist_current"] is False
    assert status["power"]["sleep_disabled"] is not None
    assert len([call for call in mac.calls if call[0] == launcher.CODESIGN]) == 1
    assert other.exists()


def test_a_loaded_job_whose_plist_is_gone_is_the_null_example(mac):
    example = contract.load("wm-status-noplist-v1.json")["jobs"]["watchdog"]
    status_cli.plist_path(install.WATCHDOG_LABEL).unlink()
    job = mac.collect()["jobs"]["watchdog"]
    assert job == {**example, "pid": 811}
    assert (job["plist"], job["plist_current"], job["loaded"]) == (False, None, True)


def test_a_hung_launchctl_and_pmset_share_one_time_budget(mac, monkeypatch):
    monkeypatch.setattr(status_cli, "BUDGET_SECONDS", 0.6)
    timeouts = []

    def hung(argv, timeout=None, env=None):
        timeouts.append(timeout)
        time.sleep(timeout)
        return 124, f"timed out after {timeout}s"

    started = time.monotonic()
    status = status_cli.collect(run=hung, battery=lambda: mac.battery, now=lambda: NOW)
    assert time.monotonic() - started < 1.5
    assert timeouts and all(timeout <= 0.6 for timeout in timeouts)
    unanswered = {"loaded": None, "running": None, "pid": None, "enabled": None}
    for job in status["jobs"].values():
        assert {key: job[key] for key in unanswered} == unanswered
    assert (status["power"]["holders"], status["power"]["sleep_disabled"]) == (None, None)


def test_a_launchctl_that_does_not_answer_is_the_unknown_example(mac, capsys, monkeypatch):
    mac.hung = {"print", "print-disabled"}
    mac.patch_main(monkeypatch)
    got = run_json(capsys)
    unknown = contract.load("wm-status-unknown-v1.json")
    contract.assert_shape(got, unknown)
    assert {name: launchd_part(job) for name, job in got["jobs"].items()} == {
        name: launchd_part(job) for name, job in unknown["jobs"].items()}
    assert got["restart_needed"] is False


def test_the_human_form_says_unknown_rather_than_stopped(mac):
    mac.hung = {"print", "print-disabled"}
    lines = status_cli.human(mac.collect(), now=lambda: NOW).splitlines()
    assert lines[1] == "agent     unknown: launchctl did not answer in time"
    assert lines[2] == "watchdog  unknown: launchctl did not answer in time"
    mac.hung = {"print-disabled"}
    mac.jobs[install.AGENT_LABEL].update(loaded=False, pid=None)
    assert status_cli.human(mac.collect(), now=lambda: NOW).splitlines()[1] == (
        "agent     not loaded")


def test_restart_needed_by_version_and_by_roots(mac):
    assert mac.collect()["restart_needed"] is False
    mac.write_status(agent_version="0.4.0")
    assert mac.collect()["restart_needed"] is True
    mac.write_status()
    other = mac.env.home / "Other"
    other.mkdir()
    paths.config_path().write_text(f"roots = [{json.dumps(str(other))}]\n")
    assert mac.collect()["restart_needed"] is True
    paths.config_path().write_text("roots = 5\n")
    assert mac.collect()["restart_needed"] is False
    mac.write_status(agent_version="0.4.0")
    mac.jobs[install.AGENT_LABEL]["pid"] = None
    assert mac.collect()["restart_needed"] is False


def test_missing_or_stale_status_json(mac):
    mac.write_status(age=400)
    got = mac.collect()
    assert got["agent"]["pid"] == 4321 and got["agent_age_seconds"] == 400
    paths.status_path().unlink()
    paths.watchdog_status_path().write_text("{not json")
    got = mac.collect()
    assert (got["agent"], got["agent_age_seconds"], got["watchdog"]) == (None, None, None)
    assert got["watchdog_age_seconds"] is not None


def test_busy_shows_the_lock_holder(mac):
    with control_lock.hold("ctl restart", now=lambda: NOW):
        busy = mac.collect()["busy"]
    assert busy == {"action": "ctl restart", "pid": os.getpid(), "since": "2026-11-22T05:01:12Z"}
    assert mac.collect()["busy"] is None


def test_status_never_prints_the_token(mac, capsys, monkeypatch):
    mac.patch_main(monkeypatch)
    assert status_cli.main(["--json"]) == 0
    assert status_cli.main([]) == 0
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err
    assert "token" not in out.out


def test_status_makes_no_network_call(mac, capsys, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("wm status made a network call")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    mac.patch_main(monkeypatch)
    assert run_json(capsys)["paired"] is True


def test_status_reads_pmset_through_the_fake(mac, capsys, monkeypatch):
    monkeypatch.setattr(status_cli, "collect", functools.partial(
        status_cli.collect, battery=lambda: mac.battery, now=lambda: NOW))
    monkeypatch.setenv("WM_FAKE_LAUNCHCTL_EXIT", "113")
    got = run_json(capsys)
    assert got["power"]["holders"] == [] and got["jobs"]["agent"]["loaded"] is False
    assert fakes.calls(mac.env.fake_log, "pmset") == [["-g", "custom"], ["-g", "assertions"],
                                                      ["-g"]]


@pytest.mark.parametrize("breakage", ["nothing", "everything gone", "garbage files",
                                      "broken config", "pmset fails", "busy lock"])
def test_always_exit_0(agent_env, capsys, monkeypatch, breakage):
    mac = Mac(agent_env)
    if breakage == "everything gone":
        for path in [paths.credentials_path(), paths.status_path(), paths.alive_path(),
                     paths.watchdog_status_path(), *map(status_cli.plist_path, mac.jobs)]:
            path.unlink()
        for job in mac.jobs.values():
            job.update(loaded=False, pid=None, disabled=True)
    elif breakage == "garbage files":
        for path in [paths.status_path(), paths.watchdog_status_path(),
                     paths.credentials_path(), paths.control_lock_path()]:
            path.write_bytes(b"\xff[not json")
    elif breakage == "broken config":
        paths.config_path().write_text("roots = [")
    elif breakage == "pmset fails":
        mac.pmset_fails = True
        mac.battery = None
    mac.patch_main(monkeypatch)
    if breakage == "busy lock":
        with control_lock.hold("tools run claude update"):
            assert status_cli.main(["--json"]) == 0
            assert status_cli.main([]) == 0
    else:
        assert status_cli.main(["--json"]) == 0
        assert status_cli.main([]) == 0
    answer = json.loads(capsys.readouterr().out.splitlines()[0])
    contract.assert_shape(answer, contract.load("wm-status-v1.json"))


def test_human_form(mac, monkeypatch):
    assert status_cli.human(mac.collect(), now=lambda: NOW).splitlines() == [
        f"mooring {cli.agent_version()} - paired with https://agents.murygin.app as machine 3 (MacBook)",
        ("agent     running, pid 4321, alive 3 s ago, core ok (last beat 7 s ago), "
         "panel link open"),
        "watchdog  running, pid 811, 0 restarts in the last hour",
        "sessions  1 live, 1 waiting",
        f"keep awake on: 1 live session, on power (caffeinate pid {os.getpid()})",
        "power     on power, battery 81%",
    ]
    mac.write_status(core={"last_ok_at": None, "failing_since": "2026-11-22T05:00:00Z",
                           "reason": "unreachable", "detail": "URLError"},
                     keep_awake={**contract.load("status-v1.json")["keep_awake"],
                                 "active": False, "pid": None, "reason": "off: no live session"},
                     agent_version="0.4.0")
    mac.jobs[install.WATCHDOG_LABEL].update(loaded=False, pid=None)
    lines = status_cli.human(mac.collect(), now=lambda: NOW).splitlines()
    assert lines[1].startswith("agent     running, pid 4321, alive 3 s ago, core failing since ")
    assert lines[1].endswith(" (unreachable), panel link open")
    assert lines[2] == "watchdog  not loaded"
    assert "keep awake off: no live session" in lines
    assert lines[-1] == "restart   needed: the agent runs other code or roots than mooring on disk"
    paths.credentials_path().unlink()
    mac.jobs[install.AGENT_LABEL].update(loaded=False, pid=None, disabled=True)
    lines = status_cli.human(mac.collect(), now=lambda: NOW).splitlines()
    assert lines[0] == f"mooring {cli.agent_version()} - not paired (mooring pair)"
    assert lines[1] == "agent     stopped by you"
