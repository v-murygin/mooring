"""Notification builders: the text, dedupe key and buttons of every platform message.

Builders are pure; `write` queues one outbox row in the caller's transaction.
"""

from __future__ import annotations

import os
import re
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
MEANING_CHARS = 200
REASON_CHARS = 160
STOCK_WAITING = "claude is waiting for your input"

# StopFailure's `error` values (Claude Code hooks reference, "StopFailure input") in the
# owner's words; `{agent}` is the session's agent as `agent_label` names it.
STOP_FAILURE_TEXTS = {
    "rate_limit": "{agent} hit the usage limit.",
    "authentication_failed": "{agent} could not sign in.",
    "oauth_org_not_allowed": "This account's organization does not allow Claude Code.",
    "account_on_hold": "The account is on hold.",
    "billing_error": "The account has a billing problem.",
    "invalid_request": "{agent} sent a request the API refused.",
    "model_not_found": "The model is not available to this account.",
    "server_error": "Anthropic's servers had a problem.",
    "max_output_tokens": "{agent} ran out of room for its answer.",
    "cloud_credential_error": "{agent} could not load its cloud credentials.",
    "unknown": "{agent} stopped with an error.",
}
STOP_FAILURE_FALLBACK = "{agent} stopped with an error."
AGENT_LABELS = {"claude": "Claude", "codex": "Codex"}


def agent_label(agent: str) -> str:
    """The agent as the owner reads it in a notice: `Claude`, `Codex`, or the name itself."""
    return AGENT_LABELS.get(agent, agent)

# The one emoji that starts a headline, by status; the words after it say the status again.
WAITING = "\u23f8\ufe0f"
FAILED = "\u274c"
WARNING = "\u26a0\ufe0f"
OFFLINE = "\U0001f534"
DONE = "\u2705"
BACK = "\U0001f7e2"
PROGRESS = "\u23f3"
STARTED = "\u25b6\ufe0f"
SKIPPED = "\u23ed\ufe0f"
PAUSED = "\U0001f4a4"
INFO = "\u2139\ufe0f"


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
    quote: str = ""
    source: str = "platform"
    # Link buttons shown before the Open in panel button.
    buttons: tuple[dict, ...] = ()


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
    return {"text": "Open in panel", "url": f"{base.rstrip('/')}/sessions/{session_id}"}


def headline(emoji: str, status: str, subject: str) -> str:
    """`<emoji> <status> · <subject>`: the line a push preview and the chat list show."""
    return f"{emoji} {status} · {subject}"


def name_of(view: SessionView) -> str:
    """The session as the owner knows it: its title, else `Session 42`."""
    title = first_line(view.title, 100) if view.title else ""
    return title or f"Session {view.id}"


def first_line(text, limit: int = REASON_CHARS) -> str:
    """The first non-empty line of `text`, cut to `limit` characters."""
    for line in str(text or "").splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= limit else line[: limit - 3].rstrip() + "..."
    return ""


# What a meaning line never shows, even when an agent or core puts it in a detail: URLs and
# scp-style remotes, file paths, exit codes, session labels, ids, launchctl. A lone `/word` is a
# slash command ("run claude /login"), not a path.
_NOISE = re.compile(
    r"\b[a-z][a-z0-9+.-]*://\S*"
    r"|\b[\w.-]+@[\w.-]+:\S*"
    r"|(?<![\w.])(?:~|\.{1,2})/[^\s,;'\"()]*"
    r"|(?<![\w.])/[^\s,;'\"()/]+/[^\s,;'\"()]*"
    r"|\brc\s*[=:]?\s*-?\d+"
    r"|\bexit (?:code|status) -?\d+"
    r"|\bcs-[\w-]*"
    r"|#\d+"
    r"|\blaunchctl\b",
    re.IGNORECASE,
)


def plain_line(text, limit: int = REASON_CHARS) -> str:
    """`first_line` for text an agent or core supplies: the first line that still says
    something once URLs, paths, exit codes, labels and ids are dropped; "" when none does."""
    for line in str(text or "").splitlines():
        line = _NOISE.sub(" ", line)
        line = re.sub(r"\(\s*\)", " ", line)
        line = re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s+", " ", line))
        line = line.strip(" :;,-")
        if re.search(r"\w", line):
            return first_line(line, limit)
    return ""


def quote_of(text) -> str:
    """The content the owner asked for, cut at REPORT_EXCERPT_CHARS."""
    text = str(text or "").strip()
    if len(text) > REPORT_EXCERPT_CHARS:
        return text[:REPORT_EXCERPT_CHARS] + "..."
    return text


def context(*parts) -> tuple[str, ...]:
    """The facts of the italic context line, as phrases."""
    return tuple(str(p) for p in parts if p)


def clock(at: datetime, zone, now: datetime) -> str:
    """`10:42` on `zone`'s wall clock, `Mon 09:00` when that is not today there."""
    local, today = at.astimezone(zone), now.astimezone(zone)
    return f"{local:%H:%M}" if local.date() == today.date() else f"{local:%a %H:%M}"


def account_name(accounts: Sequence[dict] | None, number, agent: str = "claude") -> str:
    """The account `number` of `agent` (a switch is Claude's) as the owner calls it: its label,
    cut at an `@` so an email shows its local part only, else `account 2`."""
    for account in accounts if isinstance(accounts, list) else ():
        if account.get("agent") == agent and account.get("id") == number:
            label = account.get("label", "").partition("@")[0].strip()
            return label or f"account {number}"
    return f"account {number}"


def _machine(view: SessionView) -> tuple[str, ...]:
    return context(view.machine_name)


def needs_input(
    view: SessionView, kind: str, detail: str, event_id: str, marker_id: int | None = None
) -> Notice:
    """`view` is the session after the event; the notice points at `marker_id`, or else at its
    newest marker of `kind`. With one open marker the buttons offer, it carries their answer
    buttons. `detail` is the tool for `permission`, the text for a question, elicitation, ask
    and notify, and unused for quota and startup."""
    # states imports this module, and answers imports states: both are read at call time
    from wm_core import answers, states

    if marker_id is None:
        ids = [m.id for m in view.markers if m.kind == kind]
        marker_id = max(ids) if ids else None
    key = (key_generation(view.id, view.generation, "startup") if kind == "startup"
           else key_event(view.id, event_id))
    session = {"origin": view.origin, "state": view.state,
               "markers": states.markers_to_rows(view.markers)}
    offered = answers.offer(session)
    callbacks = (tuple(answers.callbacks_for(view.id, view.markers[0]))
                 if offered["buttons"] or offered.get("questions") else ())
    name, text, quote = name_of(view), "", ""
    if kind == "permission":
        title = headline(WAITING, "Needs your OK", name)
        who = agent_label(view.agent)
        text = f"{who} wants to use {detail}." if detail else f"{who} wants to use a tool."
    elif kind == "question":
        title, quote = headline(WAITING, "Has a question", name), quote_of(detail)
    elif kind == "elicitation":
        title, quote = headline(WAITING, "Needs an answer", name), quote_of(detail)
    elif kind == "ask":
        title, quote = headline(WAITING, "Asks you", name), quote_of(detail)
    elif kind == "quota":
        title = headline(WAITING, "Usage limit", name)
        text = "Choose to wait for the reset or switch accounts."
    elif kind == "startup":
        title = headline(WAITING, "Waiting to start", name)
        text = (f"{agent_label(view.agent)} did not start on {view.machine_name or 'the Mac'}. "
                "Check that it is signed in there.")
    else:
        title = headline(WAITING, "Needs input", name)
        message = plain_line(detail, MEANING_CHARS)
        if message.rstrip(".").lower() != STOCK_WAITING.rstrip("."):
            text = message
    return Notice(
        kind="needs_input", title=title, text=text, dedupe_key=key, silent=False,
        facts=_machine(view), marker_id=marker_id, callbacks=callbacks, quote=quote,
    )


def report(view: SessionView, status: str, summary: str, generation: int) -> Notice:
    name = name_of(view)
    title = (headline(DONE, "Done", name) if status == "done"
             else headline(WARNING, "Could not finish", name))
    return Notice(
        kind="report", title=title, text="",
        dedupe_key=key_generation(view.id, generation, "report"), silent=False,
        facts=_machine(view), marker_id=None, quote=quote_of(summary),
    )


def _failed_texts(view: SessionView, reason: str, detail: str | int | None) -> tuple[str, str]:
    """The headline and the meaning line of a session that stopped."""
    name, who = name_of(view), agent_label(view.agent)
    if reason == "crashed":
        return (headline(FAILED, "Crashed", name),
                f"{who} quit unexpectedly. Resume it from the panel.")
    if reason == "vanished":
        return headline(FAILED, "Stopped", name), "Its terminal closed unexpectedly."
    if reason == "stop_failure":
        return (headline(FAILED, "Stopped on an error", name),
                STOP_FAILURE_TEXTS.get(str(detail), STOP_FAILURE_FALLBACK).format(agent=who))
    return (headline(FAILED, "Did not start", name),
            plain_line(detail) if isinstance(detail, str) and plain_line(detail)
            else f"{who} did not start.")


def failed(
    view: SessionView, reason: str, detail: str | int | None, event_id_or_generation: str | int
) -> Notice:
    """`reason`: `crashed` (detail = exit status), `vanished`, `start_failed` (detail = the text),
    or `stop_failure` (detail = the StopFailure error). An event id keys a repeatable message,
    a generation the one end message of that generation. The exit status and the error stay
    on the session's own Details."""
    if isinstance(event_id_or_generation, int):
        key = key_generation(view.id, event_id_or_generation, "end")
    else:
        key = key_event(view.id, event_id_or_generation)
    title, text = _failed_texts(view, reason, detail)
    return Notice(
        kind="failed", title=title, text=text, dedupe_key=key, silent=False,
        facts=_machine(view), marker_id=None,
    )


def paused(
    view: SessionView, event_id: str, resets_at: int | None = None, now: datetime | None = None
) -> Notice:
    """`resets_at` is the limit's reset in Unix seconds, when the agent knows it; `now` is the
    time of the event, which decides whether the clock shows the day."""
    text = "It can go on after the limit resets, or on another account."
    if resets_at is not None:
        # scheduler imports this module: it is read at call time
        from wm_core import scheduler

        reset = datetime.fromtimestamp(resets_at, UTC)
        text = (f"It can go on after the limit resets at "
                f"{clock(reset, scheduler.OWNER_TZ, now or datetime.now(UTC))}, "
                "or on another account.")
    return Notice(
        kind="paused", title=headline(PAUSED, "Paused at the usage limit", name_of(view)),
        text=text,
        dedupe_key=key_event(view.id, event_id), silent=True, facts=_machine(view),
        marker_id=None,
    )


_FAILED_ENDS = ("crashed", "vanished", "start_failed")


def ended(view: SessionView, reason: str, detail: str | int | None = None) -> Notice | None:
    """The one end message of a generation: platform sessions that ended badly only.
    `detail` is the exit status for `crashed` and the text for `start_failed`."""
    if view.origin == "external" or reason not in _FAILED_ENDS:
        return None
    return failed(view, reason, detail, view.generation)


def restarted(machine_name: str, count: int, machine_id: int, boot_time: datetime) -> Notice:
    if count == 1:
        text = "1 session ended. Resume it from the panel."
    else:
        text = f"{count} sessions ended. Resume them from the panel."
    return Notice(
        kind="restarted", title=headline(WARNING, "Restarted", machine_name), text=text,
        dedupe_key=key_boot(machine_id, boot_time), silent=False, facts=(), marker_id=None,
    )


def machine_down(name: str, since: str, age: str, dedupe_key: str) -> Notice:
    """`since` is the clock time of the last beat, `age` how long ago it was."""
    return Notice(
        kind="machine_down", title=headline(OFFLINE, "Offline", name),
        text=f"No word from its Tether agent since {since} ({age}). "
             "Its sessions show as unknown until it is back.",
        dedupe_key=dedupe_key, silent=False, facts=(), marker_id=None, source="scheduler",
    )


def machine_back(name: str, down_for: str, dedupe_key: str) -> Notice:
    return Notice(
        kind="machine_back", title=headline(BACK, "Back online", name),
        text=f"It was offline for {down_for}.", dedupe_key=dedupe_key, silent=True, facts=(),
        marker_id=None, source="scheduler",
    )


_NOT_DONE_NOUNS = {
    "stop": "stop", "worktree_remove": "removal", "switch_account": "switch", "resume": "request",
}


def command_not_done(
    machine_name: str, command: dict, session_title: str | None = None,
    account: str | None = None,
) -> Notice | None:
    """A `stop` (a Continue on the Mac's included), `switch_account`, `worktree_remove` or a
    Continue in panel's `resume` that never ran: expired unclaimed, claimed with no answer
    (marked `failed` with no `result`), or answered `failed` by the agent. `session_title` is
    the session's title (else `Session 42`), `account` the switched account as the owner calls
    it."""
    status, kind = command["status"], command["type"]
    if kind not in _NOT_DONE_NOUNS:
        return None
    if kind == "resume" and "stop_external" not in (command.get("args") or {}):
        return None  # any other resume that never ran ends its session, and the end tells
    name = first_line(session_title, 100) or f"Session {command.get('session_id')}"
    handoff = kind == "stop" and "handoff" in (command.get("args") or {})
    if handoff:
        title = headline(FAILED, "Not continued on the Mac", name)
    elif kind == "stop":
        title = headline(FAILED, "Not stopped", name)
    elif kind == "worktree_remove":
        title = headline(FAILED, "Worktree not removed", name)
    elif kind == "resume":
        title = headline(FAILED, "Not continued in panel", name)
    else:
        title = headline(FAILED, f"Not switched to {account or 'that account'}", machine_name)
    noun = "request" if handoff else _NOT_DONE_NOUNS[kind]
    if status == "expired":
        text = f"{machine_name} is offline, so the {noun} never reached it."
    elif status == "failed" and command.get("result") is None:
        text = f"{machine_name} did not answer in time."
    elif status == "failed":
        text = plain_line(command.get("detail")) or "It did not work."
    else:
        return None
    # A worktree that was not removed simply stays, so nothing waits on the owner: no sound.
    return Notice(
        kind="command_not_done", title=title, text=text,
        dedupe_key=f"command:{command['id']}:{status}", silent=kind == "worktree_remove",
        facts=(), marker_id=None,
    )


def write(
    conn, notice: Notice, *, session_id: int | None, callbacks: Sequence[dict] = ()
) -> int:
    """Queue `notice` in the caller's transaction; returns the outbox row id."""
    buttons = [*notice.buttons, *([open_button(session_id)] if session_id is not None else [])]
    row_id, _ = db.insert_notification(
        conn, notice.title, notice.text, facts=list(notice.facts), buttons=buttons,
        callbacks=list(callbacks or notice.callbacks), silent=notice.silent,
        dedupe_key=notice.dedupe_key, source=notice.source, session_id=session_id,
        kind=notice.kind, quote=notice.quote or None,
    )
    return row_id
