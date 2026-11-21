"""Tails a session's Claude Code transcript and its subagent transcripts for the chat view.

Each file has a byte-offset cursor and a pending partial-line buffer: only complete lines leave,
no byte before the cursor is read twice, and a file shorter than its cursor starts again at 0.
Lines are shrunk before they leave (oversized tool results cut, base64 images replaced by a
placeholder) while `start` and `end` stay the line's true byte offsets in the file.

Transcript text is never logged here; at most a path, a count or an exception class.
"""
import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("wm.transcript")

MAX_TOOL_RESULT = 32 * 1024
UNPARSED_PREFIX = 64 * 1024
REPLAY_ENTRIES = 200
REPLAY_MAX_BYTES = 1024 * 1024
TAIL_BLOCK = 64 * 1024
META_MAX_BYTES = 64 * 1024
_AGENT_PREFIX = "agent-"
_SESSION_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]*")


@dataclass(frozen=True)
class Entry:
    start: int
    end: int
    line: str


def _read_at(path: Path, offset: int, size: int) -> bytes:
    """Reads transcript bytes; a descriptor per call, since files rotate under `/clear`."""
    fd = os.open(path, os.O_RDONLY)
    try:
        return os.pread(fd, size, offset)
    finally:
        os.close(fd)


def _size(path: Path) -> int | None:
    try:
        return os.stat(path).st_size
    except OSError:
        return None


def _entries(chunk: bytes, base: int) -> list[Entry]:
    """`chunk` holds whole lines only (it ends with a newline or is empty)."""
    out = []
    pos = base
    for raw in chunk.split(b"\n")[:-1]:
        end = pos + len(raw) + 1
        out.append(Entry(pos, end, raw.decode("utf-8", errors="replace")))
        pos = end
    return out


def file_key(descriptor: dict) -> str:
    if "main" in descriptor:
        return f"main:{descriptor['main']}"
    return f"subagent:{descriptor['subagent']}"


def _subagent_id(path: Path) -> str | None:
    if path.parent.name == "subagents" and path.name.startswith(_AGENT_PREFIX):
        return path.stem[len(_AGENT_PREFIX):]
    return None


def _key_of(path: Path) -> str:
    agent_id = _subagent_id(path)
    return f"subagent:{agent_id}" if agent_id is not None else f"main:{path.stem}"


def _meta(path: Path) -> dict:
    try:
        with path.open("rb") as f:
            meta = json.loads(f.read(META_MAX_BYTES))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _text_or_none(value) -> str | None:
    return value if isinstance(value, str) else None


def describe(path: Path) -> dict:
    agent_id = _subagent_id(path)
    if agent_id is None:
        return {"main": path.stem}
    meta = _meta(path.with_name(f"{_AGENT_PREFIX}{agent_id}.meta.json"))
    return {"subagent": agent_id, "tool_use_id": _text_or_none(meta.get("toolUseId")),
            "agent_type": _text_or_none(meta.get("agentType"))}


def discover(main_path: Path) -> dict[str, Path]:
    found = {_key_of(main_path): main_path}
    subagents = main_path.parent / main_path.stem / "subagents"
    for path in sorted(subagents.glob(f"{_AGENT_PREFIX}*.jsonl")):
        found[_key_of(path)] = path
    return found


class FileCursor:
    def __init__(self, path: Path, offset: int = 0):
        self.path = path
        self.offset = offset
        self._pending = b""

    @property
    def position(self) -> int:
        """The next byte to read: the cursor plus the pending partial line."""
        return self.offset + len(self._pending)

    def read(self, max_bytes: int) -> list[Entry]:
        size = _size(self.path)
        if size is None:
            return []
        if size < self.position:
            self.offset = 0
            self._pending = b""
        want = min(max_bytes, size - self.position)
        if want <= 0:
            return []
        try:
            data = _read_at(self.path, self.position, want)
        except OSError as exc:
            log.debug("transcript read failed: %s %s", self.path, type(exc).__name__)
            return []
        buf = self._pending + data
        cut = buf.rfind(b"\n") + 1
        entries = _entries(buf[:cut], self.offset)
        self.offset += cut
        self._pending = buf[cut:]
        return entries


def tail(path: Path, n: int) -> tuple[list[Entry], int]:
    size = _size(path)
    if not size:
        return [], 0
    chunks = []
    pos = size
    newlines = 0
    while pos > 0 and newlines < n + 1:
        step = min(TAIL_BLOCK, pos)
        pos -= step
        block = _read_at(path, pos, step)
        chunks.append(block)
        newlines += block.count(b"\n")
    buf = b"".join(reversed(chunks))
    last = buf.rfind(b"\n")
    if last < 0:
        return [], 0
    end = pos + last + 1
    lines = buf[:last].split(b"\n")
    if pos > 0 or len(lines) > n:
        lines = lines[len(lines) - n:] if n > 0 else []
    start = end - sum(len(line) + 1 for line in lines)
    return _entries(b"".join(line + b"\n" for line in lines), start), end


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _decoded_size(data) -> int:
    if not isinstance(data, str):
        return 0
    return len("".join(data.split()).rstrip("=")) * 3 // 4


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content
                         if isinstance(b, dict) and isinstance(b.get("text"), str))
    return "" if content is None else _dumps(content)


def _shrink_blocks(blocks: list) -> bool:
    """Shrinks `blocks` in place; True when anything was cut."""
    changed = False
    for i, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        source = block.get("source")
        if (block.get("type") == "image" and isinstance(source, dict)
                and source.get("type") == "base64"):
            blocks[i] = {"type": "image", "placeholder": True,
                         "media_type": source.get("media_type"),
                         "size": _decoded_size(source.get("data"))}
            changed = True
            continue
        if isinstance(block.get("content"), list) and _shrink_blocks(block["content"]):
            changed = True
        if block.get("type") == "tool_result" and len(_dumps(block)) > MAX_TOOL_RESULT:
            text = _text(block.get("content"))
            block["content"] = text[:MAX_TOOL_RESULT]
            block["truncated"] = True
            block["length"] = len(text)
            changed = True
    return changed


def shrink(line: str) -> str:
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        prefix = line.encode("utf-8", errors="replace")[:UNPARSED_PREFIX]
        return _dumps({"unparsed": prefix.decode("utf-8", errors="replace")})
    if not isinstance(entry, dict):
        return line
    changed = False
    message = entry.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), list):
        changed = _shrink_blocks(message["content"])
    if "toolUseResult" in entry:
        length = len(_dumps(entry["toolUseResult"]))
        if length > MAX_TOOL_RESULT:
            entry["toolUseResult"] = {"truncated": True, "length": length}
            changed = True
    return _dumps(entry) if changed else line


def _start_offset(path: Path, offset) -> int:
    size = _size(path) or 0
    if isinstance(offset, int) and not isinstance(offset, bool) and 0 <= offset <= size:
        return offset
    return 0


Batch = list[tuple[dict, list[Entry]]]


class Tailer:
    """Follows one session: its newest main file and that file's subagents."""

    def __init__(self, resolve_main: Callable[[], Path | None]):
        self._resolve_main = resolve_main
        self._main: Path | None = None
        self._cursors: dict[str, FileCursor] = {}
        self._draining: list[tuple[FileCursor, int]] = []   # older files, read to a set end once

    def _drain_later(self, cursor: FileCursor) -> None:
        target = _size(cursor.path) or 0
        if cursor.position < target:
            self._draining.append((cursor, target))

    def _older_mains(self, main: Path, since: dict) -> list[Path]:
        """Earlier main files `since` names (a `/clear` or fork while the viewer was away)."""
        found = []
        for key in since:
            sid = key.removeprefix("main:")
            if sid == key or sid == main.stem or not _SESSION_ID.fullmatch(sid):
                continue
            path = main.parent / f"{sid}.jsonl"
            if path.is_file():
                found.append(path)
        return found

    def replay(self, since: dict[str, int] | None) -> Batch:
        main = self._resolve_main()
        self._main = main
        self._cursors = {}
        self._draining = []
        if main is None:
            return []
        since = since or {}
        current = discover(main)
        out: Batch = []
        for older in self._older_mains(main, since):
            for key, path in discover(older).items():
                if key in since and key not in current:
                    cursor = FileCursor(path, _start_offset(path, since[key]))
                    out.append((describe(path), cursor.read(REPLAY_MAX_BYTES)))
                    self._drain_later(cursor)
        for key, path in current.items():
            if key in since:
                cursor = FileCursor(path, _start_offset(path, since[key]))
                entries = cursor.read(REPLAY_MAX_BYTES)
            else:
                entries, cursor = self._last_entries(path)
            self._cursors[key] = cursor
            out.append((describe(path), entries))
        return self._shrunk(out)

    @staticmethod
    def _last_entries(path: Path) -> tuple[list[Entry], FileCursor]:
        entries, end = tail(path, REPLAY_ENTRIES)
        kept: list[Entry] = []
        total = 0
        for entry in entries:
            total += entry.end - entry.start
            if total > REPLAY_MAX_BYTES:
                break
            kept.append(entry)
        if kept:
            offset = kept[-1].end
        else:
            offset = entries[0].start if entries else end
        return kept, FileCursor(path, offset)

    def poll(self, max_bytes: int) -> Batch:
        main = self._resolve_main()
        if main is not None and main != self._main:
            if self._main is not None:
                for key, path in discover(self._main).items():
                    self._cursors.setdefault(key, FileCursor(path))
                for cursor in self._cursors.values():
                    self._drain_later(cursor)
            self._main = main
            self._cursors = {key: FileCursor(path) for key, path in discover(main).items()}
        elif self._main is not None:
            for key, path in discover(self._main).items():
                self._cursors.setdefault(key, FileCursor(path))
        out: Batch = []
        still = []
        for cursor, target in self._draining:
            out.append((describe(cursor.path), cursor.read(min(max_bytes, target - cursor.position))))
            if cursor.position < target:
                still.append((cursor, target))
        self._draining = still
        for cursor in self._cursors.values():
            out.append((describe(cursor.path), cursor.read(max_bytes)))
        return self._shrunk(out)

    @staticmethod
    def _shrunk(batch: Batch) -> Batch:
        return [(desc, [Entry(e.start, e.end, shrink(e.line)) for e in entries])
                for desc, entries in batch if entries]
