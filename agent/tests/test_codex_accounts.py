"""Codex accounts: one per `CODEX_HOME`, read through a one-shot app-server in each home."""
import json

from tests.fakes_codex import FIXTURES, FakeCodex
from wm_agent import codex_accounts, devrecord
from wm_agent.adapters.jsonrpc import JsonRpcError


def _result(name: str) -> dict:
    """The answer the recording gives its one request (id 2)."""
    _, records = devrecord.load(FIXTURES / name)
    for record in records:
        if record.get("dir") == "out":
            body = json.loads(record["line"])
            if body.get("id") == 2:
                return body["result"]
    raise AssertionError(name)


ACCOUNT = _result("account-read.jsonl")
LIMITS = _result("rate-limits-read.jsonl")


def _both_requests() -> list[dict]:
    """The account read's recording with the rate limit read's request and answer after it."""
    header, account = devrecord.load(FIXTURES / "account-read.jsonl")
    _, limits = devrecord.load(FIXTURES / "rate-limits-read.jsonl")
    cut = next(i for i, r in enumerate(account) if r.get("eof"))
    asked = [r for r in limits if "account/rateLimits/read" in r.get("line", "")
             or r.get("line", "").startswith('{"id":2,"result"')]
    assert len(asked) == 2
    return [{"header": header}, *account[:cut], *asked, *account[cut:]]


class FakeRun:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append({"argv": argv, **kwargs})
        return self.answers.pop(0)


def test_each_home_is_one_account(tmp_path):
    fake = FakeCodex(tmp_path / "fake", _both_requests())
    homes = (tmp_path / "home-1", tmp_path / "home-2")
    env = {"PATH": str(fake.directory), "OPENAI_API_KEY": "sk-1", "CODEX_API_KEY": "sk-2",
           "ANTHROPIC_API_KEY": "sk-3", "CLAUDECODE": "1"}
    progress = []
    accounts, complete = codex_accounts.read(homes, env=env, cwd=tmp_path,
                                             on_progress=lambda: progress.append(1))
    assert fake.mismatches() == []
    assert progress == [1, 1] and complete
    usage = {"fiveHour": {"pct": 100, "resetsAt": "2026-12-06T00:49:25Z"},
             "sevenDay": {"pct": 32, "resetsAt": "2026-12-10T14:30:24Z"}}
    assert accounts == [
        {"agent": "codex", "id": 1, "label": "user-1@redacted", "active": True,
         "signed_in": True, "usage": usage},
        {"agent": "codex", "id": 2, "label": "user-1@redacted", "active": False,
         "signed_in": True, "usage": usage}]


def test_each_home_runs_in_its_own_codex_home_without_keys(tmp_path):
    run = FakeRun([[ACCOUNT, LIMITS], [ACCOUNT, LIMITS]])
    homes = (tmp_path / "home-1", tmp_path / "home-2")
    env = {"PATH": "/bin", "OPENAI_API_KEY": "sk-1", "CODEX_API_KEY": "sk-2",
           "ANTHROPIC_API_KEY": "sk-3", "CLAUDECODE": "1", "CODEX_HOME": "/elsewhere"}
    codex_accounts.read(homes, env=env, cwd=tmp_path, run=run)
    assert [call["env"]["CODEX_HOME"] for call in run.calls] == [str(h) for h in homes]
    for call in run.calls:
        assert call["argv"] == ["codex", "app-server"]
        assert call["env"]["WM_BRIDGED"] == "1" and call["env"]["PATH"] == "/bin"
        assert not {"OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY",
                    "CLAUDECODE"} & set(call["env"])
        assert [method for method, _ in call["requests"]] == ["account/read",
                                                              "account/rateLimits/read"]


def test_signed_out_home(tmp_path):
    failed = JsonRpcError(2, -32600, "not signed in")
    run = FakeRun([[{"account": None, "requiresOpenaiAuth": True}, failed],
                   [{"account": None, "requiresOpenaiAuth": True}, failed]])
    accounts, complete = codex_accounts.read((tmp_path / "a", tmp_path / "b"), env={},
                                             cwd=tmp_path, run=run)
    assert complete
    assert accounts == [
        {"agent": "codex", "id": 1, "label": "Codex 1", "active": True, "signed_in": False,
         "usage": None},
        {"agent": "codex", "id": 2, "label": "Codex 2", "active": False, "signed_in": False,
         "usage": None}]


def test_label_falls_back(tmp_path):
    api_key = {"account": {"type": "apiKey"}, "requiresOpenaiAuth": True}
    run = FakeRun([[api_key, JsonRpcError(2, -32600, "no limits")]])
    (account,), _ = codex_accounts.read((tmp_path / "a",), env={}, cwd=tmp_path, run=run)
    assert account["label"] == "Codex 1" and account["signed_in"] is True
    assert account["usage"] is None


def test_no_email_beyond_the_label(tmp_path):
    run = FakeRun([[ACCOUNT, LIMITS]])
    (account,), _ = codex_accounts.read((tmp_path / "a",), env={}, cwd=tmp_path, run=run)
    assert set(account) == {"agent", "id", "label", "active", "signed_in", "usage"}
    text = json.dumps({key: value for key, value in account.items() if key != "label"})
    assert "@" not in text and "plus" not in text and "chatgpt" not in text


def test_the_reader_keeps_the_last_read(tmp_path):
    run = FakeRun([[ACCOUNT, LIMITS]])
    reader = codex_accounts.CodexAccounts((tmp_path / "a",), env={}, cwd=tmp_path, run=run)
    assert reader.current() is None
    reader.read_once()
    assert [account["label"] for account in reader.current()] == ["user-1@redacted"]


def test_a_long_email_is_cut_to_the_label_limit(tmp_path):
    long = {"account": {"type": "chatgpt", "email": "x" * 300 + "@example.com"}}
    run = FakeRun([[long, LIMITS]])
    (account,), _ = codex_accounts.read((tmp_path / "a",), env={}, cwd=tmp_path, run=run)
    assert account["label"] == "x" * 200


def test_a_mac_without_codex_has_no_codex_accounts(tmp_path):
    # no `codex` on PATH: the one-shot cannot start the child
    env = {"PATH": str(tmp_path / "empty")}
    homes = (tmp_path / "home-1", tmp_path / "home-2")
    assert codex_accounts.read(homes, env=env, cwd=tmp_path) == ([], True)
    reader = codex_accounts.CodexAccounts(homes, env=env, cwd=tmp_path)
    assert reader.read_once() is True and reader.current() == []


def test_a_read_that_did_not_finish_keeps_the_homes_last_entry(tmp_path):
    timed_out, exited = codex_accounts.oneshot.TIMED_OUT, codex_accounts.oneshot.EXITED
    homes = (tmp_path / "a", tmp_path / "b")
    signed_out = {"account": None, "requiresOpenaiAuth": True}
    run = FakeRun([[ACCOUNT, LIMITS], [ACCOUNT, LIMITS],       # the first read
                   [timed_out, timed_out], [exited, exited],   # the second: both homes failed
                   [signed_out, JsonRpcError(2, -32600, "x")], # the third: home 1 answered
                   [ACCOUNT, timed_out]])                      # home 2 read its account only
    reader = codex_accounts.CodexAccounts(homes, env={}, cwd=tmp_path, run=run)
    assert reader.read_once() is True
    good = reader.current()
    assert [a["signed_in"] for a in good] == [True, True]
    assert reader.read_once() is False and reader.current() == good
    assert reader.read_once() is False
    first, second = reader.current()
    assert first["signed_in"] is False and first["usage"] is None   # answered: signed out
    assert second == good[1]                                         # a half read keeps all


def test_a_first_read_that_did_not_finish_publishes_nothing(tmp_path):
    timed_out = codex_accounts.oneshot.TIMED_OUT
    run = FakeRun([[timed_out, timed_out], [ACCOUNT, LIMITS]])
    reader = codex_accounts.CodexAccounts((tmp_path / "a", tmp_path / "b"), env={}, cwd=tmp_path,
                                          run=run)
    assert reader.read_once() is False
    assert reader.current() is None
