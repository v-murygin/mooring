import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from tests import contract, fakes
from wm_agent import cliout, control_lock, install, paths, tools

HARMLESS = [sys.executable, "-c", "print('ok')"]


def program(path: Path, body: str = "") -> Path:
    """An executable Python script at `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\nimport os, sys, time\n{body}\n")
    path.chmod(0o755)
    return path


def prints(path: Path, text: str) -> Path:
    return program(path, f"print({text!r})")


def link(path: Path, target: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    return path


def launchd_bin(agent_env) -> Path:
    return agent_env.home.parent / "launchd-bin"


def homebrew_bin(agent_env) -> Path:
    return agent_env.home.parent / "homebrew" / "bin"


def recording_run(seen: list):
    def run(argv, timeout=30, env=None):
        seen.append((argv, timeout))
        return tools.watchdog.run(argv, timeout=timeout, env=env)
    return run


def mac(**found: tuple[str, str]) -> list[dict]:
    """Rows of a Mac where each named tool is found at (path, managed_by); no actions."""
    return [{"id": tool.id, "name": tool.name, "required": tool.required,
             "found": tool.id in found, "path": found.get(tool.id, (None, None))[0],
             "version": "1.0" if tool.id in found else None,
             "managed_by": found.get(tool.id, (None, None))[1], "actions": []}
            for tool in tools.TOOLS]


def by_id(rows: list[dict]) -> dict[str, dict]:
    return {row["id"]: row for row in rows}


def installer(tmp_path: Path, body: str) -> list[str]:
    """argv of a fake installer script; `resolve` hands it to run_action instead of the
    catalog's command."""
    return [sys.executable, str(program(tmp_path / "installer.py", body))]


def run(tool_id="claude", action_id="install", *, argv=None, live=0, **kwargs):
    events = []
    code = tools.run_action(tool_id, action_id, emit=events.append, live_sessions=lambda: live,
                            resolve=lambda *_: argv or HARMLESS, **kwargs)
    return code, events


def a_mac_without_homebrew(agent_env) -> None:
    home = agent_env.home
    versions = home / ".local" / "share" / "claude" / "versions"
    link(home / ".local" / "bin" / "claude", prints(versions / "2.1.330", "never run"))
    cswap = prints(home / ".local" / "share" / "uv" / "tools" / "claude-swap" / "bin" / "cswap",
                   "cswap 0.29.0")
    link(home / ".local" / "bin" / "cswap", cswap)
    prints(home / ".local" / "bin" / "uv", "uv 0.12.23 (Homebrew 2026-11-01)")
    prints(launchd_bin(agent_env) / "tmux", "tmux 3.6a")
    release = prints(home / ".codex" / "packages" / "standalone" / "releases" / "0.174.0" / "codex",
                     "codex-cli 0.174.0")
    link(home / ".local" / "bin" / "codex", release)


GROUPS = {"claude": "agent", "codex": "agent", "hermes": "agent", "agy": "agent",
          "opencode": "agent", "cswap": "accounts", "tmux": "system", "uv": "helper", "git": "helper", "gh": "helper",
          "brew": "helper"}
AGENTS_FIRST = ["claude", "codex", "hermes", "agy", "opencode", "cswap", "tmux", "uv", "git",
                "gh", "brew"]


def test_discover_matches_the_contract(agent_env, monkeypatch, capsys, tmp_path):
    a_mac_without_homebrew(agent_env)
    (tmp_path / "git-version").write_text("git version 2.50.1 (Apple Git-155)\n")
    monkeypatch.setenv("WM_FAKE_GIT_STDOUT", str(tmp_path / "git-version"))
    fixture = contract.load("wm-tools-v1.json")
    assert tools.main(["--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    contract.assert_shape(answer, fixture)
    assert answer["busy"] is None
    rows, expected = by_id(answer["tools"]), by_id(fixture["tools"])
    assert list(rows) == AGENTS_FIRST == list(expected)
    for tool_id in ("claude", "codex", "cswap", "uv", "gh", "brew"):
        assert rows[tool_id]["actions"] == expected[tool_id]["actions"], tool_id
    for tool_id in ("hermes", "agy", "opencode", "gh", "brew"):
        assert rows[tool_id] == expected[tool_id]
    assert {row["id"]: row["group"] for row in answer["tools"]} == GROUPS
    keys = ("found", "version", "managed_by")
    assert {k: rows["claude"][k] for k in keys} == {k: expected["claude"][k] for k in keys}
    assert {k: rows["cswap"][k] for k in keys} == {k: expected["cswap"][k] for k in keys}
    assert {k: rows["codex"][k] for k in keys} == {k: expected["codex"][k] for k in keys}
    assert {k: rows["uv"][k] for k in keys} == {k: expected["uv"][k] for k in keys}
    assert rows["claude"]["path"] == str(agent_env.home / ".local" / "bin" / "claude")
    assert (rows["tmux"]["version"], rows["tmux"]["actions"]) == ("3.6a", [])
    assert (rows["git"]["found"], rows["git"]["version"]) == (True, "2.50.1")
    with control_lock.hold("restart"):
        assert tools.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["busy"]["action"] == "restart"
    assert tools.main([]) == 0
    assert "Homebrew: not found" in capsys.readouterr().out


def test_claude_version_from_the_symlink_target_without_a_spawn(agent_env):
    marker = agent_env.home / "claude-ran"
    target = program(agent_env.home / ".local" / "share" / "claude" / "versions" / "2.1.330",
                     f"open({str(marker)!r}, 'w').close()")
    link(agent_env.home / ".local" / "bin" / "claude", target)
    seen = []
    row = by_id(tools.discover(run=recording_run(seen)))["claude"]
    assert (row["found"], row["version"], row["managed_by"]) == (True, "2.1.330", "native")
    assert not marker.exists()
    assert [argv for argv, _ in seen if Path(argv[0]).name in ("claude", "2.1.330")] == []


def test_claude_off_the_native_installer_answers_its_version_command(agent_env):
    prints(agent_env.home / ".claude" / "local" / "claude", "2.1.200 (Claude Code)")
    row = by_id(tools.discover())["claude"]
    assert (row["version"], row["managed_by"]) == ("2.1.200", "unknown")
    assert [a["id"] for a in row["actions"]] == ["signin"]


def test_path_tool_resolved_to_its_real_path(agent_env, monkeypatch, tmp_path):
    real_tmux = prints(tmp_path / "cellar" / "tmux" / "3.6a" / "bin" / "tmux", "tmux 3.6a")
    link(launchd_bin(agent_env) / "tmux", real_tmux)
    wm = prints(tmp_path / "venv" / "bin" / "wm", "wm")
    monkeypatch.setattr(sys, "argv", [str(wm)])
    link(launchd_bin(agent_env) / "claude", wm)
    real_claude = prints(tmp_path / "second" / "claude", "2.1.300 (Claude Code)")
    rows = by_id(tools.discover(path_env=f"{launchd_bin(agent_env)}:{real_claude.parent}"))
    assert rows["tmux"]["path"] == str(real_tmux.resolve())
    assert rows["claude"]["path"] == str(real_claude.resolve())
    assert rows["claude"]["version"] == "2.1.300"


def test_git_never_spawned_when_xcode_select_fails(agent_env, monkeypatch):
    monkeypatch.setenv("WM_FAKE_XCODE_SELECT_EXIT", "2")
    row = by_id(tools.discover())["git"]
    assert (row["found"], row["path"], row["version"]) == (False, None, None)
    assert [(a["id"], a["display"], a["runnable"]) for a in row["actions"]] == [
        ("install", "xcode-select --install", True)]
    assert fakes.calls(agent_env.fake_log, "xcode-select") == [["-p"]]
    assert fakes.calls(agent_env.fake_log, "git") == []
    assert tools.argv_for("git", "install", by_id(tools.discover())) == [tools.XCODE_SELECT,
                                                                       "--install"]


def test_version_command_over_5s_is_unknown(agent_env, monkeypatch):
    assert tools.VERSION_TIMEOUT_SECONDS == 5
    monkeypatch.setattr(tools, "VERSION_TIMEOUT_SECONDS", 0.3)
    program(launchd_bin(agent_env) / "tmux", "time.sleep(5); print('tmux 3.6a')")
    seen = []
    started = time.monotonic()
    row = by_id(tools.discover(run=recording_run(seen)))["tmux"]
    assert time.monotonic() - started < 3
    assert (row["found"], row["version"]) == (True, None)
    assert [timeout for argv, timeout in seen if argv[0].endswith("tmux")] == [0.3]


def test_a_hung_cswap_is_one_row_with_version_unknown(agent_env, monkeypatch):
    monkeypatch.setattr(tools, "VERSION_TIMEOUT_SECONDS", 0.3)
    cswap = program(agent_env.home / ".local" / "share" / "uv" / "tools" / "claude-swap" / "bin"
                    / "cswap", "time.sleep(5); print('cswap 0.29.0')")
    link(agent_env.home / ".local" / "bin" / "cswap", cswap)
    started = time.monotonic()
    row = by_id(tools.discover())["cswap"]
    assert time.monotonic() - started < 3
    assert (row["found"], row["version"], row["managed_by"]) == (True, None, "uv")
    assert [a["id"] for a in row["actions"]] == ["update", "check"]


@pytest.mark.parametrize(("path", "expected"), [
    ("/Users/owner/.local/share/claude/versions/2.1.330", "native"),
    ("/opt/homebrew/Cellar/tmux/3.6a/bin/tmux", "brew"),
    ("/usr/local/Cellar/gh/2.83.0/bin/gh", "brew"),
    ("/Users/owner/.local/share/uv/tools/claude-swap/bin/cswap", "uv"),
    ("/Users/owner/.local/bin/uv", "script"),
    ("/Users/owner/.cargo/bin/uv", "script"),
    ("/usr/bin/git", "system"),
    ("/Library/Developer/CommandLineTools/usr/bin/git", "system"),
    ("/opt/local/bin/tmux", "unknown"),
    ("/Users/owner/.npm-global/bin/claude", "unknown"),
    ("/Users/owner/.codex/packages/standalone/releases/0.174.0/bin/codex", "native"),
    ("/Users/owner/.hermes/hermes-agent/.hermes/bin/hermes", "native"),
    ("/Users/owner/.local/bin/agy", "script"),
    ("/Users/owner/.opencode/bin/opencode", "native"),
])
def test_managed_by_from_the_path(path, expected):
    assert tools.managed_by(path, Path("/Users/owner")) == expected


def test_managed_by_follows_a_symlink(agent_env):
    versions = agent_env.home / ".local" / "share" / "claude" / "versions"
    claude = link(agent_env.home / ".local" / "bin" / "claude", prints(versions / "2.1.330", ""))
    assert tools.managed_by(str(claude), agent_env.home) == "native"


BREW = ("/opt/homebrew/bin/brew", "brew")
UV = ("/Users/owner/.local/bin/uv", "script")
COPY = "copy the command and run it in Terminal"


@pytest.mark.parametrize(("found", "tool_id", "action_id", "live", "argv", "error"), [
    pytest.param({"brew": BREW, "tmux": ("/opt/homebrew/bin/tmux", "brew")}, "tmux", "update",
                 1, ["/opt/homebrew/bin/brew", "upgrade", "tmux"],
                 ("sessions_live", cliout.message("sessions_live")), id="tmux-update-live"),
    pytest.param({"brew": BREW, "tmux": ("/opt/homebrew/bin/tmux", "brew")}, "tmux", "update",
                 None, ["/opt/homebrew/bin/brew", "upgrade", "tmux"],
                 ("sessions_live", cliout.message("sessions_live")), id="tmux-unreadable"),
    pytest.param({"brew": BREW, "tmux": ("/opt/homebrew/bin/tmux", "brew")}, "tmux", "update",
                 0, ["/opt/homebrew/bin/brew", "upgrade", "tmux"], None, id="tmux-update-idle"),
    pytest.param({"tmux": ("/opt/local/bin/tmux", "unknown")}, "tmux", "update", 0, None,
                 ("no_action", ("tmux: update is not available here - it was not installed by "
                                "Homebrew")), id="tmux-not-from-homebrew"),
    pytest.param({}, "uv", "install", 0,
                 ["/bin/sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"], None,
                 id="uv-install-without-homebrew"),
    pytest.param({"brew": BREW}, "uv", "install", 0, ["/opt/homebrew/bin/brew", "install", "uv"],
                 None, id="uv-install-with-homebrew"),
    pytest.param({"uv": UV}, "uv", "update", 0, ["/Users/owner/.local/bin/uv", "self", "update"],
                 None, id="uv-update-script"),
    pytest.param({}, "cswap", "install", 0, None,
                 ("no_action", "cswap (claude-swap): install is not available here - needs uv"),
                 id="cswap-install-needs-uv"),
    pytest.param({"brew": BREW, "gh": ("/opt/homebrew/bin/gh", "brew")}, "gh", "update", 0,
                 ["/opt/homebrew/bin/brew", "upgrade", "gh"], None, id="gh-update-brew"),
    pytest.param({"gh": ("/usr/local/bin/gh", "unknown")}, "gh", "update", 0, None,
                 ("no_action", ("GitHub CLI: update is not available here - it was not "
                                "installed by Homebrew")), id="gh-update-not-from-homebrew"),
    pytest.param({"uv": UV}, "cswap", "install", 0,
                 ["/Users/owner/.local/bin/uv", "tool", "install", "claude-swap[menubar]"], None,
                 id="cswap-install-with-uv"),
    pytest.param({}, "gh", "install", 0, None,
                 ("no_action", "GitHub CLI: install is not available here - needs Homebrew"),
                 id="gh-install-needs-homebrew"),
    pytest.param({}, "brew", "install", 0, None,
                 ("no_action", f"Homebrew: install is not available here - {COPY}"),
                 id="brew-is-copy-only"),
    pytest.param({"claude": ("/c/claude", "native")}, "claude", "signin", 0, None,
                 ("no_action", f"Claude Code: sign in is not available here - {COPY}"),
                 id="claude-signin-is-copy-only"),
    pytest.param({"claude": ("/c/claude", "native")}, "claude", "update", 0,
                 ["/c/claude", "update"], None, id="claude-update-native"),
    pytest.param({"claude": ("/c/claude", "brew")}, "claude", "update", 0, None,
                 ("no_action", ("Claude Code: update is not available here - it was not "
                                "installed by the Claude Code installer")),
                 id="claude-update-brew"),
    pytest.param({"claude": ("/c/claude", "native")}, "claude", "install", 0, None,
                 ("no_action", ("Claude Code: install is not available here - it is already "
                                "installed")), id="claude-install-when-found"),
    pytest.param({}, "codex", "install", 0,
                 ["/bin/sh", "-c", "curl -fsSL https://chatgpt.com/codex/install.sh | sh"], None,
                 id="codex-install"),
    pytest.param({"codex": ("/c/codex", "native")}, "codex", "update", 0,
                 ["/bin/sh", "-c", "curl -fsSL https://chatgpt.com/codex/install.sh | sh"], None,
                 id="codex-update-native"),
    pytest.param({"brew": BREW, "codex": ("/opt/homebrew/bin/codex", "brew")}, "codex", "update",
                 0, None, ("no_action", ("Codex: update is not available here - it was not "
                                         "installed by the Codex installer")),
                 id="codex-update-brew"),
    pytest.param({}, "hermes", "install", 0,
                 ["/bin/bash", "-c",
                  "curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash"], None,
                 id="hermes-install"),
    pytest.param({"hermes": ("/h/hermes", "native")}, "hermes", "update", 0,
                 ["/h/hermes", "update"], None, id="hermes-update"),
    pytest.param({}, "agy", "install", 0,
                 ["/bin/bash", "-c", "curl -fsSL https://antigravity.google/cli/install.sh | bash"],
                 None, id="agy-install"),
    pytest.param({"agy": ("/a/agy", "script")}, "agy", "update", 0, ["/a/agy", "update"], None,
                 id="agy-update"),
    pytest.param({}, "opencode", "install", 0,
                 ["/bin/bash", "-c", "curl -fsSL https://opencode.ai/v2/install | bash"], None,
                 id="opencode-install"),
    pytest.param({"opencode": ("/o/opencode", "native")}, "opencode", "update", 0,
                 ["/bin/bash", "-c", "curl -fsSL https://opencode.ai/v2/install | bash"], None,
                 id="opencode-update-native"),
    pytest.param({"codex": ("/c/codex", "native")}, "codex", "signin", 0, None,
                 ("no_action", f"Codex: sign in is not available here - {COPY}"),
                 id="codex-signin-is-copy-only"),
])
def test_catalog_conditions(monkeypatch, found, tool_id, action_id, live, argv, error):
    rows = mac(**found)
    assert tools.argv_for(tool_id, action_id, by_id(rows)) == argv
    monkeypatch.setattr(tools, "discover", lambda **_: rows)
    resolved = []

    def resolve(t, a, current):
        resolved.append(tools.argv_for(t, a, current))
        return HARMLESS

    events = []
    code = tools.run_action(tool_id, action_id, emit=events.append, live_sessions=lambda: live,
                            resolve=resolve)
    done = events[-1]
    if error is None:
        assert (code, done["ok"], resolved) == (0, True, [argv])
    else:
        assert (code, events, resolved) == (1, [done], [])
        assert done["error"] == {"code": error[0], "message": error[1]}


def test_run_streams_start_lines_done_in_order(agent_env, tmp_path):
    argv = installer(tmp_path, "for word in ('one', 'two', 'three'):\n"
                               "    print(word, flush=True)\n    time.sleep(0.05)")
    code, events = run(argv=argv)
    assert code == 0
    assert [e["t"] for e in events] == ["start", "line", "line", "line", "done"]
    assert [e["text"] for e in events[1:4]] == ["one", "two", "three"]
    start, done = events[0], events[-1]
    assert (start["tool"], start["action"], start["display"]) == (
        "claude", "install", "curl -fsSL https://claude.ai/install.sh | bash")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", start["at"])
    assert (done["ok"], done["exit"], done["error"]) == (True, 0, None)
    assert isinstance(done["seconds"], float)
    fixture = contract.load_lines("wm-tools-run-v1.jsonl")
    for event, example in ((start, fixture[0]), (events[1], fixture[1]), (done, fixture[-1])):
        assert list(event) == list(example)
        contract.assert_shape(event, example)


def test_run_strips_ansi_and_cuts_lines_at_2000(tmp_path):
    body = ("sys.stdout.write('\\x1b[1;32mgreen\\x1b[0m\\n')\n"
            "sys.stdout.write('50%\\r100%\\r\\n')\n"
            "sys.stdout.write('x' * 5000 + '\\n')\n"
            "sys.stdout.write('\\x1b]0;a title\\x07after\\x07\\n')\n"
            "sys.stdout.flush()\n"
            "sys.stderr.write('from stderr\\n')\n"
            "sys.stderr.flush()\n"
            "sys.stdout.buffer.write(b'caf\\xc3\\xa9 \\xff\\n')")
    code, events = run(argv=installer(tmp_path, body))
    assert code == 0
    assert [e["text"] for e in events if e["t"] == "line"] == [
        "green", "100%", "x" * 2000, "after", "from stderr", "café \ufffd"]


def test_run_busy_exits_4(agent_env, tmp_path, monkeypatch):
    monkeypatch.setattr(tools.statefile, "utc", lambda ts: "2026-11-22T05:01:00Z")
    since = datetime.fromisoformat("2026-11-22T05:01:00Z").astimezone().strftime("%H:%M")
    with control_lock.hold("restart"):
        code, events = run(argv=installer(tmp_path, "print('never')"))
    assert code == 4
    assert events == [{"t": "done", "ok": False, "exit": None, "seconds": 0.0,
                       "error": {"code": "busy",
                                 "message": f"Another mooring action is running: restart since {since}"},
                       "tool": None}]
    contract.assert_shape(events[0], contract.load_lines("wm-tools-run-v1.jsonl")[-1])
    assert control_lock.holder() is None


def test_run_prints_nothing_while_it_waits_for_the_watchdogs_claim(tmp_path):
    taken, released, seen = threading.Event(), threading.Event(), []

    def claim():
        with control_lock.hold("watchdog"):
            taken.set()
            time.sleep(0.4)
            seen.append(("released", len(events)))
        released.set()

    events = []
    threading.Thread(target=claim, daemon=True).start()
    assert taken.wait(5)
    code = tools.run_action("claude", "install", emit=events.append, live_sessions=lambda: 0,
                            resolve=lambda *_: installer(tmp_path, "print('x', flush=True)"))
    assert code == 0 and released.is_set()
    assert seen == [("released", 0)], "no line before the watchdog let go"
    assert [event["t"] for event in events] == ["start", "line", "done"]


def test_run_holds_the_lock_while_the_child_runs(tmp_path):
    seen = []
    argv = installer(tmp_path, "print('x', flush=True)")
    code = tools.run_action("claude", "install", emit=lambda e: seen.append(control_lock.holder()),
                            live_sessions=lambda: 0, resolve=lambda *_: argv)
    assert code == 0 and len(seen) == 3
    assert all(h["action"] == "tools run claude install" and h["pid"] == os.getpid()
               for h in seen)
    assert control_lock.holder() is None


def test_run_unknown_tool_and_no_action():
    assert [t.id for t in tools.TOOLS] == AGENTS_FIRST
    code, events = run("vim", "install")
    assert code == 1
    assert events == [{"t": "done", "ok": False, "exit": None, "seconds": 0.0,
                       "error": {"code": "unknown_tool",
                                 "message": ("No tool named vim; known: claude, codex, hermes, agy, "
                                            "opencode, cswap, tmux, uv, git, gh, brew")},
                       "tool": None}]
    for action_id, why in (("install", COPY), ("update", "mooring has no such action for it"),
                           ("frobnicate", "mooring has no such action for it")):
        code, events = run("brew", action_id)
        assert code == 1 and len(events) == 1 and events[0]["exit"] is None
        assert events[0]["error"] == {
            "code": "no_action", "message": f"Homebrew: {action_id} is not available here - {why}"}
    code, events = run("git", "install")
    assert events[0]["error"]["message"] == (
        "git: install is not available here - it is already installed")


def test_run_timeout_ends_with_done_timeout(tmp_path):
    argv = installer(tmp_path, "print('started', flush=True); time.sleep(30)")
    started = time.monotonic()
    code, events = run(argv=argv, timeout=0.5)
    assert time.monotonic() - started < 5
    done = events[-1]
    assert code == 1 and [e["t"] for e in events] == ["start", "line", "done"]
    assert (done["ok"], done["exit"]) == (False, -signal.SIGTERM)
    assert done["error"] == {"code": "timeout",
                             "message": "curl -fsSL https://claude.ai/install.sh | bash did not "
                                        "finish in 0.5 s and was stopped"}


def gone(pid: int, within: float = 5.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_cancel_kills_the_process_group(tmp_path):
    ids = tmp_path / "ids.json"
    body = ("import json, subprocess\n"
            "sleeper = subprocess.Popen(['/bin/sleep', '60'])\n"
            f"json.dump({{'pid': os.getpid(), 'pgid': os.getpgid(0), 'sleeper': sleeper.pid}},"
            f" open({str(ids)!r}, 'w'))\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)")
    before = signal.getsignal(signal.SIGTERM)
    events = []

    def emit(event):
        events.append(event)
        if event.get("text") == "ready":
            os.kill(os.getpid(), signal.SIGTERM)

    code = tools.run_action("claude", "install", emit=emit, live_sessions=lambda: 0,
                            resolve=lambda *_: installer(tmp_path, body))
    started = json.loads(ids.read_text())
    assert started["pgid"] == started["pid"] != os.getpgid(0)
    assert gone(started["sleeper"]) and gone(started["pid"])
    done = events[-1]
    assert code == 1 and (done["ok"], done["exit"]) == (False, -signal.SIGTERM)
    assert done["error"] == {"code": "cancelled", "message": "Stopped by you"}
    assert signal.getsignal(signal.SIGTERM) is before


@pytest.mark.parametrize("output", ["pipe", "devnull"])
def test_stop_kills_group_members_that_ignore_sigterm(tmp_path, monkeypatch, output):
    monkeypatch.setattr(tools, "KILL_GRACE_SECONDS", 1.0)
    monkeypatch.setattr(tools, "DRAIN_SECONDS", 0.3)
    pid_file = tmp_path / "survivor.pid"
    redirect = "exec >/dev/null 2>&1; " if output == "devnull" else ""
    survivor = f"{redirect}trap '' TERM; echo $$ > {pid_file}; /bin/sleep 30; /bin/sleep 30"
    body = ("import subprocess\n"
            f"subprocess.Popen(['/bin/sh', '-c', {survivor!r}])\n"
            f"while not os.path.exists({str(pid_file)!r}): time.sleep(0.02)\n"
            "print('ready', flush=True)\n"
            "time.sleep(30)")
    at_done = []

    def emit(event):
        if event["t"] == "done":
            at_done.append(gone(int(pid_file.read_text()), within=2.0))

    code = tools.run_action("claude", "install", emit=emit, live_sessions=lambda: 0,
                            resolve=lambda *_: installer(tmp_path, body), timeout=1.0)
    assert code == 1 and at_done == [True]


def test_child_has_null_stdin_and_no_askpass(tmp_path, monkeypatch):
    monkeypatch.setenv("SUDO_ASKPASS", "/x/askpass")
    monkeypatch.setenv("WM_UNRELATED", "1")
    body = ("import json, stat\n"
            "st, null = os.fstat(0), os.stat('/dev/null')\n"
            "print(json.dumps({'null': stat.S_ISCHR(st.st_mode) and st.st_rdev == null.st_rdev,"
            " 'read': sys.stdin.read(), 'tty': os.isatty(0), 'leader': os.getsid(0) == os.getpid(),"
            " 'env': sorted(os.environ)}))")
    calls = []

    def popen(argv, **kwargs):
        calls.append(kwargs)
        return subprocess.Popen(argv, **kwargs)

    code, events = run(argv=installer(tmp_path, body), popen=popen)
    assert code == 0
    seen = json.loads(events[1]["text"])
    assert seen["null"] and seen["read"] == "" and not seen["tty"] and seen["leader"]
    assert "SUDO_ASKPASS" not in seen["env"] and "WM_UNRELATED" not in seen["env"]
    assert calls[0]["stdin"] == subprocess.DEVNULL and calls[0]["start_new_session"] is True
    assert calls[0]["stderr"] == subprocess.STDOUT


def test_child_env_is_the_launchd_path_and_noninteractive(monkeypatch):
    monkeypatch.setattr(tools, "launchd_path_env", install.launchd_path_env)
    base = {"HOME": "/Users/owner", "USER": "owner", "LANG": "en_US.UTF-8", "SSH_AUTH_SOCK": "/s",
            "SUDO_ASKPASS": "/a", "TERM": "xterm-256color", "PATH": "/somewhere/else"}
    assert tools.child_env(base) == {"PATH": install.launchd_path_env(), "HOME": "/Users/owner",
                                     "USER": "owner", "LANG": "en_US.UTF-8",
                                     "SSH_AUTH_SOCK": "/s", "NONINTERACTIVE": "1"}
    del base["SSH_AUTH_SOCK"]
    assert "SSH_AUTH_SOCK" not in tools.child_env(base)


def test_done_carries_the_rediscovered_row(agent_env, tmp_path):
    versions = agent_env.home / ".local" / "share" / "claude" / "versions"
    body = (f"os.makedirs({str(versions)!r}, exist_ok=True)\n"
            f"open({str(versions / '2.1.331')!r}, 'w').write('#!/bin/sh\\n')\n"
            f"os.chmod({str(versions / '2.1.331')!r}, 0o755)\n"
            f"os.makedirs({str(agent_env.home / '.local' / 'bin')!r}, exist_ok=True)\n"
            f"os.symlink({str(versions / '2.1.331')!r},"
            f" {str(agent_env.home / '.local' / 'bin' / 'claude')!r})")
    assert by_id(tools.discover())["claude"]["found"] is False
    code, events = run(argv=installer(tmp_path, body))
    row = events[-1]["tool"]
    assert code == 0
    assert (row["found"], row["version"], row["managed_by"]) == (True, "2.1.331", "native")
    assert [a["id"] for a in row["actions"]] == ["update", "signin"]
    assert row == by_id(tools.discover())["claude"]


def test_only_one_log_line_and_no_output_in_logs(agent_env, tmp_path, monkeypatch, caplog,
                                                 capsys):
    caplog.set_level(logging.DEBUG)
    argv = installer(tmp_path, "print('INSTALLER-SAYS-HELLO', flush=True)")
    code, _ = run(argv=argv)
    records = [r for r in caplog.records if r.name.startswith("wm")]
    assert code == 0 and len(records) == 1
    assert re.fullmatch(r"tool run claude install: exit 0 in \d+\.\d s", records[0].getMessage())
    assert "INSTALLER-SAYS-HELLO" not in caplog.text
    monkeypatch.setattr(tools, "argv_for", lambda *_: argv)
    assert tools.main(["run", "claude", "install", "--json"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["t"] for line in lines] == ["start", "line", "done"]
    agent_log = (paths.state_dir() / "agent.log").read_text().splitlines()
    assert len(agent_log) == 1 and "tool run claude install: exit 0 in " in agent_log[0]
    assert tools.log.handlers == [] and tools.log.level == logging.NOTSET


def test_run_uses_the_resolved_argv_only(agent_env, tmp_path):
    argv = installer(tmp_path, "print('fake')")
    spawned, handed = [], []

    def popen(cmd, **kwargs):
        assert cmd == argv, f"refusing to spawn {cmd}"
        spawned.append(cmd)
        return subprocess.Popen(cmd, **kwargs)

    def resolve(tool_id, action_id, rows):
        handed.append((tool_id, action_id, sorted(rows)))
        return argv

    events = []
    assert tools.run_action("claude", "install", emit=events.append, live_sessions=lambda: 0,
                            popen=popen, resolve=resolve) == 0
    assert spawned == [argv]
    assert handed == [("claude", "install", sorted(t.id for t in tools.TOOLS))]


def test_a_program_that_cannot_start_ends_with_done(tmp_path, monkeypatch, caplog, capsys):
    caplog.set_level(logging.INFO)
    code, events = run(argv=[str(tmp_path / "missing")])
    assert code == 1 and [e["t"] for e in events] == ["start", "line", "done"]
    assert events[1]["text"].startswith(f"Cannot start {tmp_path / 'missing'}")
    assert (events[-1]["ok"], events[-1]["exit"], events[-1]["error"]) == (False, None, None)
    assert [r.getMessage() for r in caplog.records if r.name == "wm.tools"] == [
        "tool run claude install: exit None in 0.0 s"]
    monkeypatch.setattr(tools, "argv_for", lambda *_: [str(tmp_path / "missing")])
    assert tools.main(["run", "claude", "install"]) == 1
    assert capsys.readouterr().err.splitlines()[-1] == "Could not start"


def test_vendor_sites_are_https():
    for tool in tools.TOOLS:
        assert tool.site.startswith("https://"), tool
    for entry in tools.CATALOG:
        text = " ".join(entry.argv) + " " + entry.display
        assert "sudo" not in text and "http://" not in text, entry
        if entry.downloads is not None:
            assert entry.downloads.startswith("https://") and entry.downloads in entry.display
        if "curl" in text:
            assert re.search(r"curl -[a-zA-Z]*f", entry.display), entry
            assert entry.downloads is not None, entry


AGENTS = ("claude", "codex", "hermes", "agy", "opencode")


def test_every_tool_has_a_group():
    assert {tool.id: tool.group for tool in tools.TOOLS} == GROUPS
    assert list(tools._BY_ID) == AGENTS_FIRST
    assert {tool.group for tool in tools.TOOLS} == {"agent", "accounts", "helper", "system"}


def test_agents_are_optional_but_claude():
    agents = [tool for tool in tools.TOOLS if tool.group == "agent"]
    assert [tool.id for tool in agents] == list(AGENTS)
    assert {tool.id for tool in agents if tool.required} == {"claude"}
    names = {tool.id: (tool.name, tool.vendor) for tool in agents}
    assert names["codex"] == ("Codex", "OpenAI")
    assert names["hermes"] == ("Hermes Agent", "Nous Research")
    assert names["agy"] == ("Antigravity CLI", "Google")
    assert names["opencode"] == ("OpenCode", "Anomaly")


def test_agent_catalog_entries():
    known = {tool.id for tool in tools.TOOLS} | {"xcode-select"}
    for agent in AGENTS:
        entries = {e.action: e for e in tools.CATALOG if e.tool == agent}
        assert {"install", "update", "signin"} <= set(entries), agent
        assert entries["signin"].kind == "copy" and entries["signin"].argv == ()
        for entry in (e for e in tools.CATALOG if e.tool == agent and e.kind == "run"):
            first = entry.argv[0]
            assert first.startswith("/bin/") or first[1:-1] in known, entry
    signin = {e.tool: e.display for e in tools.CATALOG if e.action == "signin"}
    assert signin["codex"] == "codex login"
    assert signin["agy"] == "agy acp --login"
    assert signin["hermes"] == "hermes model"
    assert signin["opencode"] == "opencode auth login"


def test_an_installer_hermes_is_native_behind_its_local_bin_script(agent_env):
    real = prints(agent_env.home / ".hermes/hermes-agent/.hermes/bin/hermes", "Hermes Agent v0.23.4")
    script = agent_env.home / ".local/bin/hermes"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(f'#!/bin/sh\nexec {real} "$@"\n')
    script.chmod(0o755)
    row = by_id(tools.discover(cache=None))["hermes"]
    assert (row["path"], row["managed_by"]) == (str(real), "native")
    assert [a["id"] for a in row["actions"]] == ["update", "signin"]


@pytest.mark.parametrize(("tool_id", "where", "version", "managed_by"), [
    ("codex", ".local/bin/codex", "codex-cli 0.174.0", "script"),
    ("hermes", ".local/bin/hermes", "Hermes Agent v0.23.4", "script"),
    ("hermes", ".hermes/hermes-agent/.hermes/bin/hermes", "Hermes Agent v0.23.4", "native"),
    ("agy", ".local/bin/agy", "1.5.25", "script"),
    ("opencode", ".opencode/bin/opencode", "2.4.5", "native"),
    ("opencode", ".local/bin/opencode", "2.4.5", "script"),
])
def test_discover_finds_agents_in_known_places(agent_env, tool_id, where, version, managed_by):
    path = prints(agent_env.home / where, version)
    row = by_id(tools.discover(cache=None))[tool_id]
    expected = re.search(r"\d+(?:\.\d+)+", version).group(0)
    assert (row["found"], row["path"], row["version"], row["managed_by"], row["group"]) == (
        True, str(path), expected, managed_by, "agent")
    assert [a["id"] for a in row["actions"]] == (
        ["update", "signin"] if managed_by == "native" or tool_id == "agy" else ["signin"])


def test_a_mac_without_agents_offers_each_install(agent_env):
    rows = by_id(tools.discover(cache=None))
    for agent in ("codex", "hermes", "agy", "opencode"):
        assert [a["id"] for a in rows[agent]["actions"]] == ["install"], agent
        assert rows[agent]["actions"][0]["runnable"] is True
        assert rows[agent]["actions"][0]["downloads"].startswith("https://")


def _rows(**found):
    return [{"id": tool_id, "found": ok} for tool_id, ok in found.items()]


def test_the_agent_inside_mooring_app_does_not_list_uv(monkeypatch):
    rows = _rows(tmux=True, uv=True, git=True, gh=True, brew=True)
    monkeypatch.setattr(tools.bundle, "agent_dir", lambda: Path("/Applications/Mooring.app/Contents/Resources/agent"))
    assert [row["id"] for row in tools.shown(rows)] == ["tmux", "git", "gh"]
    monkeypatch.setattr(tools.bundle, "agent_dir", lambda: None)
    assert [row["id"] for row in tools.shown(rows)] == ["tmux", "uv", "git", "gh"]


def test_homebrew_is_listed_only_while_a_missing_tool_needs_it(monkeypatch):
    monkeypatch.setattr(tools.bundle, "agent_dir", lambda: None)
    ids = lambda rows: [row["id"] for row in tools.shown(rows)]
    assert "brew" not in ids(_rows(tmux=True, gh=True, brew=False))
    assert "brew" not in ids(_rows(tmux=False, gh=True, brew=True))
    assert "brew" in ids(_rows(tmux=False, gh=True, brew=False))
    assert "brew" in ids(_rows(tmux=True, gh=False, brew=False))
