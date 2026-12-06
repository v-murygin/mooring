"""continue_as.py - `pa:<session>:<account>`, the paused notice's `Continue as #N`.

A session on the Mac's active account (`account` null on its row) goes on when the Mac switches,
which also moves the Mac's other running sessions: a press asks first, with the account-switch
warning and its Switch (`pac:`) and Cancel (`pax:`), and only Switch switches the Mac. A pinned
session cannot change account while it runs and affects only itself: a press stops it, waits for
it to end (up to WAIT_SECONDS, read from core) and resumes it with `account`. Either way the
notice is edited into what happened, or why not. A switch is taken once per generation of the
session; a failure gives it back, so the owner can press again.
"""

import time

from . import actions, delivery, lists, nav, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

WAIT_SECONDS = 30
POLL_SECONDS = 1.0
ALREADY_SENT = "Already sent"

# (chat_id, message_id) of a notice that is asking -> the buttons it had. The bot has a single
# poller thread, so a plain dict needs no lock; after a restart the buttons are rebuilt.
_asked: dict[tuple[int, int], dict | None] = {}


def _read(ctx, s: int) -> dict:
    """The session row of `s`; CoreDown and CoreRefused pass through."""
    return ctx.core.call("GET", f"/api/sessions/{s}").get("session") or {}


def _wait_ended(ctx, s: int) -> dict | None:
    """The row of `s` once it has ended, or None when it has not within WAIT_SECONDS."""
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        row = _read(ctx, s)
        if row.get("state") == "ended":
            return row
        if time.monotonic() >= deadline:
            return None
        time.sleep(POLL_SECONDS)


def _machine(ctx, row: dict) -> dict:
    try:
        machines = ctx.core.call("GET", "/api/machines").get("machines") or []
    except (CoreDown, CoreRefused):
        return {}
    return next((m for m in machines if m.get("id") == row.get("machine_id")), {})


def _machine_facts(ctx, row: dict) -> tuple[str, int]:
    """The Mac's name and the number of its running sessions besides this one."""
    machine = _machine(ctx, row)
    name = machine.get("name") or row.get("machine_name") or "the Mac"
    # the paused session is one of the machine's running sessions: it is not an "other" one
    others = max(0, (machine.get("non_ended_sessions") or 0) - (row.get("state") != "ended"))
    return name, others


def _notice_text(message: dict, asking: bool) -> str:
    """The notice's text; a message that is asking ends in the warning, which is dropped."""
    text = message.get("text") or ""
    if asking:
        text = text.rsplit("\n\n", 1)[0] if "\n\n" in text else ""
    return text


def _rebuilt(ctx, s: int) -> dict | None:
    """The paused notice's account buttons and Show session, read from the session again."""
    try:
        return delivery.build_keyboard([], delivery.account_buttons(ctx.core, s), s)
    except (CoreDown, CoreRefused):
        return None


def _cancel(ctx, callback: dict, s: int) -> None:
    """Cancel under the warning: the notice's own text and buttons come back."""
    message = callback["message"]
    markup = _asked.pop((ctx.chat_id, message["message_id"]), None) or _rebuilt(ctx, s)
    ctx.tg.answer_callback(callback["id"])
    ui.put(ctx, message["message_id"], esc(_notice_text(message, True)), markup)


def _ask(ctx, callback: dict, row: dict, account: int) -> None:
    """The first press on an unpinned session: the account-switch warning with Switch and
    Cancel under the notice. Nothing is switched."""
    message = callback["message"]
    name, others = _machine_facts(ctx, row)
    _asked[(ctx.chat_id, message["message_id"])] = message.get("reply_markup")
    markup = {"inline_keyboard": [[
        {"text": "Switch", "callback_data": nav.continue_as_confirm(row["id"], account)},
        {"text": "Cancel", "callback_data": nav.continue_as_cancel(row["id"])}]]}
    ctx.tg.answer_callback(callback["id"])
    body = esc(message.get("text") or "")
    warning = lists.switch_warning(name, account, others)
    ui.put(ctx, message["message_id"], f"{body}\n\n{warning}" if body else warning, markup)


def handle(ctx, callback: dict, route) -> None:
    s = route.args["s"]
    if route.prefix == "pax":
        _cancel(ctx, callback, s)
        return
    account = route.args["a"]
    message = callback["message"]
    message_id = message["message_id"]
    try:
        row = _read(ctx, s)
    except CoreDown:
        ctx.tg.answer_callback(callback["id"], f"{ui.CORE_DOWN} - not switched")
        return
    except CoreRefused as err:
        toast = (f"cs-{s} not found - not switched" if err.status == 404
                 else ui.short(err.detail, ui.TOAST_CHARS))
        ctx.tg.answer_callback(callback["id"], toast)
        return
    # only cswap's switch moves a session with it; any other agent's session goes on by a resume
    pinned = row.get("account") is not None or row["agent"] != actions.CLAUDE
    if route.prefix == "pa" and not pinned:
        _ask(ctx, callback, row, account)
        return
    guard = f"pa.{s}.{row.get('generation')}"
    if not ui.once(guard, ctx.chat_id, message_id):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    ctx.tg.answer_callback(callback["id"])
    asking = route.prefix == "pac"
    original = _asked.pop((ctx.chat_id, message_id), None) if asking else None
    body = esc(_notice_text(message, asking))

    def say(line: str, markup: dict | None = None) -> None:
        ui.put(ctx, message_id, f"{body}\n\n{line}" if body else line, markup)

    def failed(line: str) -> None:
        ui.release(guard, ctx.chat_id, message_id)  # nothing more will happen: press again
        if asking:  # the warning's own buttons are not the notice's
            say(line, original or _rebuilt(ctx, s))
        else:
            say(line, message.get("reply_markup"))

    if pinned and asking:  # pinned since the ask: the warning no longer fits
        failed(f"cs-{s} is pinned to #{row['account']} now - press Continue as again.")
    elif pinned:
        _restart(ctx, s, row, account, say, failed)
    else:
        _switch_machine(ctx, row, account, say, failed)


def _switch_machine(ctx, row: dict, account: int, say, failed) -> None:
    name, others = _machine_facts(ctx, row)
    try:
        lists.switch_account(ctx, row["machine_id"], account)
    except CoreRefused as err:
        failed(f"Not switched: {esc(ui.short(err.detail, ui.TOAST_CHARS))}")
    except CoreDown:
        failed(f"{ui.CORE_DOWN} - not switched")
    else:
        # an ended session is not told by a message: it is resumed
        go_on = (f"Resume cs-{row['id']} to go on" if row.get("state") == "ended"
                 else lists.GO_ON)
        say(lists.switched_text(name, account, others, go_on))


def _restart(ctx, s: int, row: dict, account: int, say, failed) -> None:
    """A pinned session: stop it, wait for the end, resume it on `account`."""
    try:
        if row.get("state") != "ended":
            say(f"Stopping cs-{s} to go on as #{account}...")
            ok, why = actions.stop(ctx, s)
            if not ok:
                failed(f"Not switched: {esc(why)}")
                return
            row = _wait_ended(ctx, s)
            if row is None:
                failed(f"cs-{s} did not end within {WAIT_SECONDS} s - not resumed on "
                       f"#{account}. Press the button again once it has ended.")
                return
    except CoreDown:
        failed(f"{ui.CORE_DOWN} - cs-{s} was told to stop; press the button again to go on "
               f"as #{account}")
        return
    except CoreRefused as err:
        failed(f"Not switched: {esc(ui.short(err.detail, ui.TOAST_CHARS))}")
        return
    ok, why = actions.resume_session(ctx, row, account=account)
    if ok:
        say(f"cs-{s} went on as #{account} - it resumed on that account. "
            "Send a message to go on.")
    else:
        failed(f"cs-{s} stopped, but it did not resume on #{account}: {esc(why)}")
