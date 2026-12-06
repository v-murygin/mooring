"""`wm hook`: it runs inside every `claude` tool call on the machine, so it must
exit 0 fast and silently on any input, and it decides what leaves the payload."""
import io
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from wm_agent import hook, procs
from wm_agent.paths import spool_dir

FIXTURES = Path(__file__).parent / "fixtures" / "hooks"
FAKE_PID = 4242
FAKE_START = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
SENTINELS = ("PROMPT-SENTINEL", "RESPONSE-SENTINEL", "LAST-MESSAGE-SENTINEL",
             "OTHER-INPUT-SENTINEL")


def fixture(prefix: str) -> dict:
    (path,) = FIXTURES.glob(f"{prefix}-*.json")
    return json.loads(path.read_text())


@pytest.fixture(autouse=True)
def _no_outer_hook_env(monkeypatch):
    monkeypatch.delenv("WM_SPOOL", raising=False)
    monkeypatch.delenv("WM_SESSION_ID", raising=False)
    monkeypatch.delenv("WM_BRIDGED", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)


@pytest.fixture
def fake_claude_parent(monkeypatch):
    monkeypatch.setattr(procs, "claude_ancestor", lambda *a, **k: FAKE_PID)
    monkeypatch.setattr(procs, "start_time", lambda pid: FAKE_START)
    return FAKE_PID


def hook_main_in_process(event: str | None, payload) -> int:
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    saved = sys.stdin
    sys.stdin = io.TextIOWrapper(io.BytesIO(data))
    try:
        return hook.main([event] if event else [])
    finally:
        sys.stdin = saved


def spool_lines(where: Path | None = None) -> list[dict]:
    where = where or spool_dir()
    return [json.loads(line) for p in sorted(where.glob("*.jsonl"))
            for line in p.read_text(encoding="utf-8").splitlines()]


def markers(where: Path | None = None) -> list[str]:
    """Marker names without their per-request nonce."""
    where = where or spool_dir()
    return sorted(p.name.rsplit(".", 1)[0] for p in where.glob("*.waiting.*"))


INPUTS = [b"", b"not json", b"\xff\xfe\x00binary", b"[1,2]",
          json.dumps({"x": "y" * (5 * 1024 * 1024)}).encode()]


@pytest.mark.parametrize("stdin", INPUTS, ids=["empty", "non-json", "binary", "array", "5mb"])
def test_hook_exits_zero_fast_on_any_input(stdin):
    t0 = time.monotonic()
    done = subprocess.run([sys.executable, "-c",
                           "import sys; from wm_agent.hook import main; sys.exit(main(sys.argv[1:]))",
                           "PermissionRequest"],
                          input=stdin, capture_output=True, timeout=10, check=False)
    assert done.returncode == 0 and done.stdout == b"" and done.stderr == b""
    assert time.monotonic() - t0 < 0.3


def _pre_for(post: dict) -> tuple[str, dict]:
    """The event that opens the marker a recorded PostToolUse clears."""
    opener = {k: v for k, v in post.items()
              if k not in ("tool_response", "tool_use_id", "duration_ms", "error", "is_interrupt")}
    event = "PreToolUse" if post["tool_name"] == "AskUserQuestion" else "PermissionRequest"
    opener["hook_event_name"] = event
    return event, opener


def _synthetic_payloads() -> list[dict]:
    base = {"session_id": "s-1", "cwd": "/work/project",
            "transcript_path": "/home/owner/.claude/projects/-work-project/s-1.jsonl",
            "scratchpad_dir": "/tmp/OTHER-INPUT-SENTINEL", "permission_mode": "default"}
    other = {"command": "echo OTHER-INPUT-SENTINEL", "description": "OTHER-INPUT-SENTINEL"}
    ask = {"questions": [{"question": "Which?", "header": "OTHER-INPUT-SENTINEL",
                          "options": [{"label": "A", "description": "OTHER-INPUT-SENTINEL"},
                                      {"label": "B", "description": "OTHER-INPUT-SENTINEL"}],
                          "multiSelect": False}]}
    return [
        {**base, "hook_event_name": "UserPromptSubmit", "prompt": "PROMPT-SENTINEL do it"},
        {**base, "hook_event_name": "UserPromptSubmit",
         "prompt": "<task-notification>PROMPT-SENTINEL</task-notification>"},
        {**base, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": other,
         "tool_use_id": "t1"},
        {**base, "hook_event_name": "PermissionRequest", "tool_name": "Bash",
         "tool_input": other, "permission_suggestions": [{"rules": "OTHER-INPUT-SENTINEL"}]},
        {**base, "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": other,
         "tool_response": {"stdout": "RESPONSE-SENTINEL"}, "tool_use_id": "t1"},
        {**base, "hook_event_name": "PermissionRequest", "tool_name": "Bash",
         "tool_input": other},
        {**base, "hook_event_name": "PostToolUseFailure", "tool_name": "Bash",
         "tool_input": other, "error": "RESPONSE-SENTINEL", "is_interrupt": False},
        {**base, "hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion",
         "tool_input": ask},
        {**base, "hook_event_name": "PostToolUse", "tool_name": "AskUserQuestion",
         "tool_input": {**ask, "answers": {"Which?": "OTHER-INPUT-SENTINEL"}},
         "tool_response": {"answers": "RESPONSE-SENTINEL"}},
        {**base, "hook_event_name": "PermissionDenied", "tool_name": "Bash",
         "tool_input": other, "reason": "OTHER-INPUT-SENTINEL"},
        {**base, "hook_event_name": "Elicitation", "mcp_server_name": "probe",
         "message": "Pick", "mode": "form",
         "requested_schema": {"type": "object", "title": "OTHER-INPUT-SENTINEL",
                              "properties": {"c": {"type": "string",
                                                   "title": "OTHER-INPUT-SENTINEL",
                                                   "enum": ["x", "y"]}}}},
        {**base, "hook_event_name": "ElicitationResult", "mcp_server_name": "probe",
         "action": "accept", "content": {"c": "RESPONSE-SENTINEL"}, "mode": "form"},
        {**base, "hook_event_name": "Stop", "last_assistant_message": "LAST-MESSAGE-SENTINEL",
         "background_tasks": [{"id": "abc", "type": "subagent", "status": "running",
                               "description": "OTHER-INPUT-SENTINEL"}]},
        {**base, "hook_event_name": "SubagentStop",
         "last_assistant_message": "LAST-MESSAGE-SENTINEL", "agent_id": "abc",
         "agent_type": "general-purpose", "background_tasks": []},
        {**base, "hook_event_name": "StopFailure", "error": "rate_limit",
         "last_assistant_message": "LAST-MESSAGE-SENTINEL"},
    ]


@pytest.fixture
def fixture_payloads() -> list[tuple[str, dict]]:
    ordered = []
    recorded = [json.loads(p.read_text()) for p in sorted(FIXTURES.glob("*.json"))]
    for payload in recorded + _synthetic_payloads():
        event = payload["hook_event_name"]
        if event in ("PostToolUse", "PostToolUseFailure"):
            ordered.append(_pre_for(payload))
        ordered.append((event, payload))
    return ordered


def test_no_prompt_or_tool_response_reaches_the_spool(fixture_payloads, fake_claude_parent):
    for event, payload in fixture_payloads:
        assert hook_main_in_process(event, payload) == 0
    lines = spool_lines()
    assert [r["type"] for r in lines] == [e for e, _ in fixture_payloads]
    assert {"PostToolUse", "PostToolUseFailure", "UserPromptSubmit", "Stop"} <= {
        r["type"] for r in lines}
    text = json.dumps(lines)
    for sentinel in SENTINELS:
        assert sentinel not in text


def test_hook_survives_an_unwritable_spool(tmp_path, monkeypatch, capsys, fake_claude_parent):
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    a_file = tmp_path / "a-file"
    a_file.write_text("")
    try:
        for where in (locked, a_file, a_file / "below"):
            monkeypatch.setenv("WM_SPOOL", str(where))
            assert hook_main_in_process("PermissionRequest", fixture("07")) == 0
            assert hook_main_in_process("UserPromptSubmit", fixture("02")) == 0
        assert capsys.readouterr() == ("", "")
        assert list(locked.iterdir()) == []
    finally:
        locked.chmod(0o700)


def test_record_is_one_line_with_its_own_event_id_and_call_key(monkeypatch, fake_claude_parent):
    monkeypatch.setenv("WM_SESSION_ID", "7")
    payload = {"session_id": "c-1", "cwd": "/w", "transcript_path": "/t.jsonl",
               "hook_event_name": "PermissionRequest", "tool_name": "Bash",
               "tool_input": {"command": "ls"}}
    hook_main_in_process("PermissionRequest", payload)
    hook_main_in_process(None, payload)
    (day,) = spool_dir().glob("*.jsonl")
    raw = day.read_text().splitlines()
    assert len(raw) == 2
    first, second = (json.loads(line) for line in raw)
    assert uuid.UUID(first["event_id"]).version == 4
    assert first["event_id"] != second["event_id"]
    assert list(first) == ["v", "event_id", "at", "type", "agent_session_id", "cwd",
                           "agent_pid", "agent_pid_start", "wm_session_id", "session_id",
                           "generation", "fields"]
    assert first["v"] == 1 and first["type"] == second["type"] == "PermissionRequest"
    assert first["agent_session_id"] == "c-1" and first["cwd"] == "/w"
    assert first["agent_pid"] == FAKE_PID
    assert first["agent_pid_start"] == FAKE_START.isoformat()
    assert first["wm_session_id"] == 7
    assert first["session_id"] is None and first["generation"] is None
    assert first["fields"] == {"transcript_path": "/t.jsonl", "tool_name": "Bash",
                               "agent_id": None,
                               "call_key": hook.call_key(None, "Bash", {"command": "ls"})}


def test_wm_session_id_that_does_not_parse_is_null(monkeypatch):
    now = datetime(2026, 11, 20, tzinfo=UTC)
    monkeypatch.setenv("WM_SESSION_ID", "x7")
    record = hook.build_record("Stop", {"background_tasks": []}, {"WM_SESSION_ID": "x7"}, now,
                               agent_pid=1, agent_pid_start=None)
    assert record["wm_session_id"] is None and record["agent_pid_start"] is None
    assert record["at"] == now.isoformat() and record["fields"] == {"background_tasks": 0}


def test_session_start_runs_in(monkeypatch, fake_claude_parent):
    # the values of Claude Code's `app.entrypoint` (docs: monitoring-usage, standard attributes)
    table = {"cli": "terminal", "claude-desktop": "desktop", "claude-desktop-3p": "desktop",
             "claude-vscode": "ide", "sdk-py": None, "sdk-ts": None, "sdk-cli": None,
             "claude-in-slack": None, "remote": None, "remote_desktop": None, "": None,
             None: None}
    for value, expected in table.items():
        assert hook.runs_in(value) == expected, value
    assert hook.RUNS_IN_ENV == "CLAUDE_CODE_ENTRYPOINT"

    for value, expected in (("cli", "terminal"), ("claude-desktop", "desktop"),
                            ("claude-vscode", "ide"), ("sdk-py", None), (None, None)):
        if value is None:
            monkeypatch.delenv(hook.RUNS_IN_ENV, raising=False)
        else:
            monkeypatch.setenv(hook.RUNS_IN_ENV, value)
        hook_main_in_process("SessionStart", fixture("01"))
        last = spool_lines()[-1]
        assert last["type"] == "SessionStart" and last["fields"]["runs_in"] == expected

    monkeypatch.setenv(hook.RUNS_IN_ENV, "cli")
    for event, prefix in (("UserPromptSubmit", "02"), ("Stop", "03"), ("SessionEnd", "41"),
                          ("PermissionRequest", "07")):
        hook_main_in_process(event, fixture(prefix))
        last = spool_lines()[-1]
        assert last["type"] == event and "runs_in" not in last["fields"]


def test_ask_user_question_options_and_elicitation_enum_are_kept():
    ask = {"tool_name": "AskUserQuestion", "tool_input": {"questions": [
        {"question": "Which?", "header": "H",
         "options": [{"label": "A", "description": "a"}, {"label": 7}, {"description": "c"},
                     {"label": "B", "description": "b"}],
         "multiSelect": False}]}}
    for event in ("PreToolUse", "PermissionRequest"):
        fields = hook.allowlisted_fields(event, ask)
        # a label that is not text keeps its place, so option indexes still match the TUI
        assert fields["questions"] == [{"question": "Which?", "options": ["A", "", "", "B"],
                                        "multi_select": False}]
    assert "questions" not in hook.allowlisted_fields("PostToolUse", ask)

    def elicit(properties):
        return {"mcp_server_name": "probe1", "message": "Pick a color", "mode": "form",
                "requested_schema": {"type": "object", "properties": properties}}

    enum = hook.allowlisted_fields("Elicitation", elicit(
        {"color": {"type": "string", "title": "Color", "enum": ["red", "blue"]}}))
    assert enum == {"server_name": "probe1", "message": "Pick a color",
                    "elicitation_field": {"name": "color", "kind": "enum",
                                          "values": ["red", "blue"]}}
    boolean = hook.allowlisted_fields("Elicitation", fixture("36"))
    assert boolean["elicitation_field"] == {"name": "confirm", "kind": "boolean",
                                            "values": ["true", "false"]}
    assert hook.allowlisted_fields("Elicitation", fixture("53"))["elicitation_field"] == {
        "name": "color", "kind": "enum", "values": ["red", "green", "blue"]}
    two = hook.allowlisted_fields("Elicitation", elicit(
        {"a": {"type": "boolean"}, "b": {"type": "string", "enum": ["x"]}}))
    assert "elicitation_field" not in two
    text = hook.allowlisted_fields("Elicitation", elicit({"name": {"type": "string"}}))
    assert "elicitation_field" not in text


def test_fields_follow_the_allowlist_per_event():
    assert hook.allowlisted_fields("SessionStart", fixture("01")) == {
        "transcript_path": fixture("01")["transcript_path"], "source": "startup"}
    assert hook.allowlisted_fields("SessionEnd", fixture("41"))["reason"] == "clear"
    failure = hook.allowlisted_fields("PostToolUseFailure", fixture("57"))
    assert failure["is_interrupt"] is False and failure["tool_name"] == "Bash"
    assert "error" not in failure
    sub = hook.allowlisted_fields("PostToolUse", fixture("48"))
    assert sub["agent_id"] == "acb7279d340d4d5a7"
    note = hook.allowlisted_fields("Notification", fixture("25"))
    assert note == {"transcript_path": fixture("25")["transcript_path"],
                    "notification_type": "idle_prompt",
                    "message": "Claude is waiting for your input"}
    assert hook.allowlisted_fields("ElicitationResult", fixture("38")) == {
        "transcript_path": fixture("38")["transcript_path"], "server_name": "probe"}
    assert hook.allowlisted_fields("Stop", fixture("03"))["background_tasks"] == 0
    assert hook.allowlisted_fields("Stop", fixture("46"))["background_tasks"] == 1
    mixed = {"background_tasks": [{"type": "subagent"}, {"type": "workflow"}, {"type": "shell"},
                                  "junk"]}
    assert hook.allowlisted_fields("Stop", mixed) == {"background_tasks": 2}
    assert hook.allowlisted_fields("StopFailure", {"error": "rate_limit"}) == {
        "error": "rate_limit"}
    assert hook.allowlisted_fields("SubagentStop", fixture("51")) == {
        "transcript_path": fixture("51")["transcript_path"]}


def test_a_task_notification_prompt_is_marked_internal(fake_claude_parent):
    injected = fixture("52")
    hook_main_in_process("UserPromptSubmit", injected)
    hook_main_in_process("UserPromptSubmit", fixture("02"))
    first, second = spool_lines()
    assert first["fields"]["internal"] is True
    assert "task-notification" not in json.dumps(first)
    assert "internal" not in second["fields"]
    assert "say ok" not in json.dumps(second)


def test_call_key_is_stable_across_key_order():
    key = hook.call_key(None, "Edit", {"a": 1, "b": 2})
    assert key == hook.call_key("main", "Edit", {"b": 2, "a": 1})
    assert len(key) == 64 and int(key, 16) >= 0
    assert key != hook.call_key("a1", "Edit", {"a": 1, "b": 2})
    assert key != hook.call_key(None, "Write", {"a": 1, "b": 2})
    assert key != hook.call_key(None, "Edit", {"a": 1, "b": 3})


def test_post_tool_use_without_a_marker_writes_nothing(fake_claude_parent):
    for event, prefix in (("PostToolUse", "21"), ("PostToolUseFailure", "57")):
        assert hook_main_in_process(event, fixture(prefix)) == 0
    assert not spool_dir().exists() or not list(spool_dir().iterdir())


def test_bridged_child_writes_nothing(monkeypatch, fake_claude_parent):
    # a bridge's child is a platform session: its protocol, not its hooks, reports it
    assert hook.BRIDGED_ENV == "WM_BRIDGED"
    monkeypatch.setenv("WM_BRIDGED", "1")
    monkeypatch.setenv("WM_SESSION_ID", "7")
    for event, prefix in (("SessionStart", "01"), ("PermissionRequest", "07"),
                          ("PreToolUse", "10"), ("Notification", "18")):
        assert hook_main_in_process(event, fixture(prefix)) == 0
    assert not spool_dir().exists() or list(spool_dir().iterdir()) == []


def test_a_claude_started_inside_a_bridged_session_is_not_seen_either(monkeypatch):
    # Known limit: `WM_BRIDGED` is inherited, so a `claude` the session itself starts (from a
    # Bash tool call) writes nothing either and never becomes an external session.
    nested_env = subprocess.run(
        [sys.executable, "-c", "import os; print(os.environ.get('WM_BRIDGED'))"],
        env={**os.environ, "WM_BRIDGED": "1"}, capture_output=True, text=True, check=True)
    assert nested_env.stdout.strip() == "1"
    monkeypatch.setenv("WM_BRIDGED", "1")
    monkeypatch.delenv("WM_SESSION_ID", raising=False)
    monkeypatch.setattr(procs, "claude_ancestor", lambda *a, **k: 4242)
    assert hook_main_in_process("SessionStart", fixture("01")) == 0
    assert hook_main_in_process("PermissionRequest", fixture("07")) == 0
    assert not spool_dir().exists() or list(spool_dir().iterdir()) == []


def test_no_record_without_a_claude_ancestor(monkeypatch):
    monkeypatch.setattr(procs, "claude_ancestor", lambda *a, **k: None)
    assert hook_main_in_process("PermissionRequest", fixture("07")) == 0
    assert hook_main_in_process("SessionStart", fixture("01")) == 0
    assert not spool_dir().exists()


def test_an_oversize_payload_is_recorded_without_its_body(monkeypatch, fake_claude_parent):
    monkeypatch.setattr(hook, "MAX_STDIN", 64)
    big = {**fixture("07"), "tool_input": {"command": "OTHER-INPUT-SENTINEL" * 10}}
    assert hook_main_in_process("PermissionRequest", big) == 0
    assert hook_main_in_process(None, big) == 0
    (line,) = spool_lines()
    assert line["type"] == "PermissionRequest" and line["fields"] == {"oversize": True}
    assert line["cwd"] is None and line["agent_session_id"] is None


def test_an_oversize_dialog_opens_and_clears_a_marker_as_core_does(monkeypatch,
                                                                   fake_claude_parent):
    p = f"{FAKE_PID}.waiting"
    bash = fixture("07")
    perm = f"{p}.permission.{_key(bash)}"
    hook_main_in_process("PermissionRequest", bash)
    monkeypatch.setattr(hook, "MAX_STDIN", 64)
    big = {**bash, "tool_input": {"command": "x" * 200}}
    # core opens a permission marker with no tool, agent or key; so does the spool
    hook_main_in_process("PermissionRequest", big)
    assert markers() == sorted([perm, f"{p}.permission.oversize"])
    (oversize,) = spool_dir().glob(f"{p}.permission.oversize.*")
    assert json.loads(oversize.read_text())["tool_name"] is None
    # the oversize PostToolUse clears the field-less one by its key, not the Bash one
    # (core: call key None on both sides)
    hook_main_in_process("PostToolUse", {**big, "tool_response": "y" * 200})
    assert markers() == [perm]
    hook_main_in_process("PostToolUse", {**big, "tool_response": "y" * 200})
    assert markers() == [perm]
    # an oversize PermissionDenied clears the oldest field-less one only
    hook_main_in_process("PermissionRequest", big)
    hook_main_in_process("PermissionRequest", big)
    hook_main_in_process("PermissionDenied", big)
    assert markers() == sorted([perm, f"{p}.permission.oversize"])
    # an oversize prompt is not known to be internal: it clears every kind, as in core
    hook_main_in_process("UserPromptSubmit", {"prompt": "z" * 200})
    assert markers() == []


def test_two_identical_requests_need_two_post_tool_uses(fake_claude_parent):
    bash = _bash("same")
    hook_main_in_process("PermissionRequest", bash)
    hook_main_in_process("PermissionRequest", bash)
    key = f"{FAKE_PID}.waiting.permission.{_key(bash)}"
    assert markers() == [key, key]
    hook_main_in_process("PostToolUse", {**bash, "hook_event_name": "PostToolUse"})
    assert markers() == [key]
    hook_main_in_process("PostToolUse", {**bash, "hook_event_name": "PostToolUse"})
    assert markers() == []


def _key(payload: dict) -> str:
    return hook.call_key(payload.get("agent_id"), payload["tool_name"], payload["tool_input"])


def _bash(command: str) -> dict:
    return {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
            "tool_input": {"command": command}}


def test_markers_follow_core_clearing_rules(fake_claude_parent):
    p = f"{FAKE_PID}.waiting"
    pr_bash = fixture("07")
    # the recording has this subagent's PreToolUse and PostToolUse (47, 48) but no dialog
    _, pr_bash_sub = _pre_for(fixture("48"))
    pre_ask, pr_plan = fixture("10"), fixture("17")
    perm, ask, plan = (f"{p}.permission.{_key(pr_bash)}", f"{p}.question.{_key(pre_ask)}",
                       f"{p}.permission.{_key(pr_plan)}")
    sub = f"{p}.permission.{_key(pr_bash_sub)}"
    notify = f"{p}.notify.notify"
    first, second = _bash("first"), _bash("second")
    steps = [
        # a Bash dialog: request, its notification, the result
        ("PermissionRequest", pr_bash, [perm]),
        ("Notification", fixture("18"), [notify, perm]),
        ("PostToolUse", fixture("21"), []),
        # AskUserQuestion: PreToolUse opens it, its PermissionRequest adds nothing, and the
        # PostToolUse whose input adds `answers` still clears it
        ("PreToolUse", pre_ask, [ask]),
        ("PermissionRequest", fixture("11"), [ask]),
        ("Notification", fixture("18"), [notify, ask]),
        ("PostToolUse", fixture("54"), []),
        # ExitPlanMode: the PostToolUse input is `{}` unedited, `{plan}` edited
        ("PermissionRequest", pr_plan, [plan]),
        ("PostToolUse", fixture("22"), []),
        ("PermissionRequest", pr_plan, [plan]),
        ("PostToolUse", fixture("60"), []),
        # a subagent's result clears the subagent's marker, not the main agent's
        ("PermissionRequest", pr_bash_sub, [sub]),
        ("PermissionRequest", pr_bash, sorted([perm, sub])),
        ("PostToolUse", fixture("48"), [perm]),
        ("PostToolUse", fixture("21"), []),
        # another call of the same tool (auto-allowed, no dialog) clears neither waiting one
        # (a Bash input is identical, so another key is another call)
        ("PermissionRequest", first, [f"{p}.permission.{_key(first)}"]),
        ("PermissionRequest", second, sorted([f"{p}.permission.{_key(first)}",
                                              f"{p}.permission.{_key(second)}"])),
        ("PostToolUseFailure", {**_bash("third"), "is_interrupt": False},
         sorted([f"{p}.permission.{_key(first)}", f"{p}.permission.{_key(second)}"])),
        ("PostToolUse", {**_bash("second"), "hook_event_name": "PostToolUse"},
         [f"{p}.permission.{_key(first)}"]),
        ("UserPromptSubmit", fixture("02"), []),
        # PermissionDenied clears its own key only
        ("PermissionRequest", pr_bash, [perm]),
        ("PermissionRequest", first, sorted([perm, f"{p}.permission.{_key(first)}"])),
        ("PermissionDenied", {**pr_bash, "reason": "classifier"},
         [f"{p}.permission.{_key(first)}"]),
        # an internal prompt clears nothing; an owner prompt clears every kind
        ("PreToolUse", pre_ask, sorted([ask, f"{p}.permission.{_key(first)}"])),
        ("Notification", fixture("37"), sorted([ask, notify, f"{p}.permission.{_key(first)}"])),
        ("UserPromptSubmit", fixture("52"),
         sorted([ask, notify, f"{p}.permission.{_key(first)}"])),
        ("UserPromptSubmit", fixture("02"), []),
        # Stop keeps everything while a background subagent runs; with none it clears
        # notify and question, never permission
        ("PermissionRequest", pr_bash, [perm]),
        ("PreToolUse", pre_ask, sorted([ask, perm])),
        ("Notification", fixture("18"), sorted([ask, notify, perm])),
        ("Stop", fixture("46"), sorted([ask, notify, perm])),
        ("Stop", fixture("03"), [perm]),
        # idle_prompt clears every kind
        ("Notification", fixture("05"), sorted([notify, perm])),
        ("Notification", fixture("25"), []),
        # /clear clears every kind (core's `_clear_conversation`), from either of its events;
        # a startup or an exit to the prompt clears nothing
        ("PermissionRequest", pr_bash, [perm]),
        ("PreToolUse", pre_ask, sorted([ask, perm])),
        ("Notification", fixture("18"), sorted([ask, notify, perm])),
        ("SessionStart", fixture("01"), sorted([ask, notify, perm])),
        ("SessionEnd", fixture("59"), sorted([ask, notify, perm])),
        ("SessionEnd", fixture("41"), []),
        ("PermissionRequest", pr_bash, [perm]),
        ("Notification", fixture("18"), sorted([notify, perm])),
        ("SessionStart", fixture("42"), []),
    ]
    for i, (event, payload, expected) in enumerate(steps):
        hook_main_in_process(event, payload)
        assert markers() == expected, f"step {i}: {event}"


def test_update_markers_ignores_a_record_without_a_pid(tmp_path):
    record = hook.base_record("PermissionRequest", agent_pid=None, agent_pid_start=None,
                              cwd=None, agent_session_id=None, wm_session_id=None,
                              fields={"tool_name": "Bash", "agent_id": None, "call_key": "k"},
                              now=datetime.now(UTC))
    hook.update_markers("PermissionRequest", record, spool=tmp_path / "sp")
    assert not (tmp_path / "sp").exists()


def test_an_oversize_payload_is_read_to_its_end(monkeypatch, fake_claude_parent):
    monkeypatch.setattr(hook, "MAX_STDIN", 64)
    data = json.dumps({**fixture("07"), "tool_input": {"command": "y" * (3 * 1024 * 1024)}})
    raw = io.BytesIO(data.encode())
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(raw))
    assert hook.main(["PermissionRequest"]) == 0
    assert raw.tell() == len(data)
    (line,) = spool_lines()
    assert line["fields"] == {"oversize": True}
