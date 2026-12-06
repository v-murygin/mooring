"""Continue a conversation in another agent: the source conversation, read on this Mac with its
own agent's history reader, written as Markdown into the new session's attachments folder, and
the first prompt that points the new agent at it.

The file holds the owner's and the agent's messages and one line per tool call with its title;
tool output is left out. It is cut to its last `MAX_BYTES`, written 0600 with `O_EXCL` and
`O_NOFOLLOW`, and goes with the folder's other files after 7 days (`attachments.sweep`). The
text never leaves the Mac: core sees the source's ids only, and nothing of it is logged."""
import logging
import os
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("wm.carry")

FILE_NAME = "previous-conversation.md"
MAX_BYTES = 200_000
TITLE_MAX = 200


def markdown(label: str, items: list[dict]) -> str:
    """The conversation as Markdown: `## You`, `## <label>` and `- Tool: <title>` lines."""
    parts = [f"# Earlier {label} conversation\n"]
    for item in items:
        kind = item.get("kind")
        text = item.get("text")
        if kind == "user" and isinstance(text, str) and text.strip():
            parts.append(f"## You\n\n{text.strip()}\n")
        elif kind == "message" and isinstance(text, str) and text.strip():
            parts.append(f"## {label}\n\n{text.strip()}\n")
        elif kind == "tool":
            title = item.get("title") or item.get("name")
            if isinstance(title, str) and title.strip():
                parts.append(f"- Tool: {' '.join(title.split())[:TITLE_MAX]}\n")
    return "\n".join(parts)


def cut(text: str) -> str:
    """The last `MAX_BYTES` of `text`, on a line start, with a note that the start is left out."""
    data = text.encode()
    if len(data) <= MAX_BYTES:
        return text
    tail = data[-MAX_BYTES:].decode(errors="ignore")
    tail = tail[tail.find("\n") + 1:] if "\n" in tail else tail
    return "_The start of the conversation is left out._\n\n" + tail


def write(folder: Path, label: str, read: Callable[[], object]) -> Path | None:
    """The file in `folder`, or None when the source could not be read. `read()` returns a
    `chat_frames.History`."""
    try:
        history = read()
    except Exception as error:  # noqa: BLE001 - a failed read starts the session without it
        log.warning("carried conversation read failed (%s)", type(error).__name__)
        return None
    if getattr(history, "reason", None) is not None or not getattr(history, "items", None):
        log.info("carried conversation not read: %s", getattr(history, "reason", None) or "empty")
        return None
    path = folder / FILE_NAME
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(cut(markdown(label, history.items)))
    except OSError as error:
        log.warning("carried conversation write failed (%s)", type(error).__name__)
        return None
    return path


def prompt(label: str, path: Path | None, owner_text: str | None) -> str:
    """The new session's first prompt: where the earlier conversation is, then the owner's
    text, if any."""
    if path is not None:
        head = (f"This continues an earlier {label} conversation in this folder. "
                f"It is in {path}; read it first.")
    else:
        head = (f"This continues an earlier {label} conversation in this folder, "
                "but it could not be read.")
    return f"{head}\n\n{owner_text}" if owner_text and owner_text.strip() else head
