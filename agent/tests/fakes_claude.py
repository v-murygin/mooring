"""A scripted Claude Code stream-json peer for adapter tests. It speaks lines and runs no process.

The lines follow what `claude -p --input-format stream-json --output-format stream-json --verbose
--permission-prompt-tool stdio` 2.1.337 writes, trimmed to the fields the adapter reads, with
ids, paths and the account replaced. The echoed prompt (`echoed_prompt`) is the shape
`--replay-user-messages` is expected to write; no recorded run has it yet."""
import json
from pathlib import Path

from wm_agent import chat_items
from wm_agent.adapters import AgentEvent, Outgoing
from wm_agent.agents_probe import Catalog
from wm_agent.argv import EFFORTS

SESSION = "00000000-0000-4000-8000-000000000001"
VERSION = "2.1.337"
MODEL = "claude-opus-5-5"
RESETS_AT = 1796434200

# Text that must never reach an event: a prompt, tool input and the turn's own output.
PROMPT = "Run ls and write notes.txt"
COMMAND = "touch secret-file.txt"
FILE_CONTENT = "the secret file body"
PLAN = "# Plan\nAppend greet() to app.py"
REPLY = "I created secret-file.txt for you."
TEXTS = (PROMPT, COMMAND, FILE_CONTENT, PLAN, REPLY)


def _line(obj: dict) -> str:
    return json.dumps(obj, separators=(",", ":"))


def hook_started() -> str:
    return _line({"type": "system", "subtype": "hook_started", "hook_name": "SessionStart:startup",
                  "hook_event": "SessionStart", "session_id": SESSION})


COMMANDS = [{"name": "compact", "description": "Compact the conversation",
             "argumentHint": "<instructions>"},
            {"name": "review", "description": "Review a pull request", "argumentHint": ""}]
SONNET = "claude-sonnet-5-5"
MODELS = [
    {"value": "default", "resolvedModel": MODEL, "displayName": "Default (recommended)",
     "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
    {"value": "opus", "resolvedModel": MODEL, "displayName": "Opus", "supportsEffort": True,
     "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
    {"value": "sonnet", "resolvedModel": SONNET, "displayName": "Sonnet",
     "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high"]},
]


def initialize_response(request_id: str, mode: str = "default", commands: list = COMMANDS,
                        models: list = MODELS) -> str:
    return _line({"type": "control_response", "response": {
        "subtype": "success", "request_id": request_id,
        "response": {
            "commands": commands, "models": models,
            "account": {"email": "user@example.com", "subscriptionType": "max"},
            "pid": 4242, "claude_code_version": VERSION, "current_permission_mode": mode,
            "session_state": "idle"}}})


def control_success(request_id: str, body: dict | None = None) -> str:
    """Claude's answer to a control request of the client's."""
    return _line({"type": "control_response", "response": {
        "subtype": "success", "request_id": request_id, "response": body or {}}})


def control_error(request_id: str, error: str = "Cannot set permission mode") -> str:
    return _line({"type": "control_response", "response": {
        "subtype": "error", "request_id": request_id, "error": error}})


def usage_response(request_id: str, five: float = 63.0, seven: float = 15.0,
                   five_resets: str | None = "2026-12-05T10:00:00+00:00",
                   seven_resets: str | None = "2026-12-09T08:00:00+00:00") -> str:
    """The answer to `get_usage`: `utilization` in percent, `resets_at` an ISO time."""
    return control_success(request_id, {
        "subscription_type": "max",
        "rate_limits": {"five_hour": {"utilization": five, "resets_at": five_resets},
                        "seven_day": {"utilization": seven, "resets_at": seven_resets}},
        "extra_usage": None,
        "limits": [{"kind": "five_hour", "percent": five, "resets_at": five_resets,
                    "severity": "normal"}]})


def status(mode: str) -> str:
    return _line({"type": "system", "subtype": "status", "status": None, "permissionMode": mode,
                  "session_id": SESSION})


def commands_changed(commands: list) -> str:
    return _line({"type": "system", "subtype": "commands_changed", "commands": commands,
                  "session_id": SESSION})


def system_init(mode: str = "default", model: str = MODEL, session: str = SESSION) -> str:
    return _line({"type": "system", "subtype": "init", "cwd": "/work/proj", "session_id": session,
                  "model": model, "permissionMode": mode, "claude_code_version": VERSION,
                  "apiKeySource": "none"})


def can_use_tool(request_id: str, tool_name: str, tool_input: dict,
                 suggestions: list | None = None, **extra) -> str:
    request = {"subtype": "can_use_tool", "tool_name": tool_name, "display_name": tool_name,
               "input": tool_input, "tool_use_id": f"toolu_{request_id}", **extra}
    if suggestions is not None:
        request["permission_suggestions"] = suggestions
    return _line({"type": "control_request", "request_id": request_id, "request": request})


def bash(request_id: str, suggestions: list | None = None) -> str:
    return can_use_tool(request_id, "Bash", {"command": COMMAND, "description": "Create a file"},
                        suggestions)


BASH_SUGGESTIONS = [
    {"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": COMMAND}],
     "behavior": "allow", "destination": "localSettings"},
    {"type": "setMode", "mode": "acceptEdits", "destination": "session"},
]

QUESTIONS = [
    {"question": "Which color do you prefer?", "header": "Color", "multiSelect": False,
     "options": [{"label": "Red", "description": "Pick red."},
                 {"label": "Blue", "description": "Pick blue."}]},
    {"question": "Which sizes?", "header": "Size", "multiSelect": True,
     "options": [{"label": "S", "description": "Small."},
                 {"label": "L", "description": "Large."}]},
]


def ask_user_question(request_id: str, questions: list = QUESTIONS) -> str:
    return can_use_tool(request_id, "AskUserQuestion", {"questions": questions},
                        requires_user_interaction=True)


def exit_plan_mode(request_id: str) -> str:
    return can_use_tool(request_id, "ExitPlanMode",
                        {"plan": PLAN, "planFilePath": "/home/user/.claude/plans/plan.md"},
                        requires_user_interaction=True)


def write_file(request_id: str) -> str:
    return can_use_tool(request_id, "Write",
                        {"file_path": "/work/proj/notes.txt", "content": FILE_CONTENT},
                        [{"type": "setMode", "mode": "acceptEdits", "destination": "session"}])


def other_control_request(request_id: str) -> str:
    return _line({"type": "control_request", "request_id": request_id,
                  "request": {"subtype": "hook_callback", "callback_id": "cb-1", "input": {}}})


def cancel(request_id: str) -> str:
    return _line({"type": "control_cancel_request", "request_id": request_id})


def rate_limit(status: str = "allowed", resets_at: int = RESETS_AT, kind: str = "five_hour",
               five: float = 0.64, seven: float | None = None,
               error_code: str | None = None) -> str:
    """`utilization` from 0 to 1; the top-level `resetsAt` is the window `kind`'s."""
    windows = {"five_hour": {"utilization": five, "status": status}}
    if seven is not None:
        windows["seven_day"] = {"utilization": seven, "status": "allowed"}
    info = {"status": status, "resetsAt": resets_at, "rateLimitType": kind,
            "unifiedWindows": windows}
    if error_code is not None:
        info["errorCode"] = error_code
    return _line({"type": "rate_limit_event", "rate_limit_info": info, "session_id": SESSION})


def assistant_text(text: str = REPLY, msg_id: str = "msg_text",
                   parent_tool_use_id: str | None = None) -> str:
    """One text block of a response; Claude writes each block on a line of its own, with the
    response's `message.id`."""
    return _line({"type": "assistant", "message": {
        "id": msg_id, "role": "assistant", "model": MODEL,
        "content": [{"type": "text", "text": text}]},
        "parent_tool_use_id": parent_tool_use_id, "session_id": SESSION,
        "uuid": f"{msg_id}-line"})


def assistant_tool_use(tool_use_id: str, name: str, tool_input: dict,
                       msg_id: str = "msg_tool") -> str:
    """A `tool_use` block; a `can_use_tool` request for it names the same `tool_use_id`."""
    return _line({"type": "assistant", "message": {
        "id": msg_id, "role": "assistant", "model": MODEL,
        "content": [{"type": "tool_use", "id": tool_use_id, "name": name,
                     "input": tool_input}]},
        "parent_tool_use_id": None, "session_id": SESSION, "uuid": f"{tool_use_id}-line"})


def tool_result(text: str = FILE_CONTENT, tool_use_id: str = "toolu_x",
                is_error: bool = False) -> str:
    return _line({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tool_use_id, "content": text,
         "is_error": is_error}]},
        "parent_tool_use_id": None, "session_id": SESSION, "uuid": f"{tool_use_id}-result"})


PROMPT_UUID = "00000000-0000-4000-8000-0000000000a1"


def echoed_prompt(text: str = PROMPT, uuid: str = PROMPT_UUID) -> str:
    """A prompt as `--replay-user-messages` writes it back: with its transcript uuid."""
    return _line({"type": "user", "message": {"role": "user", "content": text},
                  "parent_tool_use_id": None, "session_id": SESSION, "uuid": uuid,
                  "isReplay": True})


def compact_boundary() -> str:
    return _line({"type": "system", "subtype": "compact_boundary", "session_id": SESSION,
                  "uuid": "00000000-0000-4000-8000-0000000000c1",
                  "compact_metadata": {"trigger": "manual", "pre_tokens": 1000}})


def result(subtype: str = "success", is_error: bool = False, text: str | None = REPLY,
           errors: list | None = None) -> str:
    return _line({"type": "result", "subtype": subtype, "is_error": is_error, "result": text,
                  "num_turns": 2, "session_id": SESSION, "total_cost_usd": 0.01,
                  "errors": errors})


class ClaudePeer:
    """Plays Claude Code against an adapter and keeps everything the adapter gave back."""

    def __init__(self, adapter) -> None:
        self.adapter = adapter
        self.written: list[dict] = []
        self.events: list[AgentEvent] = []
        self.acks: list[dict] = []
        # The chat item updates, each checked, and every facts the adapter gave.
        self.items: list[dict] = []
        self.facts: list[dict] = []

    def take(self, out: Outgoing) -> Outgoing:
        self.written += [json.loads(line) for line in out.lines]
        self.events += out.events
        self.acks += out.acks
        for update in out.items:
            chat_items.check(update)
        self.items += out.items
        if out.facts is not None:
            self.facts.append(out.facts)
        return out

    def item(self, item_id: str) -> dict:
        """The item `item_id` as the updates so far make it, merged in order."""
        merged: dict = {}
        for update in self.items:
            if update["id"] == item_id:
                merged.update({k: v for k, v in update.items() if k != "op"})
        assert merged, item_id
        return merged

    def send(self, *lines: str) -> None:
        for line in lines:
            self.take(self.adapter.on_line(line))

    def replay(self, *lines: str) -> None:
        """Lines the bridge replays to an adopted adapter: they ran before the restart."""
        for line in lines:
            self.take(self.adapter.on_line(line, replayed=True))

    def start(self) -> None:
        """`begin`, then the CLI's answer to its `initialize`."""
        self.take(self.adapter.begin())
        self.send(hook_started(), initialize_response(self.written[-1]["request_id"]))

    def turn(self, text: str = PROMPT, ack: str = "a-prompt") -> None:
        """A prompt and the `init` line Claude writes once the turn starts."""
        self.take(self.adapter.prompt(text, ack))
        self.send(system_init())

    def requested(self, subtype: str) -> str:
        """The id of the last control request of `subtype` the adapter wrote."""
        found = [w["request_id"] for w in self.written if w.get("type") == "control_request"
                 and w["request"]["subtype"] == subtype]
        assert found, subtype
        return found[-1]

    def of(self, event_type: str) -> list[AgentEvent]:
        return [e for e in self.events if e.type == event_type]

    def response_to(self, request_id: str) -> dict:
        """The one `control_response` the adapter wrote for Claude's request."""
        found = [w["response"] for w in self.written if w.get("type") == "control_response"
                 and w["response"]["request_id"] == request_id]
        assert len(found) == 1, found
        return found[0]


def catalog(folder: Path, models=("opus", "fable", "sonnet", "haiku"),
            resolved: dict | None = None) -> Catalog:
    """A catalog whose `agents.json` in `folder` lists `models` for Claude, each with every
    effort level, and `resolved`, the model ids Claude reports for them; it never probes."""
    path = folder / "agents.json"
    entry = {"agent": "claude", "version": VERSION, "signed_in": True,
             "models": [{"value": m, "label": m, "efforts": list(EFFORTS)} for m in models],
             "default_model": models[0]}
    if resolved is not None:
        entry["resolved"] = resolved
    path.write_text(json.dumps([entry]))
    return Catalog(path, {"claude": (lambda _: None, lambda: None)})
