import json
import logging

import pytest

from tests import contract
from wm_agent import accounts_cli, paths, tools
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
    monkeypatch.setattr(tools, "_locate", lambda *args: None)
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
