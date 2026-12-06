"""cswap: the account list, switches, the version and whether auto-switch runs.
No test runs the real cswap: every call goes through a recording `run`."""
import json
import subprocess

import pytest

from wm_agent import cswap as cswap_mod
from wm_agent.cswap import Account, Accounts, Cswap, CswapError, heartbeat_accounts

OBJECT = {
    "schemaVersion": 1,
    "activeAccountNumber": 2,
    "accounts": [
        {"number": 1, "email": "a@example.com", "organizationName": "a@example.com",
         "organizationUuid": "org-1", "isOrganization": False, "active": False,
         "usageStatus": "ok", "alias": "work",
         "usage": {"fiveHour": {"pct": 12}, "sevenDay": {"pct": 40, "resetsAt": "2026-11-25T00:00Z",
                                                          "countdown": "4d", "expectedPct": 50},
                   "scoped": [{"name": "x", "pct": 1}]},
         "usageFetchedAt": "2026-11-20T10:00Z", "loginExpiresAt": "2026-12-01T00:00:00Z",
         "lastGoodUsage": {"fiveHour": {"pct": 1}}, "tokenHint": "secret-ish"},
        {"number": 2, "email": "b@example.com", "organizationName": "Org B",
         "organizationUuid": "org-2", "isOrganization": True, "active": True,
         "usageStatus": "relogin_required", "usage": None},
    ],
    "unclaimedCredentials": ["c@example.com"],
    "duplicateAccountWarnings": ["dup"],
}

EXPECTED = Accounts(active=2, items=(
    Account(number=1, email="a@example.com", alias="work", active=False,
            usage={"fiveHour": {"pct": 12},
                   "sevenDay": {"pct": 40, "resetsAt": "2026-11-25T00:00Z"}},
            login_expires_at="2026-12-01T00:00:00Z"),
    Account(number=2, email="b@example.com", alias=None, active=True, usage=None,
            login_expires_at=None),
))


class Recorder:
    def __init__(self, stdout="", returncode=0, stderr="", raises=None):
        self.calls = []
        self.stdout, self.returncode, self.stderr, self.raises = stdout, returncode, stderr, raises

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.raises is not None:
            raise self.raises
        return subprocess.CompletedProcess(argv, self.returncode, stdout=self.stdout,
                                           stderr=self.stderr)


def test_cswap_parses_both_json_shapes_and_drops_unclaimed_credentials(monkeypatch):
    monkeypatch.setattr(cswap_mod, "_process_cmdlines", list)
    from_object = Cswap(run=Recorder(json.dumps(OBJECT))).list()
    rows = [dict(row) for row in OBJECT["accounts"]]
    from_array = Cswap(run=Recorder(json.dumps(rows))).list()
    assert from_object == EXPECTED and from_array == EXPECTED

    beat = heartbeat_accounts(Cswap(run=Recorder(json.dumps(OBJECT))))
    text = json.dumps(beat)
    for word in ("unclaimedCredentials", "c@example.com", "organization", "token", "Org B",
                 "duplicate", "scoped", "countdown", "lastGood", "usageStatus"):
        assert word not in text
    assert beat["active"] == 2 and beat["accounts"][1]["alias"] is None
    assert set(beat) == {"active", "accounts", "auto_running"}
    assert set(beat["accounts"][0]) == {"number", "email", "alias", "active", "usage",
                                        "login_expires_at"}


def test_a_json_error_or_a_failed_list_raises():
    error = {"schemaVersion": 1, "error": {"type": "Locked", "message": "store is locked"}}
    with pytest.raises(CswapError, match="store is locked"):
        Cswap(run=Recorder(json.dumps(error), returncode=1)).list()
    with pytest.raises(CswapError, match="store is locked"):
        Cswap(run=Recorder(json.dumps(error))).list()
    with pytest.raises(CswapError, match="last line"):
        Cswap(run=Recorder("", returncode=2, stderr="first\nlast line\n")).list()
    with pytest.raises(CswapError):
        Cswap(run=Recorder("not json")).list()


def test_list_runs_list_json_and_switch_runs_switch_n():
    run = Recorder(json.dumps(OBJECT))
    swap = Cswap(binary="/x/cswap", run=run)
    swap.list()
    swap.switch(3)
    assert [argv for argv, _ in run.calls] == [["/x/cswap", "list", "--json"],
                                               ["/x/cswap", "switch", "3"]]


def test_a_failed_switch_raises_its_last_stderr_line():
    with pytest.raises(CswapError) as caught:
        Cswap(run=Recorder(returncode=1, stderr="Switching...\nNo account 9\n")).switch(9)
    assert str(caught.value) == "No account 9"


def test_every_cswap_call_times_out_at_30s():
    run = Recorder(json.dumps(OBJECT))
    swap = Cswap(run=run)
    swap.list()
    swap.switch(1)
    swap.version()
    assert [kw for _, kw in run.calls] == [
        {"capture_output": True, "text": True, "timeout": 30.0}] * 3
    timed_out = Cswap(run=Recorder(raises=subprocess.TimeoutExpired(["cswap"], 30.0)))
    for call in (timed_out.list, lambda: timed_out.switch(1)):
        with pytest.raises(CswapError) as caught:
            call()
        assert str(caught.value) == "cswap timed out after 30s"
    missing = Cswap(run=Recorder(raises=FileNotFoundError(2, "No such file")))
    with pytest.raises(CswapError, match="cswap not installed"):
        missing.list()


def test_version_reads_the_first_semver_or_none():
    assert Cswap(run=Recorder("cswap 0.29.0\n")).version() == "0.29.0"
    assert Cswap(run=Recorder("no version here\n")).version() is None
    assert Cswap(run=Recorder(raises=FileNotFoundError(2, "x"))).version() is None
    assert Cswap(run=Recorder(raises=subprocess.TimeoutExpired(["cswap"], 30.0))).version() is None


def test_heartbeat_accounts_is_none_when_cswap_fails_and_raises_when_missing(monkeypatch):
    monkeypatch.setattr(cswap_mod, "_process_cmdlines", list)
    with pytest.raises(cswap_mod.CswapMissing):
        heartbeat_accounts(Cswap(run=Recorder(raises=FileNotFoundError(2, "x"))))
    assert heartbeat_accounts(Cswap(run=Recorder("", returncode=1, stderr="bad"))) is None
    assert heartbeat_accounts(Cswap(run=Recorder(json.dumps(OBJECT))))["auto_running"] is False


def _settings(home, enabled):
    directory = home / ".claude-swap-backup"
    directory.mkdir(exist_ok=True)
    (directory / "menubar_settings.json").write_text(json.dumps({"auto_switch_enabled": enabled}))


def test_auto_running_counts_the_menubar_engine(monkeypatch, agent_env):
    procs = []
    monkeypatch.setattr(cswap_mod, "_process_cmdlines", lambda: procs)
    swap = Cswap(run=Recorder())
    menubar = ["/u/.local/share/uv/tools/claude-swap/bin/python", "-m", "claude_swap", "menubar"]

    procs[:] = [menubar]
    assert swap.auto_running() is False  # no settings file
    _settings(agent_env.home, True)
    assert swap.auto_running() is True
    _settings(agent_env.home, False)
    assert swap.auto_running() is False
    (agent_env.home / ".claude-swap-backup" / "menubar_settings.json").write_text("{not json")
    assert swap.auto_running() is False
    _settings(agent_env.home, True)
    procs[:] = [["/bin/zsh"], ["/usr/bin/python3", "/u/.local/bin/cswap", "list"]]
    assert swap.auto_running() is False  # enabled, but no menubar process

    for argv, expected in [
        (["/u/.local/bin/cswap", "auto"], True),
        (["cswap", "auto", "--once"], False),
        (["/usr/bin/python3", "-m", "claude_swap", "auto"], True),
        (["/opt/py/bin/Python", "-u", "/u/.local/bin/claude-swap", "auto"], True),
        (["/u/.local/bin/cswap", "list", "--json"], False),
        (["/usr/bin/vim", "auto"], False),
    ]:
        procs[:] = [argv]
        assert swap.auto_running() is expected, argv


def test_a_0_29_row_with_no_alias_key_gives_alias_none():
    row = {"number": 4, "email": "d@example.com", "active": True, "usage": None}
    accounts = Cswap(run=Recorder(json.dumps({"activeAccountNumber": 4, "accounts": [row]}))).list()
    assert accounts.items[0].alias is None and accounts.active == 4


def test_run_prefix_runs_one_account_with_the_shared_history():
    assert cswap_mod.run_prefix("/x/cswap", 2) == ["/x/cswap", "run", "2", "--share-history",
                                                   "--"]
    for bad in (0, -1, True, "2"):
        with pytest.raises(ValueError):
            cswap_mod.run_prefix("/x/cswap", bad)

