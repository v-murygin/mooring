"""ACP `session/update` notifications as chat items, from every ACP fixture."""
import pytest

from tests.acp_peer import VERSIONS, records
from tests.fakes_acp import FIXTURES
from wm_agent import chat_items
from wm_agent.adapters.acp_items import HANDLED_UPDATES, IGNORED_UPDATES, AcpItems

FILES = sorted(p for agent in VERSIONS for p in (FIXTURES / agent).glob("*/*.jsonl"))


def _updates(agent: str, name: str) -> list[dict]:
    return [b["params"]["update"] for d, b in records(agent, name)
            if d == "out" and b.get("method") == "session/update"]


def _fed(updates: list[dict]) -> tuple[AcpItems, list[dict]]:
    items = AcpItems()
    made = []
    for update in updates:
        made += items.feed(update)
    return items, made


def _chunk(kind: str, text: str, **extra) -> dict:
    return {"sessionUpdate": kind, "content": {"type": "text", "text": text}, **extra}


@pytest.mark.parametrize("path", FILES, ids=[f"{p.parent.parent.name}-{p.stem}" for p in FILES])
def test_every_fixture_update_checks(path):
    updates = _updates(path.parent.parent.name, path.stem)
    assert {u["sessionUpdate"] for u in updates} <= set(HANDLED_UPDATES) | set(IGNORED_UPDATES)
    items, made = _fed(updates)
    made += items.end_turn("cancelled")
    for update in made:
        chat_items.check(update)
    ids = [u["id"] for u in made if u["op"] == "started"]
    assert len(ids) == len(set(ids))


def test_chunks_append():
    items, made = _fed([
        _chunk("user_message_chunk", "Say "), _chunk("user_message_chunk", "ready."),
        _chunk("agent_thought_chunk", "Short."),
        _chunk("agent_message_chunk", "Rea"), _chunk("agent_message_chunk", "dy."),
        _chunk("agent_message_chunk", "Other", messageId="m2")])
    assert made == [
        {"op": "started", "id": "i1", "kind": "user", "text": "Say ", "truncated": False,
         "status": "running", "turn": "i1", "images": []},
        {"op": "delta", "id": "i1", "text": "ready."},
        {"op": "completed", "id": "i1", "status": "done"},
        {"op": "started", "id": "i2", "kind": "thinking", "text": "Short.", "truncated": False,
         "status": "running", "turn": "i1"},
        {"op": "completed", "id": "i2", "status": "done"},
        {"op": "started", "id": "i3", "kind": "message", "text": "Rea", "truncated": False,
         "status": "running", "turn": "i1"},
        {"op": "delta", "id": "i3", "text": "dy."},
        {"op": "completed", "id": "i3", "status": "done"},
        {"op": "started", "id": "i4", "kind": "message", "text": "Other", "truncated": False,
         "status": "running", "turn": "i1"}]
    assert items.end_turn(None) == [{"op": "completed", "id": "i4", "status": "done"}]
    # a text at the limit stops and is marked truncated
    items = AcpItems()
    items.feed(_chunk("agent_message_chunk", "x" * chat_items.TEXT_MAX_CHARS))
    assert items.feed(_chunk("agent_message_chunk", "more")) == [
        {"op": "completed", "id": "i1", "truncated": True}]
    assert items.feed(_chunk("agent_message_chunk", "more")) == []


def test_tool_call_and_update_one_item():
    updates = _updates("hermes", "turn-shell")
    items, made = _fed(updates)
    tool = [u for u in made if u["id"] == "i1"]
    assert tool[0] == {"op": "started", "id": "i1", "kind": "tool", "name": "execute",
                       "tool_kind": "command", "title": "ls", "turn": None,
                       "input": {"command": "ls"}, "detail": {"command": "ls"},
                       "status": "running"}
    assert tool[-1] == {"op": "completed", "id": "i1", "kind": "tool", "status": "done",
                        "output": {"text": "README.md\n", "truncated": False,
                                   "is_error": False}}
    assert len({u["id"] for u in made if u.get("kind") == "tool"}) == 1
    # a failed call is an error with its text; a later turn's call of the same id is new
    items, made = _fed(_updates("hermes", "turn-edit-denied"))
    edit = [u for u in made if u["id"] == items._tools["tc-edit"]][-1]
    assert edit["status"] == "error"
    assert edit["output"] == {"text": "The change was declined.", "truncated": False,
                              "is_error": True}
    items.prompt("again")
    again = items.feed({"sessionUpdate": "tool_call", "toolCallId": "tc-edit", "kind": "edit"})
    assert again[0]["id"] != edit["id"]
    assert items.end_turn("cancelled")[-1] == {"op": "completed", "id": again[0]["id"],
                                               "status": "cancelled"}


def test_diff_detail():
    _, made = _fed(_updates("hermes", "turn-edit-approved"))
    (edit,) = [u for u in made if u.get("tool_kind") == "edit"]
    assert edit["detail"] == {"path": "/home/user/proj/notes.txt",
                              "diff": "--- /dev/null\n+++ /home/user/proj/notes.txt\n"
                                      "@@ -0,0 +1 @@\n+hello\n"}
    (read,) = [u for u in made if u.get("tool_kind") == "read" and u["op"] == "started"]
    assert read["detail"] == {"path": "/home/user/proj"}
    changed = AcpItems().feed({
        "sessionUpdate": "tool_call", "toolCallId": "t", "kind": "edit",
        "content": [{"type": "diff", "path": "a.txt", "oldText": "one\ntwo\n",
                     "newText": "one\nthree\n"}]})
    assert changed[0]["detail"]["diff"] == (
        "--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,2 @@\n one\n-two\n+three\n")


def test_plan_is_todo():
    items = AcpItems()
    items.prompt("go")
    entries = [{"content": "Read", "priority": "high", "status": "completed"},
               {"content": "Write", "priority": "low", "status": "in_progress"},
               {"content": "Test", "priority": "medium", "status": "pending"}]
    (first,) = items.feed({"sessionUpdate": "plan", "entries": entries})
    assert first == {"op": "completed", "id": "i2", "kind": "todo", "turn": "i1", "todos": [
        {"text": "Read", "status": "completed", "active": None},
        {"text": "Write", "status": "in_progress", "active": None},
        {"text": "Test", "status": "pending", "active": None}]}
    (second,) = items.feed({"sessionUpdate": "plan", "entries": entries[:1]})
    assert second["id"] == "i2" and len(second["todos"]) == 1
    chat_items.check(first)


def test_facts_title_mode_model_context():
    items, _ = _fed(_updates("hermes", "set-config"))
    assert items.take_facts() == {"title": "New session",
                                  "model": "openrouter:anthropic/claude-sonnet-5-5",
                                  "context_tokens": 0}
    assert items.take_facts() is None
    assert items.config_options[0]["currentValue"] == "workspace_session"
    items.feed({"sessionUpdate": "usage_update", "used": 900, "size": 128000})
    items.feed({"sessionUpdate": "session_info_update", "title": "Create notes.txt"})
    assert items.take_facts() == {"title": "Create notes.txt", "context_tokens": 900}
    items.feed({"sessionUpdate": "current_mode_update", "currentModeId": "yolo"})
    assert items.current_mode == "yolo"


def test_unknown_update_kind_ignored():
    items = AcpItems()
    for kind in (*IGNORED_UPDATES, "something_new", None):
        assert items.feed({"sessionUpdate": kind, "availableCommands": []}) == []
    assert items.feed("not an update") == [] and items.take_facts() is None


def test_ids_carry_the_prefix():
    # two converters of one session (an adapter and the one that took over) never share an id
    first, second = AcpItems("aa:"), AcpItems("bb:")
    one = first.feed(_chunk("agent_message_chunk", "hi"))
    two = second.feed(_chunk("agent_message_chunk", "hi"))
    assert one[0]["id"] == "aa:i1" and two[0]["id"] == "bb:i1"
    assert first.prompt("go")[-1]["id"] == "aa:i2"


def test_a_user_item_keeps_every_image():
    items = AcpItems()
    image = {"sessionUpdate": "user_message_chunk",
             "content": {"type": "image", "mimeType": "image/png", "data": "x"}}
    made = items.feed(image)
    made += items.feed({**image, "content": {**image["content"], "mimeType": "image/jpeg"}})
    made += items.feed(image)
    for update in made:
        chat_items.check(update)
    assert made[0]["images"] == [{"mime": "image/png"}]
    assert made[-1]["images"] == [{"mime": "image/png"}, {"mime": "image/jpeg"},
                                  {"mime": "image/png"}]
    # a new user item starts its own list
    again = items.feed(_chunk("agent_message_chunk", "ok")) + items.feed(
        {**image, "content": {**image["content"], "mimeType": "image/gif"}})
    assert again[-1]["images"] == [{"mime": "image/gif"}]


def test_a_tool_left_running_by_a_completed_turn_stays_out_of_the_next():
    items = AcpItems()
    items.prompt("one")
    items.feed({"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "read",
                "status": "in_progress"})
    assert items.end_turn(None) == []
    items.prompt("two")
    # the next turn ends interrupted: only its own tools are cancelled
    assert [u for u in items.end_turn("cancelled") if u.get("status") == "cancelled"] == []
