import json
import logging
from pathlib import Path

import pytest

from tests.claude_stream import as_stream
from wm_agent import chat_items
from wm_agent.adapters import claude_items
from wm_agent.adapters.claude_items import (
    IGNORED_TYPES,
    INPUT_CHARS,
    MAPPED_TYPES,
    PREVIEW_CHARS,
    TITLE_CHARS,
    TOOL_CHARS,
    ClaudeItems,
    tool_kind,
)

FIXTURES = Path(__file__).parent / "fixtures" / "claude" / "transcripts"
SUBAGENT_FILE = "full-session/subagents/agent-aa07fe221f11cd0c4.jsonl"
CONV = "366cf096-d27c-4663-b81a-45f5b7d0c8c7"
SUBAGENT_CALL = "toolu_013bMowjhoFXkgagxaYfqknx"
SUBAGENT_ID = "aa07fe221f11cd0c4"
T0, T1 = "2026-11-24T10:00:00Z", "2026-11-24T10:00:03Z"


def entries(name: str) -> list[dict]:
    out = []
    for line in (FIXTURES / name).read_text().splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def feed_all(conv: ClaudeItems, lines, **kw) -> list[dict]:
    updates = []
    for line in lines:
        out = conv.feed(line, **kw)
        for update in out:
            chat_items.check(update)
        updates += out
    return updates


def fold(updates: list[dict]) -> dict[str, dict]:
    """The items the updates make, as the browser's store merges them."""
    items: dict[str, dict] = {}
    for update in updates:
        item = items.setdefault(update["id"], {})
        for key, value in update.items():
            if key == "op":
                continue
            if value is None:
                item.pop(key, None)
            else:
                item[key] = value
    return items


def assistant(msg_id: str, uuid: str, *blocks, model: str = "claude-sonnet-5-5", **extra) -> dict:
    return {"type": "assistant", "uuid": uuid, "timestamp": T0,
            "message": {"id": msg_id, "role": "assistant", "model": model,
                        "content": list(blocks)}, **extra}


def use(tool_id: str, name: str, **tool_input) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


def result(tool_id: str, content, *, uuid: str = "r1", is_error: bool = False, **extra) -> dict:
    block = {"type": "tool_result", "tool_use_id": tool_id, "content": content}
    if is_error:
        block["is_error"] = True
    return {"type": "user", "uuid": uuid, "timestamp": T1,
            "message": {"role": "user", "content": [block]}, **extra}


def prompt(uuid: str, content) -> dict:
    return {"type": "user", "uuid": uuid, "timestamp": T0, "isSidechain": False,
            "message": {"role": "user", "content": content}}


def test_every_fixture_converts_and_every_update_checks():
    paths = sorted(FIXTURES.rglob("*.jsonl"))
    assert FIXTURES / SUBAGENT_FILE in paths
    for path in paths:
        conv = ClaudeItems(CONV)
        name = str(path.relative_to(FIXTURES))
        if name == SUBAGENT_FILE:
            updates = feed_all(conv, entries(name), parent=SUBAGENT_CALL,
                               agent_type="general-purpose")
        else:
            updates = feed_all(conv, entries(name))
        assert updates, name
        for update in updates:
            assert len(json.dumps(update)) < 256 * 1024, name


def test_every_entry_type_in_the_fixtures_is_mapped_or_ignored():
    assert not MAPPED_TYPES & IGNORED_TYPES
    for path in FIXTURES.rglob("*.jsonl"):
        for entry in entries(str(path.relative_to(FIXTURES))):
            kind = entry.get("type")
            if kind is not None:
                assert kind in MAPPED_TYPES | IGNORED_TYPES, (path.name, kind)
    assert ClaudeItems(CONV).feed({"type": "something-new", "uuid": "x"}) == []
    assert ClaudeItems(CONV).feed({"message": {"role": "assistant"}}) == []


def test_prompt_is_a_user_item_with_fork_at_only_in_the_current_conversation():
    lines = entries("full-session.jsonl")
    first = "0265286e-9cae-4145-a2f9-59b00c53f039"

    current = fold(feed_all(ClaudeItems(CONV), lines, conversation=CONV))
    assert current[first]["kind"] == "user"
    assert current[first]["fork_at"] == first
    # A task notification is no prompt the owner sent.
    assert "fork_at" not in current["3bf69720-1521-4ce6-a666-ced2aac1c562"]

    older = fold(feed_all(ClaudeItems(CONV), lines, conversation="an-older-file"))
    assert older[first]["kind"] == "user"
    assert "fork_at" not in older[first]

    # The meta caveat of `/clear` is Claude Code's own text: no item.
    cleared = fold(feed_all(ClaudeItems(CONV), entries("after-clear.jsonl")))
    assert "c2e5ed90-ac5e-48ae-9426-00e8f8bef737" not in cleared

    # A tool result, an interruption and a subagent's prompt are no fork points.
    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [
        prompt("p1", "real prompt"),
        prompt("p2", [{"type": "text", "text": "[Request interrupted by user for tool use]"}]),
    ]) + conv.feed(prompt("p3", "a subagent prompt"), parent="run:x"))
    assert items["p1"]["fork_at"] == "p1"
    assert "fork_at" not in items["p2"]
    assert "fork_at" not in items["p3"]
    assert items["p3"]["parent"] == "run:x"


def test_a_response_split_over_lines_is_one_message():
    updates = feed_all(ClaudeItems(CONV), entries("duplicate-assistant-response.jsonl"))
    items = fold(updates)
    messages = [i for i in items if items[i]["kind"] == "message"]
    assert messages == ["msg_01R62tkBs9tw5X76JmpWXYbc/0", "msg_01KWeuP88pkzRtXmggJRnQmV/0"]
    assert json.dumps(updates).count('"lol"') == 1

    conv = ClaudeItems(CONV)
    lines = [
        assistant("m1", "a1", {"type": "thinking", "thinking": "hmm"}),
        assistant("m1", "a2", {"type": "text", "text": "first"}),
        assistant("m1", "a3", use("t1", "Bash", command="ls")),
        assistant("m1", "a4", {"type": "text", "text": "second"}),
    ]
    items = fold(feed_all(conv, lines))
    assert [(i, items[i]["kind"]) for i in items] == [
        ("m1/0", "thinking"), ("m1/1", "message"), ("t1", "tool"), ("m1/2", "message")]
    assert items["m1/2"]["text"] == "second"
    # The same lines again, as a replay that overlaps the live view, add nothing.
    assert feed_all(conv, lines) == []
    # A redacted (empty) thinking block draws nothing but keeps its place.
    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [
        assistant("m2", "b1", {"type": "thinking", "thinking": "", "signature": "x"}),
        assistant("m2", "b2", {"type": "text", "text": "after"}),
    ]))
    assert list(items) == ["m2/1"]


def test_tool_result_completes_its_tool():
    conv = ClaudeItems(CONV)
    started = feed_all(conv, [assistant("m1", "a1", use("t1", "Read", file_path="/w/a.txt"))])
    assert started == [{
        "op": "started", "id": "t1", "kind": "tool", "name": "Read", "tool_kind": "read",
        "title": "/w/a.txt", "input": {"file_path": "/w/a.txt"}, "detail": {"path": "/w/a.txt"},
        "status": "running", "started_at": T0}]
    done = feed_all(conv, [result("t1", [{"type": "text", "text": "1\tONE"}])])
    assert done == [{"op": "completed", "id": "t1", "status": "done", "ended_at": T1,
                     "output": {"text": "1\tONE", "truncated": False, "is_error": False}}]
    # A result entry is no user item.
    assert "r1" not in fold(started + done)


def test_result_for_an_unseen_tool_is_a_patch():
    updates = feed_all(ClaudeItems(CONV), [result("gone", "late", is_error=True)])
    assert updates == [{"op": "completed", "id": "gone", "status": "error", "ended_at": T1,
                        "output": {"text": "late", "truncated": False, "is_error": True}}]


def test_tool_kinds_follow_the_table():
    table = {
        "read": ["Read"],
        "edit": ["Edit", "MultiEdit", "Write", "NotebookEdit"],
        "command": ["Bash", "BashOutput", "KillShell"],
        "search": ["Grep", "Glob", "LS"],
        "fetch": ["WebFetch", "WebSearch"],
        "mcp": ["mcp__probe__echo_text"],
        "other": ["AskUserQuestion", "ToolSearch", "TaskCreate", "Skill", "Unknown"],
    }
    for kind, names in table.items():
        for name in names:
            assert tool_kind(name) == kind, name

    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [assistant(
        "m1", "a1",
        use("t1", "mcp__probe__echo_text", text="x"),
        use("t2", "Grep", pattern="TODO", path="src"),
        use("t3", "WebSearch", query="q"),
        use("t4", "WebFetch", url="https://example.com"),
        use("t5", "AskUserQuestion", questions=[{"header": "Color", "question": "Which?"}]),
        use("t6", "ToolSearch", query="select:X"),
    )]))
    assert items["t1"]["detail"] == {"server": "probe", "tool": "echo_text"}
    assert items["t2"]["detail"] == {"pattern": "TODO", "path": "src"}
    assert items["t3"]["detail"] == {"query": "q"}
    assert items["t4"]["detail"] == {"url": "https://example.com"}
    assert items["t5"]["title"] == "Color"
    assert "detail" not in items["t5"] and "detail" not in items["t6"]


def test_bash_detail_output_and_error():
    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [
        assistant("m1", "a1", use("t1", "Bash", command="ls -la", description="List")),
        result("t1", "a\nb", uuid="r1"),
        assistant("m2", "a2", use("t2", "Bash", command="false")),
        result("t2", "Exit code 1", uuid="r2", is_error=True),
    ]))
    assert items["t1"]["detail"] == {"command": "ls -la"}
    assert items["t1"]["title"] == "ls -la"
    assert items["t1"]["output"] == {"text": "a\nb", "truncated": False, "is_error": False}
    assert items["t1"]["status"] == "done"
    assert items["t2"]["output"]["is_error"] is True
    assert items["t2"]["status"] == "error"

    recorded = fold(feed_all(ClaudeItems(CONV), entries("full-session.jsonl")))
    assert recorded["toolu_011jHpJ3HJ8qfLwfvfxy8bbC"]["detail"] == {"command": "ls"}
    assert recorded["toolu_011jHpJ3HJ8qfLwfvfxy8bbC"]["status"] == "done"


def test_edit_write_and_multiedit_details_are_changes():
    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [assistant(
        "m1", "a1",
        use("t1", "Edit", file_path="/w/a", old_string="ONE", new_string="one"),
        use("t2", "Write", file_path="/w/b", content="done\n"),
        use("t3", "MultiEdit", file_path="/w/c",
            edits=[{"old_string": "x", "new_string": "y"}, {"old_string": "p", "new_string": "q"}]),
        use("t4", "NotebookEdit", notebook_path="/w/n.ipynb", new_source="print(1)"),
    )]))
    assert items["t1"]["detail"] == {"path": "/w/a", "changes": [{"old": "ONE", "new": "one"}]}
    assert items["t2"]["detail"] == {"path": "/w/b", "changes": [{"old": "", "new": "done\n"}]}
    assert items["t3"]["detail"] == {"path": "/w/c", "changes": [
        {"old": "x", "new": "y"}, {"old": "p", "new": "q"}]}
    assert items["t4"]["detail"] == {"path": "/w/n.ipynb",
                                     "changes": [{"old": "", "new": "print(1)"}]}
    assert all(items[t]["tool_kind"] == "edit" for t in ("t1", "t2", "t3", "t4"))


def test_exit_plan_mode_is_a_plan_item():
    items = fold(feed_all(ClaudeItems(CONV), entries("dialogs-plan.jsonl")))
    approved = items["toolu_01R6aFWPqehYrGUvdHkAy3KA"]
    assert approved["kind"] == "plan"
    assert approved["text"].startswith("# Plan: create plan-out.txt")
    assert approved["status"] == "done"
    rejected = items["toolu_01QN6vsHFrg2mJYzUT3sRCZ4"]
    assert rejected["kind"] == "plan"
    assert rejected["status"] == "error"
    assert "output" not in rejected


def test_todo_write_and_task_tools_give_todo_items():
    conv = ClaudeItems(CONV)
    updates = feed_all(conv, entries("todos.jsonl"))
    items = fold(updates)
    assert items["toolu_01AK3wsgg8BweK29WEg1apyC"]["kind"] == "tool"
    assert items["toolu_01AK3wsgg8BweK29WEg1apyC"]["tool_kind"] == "other"
    assert items[f"tasks:{CONV}"]["kind"] == "todo"
    assert items[f"tasks:{CONV}"]["todos"] == [
        {"text": "Read the notes", "status": "completed", "active": "Reading the notes"},
        {"text": "Write a short summary", "status": "in_progress",
         "active": "Writing a short summary"},
        {"text": "Check the summary", "status": "pending", "active": "Checking the summary"},
    ]
    # Each successful result gives the list as built so far.
    lists = [u["todos"] for u in updates if u["id"] == f"tasks:{CONV}"]
    assert [len(t) for t in lists] == [1, 2, 3, 3, 3]

    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [
        assistant("m1", "a1", use("t1", "TodoWrite", todos=[
            {"content": "A", "status": "completed", "activeForm": "Doing A"},
            {"content": "B", "status": "pending"},
        ])),
        assistant("m2", "a2", use("t2", "TaskUpdate", taskId="9", status="completed")),
        result("t2", "Task not found", is_error=True),
    ]))
    assert items["t1"]["kind"] == "todo"
    assert items["t1"]["todos"] == [{"text": "A", "status": "completed", "active": "Doing A"},
                                    {"text": "B", "status": "pending", "active": None}]
    # A refused Task call changes no list.
    assert f"tasks:{CONV}" not in items

    # Task tools in an older main file build that file's list.
    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [
        assistant("m1", "a1", use("t1", "TaskCreate", subject="Old")),
        result("t1", "Task #1 created successfully: Old"),
    ], conversation="older"))
    assert items["tasks:older"]["todos"] == [{"text": "Old", "status": "pending", "active": None}]


def test_subagent_call_and_children_carry_parent():
    conv = ClaudeItems(CONV)
    main = fold(feed_all(conv, entries("full-session.jsonl")))
    call = main[SUBAGENT_CALL]
    assert call["kind"] == "subagent"
    assert call["agent_type"] == "general-purpose"
    assert call["title"] == "Count files in folder"
    assert call["status"] == "done"
    assert call["output"]["text"].startswith("Async agent launched")

    sub = entries(SUBAGENT_FILE)
    children = fold(feed_all(conv, sub, parent=SUBAGENT_CALL, agent_type="general-purpose"))
    assert children
    assert all(item["parent"] == SUBAGENT_CALL for item in children.values())
    assert children["toolu_01Ln4TTp4fWhspEVJwXC1ZrB"]["kind"] == "tool"
    assert children[sub[0]["uuid"]]["kind"] == "user"
    assert "fork_at" not in children[sub[0]["uuid"]]
    # No todo, title or model of the main conversation comes from a subagent.
    assert all(item["kind"] != "todo" for item in children.values())

    # The call is not fed (yet): the lines still go under it, started without a title.
    alone = ClaudeItems(CONV)
    early = fold(feed_all(alone, entries(SUBAGENT_FILE),
                          parent=SUBAGENT_CALL, agent_type="general-purpose"))
    assert early[SUBAGENT_CALL] == {"id": SUBAGENT_CALL, "kind": "subagent",
                                    "agent_type": "general-purpose"}
    assert all(item["parent"] == SUBAGENT_CALL for key, item in early.items()
               if key != SUBAGENT_CALL)
    assert not any(key.startswith("run:") for key in early)

    # A file that names no call is one run of its own.
    alone = ClaudeItems(CONV)
    run = fold(feed_all(alone, entries(SUBAGENT_FILE), agent_type="general-purpose"))
    run_id = f"run:{SUBAGENT_ID}"
    assert run[run_id] == {"id": run_id, "kind": "subagent", "agent_type": "general-purpose",
                           "title": "general-purpose"}
    assert all(item["parent"] == run_id for key, item in run.items() if key != run_id)

    # Live, a subagent's messages name their call in `parent_tool_use_id`.
    live = ClaudeItems(CONV)
    feed_all(live, [assistant("m1", "a1", use("tA", "Task", description="Look", prompt="p",
                                               subagent_type="Explore"))])
    inner = fold(feed_all(live, [{**assistant("m2", "a2", use("tB", "Read", file_path="/x")),
                                  "parent_tool_use_id": "tA"}]))
    assert inner["tB"]["parent"] == "tA"


def test_clear_and_compact_are_notices():
    items = fold(feed_all(ClaudeItems(CONV), entries("full-session.jsonl")))
    notices = {i: items[i] for i in items if items[i]["kind"] == "notice"}
    boundary = [n for n in notices.values() if n["notice_kind"] == "divider"]
    assert any(n["text"] == "Conversation compacted" for n in boundary)
    assert items["0566c904-8be7-4a20-81f9-6d6a6c7b219f"]["notice_kind"] == "summary"
    assert any(n["notice_kind"] == "attachment" and n["text"] == "file edit-me.txt"
               for n in notices.values())
    # The context attachments (date, environment, skills ...) are attachments too, by type.
    assert any(n["notice_kind"] == "attachment" and n["text"] == "date"
               for n in notices.values())
    # A slash command's echo is a divider with its label.
    assert items["fde47d6e-d213-419a-8327-ed6628efefa7"] == {
        "id": "fde47d6e-d213-419a-8327-ed6628efefa7", "kind": "notice", "notice_kind": "divider",
        "text": "/compact", "started_at": "2026-11-20T17:34:33.189Z"}
    stdout = items["f5dfb432-cbfb-476e-919b-6a6b54582922"]
    assert stdout["text"] == "Compacted (ctrl+o to see full summary)"

    cleared = fold(feed_all(ClaudeItems(CONV), entries("after-clear.jsonl")))
    assert cleared["cc1f73dc-2eb2-48f6-bc57-a3b63109780d"]["notice_kind"] == "divider"
    assert cleared["cc1f73dc-2eb2-48f6-bc57-a3b63109780d"]["text"] == "/clear"
    assert cleared["8ed70511-4fb4-42bd-8486-38ec3d4327fc"]["notice_kind"] == "divider"
    assert cleared["8ed70511-4fb4-42bd-8486-38ec3d4327fc"]["text"] == "/clear"
    assert not any(i["kind"] == "user" for i in cleared.values())
    # An empty command output is no item.
    empty = {"type": "user", "uuid": "o1",
             "message": {"role": "user", "content": "<local-command-stdout></local-command-stdout>"}}
    assert ClaudeItems(CONV).feed(empty) == []
    hook = [n for n in cleared.values()
            if n["kind"] == "notice" and n["notice_kind"] == "attachment"]
    assert any(n["text"].startswith("hook_") for n in hook)

    error = fold(feed_all(ClaudeItems(CONV), [{
        "type": "system", "subtype": "api_error", "uuid": "e1", "timestamp": T0,
        "retryAttempt": 2, "maxRetries": 10}]))
    assert error["e1"] == {"id": "e1", "kind": "notice", "notice_kind": "error",
                           "text": "API error, retry 2 of 10", "started_at": T0}


def test_unknown_blocks_and_system_lines_are_other_notices():
    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [
        {"type": "system", "subtype": "something_new", "uuid": "s1", "content": "x" * 40000},
        {"type": "system", "subtype": "something_quiet", "uuid": "s2"},
        {"type": "system", "subtype": "hook_response", "uuid": "s3", "content": "hook out"},
        {"type": "system", "subtype": "init", "uuid": "s4", "content": "x", "model": "m"},
        assistant("m1", "a1", {"type": "server_tool_use", "id": "x", "name": "web_search"}),
        assistant("m1", "a2", {"type": "redacted_thinking", "data": "secret"}),
        prompt("p1", [{"type": "text", "text": "hi"}, {"type": "search_result", "x": 1}]),
    ]))
    assert items["s1"]["notice_kind"] == "other"
    assert items["s1"]["truncated"] is True
    assert "s2" not in items and "s3" not in items and "s4" not in items
    [block] = [i for i in items.values() if i.get("text") == "server_tool_use"]
    assert block["kind"] == "notice" and block["notice_kind"] == "other"
    assert items["p1/1"] == {"id": "p1/1", "kind": "notice", "notice_kind": "other",
                             "text": "search_result", "started_at": T0}
    assert items["p1"]["text"] == "hi"
    assert not any("secret" in json.dumps(i) for i in items.values())


def test_live_and_transcript_ids_match():
    main = entries("full-session.jsonl")
    sub = entries(SUBAGENT_FILE)

    replay = ClaudeItems(CONV)
    from_file = fold(feed_all(replay, main) + feed_all(
        replay, sub, parent=SUBAGENT_CALL, agent_type="general-purpose"))

    live = ClaudeItems(CONV)
    streamed = []
    for entry in main:
        line = as_stream(entry)
        if line is not None:
            streamed.append(line)
    for entry in sub:
        line = as_stream(entry, parent_tool_use_id=SUBAGENT_CALL)
        if line is not None:
            streamed.append(line)
    from_stream = fold(feed_all(live, streamed))

    def shape(items):
        return {i: (items[i]["kind"], items[i].get("parent"))
                for i in items if items[i]["kind"] in ("user", "message", "thinking", "tool",
                                                      "plan", "todo", "subagent")}

    assert shape(from_stream) == shape(from_file)
    assert len(shape(from_stream)) > 20
    # Every typed prompt forks from the same point. A stream line carries no `origin`, so a
    # task notification echoed live looks like a prompt.
    def forks(items):
        return {i for i in items if "fork_at" in items[i]}

    assert forks(from_file) <= forks(from_stream)
    assert forks(from_stream) - forks(from_file) == {"3bf69720-1521-4ce6-a666-ced2aac1c562"}


def test_request_sets_and_clears_request_id():
    conv = ClaudeItems(CONV)
    feed_all(conv, [assistant("m1", "a1", use("t1", "Bash", command="rm x"))])
    asked = conv.request("t1", "req-1")
    assert asked == [{"op": "completed", "id": "t1", "request_id": "req-1"}]
    cleared = conv.request("t1", None)
    assert cleared == [{"op": "completed", "id": "t1", "request_id": None}]
    for update in asked + cleared:
        chat_items.check(update)
    assert conv.cancel_requests() == []


def test_cancel_requests_clears_all():
    conv = ClaudeItems(CONV)
    feed_all(conv, [assistant("m1", "a1", use("t1", "Bash", command="a"),
                              use("t2", "ExitPlanMode", plan="p"))])
    conv.request("t1", "r1")
    conv.request("t2", "r2")
    cancelled = conv.cancel_requests()
    assert sorted(u["id"] for u in cancelled) == ["t1", "t2"]
    assert all(u == {"op": "completed", "id": u["id"], "request_id": None} for u in cancelled)
    assert conv.cancel_requests() == []


def test_facts_title_model_and_context():
    conv = ClaudeItems(CONV)
    assert conv.facts() == {"title": None, "model": None, "context_tokens": None}
    assert conv.facts_changed() is False
    lines = entries("full-session.jsonl")
    compact = next(i for i, e in enumerate(lines) if e.get("subtype") == "compact_boundary")
    feed_all(conv, lines[:compact])
    facts = conv.facts()
    assert facts["title"] == "Three-word greeting"
    assert facts["model"] == "claude-sonnet-5-5"
    assert isinstance(facts["context_tokens"], int) and facts["context_tokens"] > 0
    assert conv.facts_changed() is True
    assert conv.facts_changed() is False
    feed_all(conv, [lines[compact]])
    assert conv.facts()["context_tokens"] is None
    assert conv.facts_changed() is True

    conv = ClaudeItems(CONV)
    feed_all(conv, [
        {"type": "ai-title", "aiTitle": "AI"},
        {"type": "custom-title", "customTitle": "Mine"},
        {"type": "ai-title", "aiTitle": "AI later"},
        {"type": "system", "subtype": "init", "model": "claude-opus-5-5",
         "permissionMode": "default", "session_id": "s"},
        {"type": "user", "uuid": "p1", "timestamp": T0, "permissionMode": "plan",
         "message": {"role": "user", "content": "hi"}},
        assistant("m1", "a1", {"type": "text", "text": "x"}, model="<synthetic>"),
        {"type": "system", "subtype": "status", "permissionMode": "acceptEdits",
         "session_id": "s"},
    ])
    facts = conv.facts()
    assert facts == {"title": "Mine", "model": "claude-opus-5-5", "context_tokens": None}
    # A permission mode is no fact.
    conv = ClaudeItems(CONV)
    feed_all(conv, [{"type": "permission-mode", "permissionMode": "plan"},
                    {"type": "user", "uuid": "p1", "timestamp": T0, "permissionMode": "plan",
                     "message": {"role": "user", "content": "hi"}}])
    assert conv.facts_changed() is False
    # A subagent's lines change no fact.
    feed_all(conv, [assistant("m9", "a9", {"type": "text", "text": "x"}, model="other",
                              parent_tool_use_id="tA")])
    assert conv.facts()["model"] is None


def test_long_text_cut_and_image_replaced():
    big = "x" * (5 * 1024 * 1024)
    conv = ClaudeItems(CONV)
    updates = feed_all(conv, [
        prompt("p1", [{"type": "text", "text": "look"},
                      {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                   "data": "A" * 200_000}}]),
        assistant("m1", "a1", use("t1", "Bash", command="cat big")),
        result("t1", big, uuid="r1"),
        assistant("m2", "a2", use("t2", "Write", file_path="/w/big", content="y" * 1024 * 1024)),
        assistant("m3", "a3", {"type": "text", "text": big}),
    ])
    items = fold(updates)
    assert items["p1"]["text"] == "look"
    assert items["p1"]["images"] == [{"mime": "image/png"}]
    assert "AAAA" not in json.dumps(updates)
    out = items["t1"]["output"]
    assert out["truncated"] is True and len(out["text"]) == TOOL_CHARS
    write = items["t2"]
    assert write["truncated"] is True
    assert len(write["input"]["content"]) == PREVIEW_CHARS
    assert len(write["detail"]["changes"][0]["new"]) == TOOL_CHARS - TITLE_CHARS - INPUT_CHARS - len("/w/big")
    assert items["m3/0"]["truncated"] is True
    for update in updates:
        assert len(json.dumps(update)) < 256 * 1024


def test_a_tool_item_has_one_budget_for_input_and_detail():
    accented, emoji = "é" * (1024 * 1024), "\U0001f600" * (1024 * 1024)
    conv = ClaudeItems(CONV)
    updates = feed_all(conv, [
        assistant("m1", "a1", use("t1", "Edit", file_path="/w/a", old_string=accented,
                                  new_string=emoji)),
        assistant("m2", "a2", use("t2", "MultiEdit", file_path="/w/b", edits=[
            {"old_string": emoji[:30000], "new_string": accented[:30000]} for _ in range(50)])),
        assistant("m3", "a3", use("t3", "Bash", command=emoji)),
    ])
    for update in updates:
        assert len(json.dumps(update)) < 256 * 1024
        assert update["truncated"] is True
    items = fold(updates)
    edit = items["t1"]
    assert len(edit["input"]["old_string"]) == PREVIEW_CHARS
    assert len(edit["input"]["new_string"]) == PREVIEW_CHARS
    change = edit["detail"]["changes"][0]
    assert len(change["old"]) + len(change["new"]) <= TOOL_CHARS
    assert len(change["old"]) > 0
    multi = items["t2"]
    assert len(multi["detail"]["changes"]) == 50
    assert all(len(e["old_string"]) <= PREVIEW_CHARS for e in multi["input"]["edits"])


def test_a_feed_that_starts_inside_a_message_is_documented_not_guessed():
    """A feed must start at a message's first line: started at its second, the blocks count from
    there. A replay's start is backed up to a message's first line (`transcript.py`)."""
    conv = ClaudeItems(CONV)
    items = fold(feed_all(conv, [assistant("m1", "a2", {"type": "text", "text": "second"})]))
    assert list(items) == ["m1/0"]


def test_a_subagents_task_tools_leave_the_main_list_alone():
    conv = ClaudeItems(CONV)
    feed_all(conv, [assistant("m0", "a0", use("tA", "Task", description="d", prompt="p"))])
    items = fold(feed_all(conv, [
        assistant("m1", "a1", use("t1", "TaskCreate", subject="Inner")),
        result("t1", "Task #1 created successfully: Inner"),
    ], parent="tA") + feed_all(conv, [
        assistant("m2", "a2", use("t2", "TaskCreate", subject="Outer")),
        result("t2", "Task #1 created successfully: Outer", uuid="r2"),
    ]))
    assert items[f"tasks:{CONV}"]["todos"] == [
        {"text": "Outer", "status": "pending", "active": None}]
    assert items["t1"]["parent"] == "tA"


def test_a_live_line_for_an_unseen_call_goes_under_the_call():
    updates = feed_all(ClaudeItems(CONV), [{**assistant("m1", "a1", use("t1", "Read", file_path="/x")),
                                            "parent_tool_use_id": "tGone"}])
    assert updates[0] == {"op": "started", "id": "tGone", "kind": "subagent"}
    assert updates[1]["parent"] == "tGone"


def test_results_keep_what_the_old_chat_showed():
    conv = ClaudeItems(CONV)
    patch = [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 1,
              "lines": ["-ONE", "+one"]}]
    items = fold(feed_all(conv, [
        assistant("m1", "a1", use("t1", "Edit", file_path="/w/a", old_string="ONE",
                                  new_string="one")),
        result("t1", "updated", uuid="r1",
               toolUseResult={"filePath": "/w/a", "structuredPatch": patch}),
        assistant("m2", "a2", use("t2", "Bash", command="make")),
        result("t2", "out", uuid="r2", toolUseResult={"stdout": "out", "stderr": "warn",
                                                      "interrupted": False}),
        assistant("m3", "a3", use("t3", "Bash", command="sleep 9")),
        result("t3", "", uuid="r3", toolUseResult={"stdout": "", "stderr": "",
                                                   "interrupted": True}),
        assistant("m4", "a4", use("t4", "Task", description="d", prompt="p")),
        result("t4", [{"type": "text", "text": "found 3"}], uuid="r4",
               toolUseResult={"totalDurationMs": 12300, "totalTokens": 4500,
                              "totalToolUseCount": 3}),
        assistant("m5", "a5", use("t5", "Read", file_path="/w/big")),
        result("t5", "head", uuid="r5", toolUseResult={"truncated": True}),
    ]))
    assert items["t1"]["detail"] == {"path": "/w/a", "diff": "--- /w/a\n+++ /w/a\n@@ -1,1 +1,1 @@\n-ONE\n+one"}
    assert items["t2"]["output"]["text"] == "out\n\nstderr:\nwarn"
    assert items["t3"]["status"] == "cancelled"
    assert items["t4"]["output"]["text"] == "found 3\n\n12.3s, 4500 tokens, 3 tool uses"
    assert items["t5"]["output"]["truncated"] is True

    plan = fold(feed_all(ClaudeItems(CONV), entries("dialogs-plan.jsonl")))
    feedback = plan["toolu_01QN6vsHFrg2mJYzUT3sRCZ4/feedback"]
    assert feedback["kind"] == "notice" and feedback["notice_kind"] == "other"
    assert feedback["text"] == "use the word fine instead"
    assert "toolu_011hZRuzcAyGETGv3DnGcQ6w/feedback" not in plan


def test_a_new_conversation_clears_the_fork_keys_of_the_old():
    conv = ClaudeItems("old")
    feed_all(conv, [prompt("p1", "first"), prompt("p2", "second")])
    feed_all(conv, [prompt("p3", "elsewhere")], conversation="older")
    assert conv.set_conversation("new") == [
        {"op": "completed", "id": "p1", "fork_at": None},
        {"op": "completed", "id": "p2", "fork_at": None}]
    assert conv.conversation == "new"
    items = fold(feed_all(conv, [prompt("p4", "after clear")], conversation="new"))
    assert items["p4"]["fork_at"] == "p4"
    assert conv.set_conversation("new") == []


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.jsonl")), ids=lambda p: p.name)
def test_nothing_is_logged(path, caplog):
    caplog.set_level(logging.DEBUG)
    conv = ClaudeItems(CONV)
    feed_all(conv, entries(path.name))
    conv.request("x", "y")
    conv.cancel_requests()
    conv.facts()
    assert caplog.records == []


def test_a_tool_result_and_its_diff_share_one_budget():
    for char in ("漢", "\U0001f600"):              # escaped as one and as two \u units
        big = char * (64 * 1024)
        patch = [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 1,
                  "lines": ["-" + big, "+" + big]}]
        conv = ClaudeItems(CONV)
        updates = feed_all(conv, [
            assistant("m1", "a1", use("t1", "Edit", file_path="/w/a", old_string="a",
                                      new_string="b")),
            result("t1", big, toolUseResult={"filePath": "/w/a", "structuredPatch": patch}),
        ])
        done = updates[-1]
        assert done["truncated"] is True and done["output"]["truncated"] is True
        assert len(done["detail"]["diff"]) + len(done["output"]["text"]) == TOOL_CHARS
        assert len(done["output"]["text"]) >= INPUT_CHARS
        assert len(json.dumps(done)) < 256 * 1024


def test_request_marks_only_tool_and_plan_items():
    conv = ClaudeItems(CONV)
    feed_all(conv, [assistant("m1", "a1", use("t1", "Bash", command="ls"),
                              use("t2", "ExitPlanMode", plan="p"),
                              use("t3", "Task", description="d", prompt="p"),
                              use("t4", "TodoWrite", todos=[]))])
    assert conv.request("t1", "r1") == [{"op": "completed", "id": "t1", "request_id": "r1"}]
    assert conv.request("t2", "r2") == [{"op": "completed", "id": "t2", "request_id": "r2"}]
    # A subagent or todo item carries no request: the card shows the tool's name.
    assert conv.request("t3", "r3") == [] and conv.request("t4", "r4") == []
    assert conv.request("t3", None) == []
    assert sorted(u["id"] for u in conv.cancel_requests()) == ["t1", "t2"]


def test_a_converter_forgets_ended_messages_and_old_uuids(monkeypatch):
    monkeypatch.setattr(claude_items, "SEEN_UUIDS", 4)
    conv = ClaudeItems(CONV)
    first = assistant("m1", "a1", {"type": "text", "text": "one"})
    feed_all(conv, [first, assistant("m1", "a2", {"type": "text", "text": "two"})])
    assert feed_all(conv, [first]) == []                   # m1 goes on: a block seen is dropped
    for n in range(100):
        feed_all(conv, [assistant(f"n{n}", f"b{n}", {"type": "text", "text": "x"})])
    assert len(conv._blocks) == 1 and len(conv._counts) == 1
    # m1 ended when the next message began: fed again from its first line, its ids again.
    assert [u["id"] for u in feed_all(conv, [first])] == ["m1/0"]

    feed_all(conv, [prompt(f"p{n}", f"say {n}") for n in range(10)])
    assert len(conv._seen_uuids) == 4
    assert feed_all(conv, [prompt("p9", "say 9")]) == []   # a recent uuid is still known
    assert [u["id"] for u in feed_all(conv, [prompt("p0", "say 0")])] == ["p0"]
