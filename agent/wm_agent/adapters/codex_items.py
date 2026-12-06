"""Codex's thread items as chat items (docs/reference/chat-items.md#codex), live from the
`item/*` notifications of `codex app-server` and from a `thread/read` answer, one converter for
both.

The item mapping follows happy's `sessionProtocolMapper.ts` and herder's `codex/session.rs`
(docs: agent/THIRD_PARTY.md); the shapes are those of the pinned schema.

- An item's id is Codex's item id, the same live and from `thread/read`. A turn's plan list is
  `plan:<turn id>`, a notice the adapter adds `notice:<turn id>:<key>`, the key that of the
  request it is about, so an adapter that takes over the process makes the same id.
- `turn` is the id of the turn's first `userMessage` item: the prompt that opened it.
- Live, `item/started` gives a `started` update, `item/completed` a `completed` one with every
  field, so it also makes an item whose start was not seen; the deltas append to a message,
  a reasoning or a plan item. A `thread/read` answer gives one `completed` update per item, but
  a `started` one for an item still running in a running turn.
- A command's output is the aggregated output of its completion; its output deltas are not
  streamed.
- A tool still running when its turn ends interrupted or failed ends `cancelled` or `error`
  (`end_tools`): Codex may send no `item/completed` for it.
- Nothing here logs or stores a value; items are for the one viewer.
"""
import json
import mimetypes
from datetime import UTC, datetime

from wm_agent.adapters.jsonrpc import Notification
from wm_agent.chat_items import FACT_KEYS, TEXT_MAX_CHARS, cut

# A tool update's strings, so each stays well under 256 KiB however it is escaped.
TITLE_MAX = 512
STRING_MAX = 4096
DIFF_MAX = 14336
OUTPUT_MAX = 16384
# The most turns whose prompt id is kept for `turn`, the oldest dropped first.
TURNS_MAX = 1024

STATUS = {"inProgress": "running", "completed": "done", "failed": "error",
          "declined": "cancelled", "interrupted": "cancelled"}
STEP_STATUS = {"pending": "pending", "inProgress": "in_progress", "completed": "completed"}
COMPACTED = "Context compacted"
STREAMED = ("agentMessage", "reasoning", "plan")


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _time(ms: object) -> str | None:
    if not isinstance(ms, int) or isinstance(ms, bool) or ms <= 0:
        return None
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat()


def _cut_strings(value: object, limit: int) -> tuple[object, bool]:
    """`value` with each string inside it cut to `limit`, and whether one was cut."""
    if isinstance(value, str):
        return cut(value, limit)
    if isinstance(value, list):
        pairs = [_cut_strings(v, limit) for v in value]
        return [v for v, _ in pairs], any(c for _, c in pairs)
    if isinstance(value, dict):
        pairs = {k: _cut_strings(v, limit) for k, v in value.items()}
        return {k: v for k, (v, _) in pairs.items()}, any(c for _, c in pairs.values())
    return value, False


def _output(text: str, is_error: bool) -> dict:
    shown, truncated = cut(text, OUTPUT_MAX)
    return {"text": shown, "truncated": truncated, "is_error": is_error}


def _user_text(content: object) -> tuple[str, list[dict]]:
    texts, images = [], []
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind == "text" and isinstance(part.get("text"), str):
            texts.append(part["text"])
        elif kind == "image":
            url = _str(part.get("url")) or ""
            mime = url[5:].split(";", 1)[0] if url.startswith("data:") else ""
            images.append({"mime": mime or "image/*"})
        elif kind == "localImage":
            guessed, _ = mimetypes.guess_type(_str(part.get("path")) or "")
            images.append({"mime": guessed or "image/*"})
    return "\n".join(texts), images


def _reasoning_text(item: dict) -> str:
    """A reasoning item's visible text: its summary, or its raw content when it has none."""
    summary = [s for s in item.get("summary") or [] if isinstance(s, str)]
    content = [s for s in item.get("content") or [] if isinstance(s, str)]
    return "\n\n".join(summary or content)


def _unified(change: dict) -> str:
    """A change's diff as unified diff text: Codex gives an added or deleted file's content
    and an updated file's diff."""
    diff = _str(change.get("diff")) or ""
    kind = change.get("kind", {}).get("type") if isinstance(change.get("kind"), dict) else None
    if kind not in ("add", "delete"):
        return diff
    lines = diff.splitlines()
    sign = "+" if kind == "add" else "-"
    head = f"@@ -0,0 +1,{len(lines)} @@" if kind == "add" else f"@@ -1,{len(lines)} +0,0 @@"
    return "\n".join([head, *(sign + line for line in lines)]) + "\n"


def _changes_detail(changes: object) -> tuple[dict, list[dict], bool]:
    """A file change's `detail` `{path, diff}`, its `input` and whether the diff was cut."""
    changes = [c for c in changes if isinstance(c, dict) and isinstance(c.get("path"), str)] \
        if isinstance(changes, list) else []
    paths = [c["path"] for c in changes]
    if len(changes) == 1:
        diff = _unified(changes[0])
    else:
        diff = "".join(f"--- a/{c['path']}\n+++ b/{c['path']}\n{_unified(c)}" for c in changes)
    diff, cut_diff = cut(diff, DIFF_MAX)
    path, cut_path = cut(", ".join(paths), STRING_MAX)
    kinds = [{"path": c["path"], "kind": c["kind"].get("type")
              if isinstance(c.get("kind"), dict) else None} for c in changes]
    shown, cut_input = _cut_strings({"changes": kinds}, STRING_MAX)
    return {"path": path, "diff": diff}, [shown], cut_diff or cut_path or cut_input


def _mcp_output(item: dict) -> dict | None:
    error = item.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return _output(error["message"], True)
    result = item.get("result")
    if not isinstance(result, dict):
        return None
    texts = [c["text"] for c in result.get("content") or []
             if isinstance(c, dict) and isinstance(c.get("text"), str)]
    if texts:
        return _output("\n".join(texts), item.get("status") == "failed")
    structured = result.get("structuredContent")
    text = json.dumps(structured, ensure_ascii=False) if structured is not None else ""
    return _output(text, item.get("status") == "failed")


# What the chat calls Codex's own item types, as the approval does.
NAMES = {"commandExecution": "Shell", "fileChange": "Edit"}


def _tool(item: dict, done: bool) -> dict:
    """The fields of a tool item; with `done`, its output too."""
    kind = item.get("type")
    status = STATUS.get(item.get("status"), "done" if done else "running")
    fields: dict = {"name": NAMES.get(kind, kind), "status": status}
    truncated = False
    output = None
    if kind == "commandExecution":
        command = _str(item.get("command")) or ""
        shown, truncated = cut(command, STRING_MAX)
        fields.update(tool_kind="command", title=cut(command, TITLE_MAX)[0],
                      input={"command": shown, "cwd": _str(item.get("cwd"))},
                      detail={"command": shown})
        exit_code = item.get("exitCode")
        failed = status != "done" or (isinstance(exit_code, int) and exit_code != 0)
        if status == "done" and failed:
            fields["status"] = "error"
        if done and (item.get("aggregatedOutput") is not None or failed):
            output = _output(_str(item.get("aggregatedOutput")) or "", failed)
    elif kind == "fileChange":
        detail, (shown,), truncated = _changes_detail(item.get("changes"))
        fields.update(tool_kind="edit", title=cut(detail["path"], TITLE_MAX)[0],
                      input=shown, detail=detail)
        if done and status in ("error", "cancelled"):
            output = _output("declined" if status == "cancelled" else "failed", True)
    elif kind == "mcpToolCall":
        server, tool = _str(item.get("server")) or "", _str(item.get("tool")) or ""
        shown, truncated = _cut_strings(item.get("arguments"), STRING_MAX)
        fields.update(name=f"{server}.{tool}", tool_kind="mcp",
                      title=cut(f"{server}.{tool}", TITLE_MAX)[0], input=shown,
                      detail={"server": server, "tool": tool})
        if done:
            output = _mcp_output(item)
    elif kind == "webSearch":
        action = item.get("action") if isinstance(item.get("action"), dict) else {}
        url = _str(action.get("url"))
        query = _str(item.get("query")) or ""
        target = {"url": cut(url, STRING_MAX)[0]} if url and action.get("type") == "openPage" \
            else {"query": cut(query, STRING_MAX)[0]}
        fields.update(tool_kind="fetch", title=cut(url or query, TITLE_MAX)[0], input=target,
                      detail=target)
    elif kind == "imageView":
        path = cut(_str(item.get("path")) or "", STRING_MAX)[0]
        fields.update(tool_kind="read", title=cut(path, TITLE_MAX)[0], detail={"path": path})
    elif kind == "dynamicToolCall":
        tool = _str(item.get("tool")) or kind
        shown, truncated = _cut_strings(item.get("arguments"), STRING_MAX)
        fields.update(name=tool, tool_kind="other", title=cut(tool, TITLE_MAX)[0], input=shown)
        if done and item.get("success") is False:
            fields["status"] = "error"
    else:
        tool = _str(item.get("tool")) or kind
        fields.update(name=tool, tool_kind="other", title=cut(tool, TITLE_MAX)[0])
    fields["truncated"] = truncated
    if done:
        fields["output"] = output
    return fields


def _turns(thread: dict) -> list[dict]:
    return [turn for turn in thread.get("turns") or []
            if isinstance(turn, dict) and isinstance(turn.get("id"), str)]


def finished_turns(thread: object) -> int:
    """How many of a `thread/read` answer's turns had ended, from the first: a chat's `since`.
    The running turn, and any after it, is read again next time."""
    if not isinstance(thread, dict):
        return 0
    count = 0
    for turn in _turns(thread):
        if turn.get("status") == "inProgress":
            break
        count += 1
    return count


class CodexItems:
    """One conversation's items. `feed` takes a live notification, `thread` a `thread/read`
    answer's thread; both give the chat updates."""

    def __init__(self) -> None:
        # Codex turn id to the id of its first user message.
        self._prompts: dict[str, str] = {}
        # Streamed text so far, by item id: its length, and whether it reached the limit.
        self._length: dict[str, int] = {}
        self._full: set[str] = set()
        # A reasoning item streams one source: `summary` or `content`, the first that came.
        self._reasoning_source: dict[str, str] = {}
        # Item id to the request id set on it.
        self._requests: dict[str, str] = {}
        # Tool items started and not completed yet.
        self._running: dict[str, None] = {}
        self._facts = dict.fromkeys(FACT_KEYS)
        self._facts_sent = dict.fromkeys(FACT_KEYS)

    # ---- Facts ----

    def set_model(self, model: str | None) -> None:
        self._facts["model"] = model

    def take_facts(self) -> dict | None:
        """The facts that changed since the last taken, or None."""
        changed = {k: v for k, v in self._facts.items() if self._facts_sent[k] != v}
        if not changed:
            return None
        self._facts_sent.update(changed)
        return changed

    def facts(self) -> dict:
        return dict(self._facts)

    # ---- Requests and notices ----

    def request(self, item_id: str, request_id: str | None) -> list[dict]:
        """`request_id` set on, or cleared from, the item the agent asks about."""
        if request_id is None:
            if self._requests.pop(item_id, None) is None:
                return []
        else:
            self._requests[item_id] = request_id
        return [{"op": "completed", "id": item_id, "request_id": request_id}]

    def cancel_requests(self) -> list[dict]:
        updates = [{"op": "completed", "id": item_id, "request_id": None}
                   for item_id in self._requests]
        self._requests.clear()
        return updates

    def notice(self, turn_id: str | None, key: str, text: str) -> list[dict]:
        """An `other` notice the adapter adds to the turn, about the request `key` names."""
        return [{"op": "completed", "id": f"notice:{turn_id}:{key}", "kind": "notice",
                 "notice_kind": "other", "text": text, "truncated": False,
                 "turn": self._prompts.get(turn_id or "")}]

    def end_tools(self, status: str) -> list[dict]:
        """The tools still running, ended with `status`: their turn ended without them."""
        updates = [{"op": "completed", "id": item_id, "status": status}
                   for item_id in self._running]
        self._running.clear()
        return updates

    # ---- History ----

    def thread(self, thread: object, *, after: int = 0) -> list[dict]:
        """The items of a `thread/read` answer's thread (read with its turns), but those of
        its first `after` turns, which still give the later items their `turn`; all of them
        when the thread has fewer than `after` turns. In a running turn an item still running
        is `started`, and a running tool is kept for `end_tools`."""
        if not isinstance(thread, dict):
            return []
        updates: list[dict] = []
        self._name(thread.get("name"))
        turns = _turns(thread)
        if after > len(turns):
            after = 0
        for n, turn in enumerate(turns):
            running = turn.get("status") == "inProgress"
            for item in turn.get("items") or []:
                op = "started" if running and isinstance(item, dict) \
                    and item.get("status") == "inProgress" else "completed"
                made = self._item(turn["id"], item, op, None)
                if n >= after:
                    updates += made
        return updates

    def track(self, other: "CodexItems") -> None:
        """The tools `other` read still running, kept here too, so `end_tools` ends them."""
        self._running.update(other._running)

    # ---- Live ----

    def feed(self, notification: Notification) -> list[dict]:
        params = notification.params if isinstance(notification.params, dict) else {}
        method = notification.method
        turn_id = _str(params.get("turnId"))
        if method == "item/started":
            return self._item(turn_id, params.get("item"), "started",
                              _time(params.get("startedAtMs")))
        if method == "item/completed":
            return self._item(turn_id, params.get("item"), "completed",
                              _time(params.get("completedAtMs")))
        if method == "item/agentMessage/delta" or method == "item/plan/delta":
            return self._delta(params.get("itemId"), params.get("delta"))
        if method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
            source = "summary" if method.endswith("summaryTextDelta") else "content"
            item_id = params.get("itemId")
            if isinstance(item_id, str) \
                    and self._reasoning_source.setdefault(item_id, source) == source:
                return self._delta(item_id, params.get("delta"))
            return []
        if method == "item/reasoning/summaryPartAdded":
            item_id = params.get("itemId")
            if isinstance(item_id, str) and self._length.get(item_id) \
                    and self._reasoning_source.get(item_id) == "summary":
                return self._delta(item_id, "\n\n")
            return []
        if method == "item/fileChange/patchUpdated" and isinstance(params.get("itemId"), str):
            detail, (shown,), truncated = _changes_detail(params.get("changes"))
            return [{"op": "completed", "id": params["itemId"], "kind": "tool",
                     "input": shown, "detail": detail, "truncated": truncated}]
        if method == "turn/plan/updated" and turn_id is not None:
            return self._plan(turn_id, params.get("plan"))
        if method == "thread/name/updated":
            self._name(params.get("threadName"))
        elif method == "thread/tokenUsage/updated":
            usage = params.get("tokenUsage")
            last = usage.get("last") if isinstance(usage, dict) else None
            total = last.get("totalTokens") if isinstance(last, dict) else None
            if isinstance(total, int) and not isinstance(total, bool):
                self._facts["context_tokens"] = total
        return []

    def _name(self, name: object) -> None:
        if isinstance(name, str) and name:
            self._facts["title"] = name

    def _delta(self, item_id: object, text: object) -> list[dict]:
        if not isinstance(item_id, str) or not isinstance(text, str) or not text \
                or item_id in self._full:
            return []
        length = self._length.get(item_id, 0)
        room = TEXT_MAX_CHARS - length
        shown, cut_now = cut(text, room)
        self._length[item_id] = length + len(shown)
        updates = [{"op": "delta", "id": item_id, "text": shown}] if shown else []
        if cut_now:
            self._full.add(item_id)
            updates.append({"op": "completed", "id": item_id, "truncated": True})
        return updates

    def _plan(self, turn_id: str, steps: object) -> list[dict]:
        todos = [{"text": cut(s["step"], STRING_MAX)[0],
                  "status": STEP_STATUS.get(s.get("status"), "pending"), "active": None}
                 for s in steps if isinstance(s, dict) and isinstance(s.get("step"), str)] \
            if isinstance(steps, list) else []
        return [{"op": "completed", "id": f"plan:{turn_id}", "kind": "todo", "todos": todos,
                 "turn": self._prompts.get(turn_id)}]

    def _item(self, turn_id: str | None, item: object, op: str, at: str | None) -> list[dict]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) \
                or not isinstance(item.get("type"), str):
            return []
        item_id, kind = item["id"], item["type"]
        done = op == "completed"
        if kind == "userMessage" and turn_id is not None:
            self._prompts.setdefault(turn_id, item_id)
            while len(self._prompts) > TURNS_MAX:
                del self._prompts[next(iter(self._prompts))]
        fields = self._fields(item_id, kind, item, done)
        if fields is None:
            return []
        update = {"op": op, "id": item_id, **fields,
                  "turn": self._prompts.get(turn_id) if turn_id is not None else None}
        if at is not None:
            update["ended_at" if done else "started_at"] = at
        if done and kind in STREAMED:
            self._length.pop(item_id, None)
            self._full.discard(item_id)
            self._reasoning_source.pop(item_id, None)
        return [update]

    def _fields(self, item_id: str, kind: str, item: dict, done: bool) -> dict | None:
        status = "done" if done else "running"
        if kind == "userMessage":
            text, images = _user_text(item.get("content"))
            shown, truncated = cut(text)
            return {"kind": "user", "text": shown, "truncated": truncated, "images": images,
                    "status": "done"}
        if kind in STREAMED:
            if kind == "reasoning":
                text = _reasoning_text(item)
            else:
                text = _str(item.get("text")) or ""
            shown, truncated = cut(text)
            if not done:
                # the deltas stream what the start does not carry yet
                self._length[item_id] = len(shown)
                if truncated:
                    self._full.add(item_id)
            chat_kind = {"agentMessage": "message", "reasoning": "thinking", "plan": "plan"}[kind]
            return {"kind": chat_kind, "text": shown, "truncated": truncated, "status": status}
        if kind == "contextCompaction":
            return {"kind": "notice", "notice_kind": "divider", "text": COMPACTED,
                    "truncated": False, "status": "done"}
        if kind in ("hookPrompt", "functionCallOutput", "sleep"):
            return None
        if kind in ("enteredReviewMode", "exitedReviewMode"):
            text = "Review started" if kind == "enteredReviewMode" else "Review ended"
            return {"kind": "notice", "notice_kind": "other", "text": text, "truncated": False,
                    "status": "done"}
        fields = {"kind": "tool", **_tool(item, done)}
        if done:
            self._running.pop(item_id, None)
        elif fields["status"] == "running":
            self._running[item_id] = None
        if item_id in self._requests and done:
            # the item ended: the request on it was answered or withdrawn
            del self._requests[item_id]
            fields["request_id"] = None
        return fields
