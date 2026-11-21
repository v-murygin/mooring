"""lists.py - the /sessions and /machines commands, and the account Switch buttons.

/sessions lists the active sessions with an Open button each; /machines lists the
machines with one Switch button per account that is not active. A Switch press asks
first with the panel's warning (Switch / Cancel); only Switch posts the command, once per
card. The bot does not poll the command: when it expires, times out or fails, core's
`command_not_done` notification arrives as its own message.

Callback data: `sw:<machine id>:<account>` (ask), `swc:<machine id>:<account>`
(confirm), `swx` (cancel) - at most 17 bytes for an int4 id, under Telegram's 64.
"""

import posixpath
import re

from .core import CoreDown, CoreRefused
from .tgapi import esc

SESSIONS_SHOWN = 20
# Titles and machine names are unbounded; cut to this, 20 lines stay under Telegram's 4096.
NAME_CHARS = 60
SEP = " · "
_SWITCH = re.compile(r"(swc?):(\d{1,10}):(\d{1,4})")

# (chat_id, card message_id) of every card whose Switch was posted. The bot has a single
# poller thread, so a plain set needs no lock.
_switched: set[tuple[int, int]] = set()


def _short(value) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= NAME_CHARS else text[:NAME_CHARS - 3] + "..."


def _session_line(row: dict) -> str:
    label = ((row.get("meta") or {}).get("label") or row.get("title")
             or posixpath.basename(str(row.get("cwd") or "").rstrip("/")))
    state = row.get("display_state") or row.get("state")
    return SEP.join([f"cs-{row['id']}", esc(_short(label)), esc(state),
                     esc(_short(row.get("machine_name")))])


def _sessions(ctx) -> tuple[str, dict | None]:
    rows = ctx.core.call("GET", "/api/sessions?view=active").get("sessions") or []
    if not rows:
        return "No active sessions", None
    shown = rows[:SESSIONS_SHOWN]
    lines = [_session_line(row) for row in shown]
    if len(rows) > SESSIONS_SHOWN:
        lines.append(f"and {len(rows) - SESSIONS_SHOWN} more - open the panel")
    base = ctx.panel_url.rstrip("/")
    keyboard = [[{"text": f"Open cs-{row['id']}", "url": f"{base}/sessions/{row['id']}"}]
                for row in shown]
    return "\n".join(lines), {"inline_keyboard": keyboard}


def _account_label(entry: dict) -> str:
    return entry.get("email") or entry.get("alias") or ""


def _machine_line(machine: dict) -> str:
    parts = [esc(machine["name"]), "online" if machine.get("online") else "offline"]
    accounts = machine.get("accounts")
    if accounts and accounts.get("active") is not None:
        active = next((a for a in accounts.get("accounts") or []
                       if a.get("number") == accounts["active"]), {})
        parts.append(f"active #{accounts['active']} {esc(_account_label(active))}".rstrip())
    if machine.get("cswap_auto"):
        parts.append("cswap auto")
    return SEP.join(parts)


def _switch_row(machine: dict) -> list[dict]:
    accounts = machine.get("accounts") or {}
    return [{"text": f"{machine['name']}: #{a['number']}",
             "callback_data": f"sw:{machine['id']}:{a['number']}"}
            for a in accounts.get("accounts") or [] if a.get("number") != accounts.get("active")]


def _machines(ctx) -> tuple[str, dict | None]:
    machines = ctx.core.call("GET", "/api/machines").get("machines") or []
    if not machines:
        return "No machines", None
    rows = [row for row in (_switch_row(m) for m in machines) if row]
    return ("\n".join(_machine_line(m) for m in machines),
            {"inline_keyboard": rows} if rows else None)


def handle_command(ctx, message: dict, name: str) -> None:
    build = _sessions if name == "sessions" else _machines
    try:
        text, markup = build(ctx)
    except CoreDown:
        text, markup = "Core is unreachable", None
    except CoreRefused as err:
        text, markup = esc(err.detail), None
    ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup,
                        reply_to=message["message_id"])


def switch_warning(machine_name: str, account: int | None, other_sessions: int) -> str:
    """The panel's `switchWarning` wording (HTML: the name is escaped); with `account` None
    it names no account ("to another account")."""
    target = "another account" if account is None else f"#{account}"
    if not other_sessions:
        return f"Switching {esc(machine_name)} to {target}."
    return (f"Switching {esc(machine_name)} to {target} also switches its {other_sessions} "
            "other running sessions, including ones you started yourself.")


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
                {"text": "Cancel", "callback_data": "swx"}]]}
    try:
        ctx.core.call("POST", f"/api/machines/{machine_id}/switch-account", {"account": account})
    except CoreRefused as err:
        return f"Not switched: {esc(err.detail)}", None
    return f"Switching {esc(machine['name'])} to #{account} - sent", None


def handle_switch_callback(ctx, callback: dict) -> None:
    data = callback.get("data") or ""
    match = _SWITCH.fullmatch(data)
    if data != "swx" and match is None:
        ctx.tg.answer_callback(callback["id"], "Unknown button")
        return
    if match is not None and match[1] == "swc":
        key = (ctx.chat_id, callback["message"]["message_id"])
        if key in _switched:  # a second tap before the first edit landed
            ctx.tg.answer_callback(callback["id"], "Already sent")
            return
        _switched.add(key)
    ctx.tg.answer_callback(callback["id"])
    if data == "swx":
        text, markup = "Cancelled", None
    else:
        try:
            text, markup = _switch(ctx, match[1], int(match[2]), int(match[3]))
        except CoreDown:
            text, markup = "Core is unreachable - not switched", None
        except CoreRefused as err:
            text, markup = f"Not switched: {esc(err.detail)}", None
    ctx.tg.edit_message(ctx.chat_id, callback["message"]["message_id"], text,
                        reply_markup=markup)
