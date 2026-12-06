"""Codex's history: a thread's items through a one-shot app-server, and each home's threads for
the machine's history list. Driven by the fixtures of tests/fixtures/codex."""
import json
from datetime import UTC, datetime

from tests.fakes_codex import FIXTURES, FakeCodex
from wm_agent import chat_items, codex_history, devrecord, oneshot

THREAD_ID = "00000000-0000-4000-8000-000000000001"


def _result(name: str) -> dict:
    """The answer the recording gives its one request (id 2)."""
    _, records = devrecord.load(FIXTURES / name)
    for record in records:
        if record.get("dir") == "out":
            body = json.loads(record["line"])
            if body.get("id") == 2:
                return body["result"]
    raise AssertionError(name)


THREADS = _result("thread-list.jsonl")
READ = _result("thread-read.jsonl")
LISTED = THREADS["data"]


def _item_ids(turns: list[dict]) -> list[str]:
    return [item["id"] for turn in turns for item in turn["items"]]


class FakeRun:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append({"argv": argv, **kwargs})
        return self.answers.pop(0)


def test_read_gives_items(tmp_path):
    fake = FakeCodex(tmp_path / "fake", FIXTURES / "thread-read.jsonl")
    env = {"PATH": str(fake.directory), "OPENAI_API_KEY": "sk-1", "CODEX_API_KEY": "sk-2"}
    history = codex_history.read(tmp_path / "home", THREAD_ID, env=env, cwd=tmp_path)
    assert fake.mismatches() == []
    turns = READ["thread"]["turns"]
    assert history.reason is None and history.turns == len(turns) > 1
    assert all(chat_items.check(u) is None for u in history.items)
    assert [u["id"] for u in history.items] == _item_ids(turns)
    # the ids the live converter gives: the same items, completed
    assert {u["op"] for u in history.items} == {"completed"}


def test_read_after_turns_sends_only_later_turns(tmp_path):
    run = FakeRun([[READ]])
    history = codex_history.read(tmp_path / "home", THREAD_ID, after=1, env={"PATH": "/bin"},
                                 cwd=tmp_path, run=run)
    turns = READ["thread"]["turns"]
    assert [u["id"] for u in history.items] == _item_ids(turns[1:])
    assert history.turns == len(turns)
    (call,) = run.calls
    assert call["handshake"][0][1]["capabilities"] == {"experimentalApi": True}
    assert call["argv"] == ["codex", "app-server"]
    assert call["env"]["CODEX_HOME"] == str(tmp_path / "home")
    assert call["requests"] == [("thread/read", {"threadId": THREAD_ID, "includeTurns": True})]


def test_a_running_turn_is_not_counted_in_since(tmp_path):
    thread = json.loads(json.dumps(READ))
    thread["thread"]["turns"][1]["status"] = "inProgress"
    history = codex_history.read(tmp_path, THREAD_ID, env={}, cwd=tmp_path,
                                 run=FakeRun([[thread]]))
    assert history.turns == 1


def test_one_shot_failure_gives_empty_with_reason(tmp_path, caplog):
    for answer, reason in ((oneshot.TIMED_OUT, "error -32001"), ({"thread": None}, "no thread")):
        history = codex_history.read(tmp_path, THREAD_ID, env={}, cwd=tmp_path,
                                     run=FakeRun([[answer]]))
        assert history.items == [] and history.turns is None and history.reason == reason


def test_threads_per_home_with_account(tmp_path):
    run = FakeRun([[THREADS], [oneshot.EXITED], [THREADS]])
    homes = (tmp_path / "home-1", tmp_path / "home-2", tmp_path / "home-3")
    rows = codex_history.Threads(homes, env={"PATH": "/bin", "OPENAI_API_KEY": "sk"},
                                 cwd=tmp_path, run=run)()
    assert [(r["account"], r["agent_session_id"]) for r in rows] == [
        (account, t["id"]) for account in (1, 3) for t in LISTED]
    newest = LISTED[0]
    # an unnamed thread is titled by its preview
    assert newest["name"] is None
    assert rows[0] == {"agent": "codex", "agent_session_id": newest["id"], "cwd": newest["cwd"],
                       "title": newest["preview"].strip()[:codex_history.TITLE_MAX],
                       "last_at": datetime.fromtimestamp(newest["updatedAt"], UTC).isoformat(),
                       "account": 1}
    assert [c["env"]["CODEX_HOME"] for c in run.calls] == [str(h) for h in homes]
    for call in run.calls:
        assert "OPENAI_API_KEY" not in call["env"]
        assert call["requests"] == [("thread/list", {"limit": 50, "sortKey": "updated_at"})]


def test_threads_cached(tmp_path):
    clock = [100.0]
    run = FakeRun([[THREADS], [oneshot.TIMED_OUT], [THREADS], [THREADS]])
    threads = codex_history.Threads((tmp_path / "a", tmp_path / "b"), env={}, cwd=tmp_path,
                                    run=run, now=lambda: clock[0])
    assert len(threads()) == len(LISTED)        # home b did not answer
    clock[0] += 30
    assert len(threads()) == 2 * len(LISTED)    # a from the cache, b asked again
    assert len(run.calls) == 3
    clock[0] = 100.0 + codex_history.THREADS_CACHE_SECONDS + 20
    assert len(threads()) == 2 * len(LISTED)
    assert len(run.calls) == 4              # a's cache ran out; b's still holds


def test_a_thread_without_a_folder_or_id_is_left_out(tmp_path):
    listed = {"data": [{"id": "t1", "cwd": None}, {"cwd": "/w"}, "junk",
                       {"id": "t2", "cwd": "/w", "name": "Named", "preview": "p",
                        "updatedAt": None}]}
    (row,) = codex_history.Threads((tmp_path,), env={}, cwd=tmp_path,
                                   run=FakeRun([[listed]]))()
    assert row["agent_session_id"] == "t2" and row["title"] == "Named" and row["last_at"] is None


def test_a_home_that_did_not_answer_is_left_out_for_a_while(tmp_path):
    clock = [100.0]
    run = FakeRun([[oneshot.TIMED_OUT], [THREADS]])
    threads = codex_history.Threads((tmp_path / "a",), env={}, cwd=tmp_path, run=run,
                                    now=lambda: clock[0])
    assert threads() == []
    clock[0] += codex_history.THREADS_FAILED_SECONDS - 1
    assert threads() == [] and len(run.calls) == 1
    clock[0] += 2
    assert len(threads()) == len(LISTED) and len(run.calls) == 2


def test_each_home_gets_its_share_of_the_budget(tmp_path):
    clock = [0.0]
    timeouts = []

    def run(argv, timeout, **kwargs):
        timeouts.append(timeout)
        clock[0] += timeout                     # every home hangs to its timeout
        return [oneshot.TIMED_OUT]

    homes = tuple(tmp_path / name for name in "abcd")
    codex_history.Threads(homes, env={}, cwd=tmp_path, run=run, now=lambda: clock[0])()
    budget = codex_history.THREADS_BUDGET_SECONDS
    assert len(timeouts) == 4
    assert all(abs(t - budget / 4) < 1e-9 for t in timeouts)


def test_a_thread_name_is_cut_to_the_title_limit(tmp_path):
    listed = {"data": [{"id": "t1", "cwd": "/w", "name": "n" * 500}]}
    (row,) = codex_history.Threads((tmp_path,), env={}, cwd=tmp_path,
                                   run=FakeRun([[listed]]))()
    assert row["title"] == "n" * codex_history.TITLE_MAX


def test_since_past_the_threads_turns_reads_it_whole(tmp_path):
    whole = codex_history.read(tmp_path, THREAD_ID, env={}, cwd=tmp_path,
                               run=FakeRun([[READ]]))
    past = codex_history.read(tmp_path, THREAD_ID, after=5, env={}, cwd=tmp_path,
                              run=FakeRun([[READ]]))
    assert [u["id"] for u in past.items] == [u["id"] for u in whole.items] and past.turns == 2
