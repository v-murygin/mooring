"""Platform sessions in tmux: one-invocation start and respawn, the launch spec,
dead-pane status and the generation guard. Most tests run a real tmux on this
run's socket with a fake `claude` that records what it was started with."""
import json
import os
import signal
import stat
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from tests.realtmux import fake_bin_on_path, read_log, use_real_tmux, wait_for, write_fake_claude
from wm_agent import argv as argv_mod
from wm_agent import tmux
from wm_agent.bridge import SESSION_SCOPED
from wm_agent.paths import state_dir


@pytest.fixture(autouse=True)
def _short_state(short_state):
    """The bridge's socket lives in the state folder; tmp_path is too long for it."""


def record_subprocess(monkeypatch, returncode=0, stdout="", stderr=""):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(tmux.subprocess, "run", run)
    return calls


def fake_claude(monkeypatch, tmp_path):
    use_real_tmux(monkeypatch)
    log = tmp_path / "log"
    write_fake_claude(fake_bin_on_path(monkeypatch, tmp_path), log)
    return log


def pane(session_id):
    return next(p for p in tmux.list_panes() if p.session_id == session_id)


def test_an_item_with_quotes_newlines_and_command_substitution_is_one_argv_item(
        tmp_path, monkeypatch):
    log = fake_claude(monkeypatch, tmp_path)
    canary = tmp_path / "pwned"
    odd = f'say "hi" \'there\'\n$(touch {canary}) `touch {canary}` & done; 🙂 end;'
    argv = ["claude", "--settings", odd, "--session-id", str(uuid4())]
    pid = tmux.new_session(42, tmp_path, argv, {"WM_SESSION_ID": "42", "WM_SPOOL": "/s"}, 0,
                           agent="claude")
    rec = wait_for(lambda: read_log(log))[0]
    assert rec["argv"][1:] == argv[1:]
    assert rec["ppid"] == pid and not canary.exists()
    assert rec["env"] == {"WM_SESSION_ID": "42", "WM_SPOOL": "/s"}


def test_cwd_with_spaces_dots_and_unicode_reaches_tmux_verbatim(tmp_path, monkeypatch):
    log = fake_claude(monkeypatch, tmp_path)
    cwd = tmp_path / "home" / "video production" / "v1.2 Проект ü;"
    cwd.mkdir(parents=True)
    resolved = argv_mod.resolve_cwd(str(cwd), [tmp_path / "home"])
    pid = tmux.new_session(43, resolved, ["claude"], {}, 0, agent="claude")
    assert wait_for(lambda: read_log(log))[0]["cwd"] == os.path.realpath(cwd)
    assert wait_for(lambda: read_log(log))[0]["ppid"] == pid


def test_respawn_and_generation_are_one_invocation(monkeypatch):
    calls = record_subprocess(monkeypatch, stdout="4242\n")
    assert tmux.respawn(7, ["claude"], {}, 3, Path("/w"), agent="claude") == 4242
    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("respawn-pane") + 1: argv.index("respawn-pane") + 3] == ["-t", "=cs-7:"]
    assert "-k" not in argv
    assert ["set-option", "-t", "=cs-7:", "@wm_generation", "3"] == \
        argv[argv.index("set-option"):argv.index("set-option") + 5]
    assert argv.count(";") == 3 and "display-message" in argv
    assert ["set-option", "-t", "=cs-7:", "@wm_agent", "claude"] in \
        [argv[i:i + 5] for i in range(len(argv))]


def test_new_session_is_one_invocation_naming_only_the_launcher(monkeypatch):
    calls = record_subprocess(monkeypatch, stdout="77\n")
    assert tmux.new_session(9, Path("/w; x"), ["claude", "hi;"], {"K": "v;"}, 2,
                            agent="claude") == 77
    assert len(calls) == 1
    argv = calls[0]
    assert argv[:3] == ["tmux", "-L", "wm"]
    assert argv[argv.index("-s") + 1] == "cs-9"
    assert ["set-option", "-w", "-t", "=cs-9:", "remain-on-exit", "on"] in \
        [argv[i:i + 6] for i in range(len(argv))]
    assert ["set-option", "-t", "=cs-9:", "@wm_generation", "2"] in \
        [argv[i:i + 5] for i in range(len(argv))]
    assert not any(item in ("hi;", "/w; x", "v;", "K=v;") for item in argv)
    launcher = argv[argv.index("--") + 1:argv.index(";")]
    assert launcher[:4] == [sys.executable, "-I", "-m", "wm_agent.bridge"]
    assert launcher[4] == str(state_dir() / "launch" / "cs-9-g2.json")


@pytest.mark.parametrize("agent", ["", "codex;", "Claude", "a b", "x" * 33, "-x"])
def test_an_agent_name_that_is_not_the_registrys_shape_never_reaches_tmux(monkeypatch, agent):
    calls = record_subprocess(monkeypatch, stdout="77\n")
    with pytest.raises(tmux.TmuxRefused, match="not an agent name"):
        tmux.new_session(9, Path("/w"), ["claude"], {}, 0, agent=agent)
    with pytest.raises(tmux.TmuxRefused, match="not an agent name"):
        tmux.respawn(9, ["claude"], {}, 1, Path("/w"), agent=agent)
    assert calls == []
    assert not (state_dir() / "launch").exists() or not list((state_dir() / "launch").iterdir())


def test_a_refused_set_option_kills_the_session_new_session_opened(monkeypatch):
    calls = []
    answers = iter([(1, "77\n", "no such session"), (0, "", ""), (0, "", "")])

    def run(argv, **kwargs):
        calls.append(argv)
        code, out, err = next(answers)
        return subprocess.CompletedProcess(argv, code, stdout=out, stderr=err)

    monkeypatch.setattr(tmux.subprocess, "run", run)
    with pytest.raises(tmux.TmuxRefused, match="no such session") as refused:
        tmux.new_session(9, Path("/w"), ["claude"], {}, 0, agent="claude")
    assert refused.value.printed_pid == 77
    assert [c[3] for c in calls] == ["new-session", "has-session", "kill-session"]
    assert calls[2][-2:] == ["-t", "=cs-9"]

    # nothing printed: new-session itself failed (a cs-9 already open is not ours)
    calls.clear()
    answers = iter([(1, "", "duplicate session: cs-9")])
    with pytest.raises(tmux.TmuxRefused) as refused:
        tmux.new_session(9, Path("/w"), ["claude"], {}, 0, agent="claude")
    assert refused.value.printed_pid is None and len(calls) == 1


def test_new_session_returns_the_pane_pid_and_sets_generation(tmp_path, monkeypatch):
    log = fake_claude(monkeypatch, tmp_path)
    pid = tmux.new_session(42, tmp_path, ["claude"], {}, 0, agent="claude")
    assert wait_for(lambda: read_log(log))[0]["ppid"] == pid
    [listed] = tmux.list_panes()
    assert listed == tmux.PaneInfo(42, False, None, None, pid, 0, created_at=listed.created_at,
                                   cwd=listed.cwd, agent="claude")
    assert isinstance(listed.created_at, int)


def test_list_panes_ignores_machine_shell(tmp_path, monkeypatch):
    fake_claude(monkeypatch, tmp_path)
    tmux.new_session(5, tmp_path, ["claude"], {}, 0, agent="claude")
    tmux.new_shell(["/bin/sh"], tmp_path, 80, 24)
    assert tmux.has_shell()
    assert [p.session_id for p in tmux.list_panes()] == [5]


def test_an_instant_exit_leaves_a_dead_pane_with_its_status(tmp_path, monkeypatch):
    fake_claude(monkeypatch, tmp_path)
    tmux.new_session(42, tmp_path, ["claude"], {"WM_FAKE_EXIT": "3"}, 0, agent="claude")
    info = wait_for(lambda: pane(42) if pane(42).dead else None)
    assert (info.dead, info.dead_status, info.dead_signal) == (True, 3, None)


def test_a_killed_pane_reports_128_plus_its_signal(tmp_path, monkeypatch):
    log = fake_claude(monkeypatch, tmp_path)
    pid = tmux.new_session(42, tmp_path, ["claude"], {}, 0, agent="claude")
    wait_for(lambda: read_log(log))
    os.kill(pid, signal.SIGKILL)
    info = wait_for(lambda: pane(42) if pane(42).dead else None)
    assert (info.dead_status, info.dead_signal) == (137, "kill")


def test_respawn_refuses_a_live_pane(tmp_path, monkeypatch):
    log = fake_claude(monkeypatch, tmp_path)
    pid = tmux.new_session(42, tmp_path, ["claude"], {}, 0, agent="claude")
    wait_for(lambda: read_log(log))
    try:
        tmux.respawn(42, ["claude"], {}, 1, tmp_path, agent="claude")
    except tmux.TmuxRefused as refused:
        assert "still active" in str(refused)
    else:
        raise AssertionError("respawn of a live pane was not refused")
    assert pane(42).pane_pid == pid and pane(42).generation == 0
    assert list((state_dir() / "launch").iterdir()) == []


def test_cleanup_never_kills_a_resumed_generation(tmp_path, monkeypatch):
    log = fake_claude(monkeypatch, tmp_path)
    tmux.new_session(42, tmp_path, ["claude"], {"WM_FAKE_EXIT": "0"}, 0, agent="claude")
    wait_for(lambda: pane(42).dead)
    pid = tmux.respawn(42, ["claude"], {}, 1, tmp_path, agent="claude")
    assert wait_for(lambda: [r for r in read_log(log) if r["ppid"] == pid])
    assert tmux.kill_dead(42, 0) is False and tmux.has_session("cs-42") is True
    assert tmux.kill_dead(42, 1) is False and tmux.has_session("cs-42") is True
    # Generation 1 dies too: only the generation the caller read may be cleaned up.
    os.kill(pid, signal.SIGTERM)
    wait_for(lambda: pane(42).dead)
    assert tmux.kill_dead(42, 0) is False and tmux.has_session("cs-42") is True
    assert tmux.kill_dead(42, 1) is True and tmux.has_session("cs-42") is False


def test_the_stopped_mark_belongs_to_one_generation(tmp_path, monkeypatch):
    fake_claude(monkeypatch, tmp_path)
    tmux.new_session(43, tmp_path, ["claude"], {"WM_FAKE_EXIT": "0"}, 0, agent="claude")
    assert pane(43).stopped is False
    assert tmux.mark_stopped(43, 0) is True
    wait_for(lambda: pane(43).dead)
    assert pane(43).stopped is True
    # A resume is a new generation: the owner did not stop that one.
    tmux.respawn(43, ["claude"], {"WM_FAKE_EXIT": "0"}, 1, tmp_path, agent="claude")
    assert pane(43).stopped is False


def test_list_panes_tells_no_server_from_unreadable(monkeypatch):
    record_subprocess(monkeypatch, 1, stderr="no server running on /x\n")
    assert tmux.list_panes() == []
    record_subprocess(monkeypatch, 1, stderr="error connecting to /x (No such file or directory)\n")
    assert tmux.list_panes() == []
    record_subprocess(monkeypatch, 1, stderr="error connecting to /x (Permission denied)\n")
    assert tmux.list_panes() is None
    lines = ("mine\t0\t\t\t11\t\t\t\t\t1795000000\t/a\n"
             "cs-4\t1\t\tterm\t12\t2\t2\t\t\t1795000001\t\n"
             "cs-4\t0\t\t\t13\t2\t\t\t\t1795000001\t/b\n"
             "cs-5x\t0\t\t\t14\t\t\t\t\t1795000002\t\n"
             "cs-6\t1\t0\t\t15\t\t\t\t\t\t\n"
             "cs-7\t1\t0\t\t16\t3\t2\t3\tcodex\t1795000003\t/c\n")
    record_subprocess(monkeypatch, stdout=lines)
    assert tmux.list_panes() == [
        tmux.PaneInfo(4, True, 143, "term", 12, 2, stopped=True, created_at=1795000001),
        tmux.PaneInfo(6, True, 0, None, 15, None),
        tmux.PaneInfo(7, True, 0, None, 16, 3, created_at=1795000003, cwd="/c",
                      prompted=True, agent="codex")]


def test_launch_spec_is_private_and_removed_after_exec(tmp_path, monkeypatch):
    log = fake_claude(monkeypatch, tmp_path)
    spec = tmux.write_launch_spec(44, 0, ["claude"], tmp_path, {})
    assert stat.S_IMODE(spec.stat().st_mode) == 0o600
    assert stat.S_IMODE(spec.parent.stat().st_mode) == 0o700
    assert spec == state_dir() / "launch" / "cs-44-g0.json"
    subprocess.run(tmux.tmux_argv("new-session", "-d", "-s", "cs-44", "--",
                                  *tmux.launcher_argv(spec)), check=True)
    wait_for(lambda: read_log(log))
    assert not spec.exists()
    tmux.new_session(45, tmp_path, ["claude"], {}, 0, agent="claude")
    wait_for(lambda: len(read_log(log)) == 2)
    assert list((state_dir() / "launch").iterdir()) == []


def test_a_launch_that_cannot_start_exits_127_with_one_line(tmp_path):
    spec = tmux.write_launch_spec(46, 0, ["claude"], tmp_path / "gone", {})
    result = subprocess.run(tmux.launcher_argv(spec), check=False, capture_output=True,
                            text=True)
    assert result.returncode == 127
    assert len(result.stderr.splitlines()) == 1 and "FileNotFoundError" in result.stderr
    assert not spec.exists()


def test_the_launcher_never_imports_a_module_from_the_pane_cwd(tmp_path):
    planted = tmp_path / "project"
    planted.mkdir()
    marker = tmp_path / "imported"
    (planted / "json.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
    spec = tmux.write_launch_spec(47, 0, ["true"], planted, {})
    result = subprocess.run(tmux.launcher_argv(spec), cwd=planted, check=False,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not marker.exists() and not spec.exists()
    # without isolation the same folder's json.py is the one imported
    spec = tmux.write_launch_spec(48, 0, ["true"], planted, {})
    subprocess.run([sys.executable, "-m", "wm_agent.bridge", str(spec)], cwd=planted,
                   check=False, capture_output=True)
    assert marker.exists()


@pytest.mark.parametrize("name", ["wm", "default", "mine"])
def test_use_real_tmux_refuses_a_socket_that_is_not_a_test_socket(name, monkeypatch):
    monkeypatch.setenv("WM_TEST_TMUX_SOCKET", name)
    with pytest.raises(pytest.fail.Exception, match="refusing tmux socket"):
        use_real_tmux(monkeypatch)


def test_use_real_tmux_refuses_to_run_without_the_lane_socket_variable(monkeypatch):
    monkeypatch.delenv("WM_TEST_TMUX_SOCKET", raising=False)
    with pytest.raises(pytest.fail.Exception, match="WM_TEST_TMUX_SOCKET is not set"):
        use_real_tmux(monkeypatch)


def test_use_real_tmux_runs_on_the_socket_the_variable_names(monkeypatch):
    monkeypatch.setenv("WM_TEST_TMUX_SOCKET", "wm-test-elsewhere")
    assert use_real_tmux(monkeypatch) == "wm-test-elsewhere"
    assert tmux.socket_name() == "wm-test-elsewhere"
    assert tmux.tmux_argv("ls")[:3] == ["tmux", "-L", "wm-test-elsewhere"]


# --- the names of an outer Claude Code session -----------------------------------------------

# Also set inside a Claude Code shell, but the owner may set them on purpose: kept.
OWNER_ENV = {"ANTHROPIC_BASE_URL": "https://llm.example.test", "CLAUDE_CODE_USE_BEDROCK": "1",
             "GIT_EDITOR": "true", "COREPACK_ENABLE_AUTO_PIN": "0"}


def test_the_session_scoped_names():
    assert set(SESSION_SCOPED) == {
        "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID",
        "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_CHILD_NOTES_DIR",
        "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
        "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_VERSION",
        "CLAUDE_EFFORT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR",
        "CLAUDE_ENV_FILE", "CLAUDE_CODE_SSE_PORT", "AI_AGENT", "WM_LAUNCHER_PID"}
    assert len(SESSION_SCOPED) == len(set(SESSION_SCOPED))
    assert not {"WM_CONFIG_DIR", "WM_STATE_DIR", *OWNER_ENV} & set(SESSION_SCOPED)
# Run in the pane in place of claude: writes its environment to argv[1] in one replace.
_DUMP_ENV = ("import json, os, sys; open(sys.argv[1] + '.tmp', 'w').write(json.dumps(dict("
             "os.environ))); os.replace(sys.argv[1] + '.tmp', sys.argv[1])")


def _outer_env(monkeypatch) -> None:
    """The environment of a shell inside a Claude Code session, plus the owner's own config."""
    for name in SESSION_SCOPED:
        monkeypatch.setenv(name, "outer")
    for name, value in OWNER_ENV.items():
        monkeypatch.setenv(name, value)


def _dumped(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def test_the_launcher_drops_the_session_scoped_names_and_the_spec_wins(tmp_path, monkeypatch):
    _outer_env(monkeypatch)
    dump = tmp_path / "env.json"
    spec = tmux.write_launch_spec(49, 0, [sys.executable, "-c", _DUMP_ENV, str(dump)], tmp_path,
                                  {"CLAUDE_EFFORT": "max", "WM_SESSION_ID": "49"})
    result = subprocess.run(tmux.launcher_argv(spec), check=False, capture_output=True,
                            text=True)
    assert result.returncode == 0, result.stderr
    env = _dumped(dump)
    assert [name for name in SESSION_SCOPED if name in env] == ["CLAUDE_EFFORT"]
    assert env["CLAUDE_EFFORT"] == "max" and env["WM_SESSION_ID"] == "49"
    assert all(env[name] == value for name, value in OWNER_ENV.items())
    assert env["WM_CONFIG_DIR"] == os.environ["WM_CONFIG_DIR"]
    assert env["WM_STATE_DIR"] == os.environ["WM_STATE_DIR"]


def test_a_server_started_from_a_claude_shell_still_hands_claude_none_of_its_names(
        tmp_path, monkeypatch):
    socket = use_real_tmux(monkeypatch)
    _outer_env(monkeypatch)
    # Something other than the agent starts the server, with the outer session's environment.
    subprocess.run(["tmux", "-L", socket, "new-session", "-d", "-s", "outer", "sleep", "60"],
                   check=True)
    dump = tmp_path / "env.json"
    tmux.new_session(50, tmp_path, [sys.executable, "-c", _DUMP_ENV, str(dump)], {}, 0,
                     agent="claude")
    env = wait_for(lambda: _dumped(dump))
    assert [name for name in SESSION_SCOPED if name in env] == []
    assert all(env[name] == value for name, value in OWNER_ENV.items())


def test_tmux_runs_without_the_session_scoped_names(monkeypatch):
    _outer_env(monkeypatch)
    envs = []

    def run(argv, **kwargs):
        envs.append(kwargs["env"])
        return subprocess.CompletedProcess(argv, 0, stdout="77\n", stderr="")

    monkeypatch.setattr(tmux.subprocess, "run", run)
    tmux.new_session(9, Path("/w"), ["claude"], {}, 0, agent="claude")
    tmux.respawn(9, ["claude"], {}, 1, Path("/w"), agent="claude")
    assert len(envs) == 2
    for env in envs:
        assert [name for name in SESSION_SCOPED if name in env] == []
        assert all(env[name] == value for name, value in OWNER_ENV.items())
        assert env["PATH"] == os.environ["PATH"]
        assert env["WM_CONFIG_DIR"] == os.environ["WM_CONFIG_DIR"]
        assert env["WM_STATE_DIR"] == os.environ["WM_STATE_DIR"]
