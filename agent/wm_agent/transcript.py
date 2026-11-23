"""Tails a session's Claude Code transcript and its subagent transcripts for the chat view.

Per file: a byte-offset cursor and a partial-line buffer, so only complete lines leave and none
twice; a file shorter than its cursor starts again at 0. Lines are shrunk (oversized tool results
cut, base64 images replaced) while `start` and `end` stay true file offsets. Transcript text is
never logged.

A replay sends only the subagent files that belong to the lines it sends: the ones whose Task
or Agent call is among them (in the main file or in a subagent file it sends), or, when no call
is known, the ones written since the first main line. A teammate's meta file names no call id,
only the `name` its Agent call gave it, so its call is found by that name; a name given more
than once pairs each run with the nearest free call that started at or before the run's first
line. The others wait, unread, until they change or a later line names their call.
"""
import errno
import json
import logging
import os
import re
import stat
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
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
# How much of a teammate's file is read for the time of its first line.
START_MAX_BYTES = 256 * 1024
# A dormant subagent file's stat is checked every this many polls, not on each: a lead
# session holds hundreds of them. A call naming one wakes it on the poll that reads the call.
DORMANT_CHECK_POLLS = 4
_AGENT_PREFIX = "agent-"
# The tools whose `tool_use` starts a subagent; its id is the meta file's `toolUseId`.
_SUBAGENT_TOOLS = frozenset({"Task", "Agent"})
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


@dataclass(frozen=True)
class Meta:
    """What a subagent's meta file says: its call id, or for a teammate only its name."""
    call: str | None
    name: str | None
    agent_type: str | None


def read_meta(path: Path, readable: Callable[[Path], bool] = _anything) -> Meta:
    """A subagent file's meta; read only when `readable`, empty when absent."""
    meta_path = path.with_name(f"{_AGENT_PREFIX}{_subagent_id(path)}.meta.json")
    meta = _meta(meta_path) if readable(meta_path) else {}
    return Meta(_text_or_none(meta.get("toolUseId")), _text_or_none(meta.get("name")),
                _text_or_none(meta.get("agentType")))


def describe(path: Path, readable: Callable[[Path], bool] = _anything) -> dict:
    """The file's descriptor; a subagent's meta file is read only when `readable`."""
    agent_id = _subagent_id(path)
    if agent_id is None:
        return {"main": path.stem}
    meta = read_meta(path, readable)
    return {"subagent": agent_id, "tool_use_id": meta.call, "agent_type": meta.agent_type}


def pair_runs(calls: dict[str, float | None], runs: dict[Path, float | None]) -> dict[Path, str]:
    """Pairs the runs of one teammate name with the Agent calls of that name. Each run,
    earliest first, takes the latest call not yet taken that started at or before the run's
    first line: a run is never paired with a call made after it started. A run with no
    time, one that started at the same time as another, or one whose nearest call is tied
    stays unpaired; only one call and one run, either without a time, pair as they are.
    The result depends only on the two sets."""
    if len(calls) == 1 and len(runs) == 1:
        (call, called), (run, started) = next(iter(calls.items())), next(iter(runs.items()))
        if called is None or started is None:
            return {run: call}
    free = sorted((t, call) for call, t in calls.items() if t is not None)
    timed = sorted((t, str(path), path) for path, t in runs.items() if t is not None)
    starts = [t for t, _, _ in timed]
    out = {}
    for t, _, path in timed:
        if starts.count(t) > 1:
            continue
        before = [item for item in free if item[0] <= t]
        if not before or (len(before) > 1 and before[-2][0] == before[-1][0]):
            continue
        out[path] = before[-1][1]
        free.remove(before[-1])
    return out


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


def _parsed(line: str) -> dict:
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return {}
    return entry if isinstance(entry, dict) else {}


def _blocks(entry: dict) -> list:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return content if isinstance(content, list) else []


def _time(entry: dict) -> float | None:
    try:
        return datetime.fromisoformat(entry.get("timestamp")).timestamp()
    except (ValueError, TypeError):
        return None


Named = dict[str, dict[str, float | None]]


def subagent_calls(entries: list[Entry], answers: bool = False,
                   names: Named | None = None) -> set[str]:
    """The ids of the Task and Agent calls in `entries`; with `answers`, also the id of
    every call whose result they carry. `names` gathers, for each `input.name` a call
    gives a teammate, every such call's id and the time of its line."""
    ids = set()
    for entry in entries:
        if '"tool_use"' not in entry.line and not (answers and '"tool_result"' in entry.line):
            continue
        parsed = _parsed(entry.line)
        for block in _blocks(parsed):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") in _SUBAGENT_TOOLS:
                call = block.get("id")
                given = block.get("input")
                given = given.get("name") if isinstance(given, dict) else None
                if names is not None and isinstance(call, str) and isinstance(given, str):
                    names.setdefault(given, {})[call] = _time(parsed)
            elif answers and block.get("type") == "tool_result":
                call = block.get("tool_use_id")
            else:
                continue
            if isinstance(call, str):
                ids.add(call)
    return ids


def first_time(entries: list[Entry]) -> float | None:
    """The `timestamp` of the first entry that has one, as epoch seconds."""
    for entry in entries:
        if '"timestamp"' not in entry.line:
            continue
        t = _time(_parsed(entry.line))
        if t is not None:
            return t
    return None


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def _start_offset(path: Path, offset) -> int:
    size = _size(path) or 0
    if isinstance(offset, int) and not isinstance(offset, bool) and 0 <= offset <= size:
        return offset
    return 0


Batch = list[tuple[dict, list[Entry]]]


class Tailer:
    """Follows one session: its newest main file and that file's subagents.

    A file `readable` refuses is never opened. One call reads at most PASS_MAX_BYTES across all
    files; a file the budget did not reach keeps its cursor for a later `poll`. A subagent
    file `replay` left out is dormant: no cursor, only its size and mtime then. The Task and
    Agent calls read so far, paired with the teammate files of the same name, give each
    teammate its call id."""

    def __init__(self, resolve_main: Callable[[], Path | None],
                 readable: Callable[[Path], bool]):
        self._resolve_main = resolve_main
        self._readable = readable
        self._main: Path | None = None
        self._cursors: dict[str, FileCursor] = {}
        self._draining: list[tuple[FileCursor, int]] = []   # older files, read to a set end once
        self._descriptors: dict[Path, dict] = {}
        self._turn = 0                                      # the subagent file `poll` starts at
        self._dormant: dict[str, tuple[Path, tuple[int, int] | None]] = {}
        self._names: Named = {}                             # a teammate name's calls
        self._metas: dict[Path, Meta] = {}                  # kept once they name something
        self._by_name: dict[str, set[Path]] = {}            # teammate files by name
        self._starts: dict[Path, float] = {}                # a teammate file's first line
        self._polls = 0                                     # since the replay

    def _discover(self, main: Path, known: Collection[str] = ()) -> dict[str, Path]:
        """`discover`, less what `readable` refuses; a file in `known` is not asked
        again (its reads go through `_read_at`, which never follows a link)."""
        return {key: path for key, path in discover(main).items()
                if key in known or self._readable(path)}

    def _describe(self, path: Path) -> dict:
        """`describe`, kept once complete: a subagent's meta can name its `tool_use_id`
        only after its first lines, so an incomplete one is read again next time. A
        teammate's call is paired anew each time: a call or run read later can change it."""
        known = self._descriptors.get(path)
        if known is not None:
            return known
        agent_id = _subagent_id(path)
        if agent_id is None:
            descriptor = self._descriptors[path] = {"main": path.stem}
            return descriptor
        meta = self._metas.get(path)
        if meta is None:
            meta = read_meta(path, self._readable)
            if meta.call is not None or meta.name is not None:
                self._metas[path] = meta
        descriptor = {"subagent": agent_id, "tool_use_id": meta.call,
                      "agent_type": meta.agent_type}
        if meta.call is not None:
            self._descriptors[path] = descriptor
        elif meta.name is not None:
            self._by_name.setdefault(meta.name, set()).add(path)
            descriptor["tool_use_id"] = self._paired(path, meta.name)
        return descriptor

    def _paired(self, path: Path, name: str) -> str | None:
        calls = self._names.get(name)
        if not calls:
            return None
        return pair_runs(calls, {run: self._start(run) for run in self._by_name[name]}).get(path)

    def _start(self, path: Path) -> float | None:
        """The time of a teammate file's first line, kept once found."""
        known = self._starts.get(path)
        if known is not None:
            return known
        try:
            head = _read_at(path, 0, START_MAX_BYTES)
        except OSError:
            return None
        start = first_time(_entries(head[:head.rfind(b"\n") + 1], 0))
        if start is not None:
            self._starts[path] = start
        return start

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

    @staticmethod
    def _belongs(path: Path, call: str | None, calls: set[str], since: float | None) -> bool:
        """Whether a subagent file belongs to the replayed lines: its `call` is among
        `calls`, or no call is known for it and it was written at or after `since`."""
        if call is not None:
            return call in calls
        if since is None:
            return False
        try:
            return os.stat(path).st_mtime >= since
        except OSError:
            return False

    def _wake(self, calls: set[str], stamps: bool) -> None:
        """Dormant files whose call is in `calls`, or, with `stamps`, that changed since the
        replay, get a cursor at their last REPLAY_ENTRIES lines."""
        if not calls and not stamps:
            return
        for key, (path, stamp) in list(self._dormant.items()):
            if ((calls and self._describe(path)["tool_use_id"] in calls)
                    or (stamps and _stamp(path) != stamp)):
                del self._dormant[key]
                self._cursors[key] = FileCursor(path, self._tail_start(path))

    def replay(self, since: dict[str, int] | None) -> Batch:
        main = self._resolve_main()
        self._main = main
        self._cursors = {}
        self._draining = []
        self._dormant = {}
        self._names = {}
        self._by_name = {}
        self._polls = 0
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
        calls: set[str] = set()
        shown_since = None
        if main_key in current:
            entries, budget = self._replay_file(main_key, current[main_key], since, budget, out)
            # On a resume the viewer holds the earlier lines, so a result names a call it shows.
            calls = subagent_calls(entries, answers=main_key in since, names=self._names)
            shown_since = first_time(entries)
        waiting = self._newest_first({k: p for k, p in current.items() if k != main_key})
        for _, path in waiting:                 # every teammate's name is known before pairing
            self._describe(path)
        # A replayed subagent's own Task and Agent calls bring their subagents in, until a
        # round brings none: at most one round per file.
        while waiting:
            left = []
            for key, path in waiting:
                call = self._describe(path)["tool_use_id"]
                if key in since or self._belongs(path, call, calls, shown_since):
                    entries, budget = self._replay_file(key, path, since, budget, out)
                    calls |= subagent_calls(entries, answers=key in since, names=self._names)
                else:
                    left.append((key, path))
            if len(left) == len(waiting):
                break
            waiting = left
        for key, path in waiting:
            self._dormant[key] = (path, _stamp(path))
        return self._shrunk(out)

    def _replay_file(self, key: str, path: Path, since: dict, budget: int,
                     out: list[tuple[Path, list[Entry]]]) -> tuple[list[Entry], int]:
        """Reads one file for `replay` into `out`; its entries and the budget left. A file
        absent from `since` starts at its last REPLAY_ENTRIES lines."""
        offset = _start_offset(path, since[key]) if key in since else self._tail_start(path)
        cursor = FileCursor(path, offset)
        entries, used = self._read(cursor, min(REPLAY_MAX_BYTES, budget))
        self._cursors[key] = cursor
        out.append((path, entries))
        return entries, budget - used

    def poll(self, max_bytes: int) -> Batch:
        main = self._resolve_main()
        if main is not None and main != self._main:
            if self._main is not None:
                self._follow_new_files()
                for cursor in self._cursors.values():
                    self._drain_later(cursor)
            self._main = main
            self._dormant = {}
            self._names = {}
            self._by_name = {}
            self._cursors = {key: FileCursor(path) for key, path in self._discover(main).items()}
        elif self._main is not None:
            self._follow_new_files()
        self._polls += 1
        stamps = bool(self._dormant) and self._polls % DORMANT_CHECK_POLLS == 0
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
            self._wake(subagent_calls(entries, names=self._names), stamps)
        elif self._dormant:
            self._wake(set(), stamps)
        others = [c for key, c in self._cursors.items() if key != main_key]
        found: set[str] = set()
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
                found |= subagent_calls(entries, names=self._names)
        # A call in a subagent file wakes its subagent for the next poll.
        if self._dormant:
            self._wake(found, False)
        return self._shrunk(out)

    def _follow_new_files(self) -> None:
        """A cursor from 0 for every file of the followed main found since; never for a
        dormant one."""
        known = self._cursors.keys() | self._dormant.keys()
        for key, path in self._discover(self._main, known).items():
            if key not in self._dormant:
                self._cursors.setdefault(key, FileCursor(path))

    def _shrunk(self, batch: list[tuple[Path, list[Entry]]]) -> Batch:
        return [(self._describe(path), [Entry(e.start, e.end, shrink(e.line)) for e in entries])
                for path, entries in batch if entries]
