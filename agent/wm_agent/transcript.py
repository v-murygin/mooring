"""Tails a session's Claude Code transcript and its subagent transcripts for the chat view.

Each file has a byte-offset cursor and a pending partial-line buffer: only complete lines leave,
no byte before the cursor is read twice, and a file shorter than its cursor starts again at 0.
Lines are shrunk before they leave (oversized tool results cut, base64 images replaced by a
placeholder) while `start` and `end` stay the line's true byte offsets in the file.

A `Tailer` reads only files its `readable` predicate accepts (the caller's confinement
rule), and at most PASS_MAX_BYTES across all its files in one `replay` or `poll`: what a
call leaves unread, a later `poll` reads from that file's cursor.

Transcript text is never logged here; at most a path, a count or an exception class.
"""
import errno
import json
import logging
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("wm.transcript")

MAX_TOOL_RESULT = 32 * 1024
UNPARSED_PREFIX = 64 * 1024
REPLAY_ENTRIES = 200
REPLAY_MAX_BYTES = 1024 * 1024
# The most bytes one `replay` or `poll` reads across every file of a session: a session
# with hundreds of subagent files would otherwise queue tens of MB in one pass.
PASS_MAX_BYTES = 4 * 1024 * 1024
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
    """Reads transcript bytes; a descriptor per call, since files rotate under `/clear`.
    Never through a symlink and only from a regular file: a file checked when it was
    found may be replaced afterwards."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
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
    return file_key({"subagent": agent_id} if agent_id is not None else {"main": path.stem})


def _meta(path: Path) -> dict:
    try:
        meta = json.loads(_read_at(path, 0, META_MAX_BYTES))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _text_or_none(value) -> str | None:
    return value if isinstance(value, str) else None


def _anything(path: Path) -> bool:
    return True


def describe(path: Path, readable: Callable[[Path], bool] = _anything) -> dict:
    """The file's descriptor; a subagent's meta file is read only when `readable`."""
    agent_id = _subagent_id(path)
    if agent_id is None:
        return {"main": path.stem}
    meta_path = path.with_name(f"{_AGENT_PREFIX}{agent_id}.meta.json")
    meta = _meta(meta_path) if readable(meta_path) else {}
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


def _last_lines_start(path: Path, n: int) -> int:
    """The offset where the last `n` complete lines begin, found reading backwards one
    64 KB block at a time (never more in memory); 0 when the file has fewer."""
    pos = _size(path) or 0
    newlines = 0
    while pos > 0:
        step = min(TAIL_BLOCK, pos)
        pos -= step
        block = _read_at(path, pos, step)
        i = len(block)
        while (i := block.rfind(b"\n", 0, i)) >= 0:
            newlines += 1
            if newlines == n + 1:
                return pos + i + 1
    return 0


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
    """Follows one session: its newest main file and that file's subagents.

    Every file is checked with `readable` before it is first read (the main file, an
    older main `since` names, each subagent file and its meta file); a file it refuses
    is never opened. One call reads at most PASS_MAX_BYTES across all files: `replay`
    spends it on the older mains `since` names, then the main file, then the subagent
    files newest first, and `poll` on the files being drained, the main file, then the
    subagent files in turn. A file the budget did not reach keeps its cursor, so a later
    `poll` reads it from there and nothing is lost or read twice."""

    def __init__(self, resolve_main: Callable[[], Path | None],
                 readable: Callable[[Path], bool]):
        self._resolve_main = resolve_main
        self._readable = readable
        self._main: Path | None = None
        self._cursors: dict[str, FileCursor] = {}
        self._draining: list[tuple[FileCursor, int]] = []   # older files, read to a set end once
        self._descriptors: dict[Path, dict] = {}
        self._turn = 0                                      # the subagent file `poll` starts at

    def _discover(self, main: Path, known: dict[str, FileCursor] | None = None
                  ) -> dict[str, Path]:
        """`discover`, less what `readable` refuses; a file in `known` is not asked
        again (its reads go through `_read_at`, which never follows a link)."""
        known = known or {}
        return {key: path for key, path in discover(main).items()
                if key in known or self._readable(path)}

    def _describe(self, path: Path) -> dict:
        """`describe`, kept once complete: a subagent's meta can name its `tool_use_id`
        only after its first lines, so an incomplete one is read again next time."""
        known = self._descriptors.get(path)
        if known is not None:
            return known
        descriptor = describe(path, self._readable)
        if "main" in descriptor or descriptor["tool_use_id"] is not None:
            self._descriptors[path] = descriptor
        return descriptor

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
            if self._readable(path):
                found.append(path)
        return found

    @staticmethod
    def _read(cursor: FileCursor, limit: int) -> tuple[list[Entry], int]:
        """The cursor's next entries and the bytes that read took (a reset reads from 0)."""
        before = cursor.position
        entries = cursor.read(limit)
        after = cursor.position
        return entries, after - before if after >= before else after

    @staticmethod
    def _newest_first(files: dict[str, Path]) -> list[tuple[str, Path]]:
        def mtime(path: Path) -> float:
            try:
                return os.stat(path).st_mtime
            except OSError:
                return 0.0
        return sorted(files.items(), key=lambda item: mtime(item[1]), reverse=True)

    @staticmethod
    def _tail_start(path: Path) -> int:
        try:
            return _last_lines_start(path, REPLAY_ENTRIES)
        except OSError as exc:
            log.debug("transcript tail failed: %s %s", path, type(exc).__name__)
            return 0

    def replay(self, since: dict[str, int] | None) -> Batch:
        main = self._resolve_main()
        self._main = main
        self._cursors = {}
        self._draining = []
        if main is None:
            return []
        since = since or {}
        budget = PASS_MAX_BYTES
        current = self._discover(main)
        out: list[tuple[Path, list[Entry]]] = []
        for older in self._older_mains(main, since):
            for key, path in self._discover(older).items():
                if key in since and key not in current:
                    cursor = FileCursor(path, _start_offset(path, since[key]))
                    entries, used = self._read(cursor, min(REPLAY_MAX_BYTES, budget))
                    budget -= used
                    out.append((path, entries))
                    self._drain_later(cursor)
        main_key = _key_of(main)
        ordered = [(main_key, current[main_key])] if main_key in current else []
        ordered += self._newest_first({k: p for k, p in current.items() if k != main_key})
        for key, path in ordered:
            # A file absent from `since` starts at its last REPLAY_ENTRIES lines.
            offset = (_start_offset(path, since[key]) if key in since
                      else self._tail_start(path))
            cursor = FileCursor(path, offset)
            entries, used = self._read(cursor, min(REPLAY_MAX_BYTES, budget))
            budget -= used
            self._cursors[key] = cursor
            out.append((path, entries))
        return self._shrunk(out)

    def poll(self, max_bytes: int) -> Batch:
        main = self._resolve_main()
        if main is not None and main != self._main:
            if self._main is not None:
                for key, path in self._discover(self._main, self._cursors).items():
                    self._cursors.setdefault(key, FileCursor(path))
                for cursor in self._cursors.values():
                    self._drain_later(cursor)
            self._main = main
            self._cursors = {key: FileCursor(path) for key, path in self._discover(main).items()}
        elif self._main is not None:
            for key, path in self._discover(self._main, self._cursors).items():
                self._cursors.setdefault(key, FileCursor(path))
        budget = PASS_MAX_BYTES
        out: list[tuple[Path, list[Entry]]] = []
        still = []
        for cursor, target in self._draining:
            entries, used = self._read(cursor, min(max_bytes, budget, target - cursor.position))
            budget -= used
            out.append((cursor.path, entries))
            if cursor.position < target:
                still.append((cursor, target))
        self._draining = still
        main_key = _key_of(self._main) if self._main is not None else None
        if main_key in self._cursors:
            cursor = self._cursors[main_key]
            entries, used = self._read(cursor, min(max_bytes, budget))
            budget -= used
            out.append((cursor.path, entries))
        others = [c for key, c in self._cursors.items() if key != main_key]
        if others:
            first = self._turn % len(others)
            for i, cursor in enumerate(others[first:] + others[:first]):
                if budget <= 0:
                    # The next poll starts with the first file this one did not reach.
                    self._turn = first + i
                    break
                entries, used = self._read(cursor, min(max_bytes, budget))
                budget -= used
                out.append((cursor.path, entries))
        return self._shrunk(out)

    def _shrunk(self, batch: list[tuple[Path, list[Entry]]]) -> Batch:
        return [(self._describe(path), [Entry(e.start, e.end, shrink(e.line)) for e in entries])
                for path, entries in batch if entries]
