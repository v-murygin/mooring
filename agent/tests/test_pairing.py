import logging
import socket
import stat

import pytest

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
