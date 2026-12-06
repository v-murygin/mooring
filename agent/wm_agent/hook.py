"""`wm hook <event>`: the global Claude Code hook. It runs inside every `claude`
on the machine, so it exits 0 on any input, never writes to stdout or stderr
(Claude Code feeds `SessionStart` and `UserPromptSubmit` stdout into the model's
context), and keeps only the allowlisted fields of a payload: no prompt, no tool
input beyond its hash, no tool response, no assistant message ever leaves it.

`base_record` is the one builder of a spool line; agent-written events use it too.
"""
import hashlib
import json
import os
import sys
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import procs
from wm_agent import spool as spool_mod

MAX_STDIN = 8 * 1024 * 1024

# Set by the bridge for the agent process it starts. Such a `claude` is a platform session the
# agent reads from its protocol, so the hook writes nothing for it.
BRIDGED_ENV = "WM_BRIDGED"

# How Claude Code was launched, set in the environment of its hooks. The values are those of its
# `app.entrypoint` (docs: monitoring-usage); `SessionStart` carries the app as `runs_in`, and
# every other value (an SDK, a cloud session, Slack, unset) as none.
RUNS_IN_ENV = "CLAUDE_CODE_ENTRYPOINT"
RUNS_IN = {"cli": "terminal", "claude-desktop": "desktop", "claude-desktop-3p": "desktop",
           "claude-vscode": "ide"}

ASK_TOOL = "AskUserQuestion"
# The tools whose PostToolUse input differs from their request's, so their call key cannot
# match; every other tool's input is identical.
INPUT_CHANGES = (ASK_TOOL, "ExitPlanMode")
TOOL_EVENTS = ("PermissionRequest", "PermissionDenied", "PostToolUse", "PostToolUseFailure",
               "PreToolUse")
POST_EVENTS = ("PostToolUse", "PostToolUseFailure")
NOTIFY_SETTERS = ("permission_prompt", "elicitation_dialog", "elicitation_url_dialog")
BACKGROUND_TYPES = ("subagent", "workflow")
TASK_NOTIFICATION = "<task-notification>"
# The marker key of a tool event whose payload was too large to read: core holds such a
# request with no call key, tool or agent, and so does the spool.
OVERSIZE_KEY = "oversize"


def base_record(event_type: str, *, agent_pid: int | None, agent_pid_start: datetime | None,
                cwd: str | None, agent_session_id: str | None, wm_session_id: int | None,
                fields: dict, now: datetime, session_id: int | None = None,
                generation: int | None = None) -> dict:
    return {
        "v": 1,
        "event_id": str(uuid.uuid4()),
        "at": now.isoformat(),
        "type": event_type,
        "agent_session_id": agent_session_id,
        "cwd": cwd,
        "agent_pid": agent_pid,
        "agent_pid_start": agent_pid_start.isoformat() if agent_pid_start else None,
        "wm_session_id": wm_session_id,
        "session_id": session_id,
        "generation": generation,
        "fields": fields,
    }


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _wm_session_id(env: Mapping[str, str]) -> int | None:
    try:
        return int(env["WM_SESSION_ID"])
    except (KeyError, ValueError):
        return None


def runs_in(value: str | None) -> str | None:
    return RUNS_IN.get(value) if isinstance(value, str) else None


def build_record(event: str, payload: dict, env: Mapping[str, str], now: datetime, *,
                 agent_pid: int | None, agent_pid_start: datetime | None) -> dict:
    fields = allowlisted_fields(event, payload)
    if event == "SessionStart":
        fields["runs_in"] = runs_in(env.get(RUNS_IN_ENV))
    return base_record(event, agent_pid=agent_pid, agent_pid_start=agent_pid_start,
                       cwd=_str(payload.get("cwd")),
                       agent_session_id=_str(payload.get("session_id")),
                       wm_session_id=_wm_session_id(env), fields=fields, now=now)


def call_key(agent_id: str | None, tool_name: str, tool_input: object) -> str:
    body = json.dumps([agent_id or "main", tool_name, tool_input], sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


def _questions(tool_input: object) -> list[dict]:
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    if not isinstance(questions, list):
        return []
    kept = []
    for q in questions:
        if not isinstance(q, dict):
            continue
        options = q.get("options") if isinstance(q.get("options"), list) else []
        kept.append({
            "question": _str(q.get("question")),
            "options": [_str(o.get("label")) or "" for o in options if isinstance(o, dict)],
            "multi_select": q.get("multiSelect") is True,
        })
    return kept


def _elicitation_field(schema: object) -> dict | None:
    """The one enum or boolean property of a form schema, or None for any other form."""
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict) or len(properties) != 1:
        return None
    ((name, prop),) = properties.items()
    if not isinstance(prop, dict):
        return None
    if isinstance(prop.get("enum"), list):
        return {"name": name, "kind": "enum", "values": [str(v) for v in prop["enum"]]}
    if prop.get("type") == "boolean":
        return {"name": name, "kind": "boolean", "values": ["true", "false"]}
    return None


def _background_count(tasks: object) -> int:
    if not isinstance(tasks, list):
        return 0
    return sum(1 for t in tasks if isinstance(t, dict) and t.get("type") in BACKGROUND_TYPES)


def allowlisted_fields(event: str, payload: dict) -> dict:
    """The only payload data that leaves the hook, under the names core reads."""
    fields: dict = {}
    if isinstance(payload.get("transcript_path"), str):
        fields["transcript_path"] = payload["transcript_path"]
    if event == "SessionStart":
        fields["source"] = _str(payload.get("source"))
    elif event == "SessionEnd":
        fields["reason"] = _str(payload.get("reason"))
    elif event in TOOL_EVENTS:
        agent_id = _str(payload.get("agent_id"))
        tool_name = _str(payload.get("tool_name"))
        fields["tool_name"] = tool_name
        fields["agent_id"] = agent_id
        fields["call_key"] = call_key(agent_id, tool_name, payload.get("tool_input"))
        if event == "PostToolUseFailure":
            fields["is_interrupt"] = payload.get("is_interrupt") is True
        if event in ("PreToolUse", "PermissionRequest") and tool_name == ASK_TOOL:
            fields["questions"] = _questions(payload.get("tool_input"))
    elif event == "Notification":
        fields["notification_type"] = _str(payload.get("notification_type"))
        fields["message"] = _str(payload.get("message"))
    elif event == "Elicitation":
        fields["server_name"] = _str(payload.get("mcp_server_name"))
        fields["message"] = _str(payload.get("message"))
        field = _elicitation_field(payload.get("requested_schema"))
        if field is not None:
            fields["elicitation_field"] = field
    elif event == "ElicitationResult":
        fields["server_name"] = _str(payload.get("mcp_server_name"))
    elif event == "Stop":
        fields["background_tasks"] = _background_count(payload.get("background_tasks"))
    elif event == "StopFailure":
        fields["error"] = _str(payload.get("error"))
    elif event == "UserPromptSubmit":
        prompt = payload.get("prompt")
        if isinstance(prompt, str) and prompt.startswith(TASK_NOTIFICATION):
            fields["internal"] = True
    return fields


def update_markers(event: str, record: dict, spool: Path | None = None) -> None:
    """Keep the fast path's waiting markers in step with core's clearing rules, so a marker
    never goes while core still holds its counterpart open: the exact call key first, the
    oldest of the same agent and tool only for INPUT_CHANGES, the oldest key-less one for an
    oversize record, and every marker of the pid on `/clear`."""
    pid = record.get("agent_pid")
    fields = record.get("fields") or {}
    if pid is None:
        return
    tool_name = fields.get("tool_name")
    agent_id = fields.get("agent_id")
    key = fields.get("call_key") or OVERSIZE_KEY
    info = {"agent_id": agent_id, "tool_name": tool_name, "at": record.get("at")}

    def clear_all() -> None:
        for kind in spool_mod.MARKER_KINDS:
            spool_mod.clear_marker(pid, kind, None, spool)

    if event == "PermissionRequest" and tool_name != ASK_TOOL:
        spool_mod.set_marker(pid, "permission", key, info, spool)
    elif event == "PreToolUse" and tool_name == ASK_TOOL:
        spool_mod.set_marker(pid, "question", key, info, spool)
    elif event in POST_EVENTS:
        tool_kinds = ("permission", "question")
        if not spool_mod.clear_oldest_keyed(pid, tool_kinds, key, spool) \
                and tool_name in INPUT_CHANGES:
            spool_mod.clear_oldest_marker(pid, tool_kinds, agent_id, tool_name, spool)
        spool_mod.clear_marker(pid, "notify", None, spool)
    elif event == "PermissionDenied":
        spool_mod.clear_marker(pid, "permission", key, spool)
        spool_mod.clear_marker(pid, "question", key, spool)
    elif event == "UserPromptSubmit":
        if not fields.get("internal"):
            clear_all()
    elif (event, fields.get("source")) == ("SessionStart", "clear") \
            or (event, fields.get("reason")) == ("SessionEnd", "clear"):
        clear_all()
    elif event == "Notification":
        kind = fields.get("notification_type")
        if kind in NOTIFY_SETTERS:
            spool_mod.set_marker(pid, "notify", "notify", {"at": record.get("at")}, spool)
        elif kind == "idle_prompt":
            clear_all()
    elif event == "Stop" and fields.get("background_tasks") == 0:
        spool_mod.clear_marker(pid, "notify", None, spool)
        spool_mod.clear_marker(pid, "question", None, spool)


def _run(argv: list[str]) -> None:
    data = sys.stdin.buffer.read(MAX_STDIN + 1)
    oversize = len(data) > MAX_STDIN
    if oversize:
        # read the rest unkept: claude writes the whole payload, and an unread pipe breaks
        while sys.stdin.buffer.read(1024 * 1024):
            pass
    if os.environ.get(BRIDGED_ENV):
        return
    payload: dict = {}
    if not oversize:
        payload = json.loads(data)
        if not isinstance(payload, dict):
            return
    event = argv[0] if argv else _str(payload.get("hook_event_name"))
    if not event:
        return
    agent_pid = procs.claude_ancestor()
    if agent_pid is None:
        return
    if event in POST_EVENTS and not spool_mod.has_markers(agent_pid):
        return
    now = datetime.now(UTC)
    agent_pid_start = procs.start_time(agent_pid)
    if oversize:
        record = base_record(event, agent_pid=agent_pid, agent_pid_start=agent_pid_start,
                             cwd=None, agent_session_id=None,
                             wm_session_id=_wm_session_id(os.environ),
                             fields={"oversize": True}, now=now)
    else:
        record = build_record(event, payload, os.environ, now, agent_pid=agent_pid,
                              agent_pid_start=agent_pid_start)
    update_markers(event, record)
    spool_mod.append(record)


def main(argv: list[str]) -> int:
    try:
        _run(argv)
    except Exception:  # noqa: BLE001, S110 - a hook failure must never reach claude
        pass
    return 0
