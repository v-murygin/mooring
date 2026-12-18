import json
import logging
import os
from pathlib import Path

import pytest

from tests import contract
from wm_agent import accounts_cli, paths, tools
from wm_agent.adapters import acp_profiles
from wm_agent.config import AgentConfig
from wm_agent.cswap import Account, Accounts, CswapError

EMAIL = "someone@example.test"


def _account(number, active=False):
    return Account(number=number, email=EMAIL, alias=None, active=active, usage=None,
                   login_expires_at=None)


class FakeCswap:
    def __init__(self, active=1, numbers=(1, 2, 3), list_error=None, switch_error=None):
        self.active = active
        self.numbers = numbers
        self.list_error = list_error
        self.switch_error = switch_error
        self.switched = []

    def list(self):
        if self.list_error:
            raise CswapError(self.list_error)
        return Accounts(self.active, tuple(_account(n, n == self.active) for n in self.numbers))

    def switch(self, number):
        if self.switch_error:
            raise CswapError(self.switch_error)
        self.switched.append(number)


@pytest.fixture
def marker(tmp_path):
    return tmp_path / "state" / "accounts.reread"


def test_switch_ok_writes_the_marker(marker):
    cswap = FakeCswap()
    answer = accounts_cli.switch(2, cswap=cswap, marker=marker)
    assert answer == {"v": 1, "ok": True, "account": 2, "changed": True}
    assert cswap.switched == [2]
    assert marker.exists()


def test_the_default_marker_is_the_one_the_daemon_watches():
    accounts_cli.switch(2, cswap=FakeCswap())
    assert paths.accounts_reread_path().exists()
    assert paths.accounts_reread_path().name == "accounts.reread"


def test_already_active_is_unchanged_and_writes_nothing(marker):
    cswap = FakeCswap(active=2)
    answer = accounts_cli.switch(2, cswap=cswap, marker=marker)
    assert answer == {"v": 1, "ok": True, "account": 2, "changed": False}
    assert cswap.switched == []
    assert not marker.exists()


def test_unknown_number_is_bad_account_with_the_list(marker):
    cswap = FakeCswap(numbers=(1, 3))
    answer = accounts_cli.switch(2, cswap=cswap, marker=marker)
    assert answer["ok"] is False
    assert answer["error"] == {"code": "bad_account", "message": "No cswap account 2; known: 1, 3"}
    assert cswap.switched == [] and not marker.exists()


def test_cswap_missing(marker, monkeypatch):
    monkeypatch.setattr(tools, "find_cswap", lambda: None)
    answer = accounts_cli.switch(2, marker=marker)
    assert answer["error"] == {"code": "cswap_missing", "message": "cswap is not installed"}
    assert not marker.exists()


def test_cswap_error_is_switch_failed(marker):
    answer = accounts_cli.switch(2, cswap=FakeCswap(switch_error="keychain is locked"),
                                 marker=marker)
    assert answer["error"] == {"code": "switch_failed",
                               "message": "cswap could not switch: keychain is locked"}


def test_a_failing_list_is_switch_failed(marker):
    answer = accounts_cli.switch(2, cswap=FakeCswap(list_error="cswap timed out after 30s"),
                                 marker=marker)
    assert answer["error"]["code"] == "switch_failed"
    assert not marker.exists()


def test_marker_only_after_success(marker):
    accounts_cli.switch(2, cswap=FakeCswap(switch_error="boom"), marker=marker)
    accounts_cli.switch(9, cswap=FakeCswap(), marker=marker)
    accounts_cli.switch(1, cswap=FakeCswap(active=1), marker=marker)
    assert not marker.exists()


def test_no_email_in_the_log(marker, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    accounts_cli.switch(2, cswap=FakeCswap(), marker=marker)
    accounts_cli.switch(7, cswap=FakeCswap(), marker=marker)
    accounts_cli.switch(2, cswap=FakeCswap(switch_error=f"cannot switch {EMAIL}"), marker=marker)
    assert "accounts switch: to account 2" in caplog.text
    assert EMAIL not in caplog.text
    assert EMAIL not in capsys.readouterr().out


def test_answer_matches_the_contract(marker):
    fixture = contract.load("wm-accounts-switch-v1.json")
    answer = accounts_cli.switch(2, cswap=FakeCswap(), marker=marker)
    contract.assert_shape(answer, fixture)
    assert set(answer) == set(fixture)


def test_main_prints_the_json_answer_and_exits_by_it(monkeypatch, capsys):
    monkeypatch.setattr(accounts_cli, "_cswap", lambda: FakeCswap())
    assert accounts_cli.main(["switch", "2", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"v": 1, "ok": True, "account": 2,
                                                   "changed": True}
    assert accounts_cli.main(["switch", "9", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "bad_account"
    log_text = (paths.state_dir() / "agent.log").read_text()
    assert "accounts switch: to account 2" in log_text


# --- mooring accounts signin --------------------------------------------------------------

class Exec:
    """`os.execvpe`'s stand-in: records the call; nothing is started."""

    def __init__(self):
        self.calls = []

    def __call__(self, file, args, env):
        self.calls.append((file, list(args), dict(env)))


class ListedCswap(FakeCswap):
    binary = "/opt/cswap/bin/cswap"


def installed(agent_env, *names):
    local = agent_env.home / ".local" / "bin"
    local.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = local / name
        path.write_text("#!/bin/sh\nexit 0\n")
        path.chmod(0o755)
    return local


def homes_config(*homes):
    return lambda: AgentConfig(roots=(Path("~/work"),), forbidden_modes=(),
                               codex_homes=tuple(homes))


def test_signin_codex_sets_home(agent_env, tmp_path, monkeypatch, capsys):
    local = installed(agent_env, "codex")
    first, second = tmp_path / "codex-a", tmp_path / "codex-b"
    monkeypatch.setenv("WM_SESSION_ID", "42")
    monkeypatch.setenv("SOME_OTHER", "kept")
    before = {key: value for key, value in os.environ.items() if not key.startswith("WM_")}
    run = Exec()
    assert accounts_cli.signin(["codex", "2"], execvpe=run,
                               config=homes_config(first, second)) == 0
    [(file, args, env)] = run.calls
    assert (file, args) == (str(local / "codex"), [str(local / "codex"), "login"])
    assert env == {**before, "CODEX_HOME": str(second)}
    assert not any(key.startswith("WM_") for key in env)
    assert str(second) in capsys.readouterr().err


def test_signin_claude_with_account_runs_cswap(agent_env, capsys):
    local = installed(agent_env, "claude")
    run = Exec()
    assert accounts_cli.signin(["claude", "3"], execvpe=run, cswap=ListedCswap()) == 0
    [(file, args, _)] = run.calls
    assert args == [ListedCswap.binary, "run", "3", "--share-history", "--",
                    str(local / "claude")]
    assert file == ListedCswap.binary
    assert "/login" in capsys.readouterr().err
    assert accounts_cli.signin(["claude", "4"], execvpe=run, cswap=ListedCswap()) == 2
    assert capsys.readouterr().err.strip() == "No cswap account 4; known: 1, 2, 3"
    assert len(run.calls) == 1


def test_signin_claude_without_cswap_runs_claude_for_account_1(agent_env):
    local = installed(agent_env, "claude")
    run = Exec()
    assert accounts_cli.signin(["claude", "1"], execvpe=run) == 0
    assert run.calls[0][1] == [str(local / "claude")]
    assert accounts_cli.signin(["claude", "2"], execvpe=run) == 2
    assert len(run.calls) == 1


@pytest.mark.parametrize("agent", sorted(acp_profiles.PROFILES))
def test_signin_acp_runs_profile_argv(agent_env, agent):
    local = installed(agent_env, agent)
    run = Exec()
    assert accounts_cli.signin([agent, "1"], execvpe=run) == 0
    [(file, args, env)] = run.calls
    program = str(local / agent)
    assert (file, args) == (program, [program, *acp_profiles.PROFILES[agent].signin_args])
    assert not any(key.startswith("WM_") for key in env)
    # the command the Tools tab offers to copy is the same sign-in
    shown = next(e.display for e in tools.CATALOG if e.tool == agent and e.action == "signin")
    assert shown == " ".join([agent, *acp_profiles.PROFILES[agent].signin_args])
    assert accounts_cli.signin([agent, "2"], execvpe=run) == 2


@pytest.mark.parametrize("argv", [
    ["gemini", "1"], ["../codex", "1"], ["codex", "0"], ["codex", "-1"], ["codex", "x"],
    ["codex", "1.5"], ["codex", " 1"], ["codex", "3"], ["codex"], ["codex", "1", "2"],
    ["opencode", "1"]])
def test_signin_refuses_unknown_agent_and_bad_id(agent_env, tmp_path, capsys, argv):
    installed(agent_env, "codex")              # OpenCode is not installed
    run = Exec()
    assert accounts_cli.signin(argv, execvpe=run,
                               config=homes_config(tmp_path / "a", tmp_path / "b")) == 2
    assert run.calls == []
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and err.strip()


def test_signin_never_uses_a_shell(agent_env, tmp_path):
    installed(agent_env, "claude", "codex", *acp_profiles.PROFILES)
    run = Exec()
    calls = [(["codex", "1"], {"config": homes_config(tmp_path / "a")}),
             (["claude", "1"], {"cswap": ListedCswap()}),
             (["claude", "1"], {}),
             *(([agent, "1"], {}) for agent in acp_profiles.PROFILES)]
    for argv, kwargs in calls:
        assert accounts_cli.signin(argv, execvpe=run, **kwargs) == 0
    assert len(run.calls) == len(calls)
    for file, args, _ in run.calls:
        assert file == args[0] and os.path.isabs(file)
        assert os.path.basename(file) not in ("sh", "bash", "zsh")
        assert "-c" not in args


def test_main_routes_signin(monkeypatch):
    seen = []
    monkeypatch.setattr(accounts_cli, "signin", lambda argv: seen.append(argv) or 0)
    assert accounts_cli.main(["signin", "codex", "1"]) == 0
    assert seen == [["codex", "1"]]


def test_signin_claude_refuses_when_cswap_cannot_be_run(agent_env, capsys):
    installed(agent_env, "claude")

    class Unreadable(ListedCswap):
        def list(self):
            raise PermissionError(13, "Permission denied")

    run = Exec()
    assert accounts_cli.signin(["claude", "1"], execvpe=run, cswap=Unreadable()) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert err.startswith("cswap could not list its accounts: ")
    assert run.calls == []


def test_signin_exits_1_when_the_exec_fails(agent_env, capsys):
    local = installed(agent_env, "claude")

    def fail(file, args, env):
        raise PermissionError(13, "Permission denied")

    assert accounts_cli.signin(["claude", "1"], execvpe=fail) == 1
    assert capsys.readouterr().err.splitlines()[-1] == (
        f"Could not start {local / 'claude'}: Permission denied")
