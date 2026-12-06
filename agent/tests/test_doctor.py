"""`wm doctor` on the healthy scratch Mac of the status tests, breaking one fact per case.
launchctl and pmset are the fake behind `run`, tool discovery and the health read are
injected, and nothing reaches launchd or the network."""
import functools
import json
import os
import time
from pathlib import Path

import pytest

from tests import contract
from tests.test_wm_status import NOW, TOKEN, Mac
from wm_agent import agents_probe, config, doctor, fuse, install, launcher, paths, status_cli, tools
from wm_agent.adapters import registry


def protected_note(who: str) -> str:
    return ("Folders inside Desktop, Documents, Downloads, iCloud Drive or external disks are "
            "protected by macOS. The agent may be refused there, or macOS asks once whether "
            f"{who} may access the folder; prefer folders outside them, such as ~/Development.")


PROTECTED_NOTE = protected_note("Python")


class Doctor:
    def __init__(self, mac: Mac):
        self.mac = mac
        self.missing: set[str] = set()
        # Each agent with a minimum version is at it.
        self.versions = {"hermes": "0.23.4", "agy": "1.5.0"}
        self.health = (200, "200")
        self.health_calls: list[str] = []
        (mac.env.home / ".codex").mkdir()

    def tools(self, *, run):
        assert run is self.mac
        return [{"id": tool.id, "name": tool.name, "required": tool.required,
                 "group": tool.group, "found": tool.id not in self.missing,
                 "path": None if tool.id in self.missing else f"/opt/homebrew/bin/{tool.id}",
                 "version": None if tool.id in self.missing
                 else self.versions.get(tool.id, "1.2.3"),
                 "managed_by": "brew", "actions": []} for tool in tools.TOOLS]

    def read_health(self, server):
        self.health_calls.append(server)
        return self.health

    def context(self) -> doctor.DoctorContext:
        return doctor.collect_context(run=self.mac, health=self.read_health, tools=self.tools,
                                      now=lambda: NOW)

    def results(self) -> dict[str, dict]:
        return {r["id"]: r for r in doctor.run_checks(self.context())}

    def patch_main(self, monkeypatch) -> None:
        monkeypatch.setattr(doctor, "collect_context", functools.partial(
            doctor.collect_context, run=self.mac, health=self.read_health, tools=self.tools,
            now=lambda: NOW))


@pytest.fixture
def mac(agent_env) -> Mac:
    return Mac(agent_env)


@pytest.fixture
def doc(mac) -> Doctor:
    return Doctor(mac)


def test_a_healthy_mac_passes_every_check(doc):
    results = doc.results()
    assert [r["id"] for r in results.values() if not r["ok"]] == []
    assert all(r["fix"] is None for r in results.values())
    assert doc.health_calls == ["https://agents.murygin.app"]


def _status(mac, **changes):
    mac.write_status(**changes)


def _agent(mac, **changes):
    mac.jobs[install.AGENT_LABEL].update(changes)


BREAKS = {
    "wm_path": lambda d: d.mac.write_plist(install.AGENT_LABEL, "/Users/owner/old/bin/wm"),
    "paired": lambda d: paths.credentials_path().unlink(),
    "agent_plist": lambda d: status_cli.plist_path(install.AGENT_LABEL).unlink(),
    "launcher": lambda d: d.mac.use_launcher(Path(str(launcher.SYSTEM_APPLICATIONS / "Gone.app")
                                                  + launcher.SUFFIX)),
    "agent_loaded": lambda d: _agent(d.mac, loaded=False, pid=None),
    "agent_running": lambda d: _agent(d.mac, pid=None),
    "agent_alive": lambda d: Mac.touch(paths.alive_path(), 75),
    "fuse": lambda d: fuse.crashloop_path().write_text("6 starts inside 600s"),
    "agent_status": lambda d: Mac.touch(paths.status_path(), 45),
    "stuck_threads": lambda d: d.mac.write_status(stuck=["pane-monitor"]),
    "version_match": lambda d: d.mac.write_status(agent_version="0.4.0"),
    "plist_current": lambda d: d.mac.write_plist(install.WATCHDOG_LABEL, "/x/wm"),
    "watchdog": lambda d: status_cli.plist_path(install.WATCHDOG_LABEL).unlink(),
    "watchdog_gave_up": lambda d: d.mac.write_watchdog(gave_up=True, restarts_last_hour=3),
    "core_health": lambda d: setattr(d, "health", (502, "502")),
    "core_token": lambda d: d.mac.write_status(core={
        "last_ok_at": None, "failing_since": "2026-11-22T05:00:00Z", "reason": "refused",
        "detail": "HTTP 401 Unauthorized"}),
    "panel_link": lambda d: d.mac.write_status(panel={
        "open": False, "since": "2026-11-22T04:55:00Z", "last_error": "TimeoutError"}),
    "hooks": lambda d: (d.mac.env.home / ".claude" / "settings.json").write_text("{}"),
    "fast_hook": lambda d: d.mac.fast_hook().unlink(),
    **{f"tool_{agent}": functools.partial(lambda agent, d: _agent_missing(d, agent), agent)
       for agent in registry.AGENTS},
    **{f"agent_version_{agent}": functools.partial(lambda agent, d: _agent_old(d, agent), agent)
       for agent in registry.AGENTS if agents_probe.min_version(agent)},
    **{f"signed_in_{agent}": functools.partial(lambda agent, d: _signed_out(d.mac, agent), agent)
       for agent in registry.AGENTS},
    "codex_homes": lambda d: _codex_homes(d.mac, "/nonexistent/wm-test-codex"),
    "codex_signed_in": lambda d: d.mac.write_status(accounts=[
        {**row, "signed_in": False} for row in contract.load("status-v1.json")["accounts"]]),
    "custom_agents": lambda d: _custom(d.mac, command="/nonexistent/wm-test-goose"),
    "tool_tmux": lambda d: d.missing.add("tmux"),
    "tool_uv": lambda d: d.missing.add("uv"),
    "tool_git": lambda d: d.missing.add("git"),
    "tool_cswap": lambda d: d.missing.add("cswap"),
    "cswap_reads": lambda d: d.mac.write_status(cswap={
        **contract.load("status-v1.json")["cswap"], "read_at": "2026-11-22T04:52:00Z"}),
    "roots": lambda d: paths.config_path().write_text('roots = ["/nonexistent/wm-test"]\n'),
    "roots_protected": lambda d: _protected_root(d.mac),
    "console": lambda d: setattr(d.mac, "managername", "Background"),
    "keep_awake": lambda d: d.mac.write_status(keep_awake={
        **contract.load("status-v1.json")["keep_awake"], "active": False, "pid": None,
        "reason": "failed: caffeinate not found"}),
}


def _catalog(mac, agent: str, **changes) -> list[dict]:
    """The contract's `agents`, with `agent` in it and `changes` on its row."""
    rows = [row for row in contract.load("status-v1.json")["agents"] if row["agent"] != agent]
    row = {"agent": agent, "version": "1.2.3", "signed_in": True, "models": 1,
           "min_version": agents_probe.min_version(agent), "below_min": False}
    return [*rows, {**row, **changes}]


def _agent_missing(d, agent: str) -> None:
    """An agent the running agent offers, which tether no longer finds."""
    d.missing.add(agent)
    d.mac.write_status(agents=_catalog(d.mac, agent))


def _agent_old(d, agent: str) -> None:
    d.versions[agent] = "0.0.1"


def _signed_out(mac, agent: str) -> None:
    """The catalog says `agent` is signed out; for Codex, with no folder rows, so the Codex
    folders check has nothing to say and this check is the one that judges."""
    changes = {"accounts": []} if agent == "codex" else {}
    mac.write_status(agents=_catalog(mac, agent, signed_in=False), **changes)


def _codex_homes(mac, *homes: str) -> None:
    paths.config_path().write_text(paths.config_path().read_text()
                                   + f"codex_homes = {json.dumps(list(homes))}\n")


def _custom(mac, *, name="goose", command, extra="") -> None:
    """One `custom_agents` entry in the config, plus `extra` TOML lines."""
    paths.config_path().write_text(
        paths.config_path().read_text()
        + f'custom_agents = [{{ name = "{name}", label = "Goose", command = {json.dumps(command)}, '
        + 'args = ["acp"] }]\n' + extra)


def _executable(mac) -> str:
    tool = mac.env.home / "bin" / "goose"
    tool.parent.mkdir(exist_ok=True)
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    return str(tool)


def _protected_root(mac):
    root = mac.env.home / "Documents" / "code"
    root.mkdir(parents=True)
    paths.config_path().write_text(f"roots = [{json.dumps(str(root))}]\n")


# id, case, severity, (fix kind, action or text)
CASES = [
    ("wm_path", "wm_path", "error", ("action", "repair")),
    ("paired", "paired", "error", ("action", "pair")),
    ("agent_plist", "agent_plist", "error", ("action", "repair")),
    ("launcher", "launcher", "error", ("action", "repair")),
    ("agent_loaded", "agent_loaded", "error", ("action", "start")),
    ("agent_running", "agent_running", "error", ("action", "restart")),
    ("agent_alive", "agent_alive", "error", ("action", "restart")),
    ("fuse", "fuse", "error", ("action", "start")),
    ("agent_status", "agent_status", "warn", ("action", "restart")),
    ("stuck_threads", "stuck_threads", "warn", ("action", "restart")),
    ("version_match", "version_match", "warn", ("action", "restart")),
    ("plist_current", "plist_current", "warn", ("action", "repair")),
    ("watchdog", "watchdog", "warn", ("action", "install_watchdog")),
    ("watchdog", "watchdog_gave_up", "warn", ("action", "start")),
    ("core_health", "core_health", "error",
     ("info", "Check the network, then the server in Coolify")),
    ("core_token", "core_token", "error", ("action", "pair")),
    ("panel_link", "panel_link", "warn",
     ("info", "Sessions run; the panel's Chat tab is dead until it reconnects")),
    ("hooks", "hooks", "error", ("action", "repair")),
    ("fast_hook", "fast_hook", "error", ("action", "repair")),
    *((f"tool_{agent}", f"tool_{agent}", "error" if agent == "claude" else "info",
       ("action", f"tool:{agent}")) for agent in registry.AGENTS),
    *((f"agent_version_{agent}", f"agent_version_{agent}", "warn",
      ("action", f"tool:{agent}:update"))
      for agent in registry.AGENTS if agents_probe.min_version(agent)),
    # Claude's Sign In is for cswap's active account, 2 in the contract
    *((f"signed_in_{agent}", f"signed_in_{agent}", "warn",
       ("action", f"signin:{agent}:{2 if agent == 'claude' else 1}"))
      for agent in registry.AGENTS),
    ("codex_homes", "codex_homes", "error", ("action", "open_settings:agents:codex")),
    ("codex_signed_in", "codex_signed_in", "warn", ("action", "signin:codex:1")),
    ("custom_agents", "custom_agents", "warn", ("action", "open_settings:agents")),
    ("tool_tmux", "tool_tmux", "error", ("action", "tool:tmux")),
    ("tool_uv", "tool_uv", "error", ("action", "tool:uv")),
    ("tool_git", "tool_git", "error", ("action", "tool:git")),
    ("tool_cswap", "tool_cswap", "info", ("action", "tool:cswap")),
    ("cswap_reads", "cswap_reads", "warn", ("action", "tool:cswap")),
    ("roots", "roots", "error", ("action", "open_settings:agent")),
    ("roots_protected", "roots_protected", "info", ("info", PROTECTED_NOTE)),
    ("console", "console", "info", ("info", "Run over SSH: Keychain checks are unknown here")),
    ("keep_awake", "keep_awake", "info", ("info", "failed: caffeinate not found")),
]


# An agent with no minimum version is always new enough.
NEVER_FAIL = {f"agent_version_{agent}" for agent in registry.AGENTS
              if agents_probe.min_version(agent) is None}


def test_every_check_has_a_failing_case():
    assert sorted({case[0] for case in CASES} | NEVER_FAIL) == sorted(doctor.CHECK_IDS)


@pytest.mark.parametrize(("check_id", "case", "severity", "fix"), CASES,
                         ids=[case[1] for case in CASES])
def test_each_check_passes_and_fails(doc, check_id, case, severity, fix):
    assert doc.results()[check_id]["ok"] is True
    BREAKS[case](doc)
    result = doc.results()[check_id]
    assert (result["ok"], result["severity"]) == (False, severity)
    kind, value = fix
    assert result["fix"]["kind"] == kind
    assert result["fix"]["action" if kind == "action" else "text"] == value
    assert result["detail"]
    contract.assert_shape(result["fix"], contract.load("wm-doctor-v1.json")["checks"][0]["fix"])


def test_a_dependent_check_passes_while_its_cause_fails(doc, mac):
    _agent(mac, loaded=False, pid=None, disabled=True)
    results = doc.results()
    assert results["agent_loaded"] == {
        "id": "agent_loaded", "ok": True, "severity": "error", "title": "The agent is loaded",
        "detail": "Stopped by you",
        "fix": {"kind": "info", "action": None, "label": None, "text": "Stopped by you"}}
    for check_id in ("agent_running", "agent_alive", "agent_status", "panel_link"):
        assert results[check_id]["ok"] is True, check_id
    paths.credentials_path().unlink()
    doc.health_calls.clear()
    assert doc.results()["core_health"]["ok"] is True and doc.health_calls == []


def test_a_dead_agents_leftover_status_file_is_not_judged(doc, mac):
    mac.write_status(stuck=["pane-monitor"], agent_version="0.4.0")
    _agent(mac, pid=None)
    results = doc.results()
    assert results["agent_running"]["ok"] is False
    for check_id in ("stuck_threads", "version_match"):
        assert results[check_id]["ok"] is True, check_id
    assert results["stuck_threads"]["detail"] == "Not running"
    assert results["version_match"]["detail"].endswith("the agent is not running")


def test_a_loaded_job_the_owner_disabled_with_no_process_reads_stopped_by_you(doc, mac):
    _agent(mac, disabled=True, pid=None)
    results = doc.results()
    assert results["agent_loaded"]["detail"] == "Loaded in launchd"
    assert (results["agent_running"]["ok"], results["agent_running"]["detail"]) == (
        True, "Stopped by you")


def test_a_running_job_the_owner_disabled_reads_its_pid(doc, mac):
    _agent(mac, disabled=True, pid=4321)
    result = doc.results()["agent_running"]
    assert (result["ok"], result["detail"], result["fix"]) == (
        True, "pid 4321 (disabled: it will not start again after a logout)", None)


LAUNCHD_CHECKS = ("agent_loaded", "agent_running", "agent_alive", "agent_status",
                  "stuck_threads", "version_match", "watchdog", "panel_link",
                  *(f"signed_in_{agent}" for agent in registry.AGENTS), "codex_signed_in",
                  "cswap_reads", "keep_awake")


def test_an_unanswered_launchctl_is_unknown_never_a_verdict(doc, mac, capsys, monkeypatch):
    mac.hung = {"print", "print-disabled"}
    Mac.touch(paths.alive_path(), 500)
    mac.write_status(stuck=["pane-monitor"], agent_version="0.4.0")
    results = doc.results()
    for check_id in LAUNCHD_CHECKS:
        assert (results[check_id]["ok"], results[check_id]["detail"],
                results[check_id]["fix"]) == (
            True, "Unknown: launchctl did not answer in time", None), check_id
    doc.patch_main(monkeypatch)
    assert doctor.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_no_status_file_with_launchd_unanswered_is_unknown_not_stopped(doc, mac):
    mac.hung = {"print", "print-disabled"}
    paths.status_path().unlink()
    assert doc.results()["version_match"]["detail"] == "Unknown: launchctl did not answer in time"


def test_the_human_summary_counts_unknown_checks(doc, mac, capsys, monkeypatch):
    mac.hung = {"print", "print-disabled"}
    doc.patch_main(monkeypatch)
    assert doctor.main([]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        f"tether doctor: 0 errors, 0 warnings, 0 notes, {len(LAUNCHD_CHECKS)} unknown")


def test_not_loaded_with_no_answer_on_disabled_is_unknown(doc, mac):
    mac.hung = {"print-disabled"}
    _agent(mac, loaded=False, pid=None)
    results = doc.results()
    assert results["agent_loaded"]["detail"] == "Unknown: launchctl did not answer in time"
    assert results["agent_running"]["detail"] == "Not loaded"


def test_a_fast_hook_from_an_older_template_is_out_of_date(doc, mac):
    mac.fast_hook().write_text(mac.fast_hook().read_text() + "# an older line\n")
    result = doc.results()["fast_hook"]
    assert (result["ok"], result["detail"]) == (False, f"Out of date: {mac.fast_hook()}")


def test_the_readings_run_at_once(doc, mac):
    def slow_health(server):
        time.sleep(0.5)
        return 200, "200"

    def slow_tools(*, run):
        time.sleep(0.5)
        return doc.tools(run=run)

    started = time.monotonic()
    ctx = doctor.collect_context(run=mac, health=slow_health, tools=slow_tools, now=lambda: NOW)
    assert time.monotonic() - started < 0.9, "the slowest reading, not the sum"
    assert ctx.health == (200, "200") and len(ctx.tools) == len(tools.TOOLS)


def test_the_fuse_detail_is_its_note(doc):
    fuse.crashloop_path().write_text("6 starts inside 600s; wm agent stopped itself.")
    result = doc.results()["fuse"]
    assert result["detail"] == "6 starts inside 600s; wm agent stopped itself."
    assert result["fix"]["label"] == "Clear and Start"


def test_a_raising_check_is_reported_and_the_run_goes_on(doc):
    def broken(*, run):
        raise RuntimeError("discovery exploded")
    doc.tools = broken
    results = doc.results()
    assert list(results) == list(doctor.CHECK_IDS)
    for check_id in ("tool_claude", "tool_tmux", "tool_uv", "tool_git", "tool_cswap",
                     "cswap_reads"):
        assert results[check_id]["ok"] is False
        assert results[check_id]["detail"] == "The check failed: RuntimeError"
        assert results[check_id]["fix"] is None
    assert results["roots"]["ok"] is True and results["console"]["ok"] is True

    def explode(ctx):
        raise KeyError("x")
    checks = (doctor.Check("first", "warn", "First", explode), *doctor.CHECKS[:2])
    out = doctor.run_checks(doc.context(), checks)
    assert (out[0]["id"], out[0]["ok"], out[0]["detail"]) == (
        "first", False, "The check failed: KeyError")
    assert [r["ok"] for r in out[1:]] == [True, True]


def answer(capsys, exit_code) -> dict:
    assert doctor.main(["--json"]) == exit_code
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    return json.loads(out)


def test_exit_1_only_when_an_error_check_fails(doc, mac, capsys, monkeypatch):
    doc.patch_main(monkeypatch)
    got = answer(capsys, 0)
    assert got["v"] == 1 and got["ok"] is True
    BREAKS["stuck_threads"](doc)
    BREAKS["console"](doc)
    got = answer(capsys, 0)
    assert got["ok"] is True
    assert {c["id"] for c in got["checks"] if not c["ok"]} == {"stuck_threads", "console"}
    BREAKS["tool_tmux"](doc)
    got = answer(capsys, 1)
    assert got["ok"] is False and "error" not in got
    assert doctor.main([]) == 1
    assert TOKEN not in capsys.readouterr().out


def test_the_answer_matches_the_contract(doc, capsys, monkeypatch):
    doc.patch_main(monkeypatch)
    BREAKS["wm_path"](doc)
    BREAKS["roots_protected"](doc)
    got = answer(capsys, 1)
    contract.assert_shape(got, contract.load("wm-doctor-v1.json"))


def test_core_health_is_one_public_call_with_5s_timeout(mac, monkeypatch):
    made, calls = [], []

    class Client:
        def __init__(self, server, token, timeout=30.0):
            made.append((server, token, timeout))

        def request(self, method, path, body=None, *, retry=True, timeout=None):
            calls.append((method, path, body, retry, timeout))
            return 200, {"ok": True}

    monkeypatch.setattr(doctor, "CoreClient", Client)
    ctx = doctor.collect_context(run=mac, tools=lambda *, run: [], now=lambda: NOW)
    assert ctx.health == (200, "200")
    assert made == [("https://agents.murygin.app", None, 5)]
    assert calls == [("GET", "/api/health", None, False, 5)]
    paths.credentials_path().unlink()
    doctor.collect_context(run=mac, tools=lambda *, run: [], now=lambda: NOW)
    assert len(calls) == 1


def test_an_unreachable_server_is_its_detail(monkeypatch):
    class Client:
        def __init__(self, server, token, timeout=30.0):
            pass

        def request(self, method, path, body=None, *, retry=True, timeout=None):
            raise doctor.CoreUnreachable("URLError")

    monkeypatch.setattr(doctor, "CoreClient", Client)
    assert doctor.public_health("https://agents.murygin.app") == (None, "unreachable (URLError)")


def test_check_ids_in_the_contract_order(doc):
    fixture = contract.load("wm-doctor-v1.json")["checks"]
    assert doctor.CHECK_IDS == tuple(check["id"] for check in fixture)
    assert tuple(check.id for check in doctor.CHECKS) == doctor.CHECK_IDS
    produced = doctor.run_checks(doc.context())
    assert tuple(r["id"] for r in produced) == doctor.CHECK_IDS
    assert [(r["severity"], r["title"]) for r in produced] == [
        (c["severity"], c["title"]) for c in fixture]


def test_roots_protected_text(agent_env):
    assert doctor.roots_protected_note is config.roots_protected_note
    assert doctor.is_protected is config.is_protected
    fixture = {c["id"]: c for c in contract.load("wm-doctor-v1.json")["checks"]}
    assert fixture["roots_protected"]["fix"]["text"] == PROTECTED_NOTE
    home = Path.home()
    for inside in [home / "Desktop", home / "Documents" / "code", home / "Downloads" / "x",
                   home / "Library" / "Mobile Documents" / "com~apple~CloudDocs",
                   Path("/Volumes/External/work")]:
        assert doctor.is_protected(inside), inside
    for outside in [home, home / "Development", home / "Documents2", Path("/Users/Shared")]:
        assert not doctor.is_protected(outside), outside


def test_launcher_check_pass_and_fail_with_repair(doc, mac, monkeypatch, tmp_path):
    assert doc.results()["launcher"]["detail"] == "Starts tether directly"
    fixture = {c["id"]: c for c in contract.load("wm-doctor-v1.json")["checks"]}
    assert fixture["launcher"]["detail"] == "Starts tether directly"     # the wm shape, as the note
    path = mac.install_app()
    mac.use_launcher(path)
    results = doc.results()
    assert (results["launcher"]["ok"], results["launcher"]["detail"]) == (True, str(path))
    assert results["wm_path"]["ok"] is True and results["plist_current"]["ok"] is True
    mac.codesign_rc = 3
    result = doc.results()["launcher"]
    assert (result["ok"], result["fix"]["action"]) == (False, "repair")
    assert result["detail"] == (f"Not a Tether launcher: {path} "
                                "(signature check failed: code failed to satisfy)")
    path.unlink()
    result = doc.results()["launcher"]
    assert result["detail"] == f"Not a Tether launcher: {path} (not found)"
    assert result["fix"] == doctor.REPAIR
    status_cli.plist_path(install.AGENT_LABEL).unlink()
    assert doc.results()["launcher"]["ok"] is True


def test_roots_protected_names_tether_or_python_by_shape(doc, mac):
    _protected_root(mac)
    assert doc.results()["roots_protected"]["fix"]["text"] == protected_note("Python")
    mac.use_launcher(mac.install_app())
    assert doc.results()["roots_protected"]["fix"]["text"] == protected_note("Tether")
    status_cli.plist_path(install.AGENT_LABEL).unlink()
    assert doc.results()["roots_protected"]["fix"]["text"] == protected_note("Python")


def test_wm_path_asks_for_repair_while_launchd_runs_wm(doc, mac):
    wm = mac.env.bin_dir / "wm"
    assert os.path.realpath(wm) != os.path.realpath(mac.wm)
    for label in mac.jobs:
        mac.write_plist(label, str(wm))
    result = doc.results()["wm_path"]
    assert (result["ok"], result["fix"]["kind"], result["fix"]["action"]) == (
        False, "action", "repair")
    assert str(wm) in result["detail"] and mac.wm in result["detail"]


def test_hooks_count_only_our_current_entries(doc, mac):
    path = mac.env.home / ".claude" / "settings.json"
    settings = json.loads(path.read_text())
    settings["hooks"]["Stop"][0]["hooks"][0]["command"] = "/old/wm hook Stop"
    settings["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "say done"}]})
    path.write_text(json.dumps(settings))
    assert doc.results()["hooks"]["detail"] == "12 of 13"
    path.write_text("[1, 2]")
    result = doc.results()["hooks"]
    assert result["ok"] is False and result["fix"]["kind"] == "info"
    assert "is not a JSON object" in result["detail"]


def test_hooks_fail_while_a_guard_rule_is_missing(doc, mac):
    path = mac.env.home / ".claude" / "settings.json"
    settings = json.loads(path.read_text())
    assert doc.results()["hooks"]["ok"] is True
    settings["permissions"]["deny"].remove(install.guard_rules()[0])
    path.write_text(json.dumps(settings))
    result = doc.results()["hooks"]
    assert (result["ok"], result["detail"], result["fix"]["action"]) == (
        False, "13 of 13, 2 of 3 guard rules", "repair")


def test_keep_awake_follows_the_setting_in_config(doc, mac):
    assert doc.results()["keep_awake"]["ok"] is True
    roots = paths.config_path().read_text()
    paths.config_path().write_text(roots + '\n[keep_awake]\nwhen = "always"\ndisplay = "on"\n')
    result = doc.results()["keep_awake"]
    assert result["ok"] is False
    assert result["detail"] == ("The agent still keeps when sessions (set to always), "
                                "display allow (set to on)")
    assert result["fix"]["text"] == "1 live session, on power"
    mac.write_status(keep_awake={**contract.load("status-v1.json")["keep_awake"],
                                 "when": "always", "display": "on", "pid": os.getpid(),
                                 "reason": "always, on power"})
    assert doc.results()["keep_awake"]["ok"] is True


def test_human_form_lists_failing_first(doc, capsys, monkeypatch):
    doc.patch_main(monkeypatch)
    BREAKS["console"](doc)
    BREAKS["stuck_threads"](doc)
    BREAKS["tool_tmux"](doc)
    assert doctor.main([]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[:7] == [
        "tether doctor: 1 errors, 1 warnings, 1 notes",
        "FAIL error tmux is installed: Not found",
        "           fix: Install tmux",
        "FAIL warn  No agent thread is stuck: Stuck: pane-monitor",
        "           fix: Restart Agent",
        "FAIL info  Running on this Mac's own screen: Background",
        "           fix: Run over SSH: Keychain checks are unknown here",
    ]
    assert lines[7] == "ok         tether is the one launchd runs: " + doc.mac.wm
    assert len(lines) == 7 + len(doctor.CHECK_IDS) - 3


def test_doctor_never_runs_launchctl_changes(doc, mac):
    doc.results()
    verbs = {call[1] for call in mac.calls if call[0] == "launchctl"}
    assert verbs == {"print", "print-disabled", "managername"}


# --- the agents ---------------------------------------------------------------------------

def _agent_results(results: dict[str, dict]) -> dict[str, dict]:
    ids = {check.id for check in doctor._agent_checks()}
    return {check_id: result for check_id, result in results.items() if check_id in ids}


def test_only_claude_installed_is_healthy(doc, mac):
    doc.missing |= {"codex", "hermes", "agy", "opencode"}
    mac.write_status(agents=[row for row in contract.load("status-v1.json")["agents"]
                             if row["agent"] == "claude"],
                     accounts=[row for row in contract.load("status-v1.json")["accounts"]
                               if row["agent"] == "claude"])
    (mac.env.home / ".codex").rmdir()
    results = doc.results()
    agents = _agent_results(results)
    assert [check_id for check_id, r in agents.items() if not r["ok"]] == []
    assert all(r["fix"] is None for r in agents.values())
    assert agents["tool_codex"]["detail"] == "Not installed: Codex sessions are not offered"
    assert agents["codex_homes"]["detail"] == "Codex is not installed"
    assert doctor.healthy(list(results.values()))


def test_claude_missing_is_error(doc):
    doc.missing.add("claude")
    result = doc.results()["tool_claude"]
    assert (result["ok"], result["severity"], result["detail"]) == (False, "error", "Not found")
    assert result["fix"] == doctor.action("tool:claude", "Install Claude Code")
    assert not doctor.healthy(list(doc.results().values()))


def test_codex_below_min_version_warns_with_update(doc, monkeypatch):
    minimum = agents_probe.min_version
    monkeypatch.setattr(doctor.agents_probe, "min_version",
                        lambda agent: "0.151.0" if agent == "codex" else minimum(agent))
    assert doc.results()["agent_version_codex"]["ok"] is True
    doc.versions["codex"] = "0.150.2"
    result = doc.results()["agent_version_codex"]
    assert (result["ok"], result["severity"], result["detail"]) == (
        False, "warn", "0.150.2 is older than 0.151.0")
    assert result["fix"] == doctor.action("tool:codex:update", "Update Codex")


def test_signed_out_agent_warns_with_signin(doc, mac):
    _signed_out(mac, "agy")
    result = doc.results()["signed_in_agy"]
    assert (result["ok"], result["severity"], result["detail"]) == (False, "warn", "Not signed in")
    assert result["fix"] == doctor.action("signin:agy:1", "Sign In")
    mac.write_status(agents=_catalog(mac, "agy", signed_in=False, below_min=True))
    result = doc.results()["signed_in_agy"]
    assert result["ok"] is True and "older than its minimum" in result["detail"]
    mac.write_status(agents=[])
    assert doc.results()["signed_in_agy"]["detail"] == (
        "Unknown: the agent has not asked Antigravity CLI yet")


def test_codex_home_not_a_folder_is_error(doc, mac):
    file = mac.env.home / "codex-file"
    file.write_text("")
    _codex_homes(mac, str(mac.env.home / ".codex"), str(file))
    result = doc.results()["codex_homes"]
    assert (result["ok"], result["severity"], result["detail"]) == (
        False, "error", f"Not a readable folder: {file}")
    assert result["fix"] == doctor.action("open_settings:agents:codex", "Open Codex Settings")


def test_codex_home_signed_out_names_it(doc, mac):
    work = mac.env.home / ".codex-work"
    work.mkdir()
    _codex_homes(mac, str(mac.env.home / ".codex"), str(work))
    accounts = contract.load("status-v1.json")["accounts"]
    mac.write_status(accounts=[*accounts, {"agent": "codex", "id": 2, "label": "Codex 2",
                                           "active": False, "signed_in": False,
                                           "usage": None}])
    result = doc.results()["codex_signed_in"]
    assert (result["ok"], result["severity"], result["detail"]) == (
        False, "warn", f"Not signed in: Codex 2 ({work})")
    assert result["fix"] == doctor.action("signin:codex:2", "Sign In")
    assert doc.results()["codex_homes"]["ok"] is True


def test_one_signed_out_codex_folder_gives_one_warning(doc, mac):
    accounts = [{**row, "signed_in": False} if row["agent"] == "codex" else row
                for row in contract.load("status-v1.json")["accounts"]]
    mac.write_status(agents=_catalog(mac, "codex", signed_in=False), accounts=accounts)
    results = doc.results()
    warned = [r["id"] for r in results.values() if not r["ok"] and r["severity"] == "warn"]
    assert warned == ["codex_signed_in"]
    assert results["signed_in_codex"]["detail"] == "The Codex folders check judges each folder"
    assert results["codex_signed_in"]["fix"] == doctor.action("signin:codex:1", "Sign In")


def test_signed_in_codex_judges_when_no_folder_rows_exist(doc, mac):
    _signed_out(mac, "codex")
    results = doc.results()
    assert results["signed_in_codex"]["fix"] == doctor.action("signin:codex:1", "Sign In")
    assert results["codex_signed_in"]["ok"] is True


def test_checks_follow_the_registry_order():
    ids = [check.id for check in doctor._agent_checks()]
    expected = [f"{kind}_{agent}" for agent in registry.AGENTS
                for kind in ("tool", "agent_version", "signed_in")]
    assert ids == [*expected, "codex_homes", "codex_signed_in", "custom_agents"]
    start = doctor.CHECK_IDS.index("tool_claude")
    assert list(doctor.CHECK_IDS[start:start + len(ids)]) == ids
    severities = {check.id: check.severity for check in doctor._agent_checks()}
    assert [severities[f"tool_{agent}"] for agent in registry.AGENTS] == [
        "error", *["info"] * (len(registry.AGENTS) - 1)]


def test_no_custom_agent_passes(doc):
    assert doc.results()["custom_agents"]["detail"] == "None added"


def test_a_custom_agent_whose_command_is_missing_is_named(doc, mac):
    _custom(mac, command="/nonexistent/wm-test-goose")
    result = doc.results()["custom_agents"]
    assert result["ok"] is False
    assert result["detail"] == "Goose: /nonexistent/wm-test-goose is not found on this Mac"


def test_a_custom_agent_entry_that_does_not_read_says_why(doc, mac):
    paths.config_path().write_text(paths.config_path().read_text()
                                   + 'custom_agents = [{ name = "goose" }]\n')
    result = doc.results()["custom_agents"]
    assert result["ok"] is False
    assert result["detail"] == "goose is not used: command is required"
    assert result["fix"]["action"] == "open_settings:agents"


def test_a_custom_agent_that_answers_signed_in_passes(doc, mac):
    _custom(mac, command=_executable(mac))
    mac.write_status(agents=_catalog(mac, "goose"))
    result = doc.results()["custom_agents"]
    assert (result["ok"], result["detail"]) == (True, "Goose")


def test_a_custom_agent_the_agent_has_not_asked_yet_is_unknown(doc, mac):
    _custom(mac, command=_executable(mac))
    result = doc.results()["custom_agents"]
    assert (result["ok"], result["detail"]) == (True, "Goose: unknown, the agent has not asked it yet")


def test_a_custom_agent_that_asks_to_sign_in_fails(doc, mac):
    _custom(mac, command=_executable(mac))
    mac.write_status(agents=_catalog(mac, "goose", signed_in=False))
    result = doc.results()["custom_agents"]
    assert (result["ok"], result["detail"]) == (False, "Goose: asks to sign in first")


def test_a_custom_agent_that_is_off_is_not_judged(doc, mac):
    _custom(mac, command="/nonexistent/wm-test-goose", extra='disabled_agents = ["goose"]\n')
    result = doc.results()["custom_agents"]
    assert (result["ok"], result["detail"]) == (True, "Goose: off")
