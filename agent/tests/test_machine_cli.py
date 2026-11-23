import json
import logging

from tests import contract
from wm_agent import machine_cli, paths
from wm_agent.config import Credentials, save_credentials
from wm_agent.http import CoreClient, CoreUnreachable

TOKEN = "tok-3f9a1c0d2e7b4a6f8e1d"
SERVER = "https://agents.example.test"


class FakeCore:
    server = SERVER

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        self.calls.append((method, path, body, retry))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_rename_ok_matches_the_contract():
    core = FakeCore((200, {"machine_id": 3, "name": "MacBook"}))
    answer = machine_cli.rename("MacBook", client=core)
    assert answer == {"v": 1, "ok": True, "machine_id": 3, "name": "MacBook"}
    assert core.calls == [("PATCH", "/api/machine/name", {"name": "MacBook"}, False)]
    contract.assert_shape(answer, contract.load("wm-machine-rename-v1.json"))


def test_400_is_bad_name_with_core_detail():
    detail = "name must be at most 100 characters"
    answer = machine_cli.rename("x" * 101, client=FakeCore((400, {"detail": detail})))
    assert answer["error"] == {"code": "bad_name", "message": detail}


def test_409_is_name_taken():
    answer = machine_cli.rename("Studio", client=FakeCore((409, {"detail": "taken"})))
    assert answer["error"] == {"code": "name_taken",
                               "message": "Another machine already has this name"}


def test_401_403_refused():
    for status in (401, 403):
        answer = machine_cli.rename("A", client=FakeCore((status, {"detail": "no"})))
        assert answer["error"] == {
            "code": "refused", "message": f"{SERVER} refused the rename (HTTP {status}): no"}


def test_unreachable():
    answer = machine_cli.rename("A", client=FakeCore(CoreUnreachable("URLError")))
    assert answer["error"]["code"] == "unreachable"
    assert SERVER in answer["error"]["message"]


def test_other_answers_are_bad_answer():
    for answer in ((500, {}), (200, {})):
        assert machine_cli.rename("A", client=FakeCore(answer))["error"] == {
            "code": "bad_answer",
            "message": f"{SERVER} gave an unexpected answer to the rename: check the name in "
                       "the panel"}


def test_not_paired(capsys):
    assert machine_cli.main(["rename", "A", "--json"]) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "not_paired"


def test_token_never_in_stdout_or_the_log(monkeypatch, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    save_credentials(Credentials(SERVER, 3, TOKEN))
    seen = []

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        seen.append(self._token)
        return 200, {"machine_id": 3, "name": "MacBook"}

    monkeypatch.setattr(CoreClient, "request", request)
    assert machine_cli.main(["rename", "MacBook", "--json"]) == 0
    assert machine_cli.main(["rename", "MacBook"]) == 0
    out = capsys.readouterr()
    assert seen == [TOKEN, TOKEN]
    assert TOKEN not in out.out + out.err + caplog.text
    first = json.loads(out.out.splitlines()[0])
    assert first == {"v": 1, "ok": True, "machine_id": 3, "name": "MacBook"}
    log_text = (paths.state_dir() / "agent.log").read_text()
    assert log_text.count("machine rename: done") == 2
    assert TOKEN not in log_text and "MacBook" not in log_text
