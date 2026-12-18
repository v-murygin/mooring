"""An ACP agent's history for the chat: a conversation's items, from the running adapter or from
the agent's own `session/load`.

- `read` asks a one-shot `<program> acp` for `initialize` and `session/load` of the conversation
  in its folder, and makes items of the `session/update` notifications the agent replays, before
  its answer and until it has been quiet for LINGER_SECONDS after it, through `AcpItems`, the
  converter of the live items. Its stream is `load` and its ids `load:i<n>`, so the same
  conversation read again gives the same ids. An agent whose `initialize` does not offer
  `loadSession` keeps no history Mooring can read: no items, the reason NO_LOAD. `session/load`
  runs no turn, so there is nothing to cancel: the child's input closes once the read is done.
  It is for a conversation no process runs; one the runtime runs is read by its adapter
  (`AcpAdapter.history`), from the items it made.
- `since` for an ACP agent is `{"updates:<stream>": <n>}`: the first `n` updates the source made
  in its stream, the running adapter's token (which its item ids carry) or `load`. A read from
  a `since` of the same stream gives each item an update after the first `n` touched, whole as
  it stands (`UpdateLog.since`), so a viewer that merges it beside what it holds shows no text
  twice. Positions of another stream (an adapter made again, or the one-shot after the session
  ended) mean nothing there: the read is made again from the start, and its first frame
  carries `reset`, so the viewer drops the items and facts of the other stream before it takes
  them. A one-shot for a viewer of another stream reads from the start at once.
- `AcpReader` is an ACP session's history reader in the chat: `CodexReader`'s, with ACP's
  `since`. For a session the runtime runs it asks the running adapter only, never the one-shot
  beside the live process: when the adapter does not answer (not settled yet, being made
  again, timed out) it asks again after RETRY_SECONDS. A session no process runs is read by
  the one-shot. A reason NO_LOAD replays one notice: "This agent keeps no history Mooring can
  read".

Only the methods, the duration and an outcome code are logged, never a line or an item.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from wm_agent import agents_probe, oneshot
from wm_agent.adapters import acp_profiles
from wm_agent.adapters.acp_items import AcpItems
from wm_agent.adapters.jsonrpc import JsonRpcError
from wm_agent.chat_frames import HOLD, Attachment, History, changed, pack
from wm_agent.chat_items import FACT_KEYS
from wm_agent.codex_history import CodexReader

if TYPE_CHECKING:
    from wm_agent.adapters.acp_profiles import Profile

log = logging.getLogger("wm.acp_history")

READ_TIMEOUT_SECONDS = 20.0
# How long the agent may stay quiet after its `session/load` answer before the read ends: the
# title and the context size can follow the answer.
LINGER_SECONDS = 0.3
# How long a live session's reader waits before it asks the adapter again.
RETRY_SECONDS = 1.0
RETRY = "retry"
STREAM = "load"
SINCE_PREFIX = "updates:"
NO_LOAD = "no_load"
NO_HISTORY_TEXT = "This agent keeps no history Mooring can read"
NO_HISTORY = {"op": "completed", "id": f"{STREAM}:none", "kind": "notice",
              "notice_kind": "other", "text": NO_HISTORY_TEXT, "truncated": False}


def _reason(error: JsonRpcError) -> str:
    return f"error {error.code}"


def read(profile: Profile, agent_session_id: str, folder: str, *, after: int = 0,
         env: Mapping[str, str], cwd: Path, run: Callable = oneshot.run) -> History:
    """The conversation's items after the first `after` updates of the `load` stream, from one
    `session/load` in a one-shot `<program> acp`, run in `folder` when it is a folder, else in
    `cwd`; on a failure no items and the reason."""
    from wm_agent.adapters.registry import AGENT_SESSION_ID_RX
    if not AGENT_SESSION_ID_RX.fullmatch(agent_session_id):
        return History(reason="bad_session_id")
    if not os.path.isabs(folder) or "\x00" in folder:
        return History(reason="bad_folder")
    items = AcpItems(f"{STREAM}:")

    def notified(method: str, params: object) -> None:
        if method != "session/update" or not isinstance(params, dict) \
                or params.get("sessionId") != agent_session_id:
            return
        try:
            items.feed(params.get("update"))
        except Exception as error:  # noqa: BLE001 - one update must not end the read; no
            # traceback, as its message might hold item text
            log.error("%s history: an update failed (%s)", profile.agent, type(error).__name__)

    initialized, loaded = run(
        [profile.program, *profile.args], env=agents_probe.acp_child_env(profile, env),
        cwd=Path(folder) if os.path.isdir(folder) else cwd, handshake=[],
        requests=[("initialize", acp_profiles.initialize_params()),
                  ("session/load", {"sessionId": agent_session_id, "cwd": folder,
                                    "mcpServers": []})],
        timeout=READ_TIMEOUT_SECONDS, with_version=True, notified=notified,
        linger=LINGER_SECONDS)
    if isinstance(initialized, JsonRpcError):
        return History(reason=_reason(initialized))
    agent = initialized.get("agentCapabilities") if isinstance(initialized, dict) else None
    if not isinstance(agent, dict) or agent.get("loadSession") is not True:
        return History(reason=NO_LOAD)
    if isinstance(loaded, JsonRpcError):
        return History(reason=_reason(loaded))
    if isinstance(loaded, dict) and isinstance(loaded.get("configOptions"), list):
        items.set_options(loaded["configOptions"])
    # the conversation's last text is whole: no process runs its turn
    items.end_turn(None)
    return History(items=items.log.since(after), facts=items.facts(), turns=items.log.count,
                   stream=STREAM)


def since_of(since: Mapping) -> tuple[str | None, int]:
    """The stream and position an ACP `since` names, or `(None, 0)`."""
    for key, value in since.items():
        if isinstance(key, str) and key.startswith(SINCE_PREFIX) and type(value) is int:
            return key.removeprefix(SINCE_PREFIX), value
    return None, 0


class AcpReader(CodexReader):
    """An ACP session's history in the chat: one read, from the running adapter or the
    one-shot `session/load`, then the live items the service forwards."""

    LABEL = "ACP"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # The stream the viewer's position counts in.
        self._stream: str | None = None
        # The viewer holds items of another stream: the next read's first frame says `reset`.
        self._reset = False
        # When the adapter is asked again, after it did not answer for a live session.
        self._retry_at = 0.0

    def fill(self, att: Attachment, overflow: bool) -> str:
        if self._asked == RETRY:
            if self._mono() < self._retry_at:
                with self._lock:
                    self._overflow = self._overflow or overflow
                return HOLD
            self._ask(att, replay_done=self._replay_done)
        return super().fill(att, overflow)

    def _fallback(self, att: Attachment) -> None:
        # a one-shot beside the live process is never run: the adapter is asked again
        if not self._deps.live(att.session_id):
            self._read_oneshot(att)
            return
        with self._lock:
            self._asked = RETRY
        self._retry_at = self._mono() + RETRY_SECONDS

    def _read_oneshot(self, att: Attachment) -> None:
        if self._stream != STREAM:
            # positions of the adapter's stream mean nothing to the one-shot's
            self._after = 0
        super()._read_oneshot(att)

    def _position(self, since: dict) -> int:
        self._stream, position = since_of(since)
        return position

    def _take(self, att: Attachment, answer: History) -> bool:
        if answer.reason is not None:
            if answer.reason != NO_LOAD:
                log.info("ACP history of session %s: %s", att.session_id, answer.reason)
            # the viewer keeps what it holds, and its `since`
            items = [NO_HISTORY] if answer.reason == NO_LOAD else []
            since, self._reset = None, False
        else:
            if answer.stream is not None and self._stream is not None \
                    and answer.stream != self._stream:
                self._reset = True
                if self._after:
                    # read from a position of another stream: read again from the start
                    self._stream, self._turns = answer.stream, 0
                    self._ask(att, replay_done=self._replay_done)
                    return False
            items, since = answer.items, None
            if answer.turns is not None and answer.stream is not None:
                self._stream, self._turns = answer.stream, answer.turns
                since = {f"{SINCE_PREFIX}{answer.stream}": answer.turns}
        reset, self._reset = self._reset, False
        if reset:
            # the viewer drops its facts with its items: they all go again
            att.sent_facts = dict.fromkeys(FACT_KEYS)
        frames = pack(att, [(items, None, 0)], since, changed(att.sent_facts, answer.facts),
                      self._replay_done, reset=reset)
        if self._replay_done:
            att.replaying = True
        att.pending.extend(frames)
        return True
