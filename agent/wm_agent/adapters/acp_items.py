"""An ACP agent's `session/update` notifications as chat items (docs/reference/chat-items.md#acp),
live and from a `session/load` replay alike.

The update handling follows herder's `acp/session.rs` and happy's `sessionUpdateHandlers.ts`
(docs: agent/THIRD_PARTY.md).

- Ids are the converter's own, `<prefix>i<n>` counting the items it made, since ACP's chunks
  carry no id an adapter that reads them again would see; the adapter's prefix is its own token,
  so an adapter that takes over the process never makes an id an earlier one made. A tool call is keyed by its `toolCallId`
  within a turn; a call id the agent uses again in a later turn makes a new item.
- A chunk appends to the text item open when it is of the same kind and names the same
  `messageId` (or none); another chunk kind, a tool call or a plan closes it. `user_message_chunk`
  is a `user` item, which opens a turn: the items after it carry its id as `turn`; its images
  add up.
- `tool_call` starts a tool item; one already ended (`completed`, `failed`) makes it at once.
  `tool_call_update` merges what it names into its item and ends it on `completed` or
  `failed`. A call without a status runs.
- `plan` is the turn's `todo` item, its entries the list as it stands; a priority is dropped.
- `session_info_update` gives the `title` fact, `usage_update` `context_tokens`, and
  `config_option_update` the `model` fact; the converter keeps the latest config options and
  mode for the adapter.
- `available_commands_update` and every kind not named here give nothing.
- The converter keeps every update it made in its `log` (`UpdateLog`), numbered from 0, for a
  history read: `log.since(after)` gives each item an update after the first `after` touched,
  whole as it stands, `log.count` how many updates there are.
- Nothing here logs or stores a value; items are for the one viewer.
"""
import difflib
import json

from wm_agent.chat_items import FACT_KEYS, TEXT_MAX_CHARS, cut

HANDLED_UPDATES = (
    "user_message_chunk", "agent_message_chunk", "agent_thought_chunk", "tool_call",
    "tool_call_update", "plan", "session_info_update", "usage_update", "current_mode_update",
    "config_option_update",
)
IGNORED_UPDATES = ("available_commands_update",)

CHUNKS = {"user_message_chunk": "user", "agent_message_chunk": "message",
          "agent_thought_chunk": "thinking"}
TOOL_KIND = {"read": "read", "edit": "edit", "execute": "command", "search": "search",
             "fetch": "fetch"}
STATUS = {"pending": "running", "in_progress": "running", "completed": "done",
          "failed": "error"}
ENDED = ("done", "error")
PLAN_STATUS = {"pending": "pending", "in_progress": "in_progress", "completed": "completed"}
# The positions a log keeps the item of; a read from before them gets every item.
LOG_MAX_UPDATES = 4096
# A tool update's strings, so each stays well under 256 KiB however it is escaped.
TITLE_MAX = 512
STRING_MAX = 4096
DIFF_MAX = 14336
OUTPUT_MAX = 16384


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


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


def _diff(block: dict) -> str:
    """A `diff` content block as unified diff text."""
    path = _str(block.get("path")) or ""
    old = _str(block.get("oldText")) or ""
    new = _str(block.get("newText")) or ""
    # an absolute path is named as it is, a relative one under `a/` and `b/`
    before, after = (path, path) if path.startswith("/") else (f"a/{path}", f"b/{path}")
    lines = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                 fromfile=before if block.get("oldText") is not None
                                 else "/dev/null", tofile=after)
    return "".join(line if line.endswith("\n") else line + "\n" for line in lines)


def _command(raw: object) -> str | None:
    command = raw.get("command") if isinstance(raw, dict) else None
    if isinstance(command, list) and all(isinstance(part, str) for part in command):
        return " ".join(command)
    return _str(command)


def _output_text(update: dict) -> str | None:
    """A tool's output: the text of its `content` blocks, else its raw output."""
    content = update.get("content")
    texts = []
    for block in content if isinstance(content, list) else []:
        inner = block.get("content") if isinstance(block, dict) and \
            block.get("type") == "content" else None
        if isinstance(inner, dict) and isinstance(inner.get("text"), str):
            texts.append(inner["text"])
    if texts:
        return "\n".join(texts)
    raw = update.get("rawOutput")
    if raw is None:
        return None
    return raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)


class UpdateLog:
    """Every update added, numbered from 0, and each item as those updates leave it. A read
    gives one `completed` update per item, holding the item's fields as they stand, so a viewer
    that merges it beside the updates it already took never shows a text twice. Past
    LOG_MAX_UPDATES the log forgets which item each position touched, so the log keeps a size of
    its items, not of its deltas; a read that starts before that gets every item."""

    def __init__(self) -> None:
        self._items: dict[str, dict] = {}
        self._base = 0
        # The item each position after `_base` touched.
        self._touched: list[str] = []

    @property
    def count(self) -> int:
        return self._base + len(self._touched)

    def add(self, updates: list[dict]) -> list[dict]:
        for update in updates:
            self._fold(update)
            self._touched.append(update["id"])
        if len(self._touched) > LOG_MAX_UPDATES:
            self._base += len(self._touched)
            self._touched = []
        return updates

    def since(self, after: int) -> list[dict]:
        """Each item an update after the first `after` touched, as it stands, in the order
        they were first touched there; every item for an `after` the log does not hold."""
        if self._base <= after <= self.count:
            ids = list(dict.fromkeys(self._touched[after - self._base:]))
        else:
            ids = list(self._items)
        return [dict(self._items[i]) for i in ids if i in self._items]

    def _fold(self, update: dict) -> None:
        item = self._items.get(update["id"])
        if update["op"] == "delta":
            if item is not None:
                item["text"] = item.get("text", "") + update["text"]
            return
        fields = {k: v for k, v in update.items() if k != "op"}
        if item is None:
            if "kind" in fields:
                self._items[update["id"]] = {"op": "completed", **fields}
            return
        if update["op"] == "started" and item.get("status") in (*ENDED, "cancelled"):
            fields.pop("status", None)
        item.update(fields)


class AcpItems:
    """One conversation's items: `feed` takes a `session/update`'s `update`."""

    def __init__(self, prefix: str = "") -> None:
        self.log = UpdateLog()
        self._prefix = prefix
        self._count = 0
        self._turn: str | None = None
        # The open text item: (chat kind, messageId, item id), its length and whether it is full.
        self._text: tuple[str, str | None, str] | None = None
        self._length = 0
        self._full = False
        # The open user item's images, sent whole with each one added.
        self._images: list[dict] = []
        # The turn's tool calls: toolCallId to item id, and the ACP kind each was given.
        self._tools: dict[str, str] = {}
        self._kinds: dict[str, str] = {}
        self._running: dict[str, None] = {}
        self._requests: dict[str, str] = {}
        self._plan: str | None = None
        self._facts = dict.fromkeys(FACT_KEYS)
        self._facts_sent = dict.fromkeys(FACT_KEYS)
        # What the agent last said of its config options and its mode.
        self.config_options: list[dict] | None = None
        self.current_mode: str | None = None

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

    # ---- What the adapter adds ----

    def prompt(self, text: str) -> list[dict]:
        """The owner's prompt the adapter sends, which opens a turn."""
        updates = self._close_text()
        item_id = self._open_turn()
        shown, truncated = cut(text)
        return self.log.add(updates + [{"op": "completed", "id": item_id, "kind": "user",
                                        "text": shown, "truncated": truncated, "images": [],
                                        "status": "done", "turn": item_id}])

    def knows(self, tool_call_id: str) -> bool:
        return tool_call_id in self._tools

    def request(self, tool_call_id: str, request_id: str | None) -> list[dict]:
        """`request_id` set on, or cleared from, the item of the tool call the agent asks
        about."""
        item_id = self._tools.get(tool_call_id)
        if item_id is None:
            return []
        if request_id is None:
            if self._requests.pop(item_id, None) is None:
                return []
        else:
            self._requests[item_id] = request_id
        return self.log.add([{"op": "completed", "id": item_id, "request_id": request_id}])

    def cancel_requests(self) -> list[dict]:
        return self.log.add(self._cancel_requests())

    def _cancel_requests(self) -> list[dict]:
        updates = [{"op": "completed", "id": item_id, "request_id": None}
                   for item_id in self._requests]
        self._requests.clear()
        return updates

    def end_turn(self, tool_status: str | None) -> list[dict]:
        """The turn ended: its open text item is done, and with `tool_status` its tools still
        running end so."""
        updates = self._close_text() + self._cancel_requests()
        if tool_status is not None:
            updates += [{"op": "completed", "id": item_id, "status": tool_status}
                        for item_id in self._running]
            self._running.clear()
        return self.log.add(updates)

    # ---- Updates ----

    def feed(self, update: object) -> list[dict]:
        return self.log.add(self._feed(update))

    def _feed(self, update: object) -> list[dict]:
        if not isinstance(update, dict):
            return []
        kind = update.get("sessionUpdate")
        if kind in CHUNKS:
            return self._chunk(CHUNKS[kind], update)
        if kind in ("tool_call", "tool_call_update"):
            return self._tool(update, kind == "tool_call")
        if kind == "plan":
            return self._todo(update.get("entries"))
        if kind == "session_info_update":
            title = update.get("title")
            if isinstance(title, str) and title:
                self._facts["title"] = title
        elif kind == "usage_update":
            used = update.get("used")
            if isinstance(used, int) and not isinstance(used, bool):
                self._facts["context_tokens"] = used
        elif kind == "config_option_update":
            options = update.get("configOptions")
            if isinstance(options, list):
                self.set_options(options)
        elif kind == "current_mode_update":
            mode = update.get("currentModeId")
            if isinstance(mode, str):
                self.current_mode = mode
        return []

    def set_options(self, options: list) -> None:
        """The agent's config options, from an answer or an update: the model fact follows."""
        self.config_options = [o for o in options if isinstance(o, dict)]
        model = next((o.get("currentValue") for o in self.config_options
                      if o.get("category") == "model"), None)
        if isinstance(model, str):
            self._facts["model"] = model

    def _next_id(self) -> str:
        self._count += 1
        return f"{self._prefix}i{self._count}"

    def _open_turn(self) -> str:
        item_id = self._next_id()
        self._turn = item_id
        self._tools.clear()
        self._kinds.clear()
        self._running.clear()
        self._plan = None
        return item_id

    def _close_text(self) -> list[dict]:
        if self._text is None:
            return []
        item_id = self._text[2]
        self._text = None
        return [{"op": "completed", "id": item_id, "status": "done"}]

    def _chunk(self, kind: str, update: dict) -> list[dict]:
        content = update.get("content")
        content = content if isinstance(content, dict) else {}
        text = _str(content.get("text")) if content.get("type") == "text" else None
        image = content.get("type") == "image"
        if text is None and not (kind == "user" and image):
            return []
        message_id = _str(update.get("messageId"))
        updates: list[dict] = []
        if self._text is not None and self._text[:2] == (kind, message_id):
            item_id = self._text[2]
            if image:
                self._images.append({"mime": _str(content.get("mimeType")) or "image/*"})
                return [{"op": "completed", "id": item_id, "images": list(self._images)}]
            return self._delta(item_id, text or "")
        updates += self._close_text()
        item_id = self._open_turn() if kind == "user" else self._next_id()
        self._text = (kind, message_id, item_id)
        shown, truncated = cut(text or "")
        self._length, self._full = len(shown), truncated
        started = {"op": "started", "id": item_id, "kind": kind, "text": shown,
                   "truncated": truncated, "status": "running", "turn": self._turn}
        if kind == "user":
            mime = _str(content.get("mimeType")) or "image/*"
            self._images = [{"mime": mime}] if image else []
            started["images"] = list(self._images)
        return updates + [started]

    def _delta(self, item_id: str, text: str) -> list[dict]:
        if not text or self._full:
            return []
        shown, cut_now = cut(text, TEXT_MAX_CHARS - self._length)
        self._length += len(shown)
        updates = [{"op": "delta", "id": item_id, "text": shown}] if shown else []
        if cut_now:
            self._full = True
            updates.append({"op": "completed", "id": item_id, "truncated": True})
        return updates

    def _tool(self, update: dict, new: bool) -> list[dict]:
        call_id = _str(update.get("toolCallId"))
        if not call_id:
            return []
        updates = self._close_text()
        known = call_id in self._tools
        if not known:
            self._tools[call_id] = self._next_id()
        item_id = self._tools[call_id]
        if isinstance(update.get("kind"), str):
            self._kinds[call_id] = update["kind"]
        acp_kind = self._kinds.get(call_id, "other")
        fields: dict = {"kind": "tool"}
        truncated = False
        if not known:
            fields.update(name=acp_kind, tool_kind=TOOL_KIND.get(acp_kind, "other"), title="",
                          turn=self._turn)
        elif "kind" in update:
            fields.update(name=acp_kind, tool_kind=TOOL_KIND.get(acp_kind, "other"))
        if isinstance(update.get("title"), str):
            fields["title"] = cut(update["title"], TITLE_MAX)[0]
        if "rawInput" in update:
            fields["input"], cut_input = _cut_strings(update["rawInput"], STRING_MAX)
            truncated = truncated or cut_input
        detail, cut_detail = self._detail(acp_kind, update)
        if detail is not None:
            fields["detail"] = detail
            truncated = truncated or cut_detail
        if truncated:
            fields["truncated"] = True
        status = STATUS.get(update.get("status"))
        if status is None and not known:
            status = "running"
        if status is not None:
            fields["status"] = status
        ended = status in ENDED
        if ended:
            text = _output_text(update)
            if text is not None or status == "error":
                shown, cut_output = cut(text or "", OUTPUT_MAX)
                fields["output"] = {"text": shown, "truncated": cut_output,
                                    "is_error": status == "error"}
            self._running.pop(item_id, None)
            if self._requests.pop(item_id, None) is not None:
                fields["request_id"] = None
        elif status == "running":
            self._running[item_id] = None
        op = "started" if new and not known and not ended else "completed"
        return updates + [{"op": op, "id": item_id, **fields}]

    @staticmethod
    def _detail(acp_kind: str, update: dict) -> tuple[dict | None, bool]:
        content = update.get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "diff":
                path, cut_path = cut(_str(block.get("path")) or "", STRING_MAX)
                diff, cut_diff = cut(_diff(block), DIFF_MAX)
                return {"path": path, "diff": diff}, cut_path or cut_diff
        if acp_kind == "execute":
            command = _command(update.get("rawInput"))
            if command is not None:
                shown, cut_command = cut(command, STRING_MAX)
                return {"command": shown}, cut_command
            return None, False
        locations = update.get("locations")
        if acp_kind in ("read", "edit", "search") and isinstance(locations, list) and locations \
                and isinstance(locations[0], dict) and isinstance(locations[0].get("path"), str):
            path, cut_path = cut(locations[0]["path"], STRING_MAX)
            return {"path": path}, cut_path
        return None, False

    def _todo(self, entries: object) -> list[dict]:
        updates = self._close_text()
        todos = [{"text": cut(e["content"], STRING_MAX)[0],
                  "status": PLAN_STATUS.get(e.get("status"), "pending"), "active": None}
                 for e in entries if isinstance(e, dict) and isinstance(e.get("content"), str)] \
            if isinstance(entries, list) else []
        if self._plan is None:
            self._plan = self._next_id()
        return updates + [{"op": "completed", "id": self._plan, "kind": "todo", "todos": todos,
                           "turn": self._turn}]
