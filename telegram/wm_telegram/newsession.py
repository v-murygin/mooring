"""newsession.py - the new-session short form: a draft message and its buttons.

A plain message from the owner becomes one card (a reply to the draft) that walks
machine -> account -> folder -> model -> confirm. Every button carries the whole
state so far in its callback_data (under 64 bytes), so the bot keeps no per-card
memory except the double-tap guard `_started`. The draft text is read back from
the card's `reply_to_message`.
"""

import hashlib
import re
import urllib.parse
from dataclasses import dataclass, replace

from .core import CoreDown, CoreRefused
from .lists import switch_warning
from .tgapi import esc

MODELS = (("o", "opus", "Opus"), ("f", "fable", "Fable"), ("s", "sonnet", "Sonnet"),
          ("h", "haiku", "Haiku"))
_MODEL_BY_CODE = {code: name for code, name, _ in MODELS}
_ID_MAX = 2**31 - 1
_FOLDERS_SHOWN = 6
_DRAFT_URL_CHARS = 1000
_URL_MAX = 2000  # Telegram refuses a button URL above 2048 characters

# (chat_id, card message_id) of every card whose Start was accepted. The bot has a
# single poller thread, so a plain set needs no lock.
_started: set[tuple[int, int]] = set()


@dataclass(frozen=True)
class NsState:
    machine: int | None
    account: int | None
    folder: int | None
    model: str | None
    folder_hash: str | None = None


def folder_hash(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:6]


def encode_ns(state: NsState, step: str) -> str:
    parts = ["ns"]
    if state.machine is not None:
        parts.append(f"m{state.machine}")
    if state.account is not None:
        parts.append(f"a{state.account}")
    if state.folder is not None:
        parts.append(f"p{state.folder}.{state.folder_hash}")
    if state.model is not None:
        parts.append(state.model)
    parts.append(step)
    data = ":".join(parts)
    assert len(data.encode()) < 64, f"callback_data too long: {data}"
    return data


_FOLDER_TOKEN = re.compile(r"p(\d{1,3})\.([0-9a-f]{6})")


def decode_ns(data: str) -> tuple[NsState, str]:
    """The state and step in `data`; ValueError on anything malformed."""
    tokens = data.split(":")
    if len(tokens) < 2 or tokens[0] != "ns" or tokens[-1] not in ("", "go", "x"):
        raise ValueError("not a new-session button")
    step = tokens[-1]
    machine = account = folder = model = fhash = None
    stage = 0  # the order is fixed: m, a, p, model
    for token in tokens[1:-1]:
        if token[:1] == "m" and stage < 1:
            machine, stage = _int(token[1:]), 1
        elif token[:1] == "a" and stage < 2:
            account, stage = _int(token[1:]), 2
        elif token[:1] == "p" and stage < 3:
            found = _FOLDER_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad folder token")
            folder, fhash, stage = int(found.group(1)), found.group(2), 3
        elif token in _MODEL_BY_CODE and stage < 4:
            model, stage = token, 4
        else:
            raise ValueError("bad or repeated token")
    if machine is None:
        raise ValueError("no machine")
    return NsState(machine, account, folder, model, fhash), step


def _int(text: str) -> int:
    if not text.isdigit() or not 1 <= int(text) <= _ID_MAX:
        raise ValueError("bad number")
    return int(text)


# --- cards -----------------------------------------------------------------------------------


def _basename(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1] or path


def _other_folder_url(ctx, draft: str, machine_id: int) -> str:
    text = draft[:_DRAFT_URL_CHARS]
    while True:
        url = (f"{ctx.panel_url.rstrip('/')}/new?prompt={urllib.parse.quote(text, safe='')}"
               f"&machine={machine_id}")
        if len(url) <= _URL_MAX or not text:
            return url
        text = text[: len(text) // 2]


def _active(machine: dict):
    accounts = machine.get("accounts") or {}
    return accounts.get("active")


def _account_numbers(machine: dict) -> list[int]:
    accounts = (machine.get("accounts") or {}).get("accounts") or []
    return [a["number"] for a in accounts if isinstance(a.get("number"), int)]


def _card(ctx, machines: list[dict], state: NsState, draft: str) -> tuple[str, dict | None]:
    """The card for the first step `state` has not answered."""
    online = [m for m in machines if m.get("online")]
    if state.machine is None:
        rows = [[{"text": m["name"], "callback_data": encode_ns(NsState(m["id"], None, None, None), "")}]
                for m in online]
        return "Start a session - pick a machine.", {"inline_keyboard": rows}
    mach = next((m for m in online if m["id"] == state.machine), None)
    if mach is None:
        return "That machine is not online - nothing started", None
    name = esc(mach["name"])
    numbers = _account_numbers(mach)
    active = _active(mach)
    if state.account is None and len(numbers) >= 2:
        order = ([active] if active in numbers else []) + [n for n in numbers if n != active]
        rows = [[{"text": f"Keep #{n}" if n == active else f"#{n}",
                  "callback_data": encode_ns(replace(state, account=n), "")}] for n in order]
        text = f"{name}: which account?"
        others = mach.get("non_ended_sessions") or 0
        if others:
            text += "\n" + switch_warning(mach["name"], None, others)
        return text, {"inline_keyboard": rows}
    folders = (mach.get("recent_folders") or [])[:_FOLDERS_SHOWN]
    if state.folder is None:
        rows = [[{"text": _basename(path) or path,
                  "callback_data": encode_ns(
                      replace(state, folder=i, folder_hash=folder_hash(path)), "")}]
                for i, path in enumerate(folders)]
        rows.append([{"text": "Other folder", "url": _other_folder_url(ctx, draft, mach["id"])}])
        listing = "\n".join(f"{i + 1}. {esc(p)}" for i, p in enumerate(folders))
        return f"{name}: which folder?" + (f"\n{listing}" if listing else ""), {"inline_keyboard": rows}
    if state.model is None:
        rows = [[{"text": label + (" (default)" if code == "o" else ""),
                  "callback_data": encode_ns(replace(state, model=code), "")}]
                for code, _, label in MODELS]
        return f"{name}: which model?", {"inline_keyboard": rows}
    path = folders[state.folder] if state.folder < len(folders) else "?"
    account = state.account if state.account is not None else active
    lines = [f"Machine: {name}", f"Account: #{account}" if account is not None else "Account: current",
             f"Folder: {esc(path)}", f"Model: {esc(_MODEL_BY_CODE[state.model].capitalize())}",
             "effort high, mode auto"]
    if state.account is not None and state.account != active:
        lines.append(switch_warning(mach["name"], state.account,
                                    mach.get("non_ended_sessions") or 0))
    keyboard = {"inline_keyboard": [[
        {"text": "Start", "callback_data": encode_ns(state, "go")},
        {"text": "Cancel", "callback_data": encode_ns(state, "x")}]]}
    return "\n".join(lines), keyboard


def _machines(ctx) -> list[dict]:
    return ctx.core.call("GET", "/api/machines").get("machines") or []


# --- handlers --------------------------------------------------------------------------------


def handle_draft(ctx, message) -> None:
    """A plain owner message: open the card for it."""
    try:
        machines = _machines(ctx)
    except (CoreDown, CoreRefused):
        ctx.tg.send_message(ctx.chat_id, "Core is unreachable - nothing started",
                            reply_to=message["message_id"])
        return
    online = [m for m in machines if m.get("online")]
    if not online:
        ctx.tg.send_message(ctx.chat_id, "No machine is online - nothing started",
                            reply_to=message["message_id"])
        return
    state = NsState(online[0]["id"] if len(online) == 1 else None, None, None, None)
    text, markup = _card(ctx, machines, state, message.get("text") or "")
    ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup, reply_to=message["message_id"])


def handle_ns_callback(ctx, callback) -> None:
    tg = ctx.tg
    try:
        state, step = decode_ns(callback.get("data") or "")
    except ValueError:
        tg.answer_callback(callback["id"], "Expired - send the prompt again")
        return
    card = callback["message"]
    draft = (card.get("reply_to_message") or {}).get("text")
    if draft is None:
        tg.answer_callback(callback["id"], "This message is too old - send the prompt again")
        return
    key = (ctx.chat_id, card["message_id"])
    if step == "x":
        if key in _started:  # Start was tapped first: the card must not say nothing started
            tg.answer_callback(callback["id"], "Already started")
            return
        tg.answer_callback(callback["id"])
        tg.edit_message(ctx.chat_id, card["message_id"], "Cancelled - nothing started")
        return
    if step == "go":
        if key in _started:
            tg.answer_callback(callback["id"], "Already started")
            return
        _started.add(key)
        tg.answer_callback(callback["id"])
        tg.edit_message(ctx.chat_id, card["message_id"], "Starting...")
        _start(ctx, key, state, draft)
        return
    tg.answer_callback(callback["id"])
    try:
        machines = _machines(ctx)
    except (CoreDown, CoreRefused):
        tg.edit_message(ctx.chat_id, card["message_id"], "Core is unreachable - nothing started")
        return
    text, markup = _card(ctx, machines, state, draft)
    tg.edit_message(ctx.chat_id, card["message_id"], text, reply_markup=markup)


def _start(ctx, key, state: NsState, draft: str) -> None:
    tg, message_id = ctx.tg, key[1]
    if state.folder is None or state.model is None or state.folder_hash is None:
        tg.edit_message(ctx.chat_id, message_id, "Not started: the form is incomplete")
        return
    try:
        machines = _machines(ctx)
    except CoreRefused as err:
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {esc(err.detail)}")
        return
    except CoreDown:
        tg.edit_message(ctx.chat_id, message_id, "Not started: core is unreachable")
        return
    mach = next((m for m in machines if m["id"] == state.machine and m.get("online")), None)
    if mach is None:
        tg.edit_message(ctx.chat_id, message_id, "Not started: that machine is not online")
        return
    folders = (mach.get("recent_folders") or [])[:_FOLDERS_SHOWN]
    if state.folder >= len(folders) or folder_hash(folders[state.folder]) != state.folder_hash:
        _started.discard(key)  # the card's new Start must work
        moved = replace(state, folder=None, folder_hash=None)
        text, markup = _card(ctx, machines, moved, draft)
        tg.edit_message(ctx.chat_id, message_id,
                        "The recent folders changed - pick the folder again\n" + text,
                        reply_markup=markup)
        return
    body = {"machine_id": mach["id"], "cwd": folders[state.folder],
            "model": _MODEL_BY_CODE[state.model], "effort": "high",
            "permission_mode": "auto", "prompt": draft, "title": None}
    if state.account is not None and state.account != _active(mach):
        body["switch_to"] = state.account
    try:
        created = ctx.core.call("POST", "/api/sessions", body)
    except CoreRefused as err:
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {esc(err.detail)}")
        return
    except CoreDown:  # the POST may have landed: the card must not say it did not
        tg.edit_message(ctx.chat_id, message_id, "May not have started - check /sessions")
        return
    session_id = created["session_id"]
    tg.edit_message(
        ctx.chat_id, message_id, f"Started cs-{session_id} on {esc(mach['name'])}",
        reply_markup={"inline_keyboard": [[
            {"text": "Open", "url": f"{ctx.panel_url.rstrip('/')}/sessions/{session_id}"}]]})
