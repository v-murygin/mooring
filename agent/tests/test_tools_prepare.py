import json
import subprocess

import pytest

from tests import contract, fakes
from wm_agent import paths, statefile, tools
from wm_agent.cswap import Cswap

LIST = {"activeAccountNumber": 2, "accounts": [
    {"number": 1, "email": "a@example.com", "active": False},
    {"number": 2, "email": "b@example.com", "active": True}]}


def answering(stdout: str = "", returncode: int = 0, seen: list | None = None):
    def run(argv, **kwargs):
        if seen is not None:
            seen.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, returncode, stdout, "")
    return run


class Refusing(Cswap):
    def list(self):
        raise AssertionError("cswap must not run")


@pytest.mark.parametrize("name", ["Background", "StandardIO", "", "Aqua2"])
def test_not_console_outside_aqua(name):
    assert tools.prepare_cswap(managername=lambda: name, cswap=Refusing()) == {
        "v": 1, "ok": False, "error": {
            "code": "not_console",
            "message": "Run this from the Mac's own screen: the Keychain prompt never appears "
                       "over SSH or from a background job"}}


def test_managername_is_read_from_launchctl(agent_env, monkeypatch, tmp_path):
    out = tmp_path / "managername"
    monkeypatch.setenv("WM_FAKE_LAUNCHCTL_STDOUT", str(out))
    out.write_text("Background\n")
    assert tools.prepare_cswap(cswap=Refusing())["error"]["code"] == "not_console"
    out.write_text("Aqua\n")
    assert tools.prepare_cswap(cswap=Cswap(run=answering(json.dumps(LIST))))["ok"] is True
    assert fakes.calls(agent_env.fake_log, "launchctl") == [["managername"], ["managername"]]


def test_prepare_reads_accounts_with_a_120s_timeout(agent_env, monkeypatch):
    cswap_path = agent_env.home / ".local" / "bin" / "cswap"
    cswap_path.parent.mkdir(parents=True)
    cswap_path.write_text("#!/bin/sh\n")
    cswap_path.chmod(0o755)
    made, seen = [], []

    class Recording(Cswap):
        def __init__(self, binary, timeout):
            made.append((binary, timeout))
            super().__init__(binary, timeout, run=answering(json.dumps(LIST), seen=seen))

    monkeypatch.setattr(tools, "Cswap", Recording)
    statefile.write_json(paths.status_path(), {"accounts": {"read_at": "2026-11-22T05:00:40Z"}})
    assert tools.prepare_cswap(managername=lambda: "Aqua") == {
        "v": 1, "ok": True, "accounts": 2, "active": 2, "agent_read_at": "2026-11-22T05:00:40Z"}
    assert made == [(str(cswap_path), 120.0)]
    assert seen[0][0] == [str(cswap_path), "list", "--json"]
    assert seen[0][1]["timeout"] == 120.0
    paths.status_path().unlink()
    assert tools.prepare_cswap(managername=lambda: "Aqua")["agent_read_at"] is None


@pytest.mark.parametrize(("run", "message"), [
    (answering(json.dumps({"error": {"message": "Keychain item not found"}}), returncode=1),
     "Keychain item not found"),
    (answering("not json"), "cswap list printed no JSON"),
])
def test_prepare_passes_cswap_error_message(run, message):
    answer = tools.prepare_cswap(managername=lambda: "Aqua", cswap=Cswap(run=run))
    assert answer == {"v": 1, "ok": False, "error": {"code": "cswap_failed", "message": message}}


def test_prepare_without_cswap_says_so():
    assert tools.prepare_cswap(managername=lambda: "Aqua")["error"] == {
        "code": "cswap_failed", "message": "cswap not installed"}


def test_prepare_answer_matches_the_contract(monkeypatch, capsys):
    ok = tools.prepare_cswap(managername=lambda: "Aqua", cswap=Cswap(run=answering(
        json.dumps(LIST))))
    contract.assert_shape(ok, contract.load("wm-tools-prepare-v1.json"))
    assert list(ok) == list(contract.load("wm-tools-prepare-v1.json"))
    failed = tools.prepare_cswap(managername=lambda: "Ssh")
    contract.assert_shape(failed, contract.load("wm-failure-v1.json"))
    monkeypatch.setattr(tools, "prepare_cswap", lambda: ok)
    assert tools.main(["prepare", "cswap", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == ok
    monkeypatch.setattr(tools, "prepare_cswap", lambda: failed)
    assert tools.main(["prepare", "cswap", "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == failed
    assert tools.main(["prepare", "cswap"]) == 1
    assert "Run this from the Mac's own screen" in capsys.readouterr().err
    with pytest.raises(SystemExit) as usage:
        tools.main(["prepare", "tmux", "--json"])
    assert usage.value.code == 2
