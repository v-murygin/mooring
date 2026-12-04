import copy
import json
import os
import plistlib
import shlex
import stat
import sys
from pathlib import Path

import pytest

from tests import fakes
from wm_agent import control_lock, install, launcher, paths
from wm_agent.config import Credentials, save_credentials
from wm_agent.http import CoreClient

OWNER = {
    "cleanupPeriodDays": 30,
    "hooks": {"Stop": [{"hooks": [{"type": "command",
                                    "command": "~/.claude/scripts/telegram-notify.sh"}]}],
              "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard.sh"}]}]},
}

WM = "/x/wm hook"
FAST = "/s/bin/wm-hook-fast"
FAST_HOOK_SOURCE = install.fast_hook_source

# A launchctl that answers each subcommand from a JSON script: per subcommand, a
# list of exit codes consumed one per call (the last one repeats) and an optional
# stdout. It logs in the format of `tests/fakes.py`, so `fakes.calls` reads it.
_SCRIPTED_LAUNCHCTL = '''#!{python}
import json, os, sys
with open(os.environ["WM_FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"name": "launchctl", "argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
script_path = os.environ["WM_LAUNCHCTL_SCRIPT"]
with open(script_path) as handle:
    script = json.load(handle)
sub = sys.argv[1] if len(sys.argv) > 1 else ""
entry = script.get(sub, {{}})
codes = entry.get("exit", [0])
code = codes[0]
if len(codes) > 1:
    entry["exit"] = codes[1:]
    with open(script_path, "w") as handle:
        json.dump(script, handle)
sys.stdout.write(entry.get("stdout", ""))
sys.exit(code)
'''


class Launchctl:
    def __init__(self, path: Path, log: Path):
        self.path = path
        self.log = log
        self.script = {"print": {"exit": [113]}, "print-disabled": {"stdout": "disabled services = {\n}\n"}}
        self._write()

    def set(self, sub: str, **entry) -> None:
        self.script[sub] = entry
        self._write()

    def _write(self) -> None:
        self.path.write_text(json.dumps(self.script))

    def calls(self) -> list[list[str]]:
        return fakes.calls(self.log, "launchctl")


@pytest.fixture
def launchctl(agent_env, monkeypatch, tmp_path) -> Launchctl:
    fake = agent_env.bin_dir / "launchctl"
    fake.write_text(_SCRIPTED_LAUNCHCTL.format(python=sys.executable))
    fake.chmod(0o755)
    script = tmp_path / "launchctl-script.json"
    monkeypatch.setenv("WM_LAUNCHCTL_SCRIPT", str(script))
    return Launchctl(script, agent_env.fake_log)


@pytest.fixture
def clock(monkeypatch):
    state = {"now": 1000.0, "sleeps": []}

    def sleep(seconds):
        state["sleeps"].append(seconds)
        state["now"] += 2.0

    monkeypatch.setattr(install, "_sleep", sleep)
    monkeypatch.setattr(install, "_monotonic", lambda: state["now"])
    return state


@pytest.fixture
def core(monkeypatch):
    sent = []
    answers = {}

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        sent.append({"method": method, "path": path, "body": body, "token": self._token,
                     "server": self.server})
        return answers.get(path, (200, {}))

    monkeypatch.setattr(CoreClient, "request", request)
    return {"sent": sent, "answers": answers}


@pytest.fixture
def ready(agent_env, launchctl, clock, core, monkeypatch, tmp_path):
    """Paired credentials, `tether` and `wm` on PATH (`tether` is the one the install uses) and
    the hook template replaced by a temp file."""
    save_credentials(Credentials("https://core.test", 7, "machine-token-value"))
    for name in ("tether", "wm"):
        cli = agent_env.bin_dir / name
        cli.write_text("#!/bin/sh\nexit 0\n")
        cli.chmod(0o755)
    wm = agent_env.bin_dir / "tether"
    template = tmp_path / "hook_fast.sh"
    template.write_text('#!/bin/sh\nexec "__WM__" hook "$@"\n# spool ${WM_SPOOL:-__SPOOL__}\n')
    monkeypatch.setattr(install, "fast_hook_source", lambda: template)
    return {"wm": str(wm), "settings": agent_env.home / ".claude" / "settings.json"}


def _commands(merged: dict, event: str) -> list[str]:
    return [h["command"] for entry in merged["hooks"][event] for h in entry["hooks"]]


def test_merge_keeps_every_owner_hook_and_key():          # revert-proof
    merged = install.merge_hooks(copy.deepcopy(OWNER), WM, FAST)
    assert merged["cleanupPeriodDays"] == 30
    assert merged["hooks"]["Stop"][0] == OWNER["hooks"]["Stop"][0]          # owner first, unchanged
    assert merged["hooks"]["Stop"][1]["hooks"][0]["command"] == "/x/wm hook Stop"
    assert merged["hooks"]["PreToolUse"][0] == OWNER["hooks"]["PreToolUse"][0]
    assert merged["hooks"]["PreToolUse"][1]["matcher"] == "AskUserQuestion"
    assert {e for e, _ in install.HOOK_EVENTS} <= set(merged["hooks"])


def test_merge_is_idempotent():
    once = install.merge_hooks(copy.deepcopy(OWNER), WM, FAST)
    assert install.merge_hooks(copy.deepcopy(once), WM, FAST) == once


def test_merge_does_not_mutate_its_input_and_keeps_key_order():
    settings = {"model": "opus", "hooks": copy.deepcopy(OWNER["hooks"]), "theme": "dark"}
    before = copy.deepcopy(settings)
    merged = install.merge_hooks(settings, WM, FAST)
    assert settings == before
    assert list(merged) == ["model", "hooks", "theme"]
    assert list(merged["hooks"])[:2] == ["Stop", "PreToolUse"]


def test_merge_replaces_our_own_stale_entry_in_place():
    owner_a = {"hooks": [{"type": "command", "command": "a.sh"}]}
    owner_b = {"hooks": [{"type": "command", "command": "b.sh"}]}
    stale = {"hooks": [{"type": "command", "command": "/old/wm hook Stop", "timeout": 10}]}
    settings = {"hooks": {"Stop": [copy.deepcopy(owner_a), stale, copy.deepcopy(owner_b)]}}
    merged = install.merge_hooks(settings, WM, FAST)
    assert _commands(merged, "Stop") == ["a.sh", "/x/wm hook Stop", "b.sh"]
    assert merged["hooks"]["Stop"][0] == owner_a and merged["hooks"]["Stop"][2] == owner_b


def test_merge_keeps_an_owner_command_that_shares_our_entry():          # revert-proof
    notify = {"type": "command", "command": "~/bin/my-notify.sh"}
    guard = {"type": "command", "command": "guard.sh", "timeout": 5}
    settings = {"hooks": {
        # the owner added a hook to our group: same matcher, ours is updated in place
        "Stop": [{"hooks": [{"type": "command", "command": "'/old/wm' hook Stop"},
                            copy.deepcopy(notify)]}],
        # our command was added to an owner group with another matcher: ours moves out
        "PreToolUse": [{"matcher": "Bash", "hooks": [copy.deepcopy(guard),
                                                     {"type": "command",
                                                      "command": "/old/wm hook PreToolUse"}]}],
    }}
    merged = install.merge_hooks(settings, WM, FAST)
    assert merged["hooks"]["Stop"] == [{"hooks": [
        {"type": "command", "command": "/x/wm hook Stop", "timeout": 10}, notify]}]
    assert merged["hooks"]["PreToolUse"] == [
        {"matcher": "Bash", "hooks": [guard]},
        {"matcher": "AskUserQuestion", "hooks": [
            {"type": "command", "command": "/x/wm hook PreToolUse", "timeout": 10}]}]
    assert install.merge_hooks(copy.deepcopy(merged), WM, FAST) == merged

    # after an install, the owner adds a hook to our group; a re-install keeps it
    once = install.merge_hooks(copy.deepcopy(OWNER), WM, FAST)
    once["hooks"]["Stop"][1]["hooks"].append(copy.deepcopy(notify))
    again = install.merge_hooks(copy.deepcopy(once), WM, FAST)
    assert again == once
    assert _commands(again, "Stop") == [OWNER["hooks"]["Stop"][0]["hooks"][0]["command"],
                                        "/x/wm hook Stop", "~/bin/my-notify.sh"]


def test_merge_recognises_a_quoted_path_and_the_fast_hook_as_ours():
    settings = {"hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "'/Users/a b/wm' hook Stop"}]}],
        "PostToolUse": [{"hooks": [{"type": "command", "command": "/old/state/bin/wm-hook-fast PostToolUse"}]}],
        "SessionEnd": [{"hooks": [{"type": "command", "command": "/x/wmx hook SessionEnd"}]}],
    }}
    merged = install.merge_hooks(settings, WM, FAST)
    assert _commands(merged, "Stop") == ["/x/wm hook Stop"]
    assert _commands(merged, "PostToolUse") == ["/s/bin/wm-hook-fast PostToolUse"]
    assert _commands(merged, "SessionEnd") == ["/x/wmx hook SessionEnd", "/x/wm hook SessionEnd"]


def test_merge_routes_post_tool_use_through_the_fast_path():
    merged = install.merge_hooks({}, WM, FAST)
    assert _commands(merged, "PostToolUse") == ["/s/bin/wm-hook-fast PostToolUse"]
    assert _commands(merged, "PostToolUseFailure") == ["/s/bin/wm-hook-fast PostToolUseFailure"]
    others = [c for e, _ in install.HOOK_EVENTS if e not in install.FAST_EVENTS
              for c in _commands(merged, e)]
    assert others and not any(FAST in c for c in others)
    assert all(h["timeout"] == 10 for entries in merged["hooks"].values()
               for entry in entries for h in entry["hooks"])


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def test_current_wm_prefers_tether_then_wm(tmp_path, monkeypatch):
    wm = _executable(tmp_path / "first" / "wm")
    tether = _executable(tmp_path / "second" / "tether")
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", f"{wm.parent}{os.pathsep}{tether.parent}")
    assert install.current_wm() == str(tether)
    monkeypatch.setenv("PATH", str(wm.parent))
    assert install.current_wm() == str(wm)
    monkeypatch.setenv("PATH", str(empty))
    assert install.current_wm() is None


def test_install_replaces_wm_hook_entries_with_tether_entries():
    settings = copy.deepcopy(OWNER)
    for event, matcher in install.HOOK_EVENTS:
        command = f"{FAST} {event}" if event in install.FAST_EVENTS else f"/x/wm hook {event}"
        entry = {"matcher": matcher} if matcher else {}
        entry["hooks"] = [{"type": "command", "command": command, "timeout": 10}]
        settings["hooks"].setdefault(event, []).append(entry)
    merged = install.merge_hooks(settings, "/y/tether hook", FAST)
    assert install.merge_hooks(copy.deepcopy(merged), "/y/tether hook", FAST) == merged
    owner = {h["command"] for entries in OWNER["hooks"].values() for e in entries
             for h in e["hooks"]}
    for event, _ in install.HOOK_EVENTS:
        ours = [c for c in _commands(merged, event) if c not in owner]
        if event in install.FAST_EVENTS:
            assert ours == [f"{FAST} {event}"]
        else:
            assert ours == [f"/y/tether hook {event}"]
    assert merged["hooks"]["Stop"][0] == OWNER["hooks"]["Stop"][0]
    assert merged["hooks"]["PreToolUse"][0] == OWNER["hooks"]["PreToolUse"][0]


def test_owner_hook_named_like_ours_is_kept():
    owner = [{"type": "command", "command": "tether-notify hook Stop"},
             {"type": "command", "command": "mytether hook Stop"}]
    settings = {"hooks": {"Stop": [{"hooks": copy.deepcopy(owner)},
                                   {"hooks": [{"type": "command",
                                               "command": "/old/tether hook Stop"}]}]}}
    merged = install.merge_hooks(settings, "/y/tether hook", FAST)
    assert merged["hooks"]["Stop"] == [
        {"hooks": owner},
        {"hooks": [{"type": "command", "command": "/y/tether hook Stop", "timeout": 10}]}]


def test_merge_refuses_hooks_that_are_not_an_object():
    with pytest.raises(ValueError):
        install.merge_hooks({"hooks": []}, WM, FAST)
    with pytest.raises(ValueError):
        install.merge_hooks({"hooks": {"Stop": {}}}, WM, FAST)


def test_guard_rules_name_the_key_file_and_the_spool(agent_env):
    key = str(paths.credentials_path())
    spool = str(paths.spool_dir())
    assert install.guard_rules() == [f"Read(/{key})", f"Edit(/{key})", f"Edit(/{spool}/**)"]
    assert all(rule.split("(", 1)[1].startswith("//") for rule in install.guard_rules())


def test_merge_guard_adds_the_rules_after_the_owner_rules_once(agent_env):
    settings = {"model": "opus", "permissions": {"allow": ["Bash(ls)"], "deny": ["Read(.env)"]}}
    before = copy.deepcopy(settings)
    merged = install.merge_guard(settings)
    assert settings == before
    assert merged["permissions"]["allow"] == ["Bash(ls)"]
    assert merged["permissions"]["deny"] == ["Read(.env)", *install.guard_rules()]
    assert install.merge_guard(copy.deepcopy(merged)) == merged
    assert install.merge_guard({})["permissions"] == {"deny": install.guard_rules()}


def test_merge_guard_keeps_a_rule_the_owner_already_has_where_it_is(agent_env):
    first = install.guard_rules()[1]
    merged = install.merge_guard({"permissions": {"deny": [first, "Bash(rm *)"]}})
    assert merged["permissions"]["deny"] == [first, "Bash(rm *)", install.guard_rules()[0],
                                             install.guard_rules()[2]]


def test_merge_guard_refuses_permissions_of_the_wrong_shape(agent_env):
    with pytest.raises(install.SettingsError):
        install.merge_guard({"permissions": []})
    with pytest.raises(install.SettingsError):
        install.merge_guard({"permissions": {"deny": "Read(.env)"}})


def test_hook_events_are_the_twelve_and_the_ask_matcher():
    names = [e for e, m in install.HOOK_EVENTS if m is None]
    assert len(names) == 12 and "StopFailure" in names and "PreToolUse" not in names
    assert ("PreToolUse", "AskUserQuestion") in install.HOOK_EVENTS


def test_plist_keepalive_is_a_dict_and_throttle_30(agent_env):
    argv = ["/a&b/wm", "agent", "<x>"]
    path_env = install.launchd_path_env()
    assert path_env.startswith(f"{agent_env.home}/.local/bin:/opt/homebrew/bin")
    agent = plistlib.loads(install.render_plist(install.AGENT_LABEL, argv, path_env))
    watchdog = plistlib.loads(install.render_plist(install.WATCHDOG_LABEL, argv, path_env))
    assert agent["KeepAlive"] == {"SuccessfulExit": False}
    assert watchdog["KeepAlive"] is True
    for plist, out_log, err_log in (
            (agent, "workflow-murygin-agent.out.log", "workflow-murygin-agent.err.log"),
            (watchdog, "workflow-murygin-watchdog.out.log", "workflow-murygin-watchdog.err.log")):
        assert plist["ThrottleInterval"] == 30 and plist["RunAtLoad"] is True
        assert plist["EnvironmentVariables"]["PATH"] == path_env
        assert plist["ProgramArguments"] == argv
        logs = agent_env.home / "Library" / "Logs"
        assert plist["StandardOutPath"] == str(logs / out_log)
        assert plist["StandardErrorPath"] == str(logs / err_log)
    assert agent["Label"] == install.AGENT_LABEL and watchdog["Label"] == install.WATCHDOG_LABEL
    with pytest.raises(ValueError):
        install.render_plist("com.example.other", argv, path_env)


def test_both_plists_carry_the_app_bundle_identifier():
    assert install.APP_BUNDLE_ID == "com.murygin.workflow-murygin.app"
    for label in (install.AGENT_LABEL, install.WATCHDOG_LABEL):
        rendered = install.render_plist(label, ["/x/wm", "agent"], "/usr/bin")
        assert b"<key>AssociatedBundleIdentifiers</key>\n  <array><string>" \
               b"com.murygin.workflow-murygin.app</string></array>" in rendered
        assert plistlib.loads(rendered)["AssociatedBundleIdentifiers"] == [install.APP_BUNDLE_ID]


def test_install_needs_credentials(agent_env, launchctl, capsys):
    assert install.main([]) == 1
    assert "Run tether pair first" in capsys.readouterr().err
    assert launchctl.calls() == []


def test_install_runs_under_the_control_lock(ready, launchctl, capsys, monkeypatch):
    seen = []
    real = install._install
    monkeypatch.setattr(install, "_install",
                        lambda args: seen.append(control_lock.holder()["action"]) or real(args))
    assert install.main([]) == 0
    assert seen == ["install"] and control_lock.holder() is None
    with control_lock.hold("ctl restart"):
        assert install.main([]) == 4
    assert capsys.readouterr().err.startswith("Another tether action is running: ctl restart since ")
    assert seen == ["install"], "a busy install changes nothing"


def test_install_writes_settings_when_there_were_none(ready, capsys):
    assert install.main([]) == 0
    merged = json.loads(ready["settings"].read_text())
    assert _commands(merged, "Stop") == [f"{ready['wm']} hook Stop"]
    assert not list(ready["settings"].parent.glob("settings.json.wm-backup-*"))
    assert merged["permissions"]["deny"] == install.guard_rules()


def test_install_backs_up_settings_and_refuses_invalid_json(ready, capsys):
    settings = ready["settings"]
    settings.parent.mkdir(parents=True)
    old = (json.dumps(OWNER, indent=4) + "\n").encode()
    settings.write_bytes(old)
    settings.chmod(0o640)
    assert install.main([]) == 0
    backups = list(settings.parent.glob("settings.json.wm-backup-*"))
    assert len(backups) == 1 and backups[0].read_bytes() == old
    text = settings.read_text()
    assert text.endswith("}\n") and json.loads(text)["cleanupPeriodDays"] == 30
    assert stat.S_IMODE(settings.stat().st_mode) == 0o640
    assert install.main([]) == 0                    # a second run in the same second keeps both
    assert len(list(settings.parent.glob("settings.json.wm-backup-*"))) == 2
    assert backups[0].read_bytes() == old

    for bad in (b"{not json", b"[1, 2]", b'{"hooks": []}'):
        settings.write_bytes(bad)
        fast = paths.state_dir() / "bin" / "wm-hook-fast"
        fast.unlink(missing_ok=True)
        assert install.main([]) == 1
        assert settings.read_bytes() == bad
        assert not fast.exists()
    assert "settings.json" in capsys.readouterr().err


def test_install_keeps_a_symlinked_settings_file_a_symlink(ready, tmp_path):
    real = tmp_path / "dotfiles" / "settings.json"
    real.parent.mkdir()
    real.write_text(json.dumps(OWNER))
    ready["settings"].parent.mkdir(parents=True)
    ready["settings"].symlink_to(real)
    assert install.main([]) == 0
    assert ready["settings"].is_symlink()
    assert _commands(json.loads(real.read_text()), "Stop")[0] == OWNER["hooks"]["Stop"][0]["hooks"][0]["command"]


def test_install_copies_the_fast_hook_outside_the_venv(ready):
    assert install.main([]) == 0
    fast = paths.state_dir() / "bin" / "wm-hook-fast"
    assert stat.S_IMODE(fast.stat().st_mode) == 0o755
    text = fast.read_text()
    assert ready["wm"] in text and str(paths.spool_dir()) in text
    assert "__WM__" not in text and "__SPOOL__" not in text
    merged = json.loads(ready["settings"].read_text())
    assert _commands(merged, "PostToolUse") == [f"{fast} PostToolUse"]


def test_install_bootstraps_in_the_gui_domain(ready, launchctl, agent_env):
    launchctl.set("print", exit=[0, 0, 113])
    assert install.main([]) == 0
    uid = os.getuid()
    label = install.AGENT_LABEL
    plist = agent_env.home / "Library" / "LaunchAgents" / f"{label}.plist"
    assert launchctl.calls() == [
        ["bootout", f"gui/{uid}/{label}"],
        ["print", f"gui/{uid}/{label}"],
        ["print", f"gui/{uid}/{label}"],
        ["print", f"gui/{uid}/{label}"],
        ["print-disabled", f"gui/{uid}"],
        ["enable", f"gui/{uid}/{label}"],
        ["bootstrap", f"gui/{uid}", str(plist)],
    ]
    loaded = plistlib.loads(plist.read_bytes())
    assert loaded["ProgramArguments"] == [ready["wm"], "agent"]


@pytest.mark.parametrize("word", ["disabled", "true"])
def test_install_leaves_a_disabled_job_stopped(ready, launchctl, agent_env, capsys, word):
    label = install.AGENT_LABEL
    launchctl.set("print-disabled",
                  stdout=f'disabled services = {{\n\t"{label}" => {word}\n}}\n')
    plist = agent_env.home / "Library" / "LaunchAgents" / f"{label}.plist"
    plist.parent.mkdir(parents=True)
    plist.write_text("old")
    assert install.main([]) == 0
    assert plistlib.loads(plist.read_bytes())["Label"] == label
    subs = [argv[0] for argv in launchctl.calls()]
    assert "enable" not in subs and "bootstrap" not in subs
    assert f"{label}: stopped by the owner - left stopped; Start brings it back" in capsys.readouterr().out


def test_install_warns_when_the_old_job_does_not_go(ready, launchctl, clock, capsys):
    launchctl.set("print", exit=[0])
    assert install.main([]) == 0
    err = capsys.readouterr().err
    assert err.count("launchctl kill SIGTERM") == 1
    assert f"launchctl kill SIGTERM gui/{os.getuid()}/{install.AGENT_LABEL}" in err
    assert clock["sleeps"] and set(clock["sleeps"]) == {0.2}
    assert 1000.0 + 10 <= clock["now"] <= 1000.0 + 12
    subs = [argv[0] for argv in launchctl.calls()]
    assert subs[-2:] == ["enable", "bootstrap"]


def test_install_reports_a_failed_bootstrap(ready, launchctl, capsys):
    launchctl.set("bootstrap", exit=[5], stdout="Bootstrap failed: 5: Input/output error\n")
    assert install.main([]) == 1
    assert "Bootstrap failed: 5: Input/output error" in capsys.readouterr().err


def test_install_watchdog_posts_has_watchdog(ready, launchctl, core, agent_env):
    assert install.main(["--watchdog"]) == 0
    assert core["sent"] == [{"method": "POST", "path": "/api/machine/watchdog-installed",
                             "body": {"installed": True}, "token": "machine-token-value",
                             "server": "https://core.test"}]
    uid = os.getuid()
    plist = agent_env.home / "Library" / "LaunchAgents" / f"{install.WATCHDOG_LABEL}.plist"
    assert ["bootstrap", f"gui/{uid}", str(plist)] in launchctl.calls()
    assert plistlib.loads(plist.read_bytes())["ProgramArguments"] == [ready["wm"], "watchdog"]


def test_install_without_watchdog_neither_posts_nor_writes_its_plist(ready, core, agent_env):
    assert install.main([]) == 0
    assert core["sent"] == []
    assert not (agent_env.home / "Library" / "LaunchAgents"
                / f"{install.WATCHDOG_LABEL}.plist").exists()


def test_install_watchdog_refusal_exits_1(ready, core, capsys):
    core["answers"]["/api/machine/watchdog-installed"] = (403, {"detail": "machine removed"})
    assert install.main(["--watchdog"]) == 1
    assert "machine removed" in capsys.readouterr().err


def test_alias_added_once(ready, agent_env):
    zshrc = agent_env.home / ".zshrc"
    zshrc.write_text("export A=1")
    assert install.main(["--alias"]) == 0
    assert install.main(["--alias"]) == 0
    assert zshrc.read_text().splitlines() == ["export A=1", "alias claude='tether run'"]


def test_alias_replaces_the_old_wm_line_in_place(ready, agent_env, capsys):
    zshrc = agent_env.home / ".zshrc"
    zshrc.write_text("export A=1\nalias claude='wm run'\nexport B=2\n")
    assert install.main(["--alias"]) == 0
    assert zshrc.read_text() == "export A=1\nalias claude='tether run'\nexport B=2\n"
    assert (f"{zshrc}: replaced alias claude='wm run' with alias claude='tether run'"
            in capsys.readouterr().out)
    assert install.main(["--alias"]) == 0
    assert zshrc.read_text() == "export A=1\nalias claude='tether run'\nexport B=2\n"


def test_alias_replaces_every_old_wm_line_with_one_line(ready, agent_env):
    zshrc = agent_env.home / ".zshrc"
    zshrc.write_text("alias claude='wm run'\nexport A=1\nalias claude='wm run'\n")
    assert install.main(["--alias"]) == 0
    assert zshrc.read_text() == "alias claude='tether run'\nexport A=1\n"


def test_alias_already_present_drops_an_old_wm_line_after_it(ready, agent_env):
    zshrc = agent_env.home / ".zshrc"
    zshrc.write_text("alias claude='tether run'\nexport A=1\nalias claude='wm run'\n")
    assert install.main(["--alias"]) == 0
    assert zshrc.read_text() == "alias claude='tether run'\nexport A=1\n"


def test_plists_name_the_cli_found(ready, agent_env):
    assert install.main(["--watchdog"]) == 0
    for label in (install.AGENT_LABEL, install.WATCHDOG_LABEL):
        plist = agent_env.home / "Library" / "LaunchAgents" / f"{label}.plist"
        argv = plistlib.loads(plist.read_bytes())["ProgramArguments"]
        assert argv[0] == str(agent_env.bin_dir / "tether")


def test_fast_hook_renders_the_tether_path_and_keeps_its_file(ready, agent_env, monkeypatch):
    monkeypatch.setattr(install, "fast_hook_source", FAST_HOOK_SOURCE)
    assert install.main([]) == 0
    fast = paths.state_dir() / "bin" / "wm-hook-fast"
    assert [p.name for p in fast.parent.iterdir()] == ["wm-hook-fast"]
    assert f"wm={shlex.quote(str(agent_env.bin_dir / 'tether'))}" in fast.read_text().splitlines()
    merged = json.loads(ready["settings"].read_text())
    assert _commands(merged, "PostToolUse") == [f"{fast} PostToolUse"]
    assert _commands(merged, "Stop") == [f"{agent_env.bin_dir / 'tether'} hook Stop"]


# --- the launcher -------------------------------------------------------------------------

def _app(folder: Path, name: str = "Tether.app") -> Path:
    path = Path(str(folder / name) + launcher.SUFFIX)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def _program(label: str) -> list[str]:
    return plistlib.loads(install.plist_path(label).read_bytes())["ProgramArguments"]


def _no_launcher(env):
    _app(launcher.SYSTEM_APPLICATIONS)
    return ["--no-launcher"], None


def _flag_good(env):
    _app(launcher.SYSTEM_APPLICATIONS)
    chosen = _app(env.home / "Applications", "Tether Beta.app")
    return ["--launcher", str(chosen)], chosen


def _plist_kept(env):
    _app(launcher.SYSTEM_APPLICATIONS)
    kept = _app(env.home / "Applications", "Tether Beta.app")
    install.write_plist(install.AGENT_LABEL, "/old/tether", kept)
    return [], kept


def _plist_gone(env):
    gone = Path(str(env.home / "Applications" / "Old.app") + launcher.SUFFIX)
    install.write_plist(install.AGENT_LABEL, "/old/tether", gone)
    return [], _app(launcher.SYSTEM_APPLICATIONS)


def _system_default(env):
    _app(env.home / "Applications")
    return [], _app(launcher.SYSTEM_APPLICATIONS)


def _personal_default(env):
    return [], _app(env.home / "Applications")


def _fallback(env):
    _app(env.home / "Applications", "Tether Beta.app")
    return [], None


@pytest.mark.parametrize("arrange", [_no_launcher, _flag_good, _plist_kept, _plist_gone,
                                     _system_default, _personal_default, _fallback])
def test_chooser_order(ready, agent_env, capsys, arrange):
    argv, chosen = arrange(agent_env)
    assert install.main(argv) == 0
    wanted = [ready["wm"], "agent"] if chosen is None else [str(chosen), ready["wm"], "agent"]
    assert _program(install.AGENT_LABEL) == wanted


@pytest.mark.parametrize(("where", "reason"), [
    (lambda env: _app(env.home / "Desktop"), launcher.NOT_IN_APPLICATIONS),
    (lambda env: Path(str(launcher.SYSTEM_APPLICATIONS / "Tether.app") + launcher.SUFFIX),
     "not found"),
    (lambda env: _app(launcher.SYSTEM_APPLICATIONS), "signature check failed"),
])
def test_a_bad_launcher_is_refused_and_nothing_is_written(ready, agent_env, launchctl, capsys,
                                                          monkeypatch, where, reason):
    path = where(agent_env)
    monkeypatch.setenv("WM_FAKE_CODESIGN_EXIT", "3")
    capsys.readouterr()
    assert install.main(["--watchdog", "--launcher", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.err == f"Not a Tether launcher: {path} ({reason})\n"
    assert captured.out == ""
    assert not ready["settings"].exists()
    assert not (paths.state_dir() / "bin" / "wm-hook-fast").exists()
    assert not (agent_env.home / "Library" / "LaunchAgents").exists()
    assert launchctl.calls() == []


def test_launcher_and_no_launcher_are_exclusive(ready, capsys):
    with pytest.raises(SystemExit):
        install.main(["--launcher", "/x", "--no-launcher"])
    assert "not allowed with argument" in capsys.readouterr().err


def test_both_jobs_get_the_same_shape(ready, agent_env):
    path = _app(launcher.SYSTEM_APPLICATIONS)
    assert install.main(["--watchdog"]) == 0
    assert _program(install.AGENT_LABEL) == [str(path), ready["wm"], "agent"]
    assert _program(install.WATCHDOG_LABEL) == [str(path), ready["wm"], "watchdog"]
    assert install.main(["--watchdog", "--no-launcher"]) == 0
    assert _program(install.AGENT_LABEL) == [ready["wm"], "agent"]
    assert _program(install.WATCHDOG_LABEL) == [ready["wm"], "watchdog"]


def test_argv_rendered_per_shape():
    path = Path("/Applications/Tether.app/Contents/MacOS/agent-launcher")
    assert install.job_argv(install.AGENT_LABEL, "/u/.local/bin/tether", None) == [
        "/u/.local/bin/tether", "agent"]
    assert install.job_argv(install.WATCHDOG_LABEL, "/u/.local/bin/tether", path) == [
        str(path), "/u/.local/bin/tether", "watchdog"]
    for label in (install.AGENT_LABEL, install.WATCHDOG_LABEL):
        argv = install.job_argv(label, "/u/bin/tether", path)
        loaded = plistlib.loads(install.render_plist(label, argv, "/usr/bin"))
        assert loaded["ProgramArguments"] == argv
        assert loaded["AssociatedBundleIdentifiers"] == [install.APP_BUNDLE_ID]


def test_install_prints_one_line_per_job(ready, agent_env, capsys):
    assert install.main(["--watchdog", "--no-launcher"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if " starts " in line] == [
        "agent: starts tether directly", "watchdog: starts tether directly"]
    launcher.save_choice(off=False)
    path = _app(launcher.SYSTEM_APPLICATIONS)
    assert install.main([]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if " starts " in line] == [
        f"watchdog: starts through {path}", f"agent: starts through {path}"]
    install.plist_path(install.WATCHDOG_LABEL).unlink()
    assert install.main([]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if " starts " in line] == [f"agent: starts through {path}"]


def test_install_checks_the_launcher_with_the_requirement(ready, agent_env):
    path = _app(launcher.SYSTEM_APPLICATIONS)
    assert install.main([]) == 0
    assert fakes.calls(agent_env.fake_log, "codesign") == [
        ["--verify", "--strict", f"-R={launcher.REQUIREMENT}", str(path)]]


def test_no_launcher_sticks_through_a_plain_install(ready, agent_env):
    path = _app(launcher.SYSTEM_APPLICATIONS)
    assert install.main(["--watchdog", "--no-launcher"]) == 0
    assert launcher.turned_off() is True
    for argv in ([], ["--watchdog"]):
        assert install.main(argv) == 0
        assert _program(install.AGENT_LABEL) == [ready["wm"], "agent"]
        assert _program(install.WATCHDOG_LABEL) == [ready["wm"], "watchdog"]
    assert launcher.turned_off() is True
    assert install.main(["--launcher", str(path)]) == 0
    assert launcher.turned_off() is False
    assert _program(install.AGENT_LABEL) == [str(path), ready["wm"], "agent"]
    assert install.main([]) == 0
    assert _program(install.AGENT_LABEL) == [str(path), ready["wm"], "agent"]


def test_a_refused_launcher_keeps_the_saved_choice(ready, agent_env, monkeypatch):
    path = _app(launcher.SYSTEM_APPLICATIONS)
    assert install.main(["--no-launcher"]) == 0
    monkeypatch.setenv("WM_FAKE_CODESIGN_EXIT", "3")
    assert install.main(["--launcher", str(path)]) == 1
    assert launcher.turned_off() is True


def test_a_plain_install_gives_the_watchdog_plist_the_same_shape_without_loading_it(
        ready, agent_env, launchctl):
    path = _app(launcher.SYSTEM_APPLICATIONS)
    assert install.main(["--watchdog"]) == 0
    assert _program(install.WATCHDOG_LABEL) == [str(path), ready["wm"], "watchdog"]
    agent_env.fake_log.write_text("")
    assert install.main(["--no-launcher"]) == 0
    assert _program(install.AGENT_LABEL) == [ready["wm"], "agent"]
    assert _program(install.WATCHDOG_LABEL) == [ready["wm"], "watchdog"]
    watchdog_service = f"gui/{os.getuid()}/{install.WATCHDOG_LABEL}"
    assert [call for call in launchctl.calls()
            if watchdog_service in call or str(install.plist_path(install.WATCHDOG_LABEL))
            in call] == []


@pytest.mark.parametrize("saved", [True, False])
def test_a_broken_settings_file_leaves_the_launcher_choice_alone(ready, agent_env, capsys,
                                                                 saved):
    path = _app(launcher.SYSTEM_APPLICATIONS)
    launcher.save_choice(off=saved)
    ready["settings"].parent.mkdir(parents=True, exist_ok=True)
    ready["settings"].write_text("{not json")
    argv = ["--launcher", str(path)] if saved else ["--no-launcher"]
    assert install.main(argv) == 1
    assert "nothing was changed" in capsys.readouterr().err
    assert launcher.turned_off() is saved


def test_the_agent_inside_tether_app_links_tether_and_wm_to_itself(ready, agent_env, tmp_path,
                                                                  monkeypatch, capsys):
    from wm_agent import bundle
    agent = tmp_path / "Tether.app" / "Contents" / "Resources" / "agent"
    (agent / "bin").mkdir(parents=True)
    (agent / "bin" / "tether").write_text("#!/bin/sh\n")
    monkeypatch.setattr(bundle, "agent_dir", lambda executable=None: agent)
    assert install.main([]) == 0
    bin_dir = agent_env.home / ".local" / "bin"
    for name in ("tether", "wm"):
        assert os.readlink(bin_dir / name) == str(agent / "bin" / "tether")
    assert f"-> {agent / 'bin' / 'tether'}" in capsys.readouterr().out


def test_a_regular_file_where_a_link_goes_stops_the_install(ready, agent_env, tmp_path,
                                                            monkeypatch, capsys, launchctl):
    from wm_agent import bundle
    monkeypatch.setattr(bundle, "agent_dir", lambda executable=None: tmp_path / "agent")
    bin_dir = agent_env.home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "tether").write_text("mine")
    assert install.main([]) == 1
    assert "is not a link; move it away" in capsys.readouterr().err
    assert launchctl.calls() == []
