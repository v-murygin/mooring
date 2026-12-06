"""The neutral chat item format (docs/reference/chat-items.md): what a chat update may carry,
checked, and how long text is cut. Every adapter makes updates of this format and the panel
renders only it; the browser's twin of these constants is panel/web/src/chat/items.ts, and
tests/test_chat_items_contract.py keeps the two lists equal.

An update is `{op, id, ...fields}`. `started` carries `kind` and the item's fields, `delta` only
`text` (appended), `completed` the fields that changed. A field set to None clears it. Items and
their text are for the one viewer: nothing here logs or stores a value.
"""
from datetime import datetime

KINDS = ("user", "message", "thinking", "tool", "plan", "todo", "subagent", "notice")
TOOL_KINDS = ("read", "edit", "command", "search", "fetch", "mcp", "other")
STATUSES = ("running", "done", "error", "cancelled")
OPS = ("started", "delta", "completed")
NOTICE_KINDS = ("divider", "summary", "attachment", "error", "other")
TODO_STATUSES = ("pending", "in_progress", "completed")
FACT_KEYS = ("title", "model", "context_tokens")
# Counted in Unicode code points, as `cut` counts.
TEXT_MAX_CHARS = 32 * 1024

COMMON_FIELDS = ("turn", "parent", "status", "started_at", "ended_at")
KIND_FIELDS = {
    "user": ("text", "images", "fork_at", "truncated"),
    "message": ("text", "truncated"),
    "thinking": ("text", "truncated"),
    "tool": ("name", "tool_kind", "title", "input", "detail", "output", "request_id",
             "truncated"),
    "plan": ("text", "request_id", "truncated"),
    "todo": ("todos",),
    "subagent": ("agent_type", "title", "output"),
    "notice": ("notice_kind", "text", "truncated"),
}
# A `completed` update that names no kind may carry a field of any kind.
ANY_FIELDS = frozenset(COMMON_FIELDS).union(*KIND_FIELDS.values())


def cut(text: str, limit: int = TEXT_MAX_CHARS) -> tuple[str, bool]:
    """`text` cut to `limit` characters, and whether it was cut. A surrogate pair held as two
    characters is never split."""
    if len(text) <= limit:
        return text, False
    end = limit
    if 0 < end < len(text) and "\ud800" <= text[end - 1] <= "\udbff" \
            and "\udc00" <= text[end] <= "\udfff":
        end -= 1
    return text[:end], True


def _is_str(value) -> bool:
    return isinstance(value, str)


def _is_text(value) -> bool:
    return _is_str(value) and len(value) <= TEXT_MAX_CHARS


def _is_time(value) -> bool:
    if not _is_str(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_images(value) -> bool:
    return isinstance(value, list) and all(
        isinstance(i, dict) and set(i) == {"mime"} and _is_str(i["mime"]) for i in value)


def _is_todos(value) -> bool:
    return isinstance(value, list) and all(
        isinstance(t, dict) and set(t) == {"text", "status", "active"} and _is_str(t["text"])
        and t["status"] in TODO_STATUSES and (t["active"] is None or _is_str(t["active"]))
        for t in value)


def _is_output(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"text", "truncated", "is_error"}
            and _is_text(value["text"]) and isinstance(value["truncated"], bool)
            and isinstance(value["is_error"], bool))


def _is_dict(value) -> bool:
    return isinstance(value, dict)


_VALID = {
    "turn": _is_str, "parent": _is_str, "started_at": _is_time, "ended_at": _is_time,
    "status": lambda v: v in STATUSES,
    "text": _is_text, "truncated": lambda v: isinstance(v, bool),
    "images": _is_images, "fork_at": _is_str,
    "name": _is_str, "tool_kind": lambda v: v in TOOL_KINDS, "title": _is_str,
    "input": lambda v: True, "detail": _is_dict, "output": _is_output, "request_id": _is_str,
    "todos": _is_todos,
    "agent_type": _is_str,
    "notice_kind": lambda v: v in NOTICE_KINDS,
}


def check(update: dict) -> None:
    """Raise ValueError, naming the field, unless `update` is a well-formed chat update."""
    if not isinstance(update, dict):
        raise ValueError("update: not an object")  # noqa: TRY004 - every refusal is a ValueError
    op = update.get("op")
    if op not in OPS:
        raise ValueError(f"op: {op!r} is not one of {', '.join(OPS)}")
    if not _is_str(update.get("id")) or not update["id"]:
        raise ValueError("id: not a non-empty string")
    if op == "delta":
        for key in update:
            if key not in ("op", "id", "text"):
                raise ValueError(f"{key}: a delta carries only text")
        if not _is_text(update.get("text")):
            raise ValueError(f"text: not a string of at most {TEXT_MAX_CHARS} characters")
        return
    kind = update.get("kind")
    if op == "started" and kind not in KINDS:
        raise ValueError(f"kind: {kind!r} is not one of {', '.join(KINDS)}")
    if op == "completed" and "kind" in update and kind not in KINDS:
        raise ValueError(f"kind: {kind!r} is not one of {', '.join(KINDS)}")
    allowed = ANY_FIELDS if kind is None else {*COMMON_FIELDS, *KIND_FIELDS[kind]}
    for key, value in update.items():
        if key in ("op", "id", "kind"):
            continue
        if key not in allowed:
            raise ValueError(f"{key}: not a field of {'an item' if kind is None else kind}")
        if value is not None and not _VALID[key](value):
            raise ValueError(f"{key}: invalid value")
