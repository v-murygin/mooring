"""Codex's items as chat items, fed from the fixtures beside the pinned schema."""
import pytest

from tests.codex_peer import records
from tests.fakes_codex import FIXTURES
from wm_agent import chat_items
from wm_agent.adapters.codex_items import DIFF_MAX, OUTPUT_MAX, CodexItems
from wm_agent.adapters.jsonrpc import Notification

NAMES = sorted(p.stem for p in FIXTURES.glob("*.jsonl"))
TURNS = [n for n in NAMES if n.startswith("turn-")]


def _notifications(name: str) -> list[Notification]:
    return [Notification(b["method"], b.get("params")) for d, b in records(name)
            if d == "out" and "method" in b and "id" not in b]


def _feed(name: str) -> list[dict]:
    items = CodexItems()
    return [u for n in _notifications(name) for u in items.feed(n)]


def _read_thread(name: str) -> dict:
    """The thread a fixture's `thread/read` answer holds."""
    found = records(name)
    (read_id,) = [b["id"] for d, b in found if d == "in" and b.get("method") == "thread/read"]
    return next(b for d, b in found if d == "out" and b.get("id") == read_id)["result"]["thread"]


def _store(updates: list[dict]) -> dict[str, dict]:
    """The items the updates leave, merged as the browser merges them."""
    store: dict[str, dict] = {}
    for u in updates:
        fields = {k: v for k, v in u.items() if k not in ("op", "id")}
        if u["op"] == "delta":
            store[u["id"]]["text"] = store[u["id"]].get("text", "") + u["text"]
        else:
            store.setdefault(u["id"], {}).update(fields)
    return store


@pytest.mark.parametrize("name", NAMES)
def test_every_fixture_item_checks(name):
    updates = _feed(name)
    if any(d == "in" and b.get("method") == "thread/read" for d, b in records(name)):
        updates += CodexItems().thread(_read_thread(name))
    for update in updates:
        chat_items.check(update)
    if name.startswith("turn-") or name == "thread-read":
        assert updates


@pytest.mark.parametrize("name", TURNS)
def test_live_and_read_ids_match(name):
    """A turn's items read back as `thread/read` gives them (the completed items, in order)
    make the same items, with the same ids, as the live notifications did."""
    turns: dict[str, list[dict]] = {}
    for n in _notifications(name):
        if n.method == "item/completed":
            turns.setdefault(n.params["turnId"], []).append(n.params["item"])
    thread = {"id": "t", "turns": [{"id": t, "items": i, "status": "completed"}
                                   for t, i in turns.items()]}
    live = _store(_feed(name))
    read = _store(CodexItems().thread(thread))
    assert set(read) <= set(live) and read
    for item_id, item in read.items():
        shown = {k: v for k, v in live[item_id].items()
                 if k not in ("started_at", "ended_at", "request_id")}
        assert item == shown, item_id


def test_thread_read_items():
    thread = _read_thread("thread-read")
    store = _store(CodexItems().thread(thread))
    turn = thread["turns"][0]
    user = turn["items"][0]
    assert store[user["id"]]["kind"] == "user"
    assert store[user["id"]]["text"] == user["content"][0]["text"]
    assert all(store[i["id"]]["turn"] == user["id"] for i in turn["items"])


def test_command_and_file_change_details():
    store = _store(_feed("turn-command-approvals"))
    command = next(b["params"]["item"] for d, b in records("turn-command-approvals")
                   if b.get("method") == "item/completed"
                   and b["params"]["item"]["type"] == "commandExecution")
    tool = store[command["id"]]
    assert tool["kind"] == "tool" and tool["tool_kind"] == "command"
    assert tool["detail"] == {"command": command["command"]}
    assert tool["status"] == "done"
    # Codex gives no aggregated output for a command that printed nothing: no output then
    expected = None if command["aggregatedOutput"] is None else {
        "text": command["aggregatedOutput"], "truncated": False, "is_error": False}
    assert tool["output"] == expected
    declined = [u for u in store.values() if u.get("status") == "cancelled"]
    assert declined and declined[0]["tool_kind"] == "command"

    store = _store(_feed("turn-file-change"))
    change = next(b["params"]["item"] for d, b in records("turn-file-change")
                  if b.get("method") == "item/completed"
                  and b["params"]["item"]["type"] == "fileChange")
    tool = store[change["id"]]
    (recorded,) = change["changes"]
    assert tool["tool_kind"] == "edit" and tool["detail"]["path"] == recorded["path"]
    body = recorded["diff"].splitlines()
    assert tool["detail"]["diff"].splitlines()[1:] == [f"+{line}" for line in body]
    assert tool["detail"]["diff"].startswith(f"@@ -0,0 +1,{len(body)} @@")


def test_update_and_multi_file_diffs():
    item = {"type": "fileChange", "id": "p", "status": "completed", "changes": [
        {"path": "/a", "kind": {"type": "update", "move_path": None},
         "diff": "@@ -1 +1 @@\n-x\n+y\n"},
        {"path": "/b", "kind": {"type": "delete"}, "diff": "gone\n"}]}
    (update,) = CodexItems().feed(Notification("item/completed", {"turnId": "t", "item": item}))
    assert update["detail"]["path"] == "/a, /b"
    assert update["detail"]["diff"] == ("--- a//a\n+++ b//a\n@@ -1 +1 @@\n-x\n+y\n"
                                        "--- a//b\n+++ b//b\n@@ -1,1 +0,0 @@\n-gone\n")


def test_deltas_append():
    updates = _feed("turn-command-approvals")
    deltas = [n.params for n in _notifications("turn-command-approvals")
              if n.method == "item/agentMessage/delta"]
    assert deltas
    for delta in deltas:
        assert {"op": "delta", "id": delta["itemId"], "text": delta["delta"]} in updates
    store = _store(updates)
    final = next(n.params["item"] for n in _notifications("turn-command-approvals")
                 if n.method == "item/completed" and n.params["item"]["type"] == "agentMessage")
    assert store[final["id"]]["text"] == final["text"]
    assert store[final["id"]]["kind"] == "message" and store[final["id"]]["status"] == "done"


def test_reasoning_streams_one_source():
    items = CodexItems()
    start = {"turnId": "t", "item": {"type": "reasoning", "id": "r", "summary": [],
                                     "content": []}}
    assert items.feed(Notification("item/started", start))[0]["kind"] == "thinking"
    summary = items.feed(Notification("item/reasoning/summaryTextDelta",
                                      {"itemId": "r", "delta": "plan", "summaryIndex": 0}))
    raw = items.feed(Notification("item/reasoning/textDelta",
                                  {"itemId": "r", "delta": "raw", "contentIndex": 0}))
    assert summary == [{"op": "delta", "id": "r", "text": "plan"}] and raw == []


def test_long_output_cut():
    items = CodexItems()
    item = {"type": "commandExecution", "id": "c", "command": "yes", "cwd": "/",
            "status": "completed", "commandActions": [], "aggregatedOutput": "y" * 100_000,
            "exitCode": 0}
    (update,) = items.feed(Notification("item/completed", {"turnId": "t", "item": item}))
    chat_items.check(update)
    assert len(update["output"]["text"]) == OUTPUT_MAX and update["output"]["truncated"]

    change = {"type": "fileChange", "id": "p", "status": "completed",
              "changes": [{"path": "/x", "kind": {"type": "add"}, "diff": "z\n" * 50_000}]}
    (update,) = items.feed(Notification("item/completed", {"turnId": "t", "item": change}))
    assert len(update["detail"]["diff"]) == DIFF_MAX and update["truncated"] is True

    items.feed(Notification("item/started", {"turnId": "t", "item": {
        "type": "agentMessage", "id": "m", "text": ""}}))
    big = "w" * (chat_items.TEXT_MAX_CHARS - 10)
    first = items.feed(Notification("item/agentMessage/delta", {"itemId": "m", "delta": big}))
    second = items.feed(Notification("item/agentMessage/delta",
                                     {"itemId": "m", "delta": "x" * 20}))
    third = items.feed(Notification("item/agentMessage/delta", {"itemId": "m", "delta": "more"}))
    assert first == [{"op": "delta", "id": "m", "text": big}]
    assert second == [{"op": "delta", "id": "m", "text": "x" * 10},
                      {"op": "completed", "id": "m", "truncated": True}]
    assert third == []


def test_plan_updates_are_a_todo_list():
    (update,) = CodexItems().feed(Notification("turn/plan/updated", {
        "threadId": "x", "turnId": "t", "plan": [
            {"step": "Read", "status": "completed"}, {"step": "Write", "status": "inProgress"}]}))
    chat_items.check(update)
    assert update["id"] == "plan:t" and [t["status"] for t in update["todos"]] == [
        "completed", "in_progress"]


def test_request_marks_and_facts():
    items = CodexItems()
    assert items.request("c", "t/c/1") == [{"op": "completed", "id": "c", "request_id": "t/c/1"}]
    assert items.cancel_requests() == [{"op": "completed", "id": "c", "request_id": None}]
    assert items.cancel_requests() == []
    items.feed(Notification("thread/name/updated", {"threadId": "x", "threadName": "Fix it"}))
    items.set_model("gpt-5.5")
    assert items.take_facts() == {"title": "Fix it", "model": "gpt-5.5"}
    assert items.take_facts() is None


def test_a_running_turn_reads_its_running_items_as_started():
    thread = {"id": "t", "turns": [{"id": "turn-1", "status": "inProgress", "items": [
        {"type": "userMessage", "id": "u1", "content": [{"type": "text", "text": "go"}]},
        {"type": "commandExecution", "id": "cmd-1", "command": "ls", "cwd": "/w",
         "status": "completed", "exitCode": 0, "aggregatedOutput": ""},
        {"type": "commandExecution", "id": "cmd-2", "command": "sleep 60", "cwd": "/w",
         "status": "inProgress"}]}]}
    items = CodexItems()
    ops = {u["id"]: (u["op"], u["status"]) for u in items.thread(thread)}
    assert ops == {"u1": ("completed", "done"), "cmd-1": ("completed", "done"),
                   "cmd-2": ("started", "running")}
    assert items.end_tools("cancelled") == [{"op": "completed", "id": "cmd-2",
                                             "status": "cancelled"}]
    # an ended turn's items are completed, whatever they say
    thread["turns"][0]["status"] = "interrupted"
    assert {u["op"] for u in CodexItems().thread(thread)} == {"completed"}
