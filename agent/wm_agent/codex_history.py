"""Codex's history: a thread's items for the chat, and each Codex home's threads for the
machine's history list.

- `read` asks a one-shot `codex app-server` in the session's home for `thread/read` with turns
  and makes its items through `CodexItems`, the converter of the live items, so the ids match.
  It is for a thread no process runs; one the runtime runs is read by its adapter
  (`Adapter.history`) on the session's own connection.
- `since` for Codex is `{"turns": <n>}`: the turns of the thread that had ended at the read. A
  read after `n` sends only the items of the turns after the first `n`.
- `CodexReader` is a Codex session's history reader in the chat: for a session the runtime runs
  it asks the adapter (`ReaderDeps.ask_history`); when no answer comes within
  ASK_TIMEOUT_SECONDS, or for a session the runtime does not run, the one-shot read, on a
  thread of its own, so the chat loop never waits on Codex. There is no tail: a thread no
  process runs does not change, and one the runtime runs sends its items live. When live
  updates were dropped, the reader reads again from the viewer's `since`, after the read in
  flight when there is one. A read the adapter fails (the session not settled, no thread id
  yet, a refusal, the agent exiting) falls back to the one-shot; a failed one-shot ends the
  replay empty. An attach before the thread id is known replays once the id appears.
- `Threads` lists each home's `thread/list`, newest first, as history list rows, at most
  THREADS_LIMIT per home, cached for THREADS_CACHE_SECONDS per home. Each home due a read gets
  an equal share of what is left of THREADS_BUDGET_SECONDS; one that does not answer gives no
  rows and is asked again after THREADS_FAILED_SECONDS.

Both one-shots initialize with the experimental API, as the adapter does, so a read shows the
items a session's adapter sees.

Mooring never reads a Codex file, the auth file included: it asks the app-server. Only the
methods, the duration and an outcome code are logged, never a line or an item.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import oneshot
from wm_agent.adapters import codex_launch
from wm_agent.adapters.codex_items import CodexItems, finished_turns
from wm_agent.adapters.jsonrpc import JsonRpcError
from wm_agent.chat_frames import GO, HOLD, Attachment, History, ReaderDeps, changed, frame, pack

log = logging.getLogger("wm.codex_history")

READ_TIMEOUT_SECONDS = 20.0
# How long a running session's adapter has to answer a history read before the one-shot reads.
ASK_TIMEOUT_SECONDS = 10.0
THREADS_CACHE_SECONDS = 60.0
# How long a home that did not answer is left out before it is asked again.
THREADS_FAILED_SECONDS = 10.0
THREADS_LIMIT = 50
# The whole list's budget across the homes: the panel waits 10 s for a history list.
THREADS_BUDGET_SECONDS = 8.0
TITLE_MAX = 80


def _reason(error: JsonRpcError) -> str:
    return f"error {error.code}"


def read(home: Path, thread_id: str, *, after: int = 0, env: Mapping[str, str], cwd: Path,
         run: Callable = oneshot.run) -> History:
    """The thread's items after its first `after` turns, from one `thread/read` with turns in
    a one-shot app-server in `home`; on a failure no items and the reason."""
    (answer,) = run(codex_launch.APP_SERVER, env=codex_launch.child_env(env, home), cwd=cwd,
                    handshake=codex_launch.handshake(experimental=True),
                    requests=[("thread/read", {"threadId": thread_id, "includeTurns": True})],
                    timeout=READ_TIMEOUT_SECONDS)
    if isinstance(answer, JsonRpcError):
        return History(reason=_reason(answer))
    thread = answer.get("thread") if isinstance(answer, dict) else None
    if not isinstance(thread, dict):
        return History(reason="no thread")
    items = CodexItems()
    return History(items=items.thread(thread, after=after), facts=items.facts(),
                   turns=finished_turns(thread))


def _iso(seconds: object) -> str | None:
    if isinstance(seconds, bool) or not isinstance(seconds, int):
        return None
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def _row(thread: object, account: int) -> dict | None:
    """A history list row, or None for a thread without an id or an absolute folder."""
    if not isinstance(thread, dict) or not isinstance(thread.get("id"), str):
        return None
    cwd = thread.get("cwd")
    if not isinstance(cwd, str) or not cwd.startswith("/"):
        return None
    name, preview = thread.get("name"), thread.get("preview")
    title = name[:TITLE_MAX] if isinstance(name, str) and name.strip() else \
        preview.strip()[:TITLE_MAX] if isinstance(preview, str) and preview.strip() else None
    return {"agent": codex_launch.AGENT, "agent_session_id": thread["id"], "cwd": cwd,
            "title": title, "last_at": _iso(thread.get("updatedAt")), "account": account}


class Threads:
    """Each home's threads as history list rows `{agent, agent_session_id, cwd, title,
    last_at, account}`, `account` the home's position from 1."""

    def __init__(self, homes: tuple[Path, ...], *, env: Mapping[str, str], cwd: Path,
                 run: Callable = oneshot.run, now: Callable[[], float] = time.monotonic) -> None:
        self._homes = homes
        self._env = dict(env)
        self._cwd = cwd
        self._run = run
        self._now = now
        self._lock = threading.Lock()
        # Per home: when it was read and its rows, None for a home that did not answer.
        self._cache: dict[int, tuple[float, list[dict] | None]] = {}

    def __call__(self) -> list[dict]:
        with self._lock:
            started = self._now()
            due = [account for account in range(1, len(self._homes) + 1)
                   if not self._fresh(account, started)]
            for n, account in enumerate(due):
                # each home its share of what is left, so a hung one cannot starve the rest
                left = THREADS_BUDGET_SECONDS - (self._now() - started)
                if left <= 0:
                    break
                listed = self._list(self._homes[account - 1], account, left / (len(due) - n))
                self._cache[account] = (self._now(), listed)
            rows: list[dict] = []
            for account in range(1, len(self._homes) + 1):
                cached = self._cache.get(account)
                if cached is not None and cached[1] is not None:
                    rows += cached[1]
            return rows

    def _fresh(self, account: int, now: float) -> bool:
        cached = self._cache.get(account)
        if cached is None:
            return False
        keep = THREADS_CACHE_SECONDS if cached[1] is not None else THREADS_FAILED_SECONDS
        return now - cached[0] < keep

    def _list(self, home: Path, account: int, timeout: float) -> list[dict] | None:
        (answer,) = self._run(
            codex_launch.APP_SERVER, env=codex_launch.child_env(self._env, home), cwd=self._cwd,
            handshake=codex_launch.handshake(experimental=True),
            requests=[("thread/list", {"limit": THREADS_LIMIT, "sortKey": "updated_at"})],
            timeout=timeout)
        if isinstance(answer, JsonRpcError) or not isinstance(answer, dict):
            log.info("Codex threads of home %s: %s", account,
                     _reason(answer) if isinstance(answer, JsonRpcError) else "no list")
            return None
        data = answer.get("data")
        rows = [_row(thread, account) for thread in data] if isinstance(data, list) else []
        return [row for row in rows if row is not None][:THREADS_LIMIT]


class CodexReader:
    """A Codex session's history in the chat: one read, from the running adapter or the
    one-shot, then the live items the service forwards."""

    # The agent its log lines name.
    LABEL = "Codex"

    def __init__(self, deps: ReaderDeps, *, monotonic: Callable[[], float] = time.monotonic,
                 spawn: Callable[[Callable[[], None]], None] | None = None) -> None:
        self._deps = deps
        self._mono = monotonic
        self._spawn = spawn or _thread
        self._lock = threading.Lock()
        # The read in flight: the adapter's ack, or "oneshot"; when the adapter was asked;
        # whether its frames end the replay; the turns it reads after.
        self._asked: str | None = None
        self._asked_at = 0.0
        self._replay_done = False
        self._after = 0
        self._answer: History | None = None
        # Published updates were dropped and no read since holds them.
        self._overflow = False
        # The `since` last sent: the turns a read after dropped updates starts after.
        self._turns = 0

    def attach(self, att: Attachment) -> bool:
        self._turns = self._position(att.since or {})
        att.live = self._deps.live(att.session_id)
        if att.agent_session_id is None:
            att.pending.append(frame(att, [], replay_done=True))
            return True
        self._ask(att, replay_done=True)
        return True

    def fill(self, att: Attachment, overflow: bool) -> str:
        with self._lock:
            self._overflow = self._overflow or overflow
        if att.agent_session_id is None:
            entry = self._deps.session_map.get(att.session_id)
            att.agent_session_id = entry.agent_session_id if entry is not None else None
            if att.agent_session_id is not None:
                # the viewer had its `replay_done`: the thread's items go out as ordinary frames
                self._ask(att, replay_done=False)
        if self._asked is None and self._overflow and att.agent_session_id is not None:
            self._ask(att, replay_done=False)
        if self._asked is not None:
            with self._lock:
                answer, self._answer = self._answer, None
            if answer is None:
                if self._asked != "oneshot" and self._mono() - self._asked_at \
                        > ASK_TIMEOUT_SECONDS:
                    self._fallback(att)
                return HOLD
            if answer.reason is not None and self._asked != "oneshot":
                log.info("%s history of session %s: %s", self.LABEL, att.session_id,
                         answer.reason)
                self._fallback(att)
                return HOLD
            self._asked = None
            if not self._take(att, answer):
                return HOLD
            if self._overflow:
                # updates were dropped while the read was in flight: read again from here
                self._ask(att, replay_done=False)
                return HOLD
        att.live = self._deps.live(att.session_id)
        return GO

    def delivered(self, ack: str, history: History) -> bool:
        with self._lock:
            if ack != self._asked:
                return False
            self._answer = history
            if ack != "oneshot" and history.reason is None:
                # the adapter's read holds every update published before it
                self._overflow = False
            return True

    def _ask(self, att: Attachment, replay_done: bool) -> None:
        with self._lock:
            self._overflow = False
        self._replay_done = replay_done
        self._after = self._turns
        if not self._deps.live(att.session_id):
            self._read_oneshot(att)
            return
        self._asked = f"history-{uuid.uuid4().hex}"
        self._asked_at = self._mono()
        self._deps.ask_history(att.session_id, self._asked, self._after)

    def _fallback(self, att: Attachment) -> None:
        """The adapter did not answer: the one-shot reads the thread instead."""
        self._read_oneshot(att)

    def _read_oneshot(self, att: Attachment) -> None:
        """The read on a thread of its own; its answer is taken on a later pass."""
        with self._lock:
            self._asked = "oneshot"
        agent, account = att.agent or codex_launch.AGENT, att.account
        conversation, after, folder = att.agent_session_id, self._after, att.cwd

        def work() -> None:
            try:
                history = self._deps.read_history(agent, account, conversation, after, folder)
            except Exception as error:  # noqa: BLE001 - the viewer gets an empty replay
                history = History(reason=type(error).__name__)
            self.delivered("oneshot", history)

        self._spawn(work)

    def _position(self, since: dict) -> int:
        """Where a read from the viewer's `since` starts: the turns it names."""
        turns = since.get("turns", 0)
        return turns if type(turns) is int else 0

    def _take(self, att: Attachment, answer: History) -> bool:
        """Queues the read's frames; False when it asked again instead."""
        if answer.reason is not None:
            log.info("%s history of session %s: %s", self.LABEL, att.session_id, answer.reason)
        since = None
        if answer.turns is not None:
            self._turns = answer.turns
            since = {"turns": answer.turns}
        frames = pack(att, [(answer.items, None, 0)], since,
                      changed(att.sent_facts, answer.facts), self._replay_done)
        if self._replay_done:
            att.replaying = True
        att.pending.extend(frames)
        return True


def _thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="codex-history", daemon=True).start()
