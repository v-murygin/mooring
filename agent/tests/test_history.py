"""The machine's past conversations, titled from the transcript."""
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from wm_agent.claude_paths import config_dir
from wm_agent.history import scan

ID_A = "11111111-1111-4111-8111-111111111111"
ID_B = "22222222-2222-4222-8222-222222222222"
ID_C = "33333333-3333-4333-8333-333333333333"
ID_D = "44444444-4444-4444-8444-444444444444"


def write(project: str, session_id: str, lines: list[dict], mtime: float):
    directory = config_dir() / "projects" / project
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{session_id}.jsonl"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    os.utime(path, (mtime, mtime))
    return path


def user(content, **extra):
    return {"type": "user", "cwd": "/w/app", "message": {"role": "user", "content": content},
            **extra}


FIRST = {"type": "last-prompt", "leafUuid": "abc"}


def test_history_titles_from_ai_title_or_first_prompt():
    write("-w-app", ID_A, [
        FIRST, user("first prompt"),
        {"type": "ai-title", "aiTitle": "Old title", "sessionId": ID_A},
        {"type": "custom-title", "customTitle": "Named by -n", "sessionId": ID_A},
        {"type": "ai-title", "aiTitle": "Newest ai title", "sessionId": ID_A},
    ], 1000)
    write("-w-app", ID_B, [
        FIRST, user("first prompt"),
        {"type": "ai-title", "aiTitle": "One", "sessionId": ID_B},
        {"type": "ai-title", "aiTitle": "Two", "sessionId": ID_B},
    ], 2000)
    long_prompt = "x" * 100
    write("-w-app", ID_C, [
        FIRST,
        user("<system-reminder>meta</system-reminder>", isMeta=True),
        user([{"type": "tool_result", "content": "result"}]),
        user("<task-notification>a subagent finished</task-notification>"),
        user(long_prompt),
        user("second prompt"),
    ], 3000)
    write("-w-other", ID_D, [FIRST, {"type": "assistant", "cwd": "/w/other"}], 4000)

    items = scan()
    assert [i["agent_session_id"] for i in items] == [ID_D, ID_C, ID_B, ID_A]
    by_id = {i["agent_session_id"]: i for i in items}
    assert by_id[ID_A]["title"] == "Named by -n"
    assert by_id[ID_B]["title"] == "Two"
    assert by_id[ID_C]["title"] == "x" * 80
    assert by_id[ID_D]["title"] is None
    assert by_id[ID_A]["cwd"] == "/w/app" and by_id[ID_D]["cwd"] == "/w/other"
    assert by_id[ID_A]["last_at"] == datetime.fromtimestamp(1000, UTC).isoformat()
    assert set(by_id[ID_A]) == {"agent", "agent_session_id", "cwd", "title", "last_at", "account"}
    assert by_id[ID_A]["agent"] == "claude" and by_id[ID_A]["account"] is None

    assert [i["agent_session_id"] for i in scan(limit=2)] == [ID_D, ID_C]


def test_history_ignores_subagent_files_and_garbage_lines():
    write("-w-app", ID_A, [FIRST, user("hello")], 1000)
    sub = config_dir() / "projects" / "-w-app" / ID_A / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-1.jsonl").write_text(json.dumps(user("sub")) + "\n")
    path = config_dir() / "projects" / "-w-app" / f"{ID_A}.jsonl"
    path.write_text("not json\n" + path.read_text() + "[1, 2]\n")
    os.utime(path, (1000, 1000))
    items = scan()
    assert [(i["agent_session_id"], i["title"]) for i in items] == [(ID_A, "hello")]


def test_history_is_empty_without_a_projects_dir():
    assert scan() == []


HEADLESS = Path(__file__).parent / "fixtures" / "claude" / "transcripts" / "headless-sdk-cli.jsonl"
ID_HEADLESS = "77777777-7777-4777-8777-777777777777"


def test_headless_transcript_listed():
    # what `claude -p` writes for a platform session: queue lines first, `entrypoint: sdk-cli`
    lines = [json.loads(line) for line in HEADLESS.read_text().splitlines()]
    write("-work-app", ID_HEADLESS, lines, 5000)
    (item,) = scan()
    assert item == {"agent": "claude", "agent_session_id": ID_HEADLESS, "cwd": "/work/app",
                    "title": "Rename utils helper",
                    "last_at": datetime.fromtimestamp(5000, UTC).isoformat(), "account": None}
    write("-work-app", ID_HEADLESS, [line for line in lines if line["type"] != "ai-title"], 5000)
    assert scan()[0]["title"] == "Rename the helper in utils"


def test_codex_threads_listed_with_agent(tmp_path):
    """Codex's threads join Claude's rows, newest first, each naming its agent and the Codex
    account (home) it was found in, so a resume reopens it there."""
    from tests.test_codex_history import LISTED, THREADS, FakeRun
    from wm_agent.codex_history import TITLE_MAX, Threads
    newest, second = LISTED[0], LISTED[1]
    assert newest["updatedAt"] - second["updatedAt"] > 1
    # Claude's conversation falls between the newest thread and the next
    write("-w-app", ID_A, [FIRST, user("hello")], newest["updatedAt"] - 1)
    run = FakeRun([[THREADS], [THREADS]])
    threads = Threads((tmp_path / "home-1", tmp_path / "home-2"), env={}, cwd=tmp_path, run=run)
    items = scan(others=threads)
    assert [(i["agent"], i["account"]) for i in items] == [
        ("codex", 1), ("codex", 2), ("claude", None),
        *[("codex", account) for _ in LISTED[1:] for account in (1, 2)]]
    assert items[0] == {
        "agent": "codex", "agent_session_id": newest["id"], "cwd": newest["cwd"],
        "title": newest["preview"].strip()[:TITLE_MAX],
        "last_at": datetime.fromtimestamp(newest["updatedAt"], UTC).isoformat(), "account": 1}
    assert scan(limit=2, others=threads) == items[:2]


def test_codex_failure_keeps_claude_rows():
    def broken():
        raise RuntimeError("boom")
    write("-w-app", ID_A, [FIRST, user("hello")], 1000)
    assert [i["agent"] for i in scan(others=broken)] == ["claude"]


def test_claude_title_is_the_last_custom_title_else_ai_title_never_a_prompt():
    from wm_agent.history import claude_title
    path = write("-w-app", ID_A, [
        FIRST, user("a prompt that is never a title"),
        {"type": "ai-title", "aiTitle": "Old  ai\ntitle", "sessionId": ID_A},
    ], 1000)
    assert claude_title(ID_A) == "Old ai title"
    assert claude_title(ID_A, str(path)) == "Old ai title"
    write("-w-app", ID_A, [
        FIRST, {"type": "custom-title", "customTitle": "Named by -n", "sessionId": ID_A},
        {"type": "ai-title", "aiTitle": "Newer ai title", "sessionId": ID_A},
    ], 1000)
    assert claude_title(ID_A) == "Named by -n"
    write("-w-app", ID_B, [FIRST, user("only a prompt")], 1000)
    assert claude_title(ID_B) is None
    assert claude_title(ID_C) is None
    assert claude_title("not-a-uuid") is None


def test_claude_title_reads_only_under_the_projects_dir(tmp_path):
    from wm_agent.history import claude_title
    outside = tmp_path / f"{ID_D}.jsonl"
    outside.write_text(json.dumps({"type": "ai-title", "aiTitle": "Outside"}) + "\n")
    assert claude_title(ID_D, str(outside)) is None
    link = config_dir() / "projects" / "-w-app" / f"{ID_D}.jsonl"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside)
    assert claude_title(ID_D) is None
