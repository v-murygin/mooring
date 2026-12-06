"""Claude's messages as chat items (docs/reference/chat-items.md). One converter reads both
sources: a transcript entry and a `claude -p` stream-json line share their shape (`type`, `uuid`,
`message.id`, `message.content` blocks), so an item seen live and again in a replay has one id.

The merge of a response written over several lines, the pairing of tool results with their calls
and the placing of subagent lines are adapted from claude-code-viewer (MIT, see THIRD_PARTY.md),
by way of the panel's former browser parser.

Ids: a prompt or a notice is its entry's `uuid`; a text or thinking block is
`<message.id>/<n>`, `n` counting that message's text and thinking blocks in order; a tool, plan,
todo or subagent item is its `tool_use` id; a subagent run whose file names no call is
`run:<agent id>`; the list the Task tools build is `tasks:<conversation>`.

`n` counts from the first line of a message this converter is fed, so a feed must start at a
message's first line: a feed that starts at its second line gives its blocks the ids of the
earlier ones. Two identical blocks in one message collapse to one, as the old browser chat did.

Pure: no files, no clock, and nothing here logs any value.
"""
import collections
import hashlib
import json
import re

from wm_agent.chat_items import FACT_KEYS, TEXT_MAX_CHARS, TODO_STATUSES, cut
from wm_agent.forkcut import is_prompt

# Entry types that become items or facts.
MAPPED_TYPES = frozenset({
    "user", "assistant", "system", "attachment", "summary", "custom-title", "ai-title",
})
# Entry types that carry nothing the chat shows: transcript metadata, and the stream-json lines
# the adapter reads for itself.
IGNORED_TYPES = frozenset({
    "api-request", "api-request-blob", "api-request-shape", "file-history-delta",
    "file-history-snapshot", "session-owner", "atis-latch", "tools-used", "cost-state",
    "data-flow-records", "last-prompt", "mode", "queue-operation", "agent-name", "agent-setting",
    "pr-link", "progress", "bridge-session", "permission-mode",
    "result", "rate_limit_event", "control_request", "control_response",
    "control_cancel_request", "keep_alive", "stream_event",
})
# `system` subtypes that show nothing: stream-json bookkeeping the adapter reads for itself, and
# the hook summary written after each turn.
IGNORED_SYSTEM = frozenset({
    "init", "status", "stop_hook_summary", "hook_started", "hook_response", "hook_progress",
    "thinking_tokens", "task_summary", "task_started", "task_progress", "task_notification",
    "commands_changed", "post_turn_summary", "files_persisted",
})

_KINDS = {
    "Read": "read",
    "Edit": "edit", "MultiEdit": "edit", "Write": "edit", "NotebookEdit": "edit",
    "Bash": "command", "BashOutput": "command", "KillShell": "command",
    "Grep": "search", "Glob": "search", "LS": "search",
    "WebFetch": "fetch", "WebSearch": "fetch",
}
SUBAGENT_TOOLS = ("Task", "Agent")
PLAN_TOOL = "ExitPlanMode"
TODO_TOOL = "TodoWrite"
TASK_TOOLS = ("TaskCreate", "TaskUpdate")

# One tool update's characters, over its title, `input` and `detail` when it starts and its
# output and diff when it ends: an update stays under 256 KiB even with every character escaped
# as a surrogate pair. Edit content travels in `detail`; `input` keeps a preview of it.
TOOL_CHARS = 16 * 1024
TITLE_CHARS = 1024
# Kept for `input` out of the budget when a `detail` is drawn instead, and for a result's
# output beside its diff.
INPUT_CHARS = 2048
PREVIEW_CHARS = 256
# The uuids a converter remembers to drop a line fed twice (the echo of a prompt, a line the
# bridge replays): a pass reads at most 4 MiB and no line with a uuid is under 256 bytes, so
# this outlasts any overlap of two reads.
SEEN_UUIDS = 16 * 1024
_EDIT_CONTENT = ("old_string", "new_string", "content", "new_source")

# The argument a tool call is known by: its title.
_KEY_ARGUMENT = {
    "Bash": "command", "Read": "file_path", "Edit": "file_path", "MultiEdit": "file_path",
    "Write": "file_path", "NotebookEdit": "notebook_path", "LS": "path", "Glob": "pattern",
    "Grep": "pattern", "Task": "description", "Agent": "description", "WebFetch": "url",
    "WebSearch": "query", "Skill": "skill",
}
_FILE_ATTACHMENTS = ("file", "edited_text_file", "compact_file_reference")
_TASK_CREATED = re.compile(r"Task #(\S+) created")
_TAG = re.compile(r"<[^>]*>")
_USER_SAID = "the user said:\n"
# A slash command's prompt is Claude Code's tag envelope, and its output a second one.
_COMMAND_NAME = re.compile(r"<command-name>([^<]*)</command-name>")
_COMMAND_ARGS = re.compile(r"<command-args>([^<]*)</command-args>")
_COMMAND_STDOUT = re.compile(r"^\s*<local-command-stdout>([\s\S]*)</local-command-stdout>\s*$")
_TAGS_ONLY = re.compile(r"^\s*(?:<([a-z][a-z-]*)>(?:(?!</\1>)[\s\S])*</\1>\s*)+$")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def tool_kind(name: str) -> str:
    """The neutral kind of one of Claude's tools."""
    if name.startswith("mcp__"):
        return "mcp"
    return _KINDS.get(name, "other")


def _str(value) -> str | None:
    return value if isinstance(value, str) else None


def _num(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


class _Budget:
    """Characters left for one item's strings; each string is also cut to `TEXT_MAX_CHARS`."""

    def __init__(self, chars: int) -> None:
        self.left = chars
        self.cut = False

    def text(self, value: str, limit: int | None = None) -> str:
        allowed = self.left if limit is None else min(self.left, limit)
        out, was_cut = cut(value, min(allowed, TEXT_MAX_CHARS))
        self.left -= len(out)
        self.cut |= was_cut
        return out

    def tree(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.tree(v) for v in value]
        if isinstance(value, dict):
            return {k: self.tree(v) for k, v in value.items()}
        return value


def _previewed(name: str, tool_input):
    """An edit's input with its content strings cut to a preview: the content is in `detail`."""
    if tool_kind(name) != "edit" or not isinstance(tool_input, dict):
        return tool_input, False
    was_cut = False

    def short(d: dict) -> dict:
        nonlocal was_cut
        out = dict(d)
        for key in _EDIT_CONTENT:
            if isinstance(out.get(key), str):
                out[key], c = cut(out[key], PREVIEW_CHARS)
                was_cut |= c
        return out

    out = short(tool_input)
    if isinstance(out.get("edits"), list):
        out["edits"] = [short(e) if isinstance(e, dict) else e for e in out["edits"]]
    return out, was_cut


def _title(name: str, tool_input) -> str:
    if not isinstance(tool_input, dict):
        return ""
    key = _KEY_ARGUMENT.get(name)
    value = tool_input.get(key) if key else None
    if isinstance(value, str):
        return value
    if name == TODO_TOOL and isinstance(tool_input.get("todos"), list):
        return f"{len(tool_input['todos'])} todos"
    if name == "AskUserQuestion" and isinstance(tool_input.get("questions"), list):
        first = tool_input["questions"][0] if tool_input["questions"] else None
        if isinstance(first, dict) and isinstance(first.get("header"), str):
            return first["header"]
    return ""


def _change(old, new) -> dict:
    return {"old": old if isinstance(old, str) else "", "new": new if isinstance(new, str) else ""}


def _path(name: str, i: dict) -> str | None:
    return _str(i.get("notebook_path") if name == "NotebookEdit" else i.get("file_path"))


def _detail(name: str, kind: str, i: dict) -> dict | None:
    if kind == "command":
        return {"command": i["command"]} if isinstance(i.get("command"), str) else None
    if kind == "read":
        return {"path": _str(i.get("file_path"))}
    if kind == "search":
        return {"pattern": _str(i.get("pattern")), "path": _str(i.get("path"))}
    if kind == "fetch":
        return {"url": _str(i.get("url"))} if name == "WebFetch" else {"query": _str(i.get("query"))}
    if kind == "mcp":
        server, _, tool = name[len("mcp__"):].partition("__")
        return {"server": server, "tool": tool}
    if kind == "edit":
        if name == "Edit":
            changes = [_change(i.get("old_string"), i.get("new_string"))]
        elif name == "MultiEdit":
            edits = i.get("edits") if isinstance(i.get("edits"), list) else []
            changes = [_change(e.get("old_string"), e.get("new_string"))
                       for e in edits if isinstance(e, dict)]
        elif name == "Write":
            changes = [_change("", i.get("content"))]
        else:
            changes = [_change("", i.get("new_source"))]
        return {"path": _path(name, i), "changes": changes}
    return None


def _diff(path: str | None, patch) -> str | None:
    """Claude's `structuredPatch` as unified diff text, or None for another shape."""
    if not isinstance(patch, list) or not patch:
        return None
    name = path or "file"
    lines = [f"--- {name}", f"+++ {name}"]
    for hunk in patch:
        if not isinstance(hunk, dict) or not isinstance(hunk.get("lines"), list) or not all(
                _num(hunk.get(k)) for k in ("oldStart", "oldLines", "newStart", "newLines")):
            return None
        lines.append(f"@@ -{hunk['oldStart']},{hunk['oldLines']} "
                     f"+{hunk['newStart']},{hunk['newLines']} @@")
        lines += [line for line in hunk["lines"] if isinstance(line, str)]
    return "\n".join(lines)


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif block.get("type") == "image":
            parts.append("[image]")
    return "\n".join(parts)


def _duration(ms: float) -> str:
    """A length of time as the chat prints it."""
    if ms < 1000:
        return f"{int(ms)}ms"
    tenths = round(ms / 100)
    if tenths < 600:
        return f"{tenths / 10:.1f}s"
    seconds = round(ms / 1000)
    return f"{seconds // 60}m {seconds % 60}s"


def _stats(result: dict) -> str | None:
    """A subagent's run as one short line: its time, tokens and tool uses."""
    parts = []
    if _num(result.get("totalDurationMs")):
        parts.append(_duration(result["totalDurationMs"]))
    if _num(result.get("totalTokens")):
        parts.append(f"{int(result['totalTokens'])} tokens")
    if _num(result.get("totalToolUseCount")):
        count = int(result["totalToolUseCount"])
        parts.append(f"{count} tool use{'' if count == 1 else 's'}")
    return ", ".join(parts) or None


def _command_label(text: str) -> str | None | bool:
    """A slash command's echo as its divider label: `/name args` for its prompt, the output for
    its stdout, None for an empty stdout (no item); False for text that is no echo."""
    if not text.lstrip().startswith("<"):
        return False
    name = _COMMAND_NAME.search(text) if _TAGS_ONLY.match(text) else None
    if name:
        command = name.group(1).strip()
        args = _COMMAND_ARGS.search(text)
        label = command if command.startswith("/") else f"/{command}"
        return f"{label} {args.group(1).strip()}" if args and args.group(1).strip() else label
    stdout = _COMMAND_STDOUT.match(text)
    if stdout:
        return _ANSI.sub("", stdout.group(1)).strip() or None
    return False


def _system_notice(e: dict) -> tuple[str, str] | None:
    """A `system` entry's notice kind and text, or None for one that shows nothing."""
    subtype, content = e.get("subtype"), _str(e.get("content"))
    if subtype in IGNORED_SYSTEM:
        return None
    if subtype == "compact_boundary":
        return "divider", content or "Conversation compacted"
    if subtype == "local_command":
        run = e.get("commandRun")
        command = run.get("command") if isinstance(run, dict) else None
        if isinstance(command, str) and command:
            return "divider", f"/{command}"
        return "divider", _TAG.sub("", content or "").strip() or "Local command"
    if subtype == "turn_duration":
        ms = e.get("durationMs")
        return "other", f"Turn took {_duration(ms)}" if _num(ms) else "Turn ended"
    if subtype == "informational":
        prefix = "Warning: " if e.get("level") == "warning" else ""
        return "other", prefix + (content or "")
    if subtype == "away_summary":
        return ("summary", content) if content else None
    if subtype == "api_error":
        attempt, most = e.get("retryAttempt"), e.get("maxRetries")
        if isinstance(attempt, int) and isinstance(most, int):
            return "error", f"API error, retry {attempt} of {most}"
        return "error", "API error"
    # `bridge_status`, the old entries without a subtype and any subtype not known here.
    return ("other", content) if content else None


def _attachment_label(a: dict) -> str | None:
    kind = a.get("type")
    if not isinstance(kind, str) or not kind:
        return None
    if kind in _FILE_ATTACHMENTS:
        name = a.get("displayPath") or a.get("filename")
    elif kind.startswith("hook_"):
        name = a.get("hookName")
    else:
        name = None
    return f"{kind} {name}" if isinstance(name, str) and name else kind


def _todos(raw) -> list[dict]:
    out = []
    for t in raw if isinstance(raw, list) else []:
        if not isinstance(t, dict) or not isinstance(t.get("content"), str) \
                or t.get("status") not in TODO_STATUSES:
            continue
        active = t.get("activeForm")
        out.append({"text": cut(t["content"])[0], "status": t["status"],
                    "active": cut(active)[0] if isinstance(active, str) else None})
    return out


def _block_key(block: dict) -> str:
    return hashlib.sha256(json.dumps(block, sort_keys=True).encode()).hexdigest()


class ClaudeItems:
    """Turns Claude's messages, one at a time, into chat item updates, and keeps the session's
    facts. `conversation` is the session's current main transcript id, the one a prompt may fork
    from; `set_conversation` changes it (after `/clear`). The list the Task tools build is keyed
    by the conversation, so it must be known before the first Task call: with None, the calls
    fed until it is set build the list `tasks:`."""

    def __init__(self, conversation: str | None) -> None:
        self._conversation = conversation
        # The last SEEN_UUIDS uuids fed, oldest first.
        self._seen_uuids: set[str] = set()
        self._seen_order: collections.deque[str] = collections.deque()
        # Per message id: the keys of the blocks seen and the count of text and thinking blocks,
        # kept for the message each owner (None for the main chain) is in.
        self._blocks: dict[str, set[str]] = {}
        self._counts: dict[str, int] = {}
        self._open: dict[str | None, str] = {}
        # The kind of each item made from a `tool_use`, by its id; a tool's name and path.
        self._kinds: dict[str, str] = {}
        self._tools: dict[str, tuple[str, str | None]] = {}
        self._runs: set[str] = set()
        # Task tool calls waiting for their result: id -> (name, input, conversation).
        self._task_calls: dict[str, tuple[str, dict, str]] = {}
        self._tasks: dict[str, list[dict]] = {}
        # Conversations whose Task list is not known from its start: no `tasks:` item for them.
        self._tasks_partial: set[str] = set()
        self._requests: set[str] = set()
        # Prompts that carry `fork_at`, by uuid, with the conversation they fork from.
        self._forks: dict[str, str | None] = {}
        self._custom_title: str | None = None
        self._ai_title: str | None = None
        self._facts = dict.fromkeys(FACT_KEYS)
        self._changed = False

    @property
    def conversation(self) -> str | None:
        return self._conversation

    def set_conversation(self, conversation: str | None) -> list[dict]:
        """Makes `conversation` the current one, and clears `fork_at` on the prompts of the
        others: a prompt of an older main file is no fork point."""
        self._conversation = conversation
        stale = sorted(u for u, conv in self._forks.items() if conv != conversation)
        for uuid in stale:
            del self._forks[uuid]
        return [{"op": "completed", "id": uuid, "fork_at": None} for uuid in stale]

    def feed(self, message: dict, *, parent: str | None = None, conversation: str | None = None,
             agent_type: str | None = None) -> list[dict]:
        """The updates of one transcript entry or stream-json line. `parent` is the call id a
        subagent file's meta names (a stream-json line names it in `parent_tool_use_id`): the
        lines go under that call, fed or not; a sidechain line with no call goes under the run
        `run:<agent id>`, made with `agent_type`. `conversation` is the main file the entry
        came from, by default the current one. Feed a main file's entries before those of its
        subagent files, and start at a message's first line."""
        if not isinstance(message, dict):
            return []
        kind = message.get("type")
        if kind not in MAPPED_TYPES:
            return []
        uuid = _str(message.get("uuid"))
        if kind != "assistant" and uuid is not None:
            if uuid in self._seen_uuids:
                return []
            self._seen(uuid)
        before = dict(self._facts)
        updates: list[dict] = []
        owner = self._parent(message, parent, agent_type, updates)
        main = owner is None and not message.get("isSidechain")
        conv = conversation if conversation is not None else self._conversation
        if kind == "assistant":
            self._assistant(message, owner, main, conv, updates)
        elif kind == "user":
            self._user(message, owner, conv, updates)
        elif kind == "system":
            self._system(message, owner, updates)
        elif kind == "attachment":
            self._attachment(message, owner, updates)
        elif kind == "summary":
            self._summary(message, owner, updates)
        elif main:
            self._fact_entry(message)
        if main and kind in ("assistant", "user", "system"):
            self._facts_of(message)
        if self._facts != before:
            self._changed = True
        return updates

    def seed_tasks(self, message: dict, conversation: str) -> None:
        """A main-file line before the replay's start: its Task tool calls and their results
        build the list `tasks:<conversation>`, and nothing goes out."""
        if not isinstance(message, dict) or message.get("isSidechain"):
            return
        m = message.get("message")
        content = m.get("content") if isinstance(m, dict) else None
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if message.get("type") == "assistant" and block.get("type") == "tool_use" \
                    and block.get("name") in TASK_TOOLS and isinstance(block.get("id"), str):
                raw = block.get("input")
                self._task_calls[block["id"]] = (block["name"], raw if isinstance(raw, dict)
                                                 else {}, conversation)
            elif message.get("type") == "user" and block.get("type") == "tool_result" \
                    and isinstance(block.get("tool_use_id"), str):
                call = self._task_calls.pop(block["tool_use_id"], None)
                if call is not None and block.get("is_error") is not True:
                    raw = message.get("toolUseResult", message.get("tool_use_result"))
                    self._task_result(call, raw if isinstance(raw, dict) else {},
                                      _result_text(block.get("content")))

    def seed_lines(self, lines: list[str] | None, conversation: str) -> None:
        """`seed_tasks` for each of a main file's lines before where the feed starts, as
        `transcript.task_lines` gives them; None marks the conversation's list unknown."""
        if lines is None:
            self.tasks_partial(conversation)
            return
        for line in lines:
            try:
                message = json.loads(line)
            except (ValueError, RecursionError):
                continue
            self.seed_tasks(message, conversation)

    def restart(self, conversation: str) -> None:
        """A main file read again from its start (it was rewritten): what its lines built is
        forgotten, so they build it again and nothing doubles."""
        self._tasks.pop(conversation, None)
        self._tasks_partial.discard(conversation)
        self._task_calls = {k: v for k, v in self._task_calls.items() if v[2] != conversation}
        last = self._open.pop(None, None)
        self._blocks.pop(last, None)
        self._counts.pop(last, None)
        self._seen_uuids.clear()
        self._seen_order.clear()

    def tasks_partial(self, conversation: str) -> None:
        """The Task calls of `conversation` before the replay could not all be read: its list
        is not known, so this converter sends none."""
        self._tasks_partial.add(conversation)

    def request(self, tool_use_id: str, request_id: str | None) -> list[dict]:
        """The update that sets the request Claude waits for on a tool or plan, or clears it;
        none for a subagent or todo item, whose card shows the tool's name alone."""
        if self._kinds.get(tool_use_id) in ("subagent", "todo"):
            return []
        if request_id is None:
            self._requests.discard(tool_use_id)
        else:
            self._requests.add(tool_use_id)
        return [{"op": "completed", "id": tool_use_id, "request_id": request_id}]

    def cancel_requests(self) -> list[dict]:
        """Clears every request this converter set."""
        out = [{"op": "completed", "id": i, "request_id": None} for i in sorted(self._requests)]
        self._requests.clear()
        return out

    def facts(self) -> dict:
        """The session's facts, None where unknown."""
        return dict(self._facts)

    def facts_changed(self) -> bool:
        """True once after the facts changed."""
        changed, self._changed = self._changed, False
        return changed

    def _seen(self, uuid: str) -> None:
        self._seen_uuids.add(uuid)
        self._seen_order.append(uuid)
        if len(self._seen_order) > SEEN_UUIDS:
            self._seen_uuids.discard(self._seen_order.popleft())

    def _parent(self, message: dict, parent: str | None, agent_type: str | None,
                updates: list[dict]) -> str | None:
        """The item a line goes under: the call its file or line names, whether that call was
        fed or not (a file read before its call, a resume that starts after it), else, for a
        sidechain line, the run of its agent id. A call not fed yet starts as a `subagent`
        item without a title, which the call fills in; a run takes `agent_type` as its title."""
        call = parent if parent is not None else _str(message.get("parent_tool_use_id"))
        agent = _str(message.get("agentId"))
        if call is not None:
            owner = call
        elif agent and message.get("isSidechain"):
            owner = f"run:{agent}"
        else:
            return None
        if owner not in self._runs and self._kinds.get(owner) != "subagent":
            self._runs.add(owner)
            start = {"op": "started", "id": owner, "kind": "subagent"}
            if agent_type:
                start["agent_type"] = agent_type
                if call is None:
                    start["title"] = agent_type
            updates.append(start)
        return owner

    def _assistant(self, e: dict, owner: str | None, main: bool, conv: str | None,
                   updates: list[dict]) -> None:
        m = e.get("message")
        if not isinstance(m, dict):
            return
        content = m.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        if not isinstance(content, list):
            return
        msg_id = _str(m.get("id")) or _str(e.get("uuid"))
        if msg_id is None:
            return
        last = self._open.get(owner)
        if last != msg_id:
            # A new message of this owner: the last one's lines are all in.
            self._blocks.pop(last, None)
            self._counts.pop(last, None)
            self._open[owner] = msg_id
        seen = self._blocks.setdefault(msg_id, set())
        at = _str(e.get("timestamp"))
        for block in content:
            if not isinstance(block, dict):
                continue
            key = _block_key(block)
            if key in seen:
                continue
            seen.add(key)
            btype = block.get("type")
            if btype in ("text", "thinking"):
                text = block.get("text" if btype == "text" else "thinking")
                n = self._counts.get(msg_id, 0)
                self._counts[msg_id] = n + 1
                if not isinstance(text, str) or text == "":
                    continue
                body, was_cut = cut(text)
                item = {"op": "started", "id": f"{msg_id}/{n}",
                        "kind": "message" if btype == "text" else "thinking", "text": body}
                if was_cut:
                    item["truncated"] = True
                updates.append(self._place(item, owner, at))
            elif btype == "tool_use" and isinstance(block.get("id"), str) \
                    and isinstance(block.get("name"), str):
                updates.append(self._place(self._tool_use(block, main, conv), owner, at))
            elif btype in ("tool_result", "redacted_thinking"):
                continue
            elif isinstance(btype, str):
                updates.append(self._place(
                    {"op": "started", "id": f"{msg_id}/{btype}/{key[:12]}", "kind": "notice",
                     "notice_kind": "other", "text": cut(btype)[0]}, owner, at))

    def _tool_use(self, block: dict, main: bool, conv: str | None) -> dict:
        tool_id, name = block["id"], block["name"]
        raw = block.get("input")
        tool_input = raw if isinstance(raw, dict) else {}
        if name in SUBAGENT_TOOLS:
            self._kinds[tool_id] = "subagent"
            item = {"op": "started", "id": tool_id, "kind": "subagent",
                    "title": cut(_title(name, tool_input))[0], "status": "running"}
            agent = tool_input.get("subagent_type")
            if isinstance(agent, str) and agent:
                item["agent_type"] = agent
            return item
        if name == PLAN_TOOL:
            self._kinds[tool_id] = "plan"
            text, was_cut = cut(_str(tool_input.get("plan")) or "")
            item = {"op": "started", "id": tool_id, "kind": "plan", "text": text,
                    "status": "running"}
            if was_cut:
                item["truncated"] = True
            return item
        if name == TODO_TOOL:
            self._kinds[tool_id] = "todo"
            return {"op": "started", "id": tool_id, "kind": "todo",
                    "todos": _todos(tool_input.get("todos")), "status": "running"}
        self._kinds[tool_id] = "tool"
        self._tools[tool_id] = (name, _path(name, tool_input))
        if name in TASK_TOOLS and main:
            self._task_calls[tool_id] = (name, tool_input, conv or "")
        kind = tool_kind(name)
        title = _Budget(TITLE_CHARS)
        item = {"op": "started", "id": tool_id, "kind": "tool", "name": name, "tool_kind": kind,
                "title": title.text(_title(name, tool_input))}
        left = TOOL_CHARS - TITLE_CHARS
        detail, detail_budget = _detail(name, kind, tool_input), _Budget(left - INPUT_CHARS)
        if detail is not None:
            item["detail"] = detail_budget.tree(detail)
        previewed, preview_cut = _previewed(name, raw if raw is not None else {})
        input_budget = _Budget(INPUT_CHARS + detail_budget.left)
        item["input"] = input_budget.tree(previewed)
        if title.cut or detail_budget.cut or input_budget.cut or preview_cut:
            item["truncated"] = True
        item["status"] = "running"
        return item

    def _user(self, e: dict, owner: str | None, conv: str | None, updates: list[dict]) -> None:
        if e.get("isMeta"):
            return
        m = e.get("message")
        if not isinstance(m, dict):
            return
        content = m.get("content")
        blocks = [content] if isinstance(content, str) else content
        if not isinstance(blocks, list):
            return
        at = _str(e.get("timestamp"))
        uuid = _str(e.get("uuid"))
        parts: list[str] = []
        images: list[dict] = []
        other = False
        for n, block in enumerate(blocks):
            if isinstance(block, str):
                parts.append(block)
                other = True
            elif not isinstance(block, dict):
                continue
            elif block.get("type") == "tool_result":
                self._result(e, block, owner, conv, at, updates)
            elif block.get("type") == "text" and isinstance(block.get("text"), str):
                parts.append(block["text"])
                other = True
            elif block.get("type") == "image":
                source = block.get("source")
                mime = source.get("media_type") if isinstance(source, dict) else None
                images.append({"mime": mime if isinstance(mime, str) else "image"})
                other = True
            elif block.get("type") == "document":
                parts.append("[document]")
                other = True
            elif isinstance(block.get("type"), str) and uuid is not None:
                updates.append(self._place(
                    {"op": "started", "id": f"{uuid}/{n}", "kind": "notice",
                     "notice_kind": "other", "text": cut(block["type"])[0]}, owner, at))
        if not other or uuid is None:
            return
        joined = "\n".join(parts)
        if e.get("isCompactSummary"):
            self._notice(uuid, "summary", joined, owner, at, updates)
            return
        label = _command_label(joined) if not images else False
        if label is not False:
            if label is not None:
                self._notice(uuid, "divider", label, owner, at, updates)
            return
        text, was_cut = cut(joined)
        if text == "" and not images:
            return
        item = {"op": "started", "id": uuid, "kind": "user", "text": text}
        if images:
            item["images"] = images
        if owner is None and conv == self._conversation and is_prompt(e):
            item["fork_at"] = uuid
            self._forks[uuid] = conv
        if was_cut:
            item["truncated"] = True
        updates.append(self._place(item, owner, at))

    def _result(self, e: dict, block: dict, owner: str | None, conv: str | None,
                at: str | None, updates: list[dict]) -> None:
        tool_id = block.get("tool_use_id")
        if not isinstance(tool_id, str) or not tool_id:
            return
        raw = e.get("toolUseResult", e.get("tool_use_result"))
        result = raw if isinstance(raw, dict) else {}
        is_error = block.get("is_error") is True
        kind = self._kinds.get(tool_id)
        name, path = self._tools.get(tool_id, (None, None))
        text = _result_text(block.get("content"))
        status = "error" if is_error else "done"
        update = {"op": "completed", "id": tool_id}
        if tool_kind(name or "") == "command" and isinstance(result.get("stdout"), str):
            text = result["stdout"]
            stderr = result.get("stderr")
            if isinstance(stderr, str) and stderr:
                text = f"{text}\n\nstderr:\n{stderr}" if text else f"stderr:\n{stderr}"
            if result.get("interrupted") is True:
                status = "cancelled"
        if kind == "subagent" and not is_error:
            stats = _stats(result)
            if stats:
                text = f"{text}\n\n{stats}" if text else stats
        update["status"] = status
        if at is not None:
            update["ended_at"] = at
        # A tool's output and diff share its update's budget; a subagent's output has its own.
        budget = _Budget(TEXT_MAX_CHARS if kind == "subagent" else TOOL_CHARS)
        if tool_kind(name or "") == "edit" and not is_error:
            diff = _diff(_str(result.get("filePath")) or path, result.get("structuredPatch"))
            if diff is not None:
                update["detail"] = {"path": _str(result.get("filePath")) or path,
                                    "diff": budget.text(diff, TOOL_CHARS - INPUT_CHARS)}
                if budget.cut:
                    update["truncated"] = True
        if kind not in ("plan", "todo"):
            budget.cut = False
            body = budget.text(text)
            truncated = budget.cut or block.get("truncated") is True \
                or result.get("truncated") is True
            update["output"] = {"text": body, "truncated": truncated, "is_error": is_error}
        updates.append(update)
        if kind == "plan" and is_error:
            content = _result_text(block.get("content"))
            if _USER_SAID in content:
                feedback = content.split(_USER_SAID, 1)[1].strip()
                if feedback:
                    self._notice(f"{tool_id}/feedback", "other", feedback, owner, at, updates)
        call = self._task_calls.pop(tool_id, None)
        if call is not None and not is_error:
            todo = self._task_result(call, result, _result_text(block.get("content")))
            if todo is not None:
                updates.append(todo)

    def _task_result(self, call: tuple[str, dict, str], result: dict, text: str) -> dict | None:
        """The Task tools' list after one successful call, or None when it did not change."""
        name, tool_input, conv = call
        tasks = self._tasks.setdefault(conv, [])
        if name == "TaskCreate":
            task = result.get("task")
            task_id = task.get("id") if isinstance(task, dict) else None
            if not isinstance(task_id, str):
                found = _TASK_CREATED.search(text)
                task_id = found.group(1) if found else None
            subject = tool_input.get("subject")
            if task_id is None or not isinstance(subject, str) \
                    or any(t["id"] == task_id for t in tasks):
                # a task seeded and then fed again (an adapter made again, a replay) is one
                return None
            active = tool_input.get("activeForm")
            tasks.append({"id": task_id, "text": subject, "status": "pending",
                          "active": active if isinstance(active, str) else None})
        else:
            if result.get("success") is False:
                return None
            task = next((t for t in tasks if t["id"] == tool_input.get("taskId")), None)
            if task is None:
                return None
            status = tool_input.get("status")
            if status == "deleted":
                tasks.remove(task)
            else:
                if status in TODO_STATUSES:
                    task["status"] = status
                elif status is not None:
                    return None
                if isinstance(tool_input.get("subject"), str):
                    task["text"] = tool_input["subject"]
                if isinstance(tool_input.get("activeForm"), str):
                    task["active"] = tool_input["activeForm"]
        if conv in self._tasks_partial:
            return None
        todos = [{"text": cut(t["text"])[0], "status": t["status"],
                  "active": cut(t["active"])[0] if t["active"] is not None else None}
                 for t in tasks]
        return {"op": "started", "id": f"tasks:{conv}", "kind": "todo", "todos": todos}

    def _system(self, e: dict, owner: str | None, updates: list[dict]) -> None:
        if e.get("isMeta"):
            return
        notice = _system_notice(e)
        uuid = _str(e.get("uuid"))
        if notice is None or uuid is None:
            return
        self._notice(uuid, *notice, owner, _str(e.get("timestamp")), updates)

    def _attachment(self, e: dict, owner: str | None, updates: list[dict]) -> None:
        a, uuid = e.get("attachment"), _str(e.get("uuid"))
        label = _attachment_label(a) if isinstance(a, dict) else None
        if label is not None and uuid is not None:
            self._notice(uuid, "attachment", label, owner, _str(e.get("timestamp")), updates)

    def _summary(self, e: dict, owner: str | None, updates: list[dict]) -> None:
        text = _str(e.get("summary"))
        if not text:
            return
        leaf = _str(e.get("leafUuid")) or _block_key({"summary": text})[:16]
        notice_id = f"summary:{leaf}"
        if notice_id in self._seen_uuids:
            return
        self._seen(notice_id)
        self._notice(notice_id, "summary", text, owner, None, updates)

    def _notice(self, notice_id: str, kind: str, text: str, owner: str | None, at: str | None,
                updates: list[dict]) -> None:
        body, was_cut = cut(text)
        item = {"op": "started", "id": notice_id, "kind": "notice", "notice_kind": kind,
                "text": body}
        if was_cut:
            item["truncated"] = True
        updates.append(self._place(item, owner, at))

    @staticmethod
    def _place(item: dict, owner: str | None, at: str | None) -> dict:
        if owner is not None:
            item["parent"] = owner
        if at is not None:
            item["started_at"] = at
        return item

    def _fact_entry(self, e: dict) -> None:
        kind = e.get("type")
        if kind == "custom-title" and isinstance(e.get("customTitle"), str):
            self._custom_title = e["customTitle"]
        elif kind == "ai-title" and isinstance(e.get("aiTitle"), str):
            self._ai_title = e["aiTitle"]
        self._facts["title"] = self._custom_title or self._ai_title

    def _facts_of(self, e: dict) -> None:
        kind = e.get("type")
        if kind == "assistant":
            m = e.get("message")
            model = m.get("model") if isinstance(m, dict) else None
            if not isinstance(model, str) or model in ("", "<synthetic>"):
                return
            self._facts["model"] = model
            usage = m.get("usage")
            if isinstance(usage, dict):
                self._facts["context_tokens"] = sum(
                    v for v in (usage.get("input_tokens"), usage.get("cache_creation_input_tokens"),
                                usage.get("cache_read_input_tokens"))
                    if isinstance(v, int) and not isinstance(v, bool))
        elif kind == "system":
            subtype = e.get("subtype")
            if subtype == "compact_boundary":
                self._facts["context_tokens"] = None
            elif subtype == "init" and isinstance(e.get("model"), str) and e["model"]:
                self._facts["model"] = e["model"]
