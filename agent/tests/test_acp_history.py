"""An ACP agent's history: a conversation's items through a one-shot `session/load`. Driven by the
`session-load` fixtures of tests/fixtures/acp: agy's and OpenCode's are recordings, Hermes's is
hand-written."""
import json

import pytest

from tests.acp_peer import path, records
from tests.fakes_acp import FakeAcp
from wm_agent import acp_history, chat_items, devrecord, oneshot
from wm_agent.adapters import acp_items
from wm_agent.adapters.acp_items import UpdateLog
from wm_agent.adapters.acp_profiles import PROFILES
from wm_agent.adapters.jsonrpc import JsonRpcError

FOLDER = "/home/user/proj"


def loaded_session(agent: str) -> str:
    """The session the fixture loads."""
    return next(b["params"]["sessionId"] for d, b in records(agent, "session-load")
                if d == "in" and b.get("method") == "session/load")


def without_list(agent: str) -> list[dict]:
    """The fixture without its `session/list` and the answer to it: the read loads by id."""
    header, found = devrecord.load(path(agent, "session-load"))
    listed = {json.loads(r["line"])["id"] for r in found if r.get("dir") == "in" and "line" in r
              and json.loads(r["line"]).get("method") == "session/list"}
    kept = [r for r in found if "line" not in r or json.loads(r["line"]).get("id") not in listed]
    return [{"header": header}, *kept]


def fixture_run(agent: str):
    """`oneshot.run` played from the fixture: its notifications go to `notified`, and the
    answers to `initialize` and `session/load` are the results."""
    found = records(agent, "session-load")
    calls = []

    def run(argv, **kwargs):
        calls.append({"argv": argv, **kwargs})
        answers = {}
        ids = {b["id"]: b["method"] for d, b in found if d == "in" and "method" in b}
        for direction, body in found:
            if direction != "out":
                continue
            if "method" in body:
                kwargs["notified"](body["method"], body.get("params"))
            elif ids.get(body["id"]) in ("initialize", "session/load"):
                answers[ids[body["id"]]] = body["result"]
        return [answers[method] for method, _ in kwargs["requests"]]

    run.calls = calls
    return run


@pytest.mark.parametrize("agent", ["agy", "opencode", "hermes"])
def test_load_replay_gives_items(agent, tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    fake = FakeAcp(tmp_path / "fake", without_list(agent), program=agent, cwd=str(folder))
    env = {"PATH": str(fake.directory), "OPENAI_API_KEY": "sk-1", "WM_SESSION_ID": "9"}
    session = loaded_session(agent)
    history = acp_history.read(PROFILES[agent], session, str(folder), env=env, cwd=tmp_path)
    assert fake.mismatches() == []
    methods = [json.loads(line).get("method") for line in fake.received()]
    assert methods == ["initialize", "session/load"]
    load = json.loads(fake.received()[1])["params"]
    assert load == {"sessionId": session, "cwd": str(folder), "mcpServers": []}
    assert history.reason is None and history.stream == "load"
    assert all(chat_items.check(u) is None for u in history.items)
    assert all(u["id"].startswith("load:") for u in history.items)
    # one whole update per item, the position counting every update
    assert all(u["op"] == "completed" for u in history.items)
    assert len({u["id"] for u in history.items}) == len(history.items) <= history.turns
    started = [u["kind"] for u in history.items if "kind" in u]
    if agent == "agy":
        # a prompt and its two declined edits; the title and the context size come after the
        # answer, which the read waits for
        assert started == ["user", "tool", "tool"]
        assert {u["status"] for u in history.items if u.get("kind") == "tool"} == {"error"}
        assert history.facts["title"] == "Create Notes.txt File"
        assert history.facts["context_tokens"] == 24869
    elif agent == "opencode":
        # a session with no turn: no items, and its model from the load's answer
        assert started == []
        assert history.facts["model"] == "opencode/deepseek-v4.1-flash-free"
    else:
        assert started == ["user", "thinking", "message", "tool", "todo"]
        assert history.facts["context_tokens"] == 900
    assert fake.started_with() == ["acp"]


def test_read_again_gives_the_same_ids_and_after_skips():
    first = acp_history.read(PROFILES["hermes"], loaded_session("hermes"), FOLDER, env={},
                             cwd=FOLDER, run=fixture_run("hermes"))
    same = acp_history.read(PROFILES["hermes"], loaded_session("hermes"), FOLDER, env={},
                            cwd=FOLDER, run=fixture_run("hermes"))
    assert same.items == first.items
    again = acp_history.read(PROFILES["hermes"], loaded_session("hermes"), FOLDER, after=4,
                             env={}, cwd=FOLDER, run=fixture_run("hermes"))
    # the items an update after the first 4 touched, whole
    whole = {u["id"]: u for u in first.items}
    assert again.items and len(again.items) < len(first.items)
    assert all(whole[u["id"]] == u for u in again.items) and again.turns == first.turns


def test_load_runs_initialize_then_load_and_lingers():
    run = fixture_run("agy")
    env = {"PATH": "/bin", "OPENAI_API_KEY": "sk-1", "ANTHROPIC_API_KEY": "sk-2",
           "CODEX_HOME": "/c", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s"}
    acp_history.read(PROFILES["agy"], loaded_session("agy"), FOLDER, env=env, cwd=FOLDER,
                     run=run)
    (call,) = run.calls
    assert call["argv"] == ["agy", "acp"] and call["with_version"] is True
    assert [m for m, _ in call["requests"]] == ["initialize", "session/load"]
    assert call["linger"] == acp_history.LINGER_SECONDS and call["handshake"] == []
    # nothing of the agent's comes from the session's or the other agents' keys
    assert call["env"] == {"PATH": "/bin", "WM_BRIDGED": "1", **PROFILES["agy"].set_env}


def test_no_load_capability_gives_empty():
    def run(argv, **kwargs):
        return [{"protocolVersion": 1, "agentCapabilities": {}},
                JsonRpcError(3, -32601, "Method not found")]

    history = acp_history.read(PROFILES["hermes"], "s-1", FOLDER, env={}, cwd=FOLDER, run=run)
    assert history.reason == acp_history.NO_LOAD and history.items == []
    assert chat_items.check(acp_history.NO_HISTORY) is None
    assert acp_history.NO_HISTORY["text"] == "This agent keeps no history Mooring can read"


@pytest.mark.parametrize("answers", [
    [oneshot.TIMED_OUT, oneshot.TIMED_OUT],
    [{"protocolVersion": 1, "agentCapabilities": {"loadSession": True}},
     JsonRpcError(3, -32001, "timeout")]])
def test_one_shot_failure_gives_empty_with_reason(answers):
    history = acp_history.read(PROFILES["agy"], "s-1", FOLDER, env={}, cwd=FOLDER,
                               run=lambda argv, **kw: answers)
    assert history.items == [] and history.reason == "error -32001"


@pytest.mark.parametrize(("sid", "folder", "reason"), [
    ("-rf", FOLDER, "bad_session_id"), ("s 1", FOLDER, "bad_session_id"),
    ("s-1", "relative/path", "bad_folder")])
def test_bad_id_or_folder_runs_nothing(sid, folder, reason):
    history = acp_history.read(PROFILES["agy"], sid, folder, env={}, cwd=FOLDER,
                               run=lambda *a, **kw: pytest.fail("nothing runs"))
    assert history.reason == reason


def test_since_of():
    assert acp_history.since_of({"updates:ab12": 4}) == ("ab12", 4)
    assert acp_history.since_of({"turns": 2}) == (None, 0)
    assert acp_history.since_of({}) == (None, 0)


def merged(store: dict[str, dict], updates: list[dict]) -> dict[str, dict]:
    """The browser's merge (panel/web/src/chat/items.ts `ItemStore.apply`): a delta appends to
    its item's text, any other update sets the fields it names."""
    for update in updates:
        if update["op"] == "delta":
            if update["id"] in store:
                store[update["id"]]["text"] += update["text"]
        else:
            store.setdefault(update["id"], {}).update(
                {k: v for k, v in update.items() if k != "op"})
    return store


def chunk(text: str) -> dict:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def test_a_resume_mid_message_never_shows_a_text_twice():
    items = acp_items.AcpItems("tok:")
    items.prompt("go")
    items.feed(chunk("Hel"))
    # a viewer attaches mid-message: the read, then the live updates
    viewer = merged({}, items.log.since(0))
    at = items.log.count
    viewer = merged(viewer, items.feed(chunk("lo ")) + items.feed(chunk("world")))
    assert viewer["tok:i2"]["text"] == "Hello world"
    # its socket reconnects: it resumes from the `since` it got, holding what it took live
    items.feed(chunk("!"))
    viewer = merged(viewer, items.log.since(at))
    assert viewer["tok:i2"]["text"] == "Hello world!"
    # the same resume again changes nothing, and a fresh viewer sees the same
    assert merged(viewer, items.log.since(at))["tok:i2"]["text"] == "Hello world!"
    assert merged({}, items.log.since(0)) == viewer
    # one update per item touched after the position: the message alone
    assert [u["id"] for u in items.log.since(at)] == ["tok:i2"]


def test_the_log_forgets_its_positions_past_its_limit(monkeypatch):
    """Each read gives the items whole; past the limit, a read from before it gets them all."""
    monkeypatch.setattr(acp_items, "LOG_MAX_UPDATES", 4)
    log = UpdateLog()
    updates = [
        {"op": "started", "id": "m", "kind": "message", "text": "he", "status": "running"},
        {"op": "delta", "id": "m", "text": "llo"},
        {"op": "started", "id": "t", "kind": "tool", "name": "edit", "status": "running"},
        {"op": "completed", "id": "t", "request_id": "r/1"},
        {"op": "completed", "id": "t", "request_id": None, "status": "done"},
        {"op": "completed", "id": "m", "status": "done"},
        {"op": "delta", "id": "m", "text": "!"}]
    for update in updates:
        log.add([update])
    assert log.count == 7
    message = {"op": "completed", "id": "m", "kind": "message", "text": "hello!",
               "status": "done"}
    tool = {"op": "completed", "id": "t", "kind": "tool", "name": "edit", "status": "done",
            "request_id": None}
    # past the limit, the items touched after the position, whole
    assert log.since(6) == [message] and log.since(7) == []
    # from before it, every item, in the order first seen
    assert log.since(0) == [message, tool] and log.since(2) == [message, tool]
    # a read is a copy: the log goes on unchanged
    log.since(0)[0]["text"] = "x"
    assert log.since(6) == [message]
