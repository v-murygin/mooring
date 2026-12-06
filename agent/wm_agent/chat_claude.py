"""Claude's history reader: a session's transcript as chat items, through `ClaudeItems`, so its
replay and its tail give the ids the runtime's live items have.

An attach replays the transcript as chat items, ending with a frame that carries `replay_done`.
After that, each pass reads by the source the service picks: while the session is live (the
runtime publishes its items) the tail stands still, once it has read what it owes: the files up
to their sizes at the replay (what the replay's cut left), everything after published updates
were dropped, and one read on the pass the session became live. Until then the published
updates wait (HOLD), so items go out old before new. While the tail stands still, a cursor of
its own reads the title entries of the main file, found again each pass, so `facts.title`
follows. Otherwise the transcript's tail, from `Tailer.positions()`. The last frame made from
one transcript read carries `since`, the positions after its entries; a live one does not. When
the runtime lets the session go, the tail reads the live period again, and sends its facts only
once it has read it all.

A replay that starts inside a main file first reads that file's Task calls before the start, at
most TASKS_SCAN_MAX_BYTES, so the list `tasks:<conversation>` it sends is whole; a file too long
for that sends no list.

A transcript needs a UUID `agent_session_id` whose main file lies, after `realpath`, under
`<config dir>/projects`; the tailer reads only what `_readable` accepts. An attach without an id
waits for the session to name one. Nothing here logs an item or a line.
"""
from __future__ import annotations

import logging
import os
import re
import stat
from pathlib import Path

from wm_agent import claude_paths, transcript
from wm_agent.adapters.claude_items import ClaudeItems
from wm_agent.chat_frames import (
    CHAT_FRAME_MAX_BYTES,
    GO,
    GONE,
    HOLD,
    REFUSED,
    Attachment,
    History,
    ReaderDeps,
    changed,
    frame,
    pack,
    parsed,
)

log = logging.getLogger("wm.chat")

# How much of the main files before a replay's start is read for their Task calls: one pass.
TASKS_SCAN_MAX_BYTES = transcript.PASS_MAX_BYTES

_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class ClaudeReader:
    def __init__(self, deps: ReaderDeps) -> None:
        self._deps = deps
        self.items = ClaudeItems(None)
        self.path: Path | None = None
        self.tailer: transcript.Tailer | None = None
        # Published updates were dropped: the transcript is read while live too, until a
        # read brings nothing.
        self.resync = False
        # While live after the replay: the sizes its files had then, which the tail reads up
        # to before it stands still.
        self.catchup: dict[str, int] | None = None
        # While live: the main file, read for its title entries only.
        self.titles: transcript.FileCursor | None = None
        # After the runtime let the session go: the sizes its files had then. The tail reads
        # the live period again up to them, and sends no facts until it has.
        self.refeed: dict[str, int] | None = None

    def delivered(self, ack: str, history: History) -> bool:
        return False

    def attach(self, att: Attachment) -> bool:
        if att.agent_session_id is None:
            att.pending.append(frame(att, [], replay_done=True))
            return True
        try:
            self.path = self._resolve(att)
            if self.path is not None:
                self._replay(att, att.since, replay_done=True)
        except Exception as error:  # noqa: BLE001 - a failed attach drops only itself
            log.warning("chat attach for session %s failed: %s", att.session_id,
                        type(error).__name__)
            self.path = None
        if self.path is None:
            self.tailer = None
            att.pending.clear()
            att.pending.append(frame(att, [], replay_done=True))
            return False
        return True

    def fill(self, att: Attachment, overflow: bool) -> str:
        """Queues the transcript's new lines. While the session is live the tail reads only
        what it still owes (the replay's catch-up, a resync after dropped updates, the pass the
        session became live), and the published updates wait until it has read that;
        otherwise only the title entries are read."""
        self.resync |= overflow
        if self.tailer is None and not self._identify(att):
            self.tailer = None
            return REFUSED
        if self.tailer is None:
            return GO
        live = self._deps.live(att.session_id)
        if not self._read(att, live):
            return GONE
        if live and (self.catchup is not None or self.resync):
            return HOLD
        return GO

    def _replay(self, att: Attachment, since: dict | None, replay_done: bool) -> None:
        """Reads the replay from `since` and queues its frames."""
        self.items.set_conversation(self.path.stem)
        self.tailer = self._deps.tailer_factory(lambda: self.path, _readable)
        batch = self.tailer.replay(since)
        self._seed_tasks(batch)
        att.pending.extend(self._transcript_frames(att, batch, replay_done))
        att.replaying = True
        att.live = self._deps.live(att.session_id)
        sizes = self.tailer.sizes()
        self.catchup = sizes if att.live and self.tailer.behind(sizes) else None

    def _seed_tasks(self, batch: transcript.Batch) -> None:
        """Each main file's Task calls before where the replay starts, to the converter, at
        most TASKS_SCAN_MAX_BYTES across the files; a file it cannot read from its start
        leaves its conversation's list unknown."""
        starts = {d["main"]: entries[0].start for d, entries in batch if "main" in d}
        starts.setdefault(self.path.stem,
                          self.tailer.positions().get(f"main:{self.path.stem}", 0))
        budget = TASKS_SCAN_MAX_BYTES
        for conversation, start in starts.items():
            path = self.path.with_name(f"{conversation}.jsonl")
            lines = transcript.task_lines(path, start, budget) \
                if start <= 0 or _readable(path) else None
            if lines is not None:
                budget -= start
            self.items.seed_lines(lines, conversation)

    def _read(self, att: Attachment, live: bool) -> bool:
        """One pass's transcript read; False when the transcript can no longer be read."""
        became_live = live and not att.live
        let_go = att.live and not live
        att.live = live
        if live:
            self.refeed = None
        else:
            self.catchup = None
            if let_go:
                self.refeed = self.tailer.sizes()
        if live and not (self.resync or self.catchup is not None or became_live):
            return self._read_titles(att)
        path = self._resolve(att)
        if path is None:
            return False
        self.path = path
        self.titles = None
        until = self.catchup if live and not self.resync else None
        batch = self.tailer.poll(CHAT_FRAME_MAX_BYTES, until)
        if not batch and until is None:
            self.resync = False
        if self.catchup is not None and not self.tailer.behind(self.catchup):
            self.catchup = None
        quiet = self.refeed is not None and self.tailer.behind(self.refeed)
        if not quiet:
            self.refeed = None
        att.pending.extend(self._transcript_frames(att, batch, facts=not quiet))
        return True

    def _read_titles(self, att: Attachment) -> bool:
        """While live: the main file's new `ai-title` and `custom-title` entries, from where
        the tail stands, to the converter, so `facts.title` follows; the tail stays put. The
        main file is found again each pass (`/clear` makes a new one) and read only when
        `_readable`. False when the transcript can no longer be found."""
        path = self._resolve(att)
        if path is None:
            return False
        self.path = path
        if not _readable(path):
            return True
        if self.titles is None or self.titles.path != path:
            self.titles = transcript.FileCursor(
                path, self.tailer.positions().get(f"main:{path.stem}", 0))
        updates = []
        for entry in self.titles.read(CHAT_FRAME_MAX_BYTES):
            if "ai-title" not in entry.line and "custom-title" not in entry.line:
                continue
            message = parsed(entry.line)
            if message is not None:
                updates += self.items.feed(message, conversation=self.path.stem)
        att.pending.extend(pack(att, [(updates, None, 0)], None,
                                changed(att.sent_facts, {"title": self.items.facts()["title"]})))
        return True

    def _identify(self, att: Attachment) -> bool:
        """An attachment made without an id: once the session names one, its replay goes
        out as ordinary frames (the viewer had its `replay_done`). False for a named
        transcript it cannot serve."""
        entry = self._deps.session_map.get(att.session_id)
        found = entry.agent_session_id if entry is not None else None
        if found is None:
            path = self._deps.external.transcript_path(att.session_id)
            found = Path(path).stem if path else None
        if found is None or not _UUID.fullmatch(found):
            return True
        att.agent_session_id = found
        self.path = self._resolve(att)
        if self.path is None:
            return False
        self._replay(att, None, replay_done=False)
        return True

    def _transcript_frames(self, att: Attachment, batch: transcript.Batch,
                           replay_done: bool = False, facts: bool = True) -> list[str]:
        """Every entry of one replay or poll through the converter, main files before their
        subagent files, as frames that each carry the `since` after their last whole entry,
        and the facts that changed unless `facts` is False. A new main file (`/clear`) first
        clears the fork points of the old one's prompts; a main file read again from its start
        (rewritten shorter) first has the converter forget what it built from it."""
        for key in self.tailer.take_restarts():
            if key.startswith("main:"):
                self.items.restart(key.removeprefix("main:"))
        updates = []
        if self.path.stem != self.items.conversation:
            updates = self.items.set_conversation(self.path.stem)
        units: list[tuple[list[dict], str | None, int]] = [(updates, None, 0)]
        for descriptor, entries in batch:
            key = transcript.file_key(descriptor)
            parent = descriptor.get("tool_use_id")
            agent_type = descriptor.get("agent_type")
            conversation = descriptor.get("main")
            for entry in entries:
                message = parsed(entry.line)
                units.append((self.items.feed(message, parent=parent, agent_type=agent_type,
                                              conversation=conversation)
                              if message is not None else [], key, entry.end))
        since = self.tailer.positions()
        for descriptor, entries in reversed(batch):
            since[transcript.file_key(descriptor)] = entries[0].start
        return pack(att, units, since,
                    changed(att.sent_facts, self.items.facts()) if facts else {}, replay_done)

    def _resolve(self, att: Attachment) -> Path | None:
        """The session's main transcript: the session map's path, else the external
        tracker's, else the one computed from the cwd and id - the first that exists.
        None, logged, when the result is outside the projects dir or the id is no UUID."""
        if not _UUID.fullmatch(att.agent_session_id or ""):
            log.info("chat attach refused for session %s", att.session_id)
            return None
        entry = self._deps.session_map.get(att.session_id)
        path = None
        for candidate in (entry.transcript_path if entry is not None else None,
                          self._deps.external.transcript_path(att.session_id)):
            if candidate and os.path.exists(candidate):
                path = candidate
                break
        if path is None:
            path = claude_paths.transcript_for(att.cwd, att.agent_session_id)
        confined = _confined(path)
        if confined is None:
            log.info("chat attach refused for session %s", att.session_id)
        return confined


def _confined(path: str | Path, suffixes: tuple[str, ...] = (".jsonl",)) -> Path | None:
    """The realpath of `path` when it lies under `<config dir>/projects` and ends in one
    of `suffixes`, else None."""
    root = os.path.realpath(claude_paths.config_dir() / "projects")
    real = os.path.realpath(path)
    if not real.endswith(suffixes) or os.path.commonpath([root, real]) != root:
        return None
    return Path(real)


def _readable(path: Path) -> bool:
    """THE rule for every file a chat tailer opens: confined as above (a transcript or a
    subagent's meta file) and, after realpath, a regular file. A planted symlink out of
    the projects dir, a FIFO or a directory is never read."""
    real = _confined(path, (".jsonl", ".meta.json"))
    if real is None:
        return False
    try:
        return stat.S_ISREG(os.stat(real).st_mode)
    except OSError:
        return False
