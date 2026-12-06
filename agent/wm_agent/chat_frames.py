"""What the chat service and the history readers share: an attachment (one viewer's window onto
one session), the reader protocol, a history read's result, and the chat frames made from item
updates.

An attachment's reader is its session's agent's (`AgentKind.history`): Claude's tails the
transcript (`chat_claude`), Codex's asks the running adapter or a one-shot app-server for the
thread (`codex_history`), an ACP agent's the running adapter or a one-shot `session/load`
(`acp_history`). Nothing here logs, stores or sends an item anywhere but the viewer.
"""
from __future__ import annotations

import collections
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from wm_agent.chat_items import FACT_KEYS

if TYPE_CHECKING:
    from wm_agent import transcript
    from wm_agent.external import ExternalTracker
    from wm_agent.session_map import SessionMap

CHAT_FRAME_MAX_BYTES = 256 * 1024

# What a reader's pass says to the service.
GO = "go"            # the published updates may follow
HOLD = "hold"        # the published updates wait: the reader still owes older items
GONE = "gone"        # the conversation can no longer be read: the attachment goes
REFUSED = "refused"  # the conversation cannot be served: what is pending goes, then it does


@dataclass
class History:
    """A history read: the conversation's items and facts, its position for the viewer's
    `since` (Codex: how many of its turns have ended; ACP: how many updates the source made in
    its `stream`), or the reason it failed (an outcome code, never a line)."""
    items: list[dict] = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    turns: int | None = None
    stream: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ReaderDeps:
    """What a reader may use. `ask_history(session_id, ack, after)` has the runtime ask a
    running session's adapter for its history (`Runtime.history_for`), answered through
    `ChatService.publish_replay`; `read_history(agent, account, conversation, after, folder)`
    reads the history of a conversation no process runs, blocking; `folder` is the session's
    working folder."""
    session_map: SessionMap
    external: ExternalTracker
    live: Callable[[int], bool]
    tailer_factory: Callable[[Callable[[], Path | None], Callable[[Path], bool]],
                             transcript.Tailer]
    ask_history: Callable[[int, str, int], None]
    read_history: Callable[[str, int | None, str, int, str], History]


class HistoryReader(Protocol):
    """One attachment's source of its conversation's history, made per attachment by
    `AgentKind.history`. Runs on the chat loop, but for `delivered`."""

    def attach(self, att: Attachment) -> bool:
        """Queues the replay from `att.since`, its last frame carrying `replay_done`; False
        when the conversation cannot be served."""
        ...

    def fill(self, att: Attachment, overflow: bool) -> str:
        """One pass's read: GO, HOLD, GONE or REFUSED. `overflow`: published updates were
        dropped since the last pass. The reader keeps `att.live` as it last saw it."""
        ...

    def delivered(self, ack: str, history: History) -> bool:
        """The answer to the history read `ack` names, from the runtime's thread; False when
        the read is not this reader's."""
        ...


class Attachment:
    """One viewer's window onto one session: its reader, the frames not yet taken and the
    updates the runtime published for it. `published`, `published_facts`, `overflow`,
    `refused` and `snapshot` are guarded by the service's lock; the rest belongs to the run
    loop."""

    def __init__(self, session: str, viewer: str, since: dict | None, cwd: str,
                 agent_session_id: str | None, agent: str | None, account: int | None):
        self.session = session
        self.viewer = viewer
        self.session_id = int(session)
        self.since = since
        self.cwd = cwd
        self.agent_session_id = agent_session_id
        self.agent = agent
        self.account = account
        self.reader: HistoryReader | None = None
        self.pending: collections.deque[str] = collections.deque()
        self.replaying = False
        # Answered as one it cannot serve: it sends what is pending, then leaves.
        self.refused = False
        self.published: list[dict] = []
        self.published_facts: dict = {}
        self.overflow = False
        # Whether the session was live on the reader's last pass; the runtime's snapshot of its
        # open requests and facts, and whether it went out.
        self.live = False
        self.snapshot: tuple[list[dict], dict] = ([], {})
        self.snapshotted = False
        # The facts as last sent, from either source: a frame carries the keys that changed.
        self.sent_facts = dict.fromkeys(FACT_KEYS)


def parsed(line: str) -> dict | None:
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return message if isinstance(message, dict) else None


def changed(held: dict, facts: dict) -> dict:
    """The facts that differ from `held`, which takes them."""
    out = {key: value for key, value in facts.items() if key in held and held[key] != value}
    held.update(out)
    return out


def pack(att: Attachment, units: list[tuple[list[dict], str | None, int]],
         since: dict[str, int] | None, facts: dict, replay_done: bool = False,
         reset: bool = False) -> list[str]:
    """`units` as frames of at most CHAT_FRAME_MAX_BYTES; an update larger than that goes
    alone. A unit is the updates of one entry, its stream key and the entry's end. Only the
    last frame carries `facts`, `replay_done` and, with `since` (the positions before the
    first unit), those positions moved past every unit; when they do not fit beside its
    updates they go in a frame of their own. With `reset` the first frame carries it. With
    none of these, no updates make no frame."""
    final = None
    if since is not None:
        final = dict(since)
        final.update((key, end) for _, key, end in units if key is not None)
    base = len(frame(att, [], reset=reset))
    tail = len(frame(att, [], since=final, facts=facts, replay_done=replay_done)) - base
    budget = CHAT_FRAME_MAX_BYTES - base
    frames, chunk, size = [], [], 0
    for updates, _, _ in units:
        for update in updates:
            n = len(json.dumps(update)) + 2
            if chunk and size + n > budget:
                frames.append(frame(att, chunk, reset=reset and not frames))
                chunk, size = [], 0
            chunk.append(update)
            size += n
    if chunk and size + tail > budget:
        frames.append(frame(att, chunk, reset=reset and not frames))
        chunk = []
    if chunk or facts or replay_done or (final is not None and frames) \
            or (reset and not frames):
        frames.append(frame(att, chunk, since=final, facts=facts, replay_done=replay_done,
                            reset=reset and not frames))
    return frames


def frame(att: Attachment, items: list[dict], *, since: dict[str, int] | None = None,
          facts: dict | None = None, replay_done: bool = False, reset: bool = False) -> str:
    body: dict = {"t": "chat", "session": att.session, "viewer": att.viewer, "items": items}
    if reset:
        body["reset"] = True
    if facts:
        body["facts"] = facts
    if since is not None:
        body["since"] = since
    if replay_done:
        body["replay_done"] = True
    return json.dumps(body)
