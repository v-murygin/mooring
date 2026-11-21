"""Notification builders (spec 13): the text, dedupe key and buttons of every platform message.

Builders are pure; `write` queues one outbox row in the caller's transaction.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from wm_core import db

if TYPE_CHECKING:
    from wm_core.states import SessionView

_PUBLIC_URL_ENV = "WM_PANEL_PUBLIC_URL"
_DEFAULT_PUBLIC_URL = "https://agents.murygin.app"
REPORT_EXCERPT_CHARS = 600
STARTUP_TEXT = "Claude is waiting at startup - open the terminal"


@dataclass(frozen=True)
class Notice:
    kind: str
    title: str
    text: str
    dedupe_key: str
    silent: bool
    facts: tuple[str, ...]
    marker_id: int | None
    callbacks: tuple[dict, ...] = ()


def key_event(session_id: int, event_id: str) -> str:
    """Repeatable messages: replay-safe because the hook mints the event id."""
    return f"platform:{session_id}:e:{event_id}"


def key_generation(session_id: int, generation: int, kind: str) -> str:
    """Once-per-generation messages: the end, the report, the startup timeout."""
    return f"platform:{session_id}:g{generation}:{kind}"


def key_boot(machine_id: int, boot_time: datetime) -> str:
    """In UTC: one boot read with the agent's offset or Postgres's session zone is one key."""
    return f"machine:{machine_id}:boot:{boot_time.astimezone(UTC).isoformat()}"


def open_button(session_id: int) -> dict:
    base = os.environ.get(_PUBLIC_URL_ENV) or _DEFAULT_PUBLIC_URL
    return {"text": "Open", "url": f"{base.rstrip('/')}/sessions/{session_id}"}


def _label(view: SessionView) -> str:
    return f"cs-{view.id} {view.title}" if view.title else f"cs-{view.id}"


def _facts(machine_name: str) -> tuple[str, ...]:
    return (f"Machine={machine_name}",) if machine_name else ()


def needs_input(
    view: SessionView, kind: str, detail: str, event_id: str, marker_id: int | None = None
) -> Notice:
    """`view` is the session after the event; the notice points at `marker_id`, or else at its
    newest marker of `kind`. With one open marker the buttons offer, it carries their answer
    buttons."""
    # states imports this module, and answers imports states: both are read at call time
    from wm_core import answers, states

    if marker_id is None:
        ids = [m.id for m in view.markers if m.kind == kind]
        marker_id = max(ids) if ids else None
    key = (key_generation(view.id, view.generation, "startup") if kind == "startup"
           else key_event(view.id, event_id))
    session = {"origin": view.origin, "state": view.state,
               "markers": states.markers_to_rows(view.markers)}
    callbacks = (tuple(answers.callbacks_for(view.id, view.markers[0]))
                 if answers.offer(session)["buttons"] else ())
    return Notice(
        kind="needs_input", title=f"{_label(view)} needs input", text=detail, dedupe_key=key,
        silent=False, facts=_facts(view.machine_name), marker_id=marker_id, callbacks=callbacks,
    )


def report(view: SessionView, status: str, summary: str, generation: int) -> Notice:
    summary = summary or ""
    excerpt = summary[:REPORT_EXCERPT_CHARS]
    if len(summary) > REPORT_EXCERPT_CHARS:
        excerpt += "..."
    return Notice(
        kind="report", title=f"{_label(view)} - {status}", text=excerpt,
        dedupe_key=key_generation(view.id, generation, "report"), silent=False,
        facts=_facts(view.machine_name), marker_id=None,
    )


def _failed_text(reason: str, detail: str | int | None) -> str:
    if reason == "crashed":
        return (f"Claude exited with status {detail}." if detail is not None
                else "Claude exited unexpectedly.")
    if reason == "vanished":
        return "Its tmux session disappeared."
    if reason == "stop_failure":
        return f"Stopped with error {detail}."
    return str(detail) if detail else "The session did not start."


def failed(
    view: SessionView, reason: str, detail: str | int | None, event_id_or_generation: str | int
) -> Notice:
    """`reason`: `crashed` (detail = exit status), `vanished`, `start_failed` (detail = the text),
    or `stop_failure` (detail = the StopFailure error). An event id keys a repeatable message,
    a generation the one end message of that generation."""
    if isinstance(event_id_or_generation, int):
        key = key_generation(view.id, event_id_or_generation, "end")
    else:
        key = key_event(view.id, event_id_or_generation)
    return Notice(
        kind="failed", title=f"{_label(view)} failed", text=_failed_text(reason, detail),
        dedupe_key=key, silent=False, facts=_facts(view.machine_name), marker_id=None,
    )


def paused(view: SessionView, event_id: str) -> Notice:
    return Notice(
        kind="paused", title=f"{_label(view)} paused at usage limit",
        text="Claude stopped at the usage limit.", dedupe_key=key_event(view.id, event_id),
        silent=True, facts=_facts(view.machine_name), marker_id=None,
    )


_FAILED_ENDS = ("crashed", "vanished", "start_failed")


def ended(view: SessionView, reason: str, detail: str | int | None = None) -> Notice | None:
    """The one end message of a generation: platform and local sessions that ended badly only.
    `detail` is the exit status for `crashed` and the text for `start_failed`."""
    if view.origin == "external" or reason not in _FAILED_ENDS:
        return None
    return failed(view, reason, detail, view.generation)


def restarted(machine_name: str, count: int, machine_id: int, boot_time: datetime) -> Notice:
    noun = "session" if count == 1 else "sessions"
    return Notice(
        kind="restarted", title=f"{machine_name} restarted",
        text=f"{count} {noun} ended - Resume from the panel",
        dedupe_key=key_boot(machine_id, boot_time), silent=False, facts=_facts(machine_name),
        marker_id=None,
    )


def command_not_done(machine_name: str, command: dict) -> Notice | None:
    """A `stop`, `switch_account` or `worktree_remove` that never ran: expired unclaimed,
    claimed with no answer (C2 marks it `failed` with no `result`), or answered `failed` by the
    agent."""
    status = command["status"]
    if command["type"] == "stop":
        title = f"Stop of cs-{command['session_id']} not done"
    elif command["type"] == "worktree_remove":
        title = f"Worktree removal of cs-{command['session_id']} not done"
    elif command["type"] == "switch_account":
        title = f"Switch of {machine_name} to #{command['args']['account']} not done"
    else:
        return None
    if status == "expired":
        text = f"{machine_name} is unreachable - not delivered."
    elif status == "failed" and command.get("result") is None:
        from wm_core import commands  # commands -> sessions -> notify: imported at call time

        seconds = commands.CLAIMED_TIMEOUTS[command["type"]]
        text = f"No answer from {machine_name} within {seconds} s."
    elif status == "failed":
        text = f"Failed: {command.get('detail')}"
    else:
        return None
    return Notice(
        kind="command_not_done", title=title, text=text,
        dedupe_key=f"command:{command['id']}:{status}", silent=False,
        facts=_facts(machine_name), marker_id=None,
    )


def write(
    conn, notice: Notice, *, session_id: int | None, callbacks: Sequence[dict] = ()
) -> int:
    """Queue `notice` in the caller's transaction; returns the outbox row id."""
    buttons = [open_button(session_id)] if session_id is not None else []
    row_id, _ = db.insert_notification(
        conn, notice.title, notice.text, facts=list(notice.facts), buttons=buttons,
        callbacks=list(callbacks or notice.callbacks), silent=notice.silent,
        dedupe_key=notice.dedupe_key, source="platform", session_id=session_id, kind=notice.kind,
    )
    return row_id
