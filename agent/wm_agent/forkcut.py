"""A fork from a chosen prompt: a copy of a conversation's transcript that ends with that
prompt's turn, under the fork's own session id, which `claude --resume <new id>` continues.

Measured on Claude Code 2.1.332 (docs/reference/claude-code.md#forking-from-a-message): such a
copy, with `sessionId` rewritten on every line, resumes as its own conversation and keeps its
id. The cut keeps every line up to the next prompt after the chosen one, without the lines
Claude Code writes for that prompt ahead of it: its `queue-operation` pair, its
`file-history-snapshot`, and for a `/compact` the boundary, the summary and the caveat.

The source is only read. No line, and nothing of a line, is logged or returned: the result is
two counts.
"""
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

QUEUE_OPERATION = "queue-operation"
SNAPSHOT = "file-history-snapshot"

# A user line that starts this way is Claude Code's own text, not a prompt the owner typed.
_NOT_TYPED = ("<task-notification>", "<local-command-stdout>", "<local-command-stderr>",
              "<bash-stdout>", "<bash-stderr>", "[Request interrupted by user")


class CutRefused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Cut:
    path: Path
    lines: int
    malformed: int


def _text(content) -> str | None:
    """The prompt's text: the string, or the first text block of a list that holds no tool
    result; None for anything else."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or not content:
        return None
    blocks = [block for block in content if isinstance(block, dict)]
    if any(block.get("type") == "tool_result" for block in blocks):
        return None
    texts = [block["text"] for block in blocks
             if block.get("type") == "text" and isinstance(block.get("text"), str)]
    return texts[0] if texts else ""


def is_prompt(entry) -> bool:
    """A prompt the owner sent: a top-level `user` line, not a subagent's (`isSidechain`), not
    Claude Code's own text (`isMeta`, a compaction summary, a task notification, a command's
    output, an interruption), holding no tool result. The chat converter
    (`agent/wm_agent/adapters/claude_items.py`) marks the same lines with `fork_at`, and the
    panel offers "Fork from here" on those it draws as a prompt bubble."""
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return False
    if entry.get("isSidechain") or entry.get("isMeta") or entry.get("isCompactSummary"):
        return False
    origin = entry.get("origin")
    if entry.get("promptSource") == "system" or (
            isinstance(origin, dict) and origin.get("kind") == "task-notification"):
        return False
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    text = _text(content)
    if text is None or (isinstance(content, str) and not text.strip()):
        return False
    return not text.lstrip().startswith(_NOT_TYPED)


def _parsed(raw: bytes) -> dict | None:
    try:
        entry = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) else None


def _line(raw: bytes, entry: dict, new_id: str, old_id: str) -> bytes:
    """The line with its `sessionId` set to the fork's id, and a top-level `session_id` too
    where it names the source (its own `sessionId` or the file's id); a line without either,
    as it was."""
    old = {old_id, entry.get("sessionId")}
    snake = "session_id" in entry and entry["session_id"] in old
    if "sessionId" not in entry and not snake:
        return raw.rstrip(b"\r\n") + b"\n"
    if "sessionId" in entry:
        entry["sessionId"] = new_id
    if snake:
        entry["session_id"] = new_id
    text = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    try:
        return text.encode("utf-8") + b"\n"
    except UnicodeEncodeError:
        # a lone surrogate the source held as an escape stays one
        return json.dumps(entry, separators=(",", ":")).encode("ascii") + b"\n"


def _open_source(source: Path):
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        raise CutRefused("conversation not found in this folder") from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise CutRefused("conversation not found in this folder")
    return os.fdopen(fd, "rb")


def _waits(entry: dict) -> bool:
    """A line Claude Code writes just before a prompt, for it: the `queue-operation` pair, and
    for a `/compact` its `compact_boundary`, the summary and the `isMeta` caveat. After the
    chosen prompt such lines wait for the line that follows them."""
    kind = entry.get("type")
    if kind == QUEUE_OPERATION:
        return True
    if kind == "system":
        return entry.get("subtype") == "compact_boundary"
    return kind == "user" and bool(entry.get("isCompactSummary") or entry.get("isMeta"))


def _copy(handle, out, at: str, new_id: str, old_id: str) -> tuple[bool, int, int]:
    """Write the kept lines; (whether `at` was found, lines written, malformed lines left
    out). After the chosen prompt, the lines `_waits` names wait: the next prompt drops them
    with itself, any other line takes them along, so an auto-compaction inside the chosen
    turn stays. A `file-history-snapshot` of a message not written yet (the next prompt's,
    which Claude Code can write lines ahead of it) waits for that message and goes with it."""
    found, written, malformed = False, 0, 0
    held: list[bytes] = []
    snapshots: dict[str, list[bytes]] = {}
    uuids: set[str] = set()
    for raw in handle:
        if not raw.strip():
            continue
        entry = _parsed(raw)
        if entry is None:
            malformed += 1
            continue
        if found and is_prompt(entry):
            return found, written, malformed
        line = _line(raw, entry, new_id, old_id)
        if found and _waits(entry):
            held.append(line)
            continue
        message = entry.get("messageId")
        if found and entry.get("type") == SNAPSHOT and isinstance(message, str) \
                and message not in uuids:
            snapshots.setdefault(message, []).append(line)
            continue
        uuid = entry.get("uuid")
        lines = [*snapshots.pop(uuid, []), *held, line] if isinstance(uuid, str) else [*held, line]
        out.write(b"".join(lines))
        written += len(lines)
        held = []
        if isinstance(uuid, str):
            uuids.add(uuid)
        if not found and uuid == at:
            if not is_prompt(entry):
                raise CutRefused("message is not a prompt")
            found = True
    return found, written, malformed


def cut(source: Path, dest_dir: Path, new_id: str, at: str) -> Cut:
    """`<dest_dir>/<new_id>.jsonl`: `source` up to and with the turn of the prompt whose line
    has the `uuid` `at`, every `sessionId` set to `new_id`. Written to a 0600 `.tmp` beside it
    and linked into place, so claude never reads half a copy and an existing file is never
    replaced. Malformed lines (a half-written last line of a running source among them) are
    left out. `CutRefused` when `at` is no line of the source, or is a line that is not a
    prompt."""
    final = dest_dir / f"{new_id}.jsonl"
    temp = dest_dir / f"{new_id}.jsonl.tmp"
    with _open_source(source) as handle:
        if final.exists():
            raise CutRefused("conversation already exists")
        dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                os.fchmod(out.fileno(), 0o600)
                found, written, malformed = _copy(handle, out, at, new_id, source.stem)
                if not found:
                    raise CutRefused("message not found in this conversation")
                out.flush()
                os.fsync(out.fileno())
            try:
                os.link(temp, final)
            except FileExistsError:
                raise CutRefused("conversation already exists") from None
        finally:
            temp.unlink(missing_ok=True)
    return Cut(path=final, lines=written, malformed=malformed)
