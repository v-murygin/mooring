import json
import logging
import socket
import stat

import pytest

from tests import contract
from wm_agent import cli, config, pairing, paths
from wm_agent.config import Credentials
from wm_agent.http import CoreClient, CoreUnreachable

TOKEN = "tok-3f9a1c0d2e7b4a6f8e1d"


@pytest.fixture
def core(monkeypatch):
    sent = []
    state = {"answer": (200, {"machine_id": 12, "token": TOKEN})}

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        sent.append({"method": method, "path": path, "body": body, "retry": retry,
                     "server": self.server, "token": self._token})
        answer = state["answer"]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(CoreClient, "request", request)
    state["sent"] = sent
    return state


def test_pair_writes_credentials_and_never_prints_the_token(core, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    assert pairing.main(["ABCD2345", "--server", "https://agents.example.test/"]) == 0
    assert core["sent"] == [{"method": "POST", "path": "/api/machines/pair",
                             "body": {"code": "ABCD2345", "hostname": socket.gethostname(),
                                      "agent_version": cli.agent_version()},
                             "retry": False, "server": "https://agents.example.test",
                             "token": None}]
    assert config.load_credentials() == Credentials("https://agents.example.test", 12, TOKEN)
    assert stat.S_IMODE(paths.credentials_path().stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.config_dir().stat().st_mode) == 0o700
    out, err = capsys.readouterr()
    assert "Paired as machine 12 with https://agents.example.test" in out
    assert TOKEN not in out + err + caplog.text


def test_pair_again_says_it_replaced_the_old_pairing(core, capsys):
    config.save_credentials(Credentials("https://old.example.test", 4, "old-token"))
    assert pairing.main(["ABCD2345", "--server", "https://agents.example.test"]) == 0
    out = capsys.readouterr().out
    assert "Replaced the previous pairing (machine 4)" in out
    assert "old-token" not in out and TOKEN not in out


def test_pair_403_exits_1_with_the_reason(core, capsys):
    core["answer"] = (403, {"detail": "This code is wrong, used or expired"})
    assert pairing.main(["ABCD2345", "--server", "https://agents.example.test"]) == 1
    assert "This code is wrong, used or expired" in capsys.readouterr().err
    assert not paths.credentials_path().exists()


def test_pair_unreachable_names_the_error_class(core, capsys):
    core["answer"] = CoreUnreachable("URLError")
    assert pairing.main(["ABCD2345", "--server", "https://agents.example.test"]) == 1
    assert "Cannot reach https://agents.example.test: URLError" in capsys.readouterr().err
    assert not paths.credentials_path().exists()


def test_pair_garbled_200_saves_nothing(core, capsys):
    core["answer"] = (200, {"machine_id": "12"})
    assert pairing.main(["ABCD2345", "--server", "https://agents.example.test"]) == 1
    assert not paths.credentials_path().exists()


def test_pair_refuses_a_plain_http_server_except_loopback(core, capsys):
    for server in ("http://example.com", "ftp://example.com", "https://", "http://127.0.0.1",
                   "http://127.0.0.1.example.com:80"):
        assert pairing.main(["ABCD2345", "--server", server]) == 2
    assert core["sent"] == []
    assert pairing.main(["ABCD2345", "--server", "http://127.0.0.1:58129"]) == 0
    assert pairing.main(["ABCD2345", "--server", "http://localhost:58129/"]) == 0
    assert [s["server"] for s in core["sent"]] == ["http://127.0.0.1:58129",
                                                   "http://localhost:58129"]


def pair_json(capsys, server="https://agents.example.test"):
    code = pairing.main(["ABCD2345", "--server", server, "--json"])
    out, err = capsys.readouterr()
    assert out.count("\n") == 1 and err == ""
    return code, json.loads(out)


def test_pair_json_ok_and_replaced_machine(core, capsys):
    assert pair_json(capsys) == (0, {"v": 1, "ok": True, "machine_id": 12,
                                     "server": "https://agents.example.test",
                                     "replaced_machine_id": None})
    core["answer"] = (200, {"machine_id": 13, "token": TOKEN + "x"})
    code, answer = pair_json(capsys)
    assert code == 0 and answer["machine_id"] == 13 and answer["replaced_machine_id"] == 12
    contract.assert_shape(answer, contract.load("wm-pair-v1.json"))
    assert config.load_credentials() == Credentials("https://agents.example.test", 13, TOKEN + "x")


def test_pair_json_bad_server_exits_2_with_json(core, capsys):
    assert pair_json(capsys, "http://example.com") == (2, {
        "v": 1, "ok": False,
        "error": {"code": "bad_server", "message": "The server must be https://..., or "
                  "http://127.0.0.1:<port> or http://localhost:<port>"}})
    assert core["sent"] == []
    assert pairing.main(["ABCD2345", "--server", "http://example.com"]) == 2
    assert capsys.readouterr().err.endswith("; got http://example.com\n")


def test_pair_json_unreachable_refused_bad_answer(core, capsys):
    server = "https://agents.example.test"
    core["answer"] = CoreUnreachable("URLError")
    assert pair_json(capsys) == (1, {"v": 1, "ok": False, "error": {
        "code": "unreachable", "message": f"Cannot reach {server}: URLError"}})
    core["answer"] = (403, {"detail": "This code is wrong, used or expired"})
    assert pair_json(capsys) == (1, {"v": 1, "ok": False, "error": {
        "code": "refused",
        "message": f"{server} refused the pairing (HTTP 403): This code is wrong, used or "
                   "expired"}})
    core["answer"] = (200, {"machine_id": True, "token": TOKEN})
    code, answer = pair_json(capsys)
    assert (code, answer["error"]) == (1, {
        "code": "bad_answer",
        "message": f"{server} gave an unexpected answer to the pairing: nothing was saved"})
    contract.assert_shape(answer, contract.load("wm-failure-v1.json"))
    assert not paths.credentials_path().exists()


def test_pair_json_never_prints_the_token(core, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    config.save_credentials(Credentials("https://old.example.test", 4, "old-token"))
    code, answer = pair_json(capsys)
    assert code == 0 and answer["replaced_machine_id"] == 4
    assert TOKEN not in json.dumps(answer) + caplog.text
    assert "old-token" not in json.dumps(answer)


def test_pair_saves_through_the_shared_helper(core, monkeypatch):
    saved = []
    monkeypatch.setattr(pairing, "save_credentials",
                        lambda *args: saved.append(args) or paths.credentials_path())
    assert pairing.main(["ABCD2345", "--server", "https://agents.example.test"]) == 0
    assert saved == [("https://agents.example.test", 12, TOKEN)]
    assert not paths.credentials_path().exists()


def test_the_shared_helper_writes_0600_and_answers_the_path():
    path = pairing.save_credentials("https://agents.example.test", 9, TOKEN)
    assert path == paths.credentials_path()
    assert config.load_credentials() == Credentials("https://agents.example.test", 9, TOKEN)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
