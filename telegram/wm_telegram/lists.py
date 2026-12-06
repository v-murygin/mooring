"""lists.py - the account Switch buttons.

`sw:<machine>:<account>` asks with the panel's warning, `swc:` confirms (posted once per card),
`swx:<machine>` cancels; a bare `swx` ends on the Machines list. The bot does not poll the
command: core's `command_not_done` notice arrives on its own.
"""

import re

from . import machines_view, nav, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

_SWITCH = re.compile(r"(swc?):(\d{1,10}):(\d{1,4})")
_CANCEL = re.compile(r"swx(?::(\d{1,10}))?")

# (chat_id, card message_id) of every card whose Switch was posted. The bot has a single
# poller thread, so a plain set needs no lock.
_switched: set[tuple[int, int]] = set()


def switch_warning(machine_name: str, account: int | None, other_sessions: int) -> str:
    """The panel's `switchWarning` wording (HTML: the name is escaped); with `account` None
    it names no account ("to another account")."""
    target = "another account" if account is None else f"#{account}"
    if not other_sessions:
        return f"Switching {esc(machine_name)} to {target}."
    return (f"Switching {esc(machine_name)} to {target} also switches its {other_sessions} "
            "other running sessions, including ones you started yourself.")


GO_ON = "send a message to go on"


def switched_text(machine_name: str, account: int, other_sessions: int,
                  go_on: str = GO_ON) -> str:
    """What a switch that was sent says, in the words of `switch_warning` (HTML); `go_on` is
    what the paused session needs next."""
    text = f"Switched {esc(machine_name)} to #{account} - {go_on}."
    if other_sessions:
        text += (f" It also switched its {other_sessions} other running sessions, including "
                 "ones you started yourself.")
    return text


def switch_account(ctx, machine_id: int, account: int) -> None:
    """Post the switch of a machine's active account; core's refusal and CoreDown pass through."""
    ctx.core.call("POST", f"/api/machines/{machine_id}/switch-account", {"account": account})


def _machine(ctx, machine_id: int) -> dict | None:
    machines = ctx.core.call("GET", "/api/machines").get("machines") or []
    return next((m for m in machines if m.get("id") == machine_id), None)


def _switch(ctx, kind: str, machine_id: int, account: int) -> tuple[str, dict | None]:
    machine = _machine(ctx, machine_id)
    if machine is None:
        return "Not switched: machine not found", None
    if kind == "sw":
        return switch_warning(machine["name"], account, machine.get("non_ended_sessions") or 0), {
            "inline_keyboard": [[
                {"text": "Switch", "callback_data": f"swc:{machine_id}:{account}"},
                {"text": "Cancel", "callback_data": nav.switch_cancel(machine_id)}]]}
    try:
        switch_account(ctx, machine_id, account)
    except CoreRefused as err:
        return f"Not switched: {esc(err.detail)}", None
    return machines_view.render_card(ctx, machine_id, note=f"Switching to #{account} - sent")


def handle_switch_callback(ctx, callback: dict) -> None:
    data = callback.get("data") or ""
    match = _SWITCH.fullmatch(data)
    cancel = _CANCEL.fullmatch(data)
    found = match or cancel
    machine_id = found[2] if match else found[1] if found else None
    if found is None or (machine_id and not 1 <= int(machine_id) <= nav.ID_MAX):
        ctx.tg.answer_callback(callback["id"], "Unknown button")
        return
    if match is not None and match[1] == "sw":
        # A fresh ask: its Switch is a first press even when an earlier one was sent from
        # this card (a double tap of ONE Switch never passes through here).
        _switched.discard((ctx.chat_id, callback["message"]["message_id"]))
    if match is not None and match[1] == "swc":
        key = (ctx.chat_id, callback["message"]["message_id"])
        if key in _switched:  # a second tap before the first edit landed
            ctx.tg.answer_callback(callback["id"], "Already sent")
            return
        _switched.add(key)
    ctx.tg.answer_callback(callback["id"])
    if cancel is not None:
        text, markup = (machines_view.render_card(ctx, int(cancel[1])) if cancel[1]
                        else machines_view.render_list(ctx))
    else:
        try:
            text, markup = _switch(ctx, match[1], int(match[2]), int(match[3]))
        except CoreDown:
            text, markup = f"{ui.CORE_DOWN} - not switched", None
        except CoreRefused as err:
            text, markup = f"Not switched: {esc(err.detail)}", None
    ui.edit(ctx, callback["message"], text, markup)
