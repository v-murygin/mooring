"""newsession.py - the new-session short form: a draft message and its buttons.

A plain message becomes one card walking machine -> account -> folder -> model -> confirm. Each
button carries the whole state in its callback_data, so the bot keeps no per-card memory beyond
the double-tap guard `_started`. "Continue a past dialog" picks a conversation from the
machine's history, whose folder replaces the chosen one.

With topic mode on, a started session gets its topic at once: the topic its draft was typed in,
or else a new one with a first line in it.
"""

import hashlib
import logging
import re
import urllib.parse
from dataclasses import dataclass, replace

from . import history, nav, topics, ui
from .core import CoreDown, CoreRefused
from .lists import switch_warning
from .tgapi import esc, unwrap

log = logging.getLogger("wm-telegram")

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
    history: str | None = None  # the past dialog's `nav.history_hash`
    page: int | None = None  # the page of the past-dialog list being shown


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
    if state.history is not None:
        parts.append(f"h{state.history}")
    if state.page is not None:
        parts.append(f"l{state.page}")
    if state.model is not None:
        parts.append(state.model)
    parts.append(step)
    data = ":".join(parts)
    assert len(data.encode()) < 64, f"callback_data too long: {data}"
    return data


_FOLDER_TOKEN = re.compile(r"p(\d{1,3})\.([0-9a-f]{6})")
_HISTORY_TOKEN = re.compile(r"h([0-9a-f]{10})")
_PAGE_TOKEN = re.compile(r"l(\d{1,2})", re.ASCII)


def decode_ns(data: str) -> tuple[NsState, str]:
    """The state and step in `data`; ValueError on anything malformed."""
    tokens = data.split(":")
    if len(tokens) < 2 or tokens[0] != "ns" or tokens[-1] not in ("", "go", "x"):
        raise ValueError("not a new-session button")
    step = tokens[-1]
    machine = account = folder = model = fhash = past = page = None
    # The order is fixed: m, then either a then p or h, then model. `l` (the past-dialog
    # list) stands alone after m.
    stage = 0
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
        elif token[:1] == "h" and stage == 1:
            found = _HISTORY_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad history token")
            past, stage = found.group(1), 3
        elif token[:1] == "l" and stage == 1 and step == "":
            found = _PAGE_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad page token")
            page, stage = int(found.group(1)), 5
        else:
            raise ValueError("bad or repeated token")
    if machine is None:
        raise ValueError("no machine")
    return NsState(machine, account, folder, model, fhash, past, page), step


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
    online = [m for m in machines if ui.reachable(m)]
    if state.machine is None:
        rows = [[{"text": m["name"], "callback_data": encode_ns(NsState(m["id"], None, None, None), "")}]
                for m in online]
        return "Start a session - pick a machine.", {"inline_keyboard": rows}
    mach = next((m for m in online if m["id"] == state.machine), None)
    if mach is None:
        picked = next((m for m in machines if m["id"] == state.machine), None)
        return f"{ui.unreachable_text(machines, picked)} - nothing started", None
    name = esc(mach["name"])
    if state.history is not None:  # a past dialog was picked: its folder, the active account
        return _models(name, state)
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
        rows.append(_past_row(mach["id"]))
        return text, {"inline_keyboard": rows}
    folders = (mach.get("recent_folders") or [])[:_FOLDERS_SHOWN]
    if state.folder is None:
        rows = [[{"text": _basename(path) or path,
                  "callback_data": encode_ns(
                      replace(state, folder=i, folder_hash=folder_hash(path)), "")}]
                for i, path in enumerate(folders)]
        rows.append([{"text": "Other folder", "url": _other_folder_url(ctx, draft, mach["id"])}])
        rows.append(_past_row(mach["id"]))
        listing = "\n".join(f"{i + 1}. {esc(p)}" for i, p in enumerate(folders))
        return f"{name}: which folder?" + (f"\n{listing}" if listing else ""), {"inline_keyboard": rows}
    if state.model is None:
        return _models(name, state)
    path = folders[state.folder] if state.folder < len(folders) else "?"
    account = state.account if state.account is not None else active
    lines = [f"Machine: {name}", f"Account: #{account}" if account is not None else "Account: current",
             f"Folder: {esc(path)}", f"Model: {esc(_MODEL_BY_CODE[state.model].capitalize())}",
             "effort high, mode auto"]
    if state.account is not None and state.account != active:
        lines.append(switch_warning(mach["name"], state.account,
                                    mach.get("non_ended_sessions") or 0))
    return "\n".join(lines), _confirm_keyboard(state)


def _models(name: str, state: NsState) -> tuple[str, dict]:
    rows = [[{"text": label + (" (default)" if code == "o" else ""),
              "callback_data": encode_ns(replace(state, model=code), "")}]
            for code, _, label in MODELS]
    return f"{name}: which model?", {"inline_keyboard": rows}


def _past_row(machine_id: int) -> list[dict]:
    return [{"text": "Continue a past dialog",
             "callback_data": encode_ns(NsState(machine_id, None, None, None, page=0), "")}]


def _past_list(name: str, machine_id: int, items: list, page: int) -> tuple[str, dict]:
    """The past dialogs that can be continued (those with a folder), a page of them."""
    usable = [i for i in items if i.get("cwd")]
    shown, page, pages = history.pages_of(usable, page)
    if not usable:
        lines = [f"{name}: no past dialog with a folder to continue."]
    else:
        first = page * history.PAGE + 1
        last = first + len(shown) - 1
        lines = [f"{name}: continue which past dialog? {first}-{last} of {len(usable)}"]
    rows = []
    for n, item in enumerate(shown, page * history.PAGE + 1):
        lines.append(f"{n}. {esc(ui.short(history.title(item), 60))} · "
                     f"{esc(ui.short(history.folder(item), 60))} · {ui.ago(item.get('last_at'))}")
        rows.append([{"text": ui.short(history.title(item), 32), "callback_data": encode_ns(
            NsState(machine_id, None, None, None,
                    history=nav.history_hash(item["claude_session_id"])), "")}])
    if pages > 1:
        rows.append(ui.pager(
            lambda p: encode_ns(NsState(machine_id, None, None, None, page=p), ""), page, pages))
    rows.append([{"text": "Back", "callback_data": encode_ns(
        NsState(machine_id, None, None, None), "")}])
    return "\n".join(lines), {"inline_keyboard": rows}


def _past_confirm(name: str, state: NsState, item: dict) -> tuple[str, dict]:
    lines = [f"Machine: {name}", f"Continues: {esc(ui.short(history.title(item), 60))}",
             f"Folder: {esc(item['cwd'])}",
             f"Model: {esc(_MODEL_BY_CODE[state.model].capitalize())}",
             "effort high, mode auto", "The draft is sent as the first message."]
    return "\n".join(lines), _confirm_keyboard(state)


def _confirm_keyboard(state: NsState) -> dict:
    return {"inline_keyboard": [[
        {"text": "Start", "callback_data": encode_ns(state, "go")},
        {"text": "Cancel", "callback_data": encode_ns(state, "x")}]]}


def _past_card(ctx, message_id: int, mach: dict, state: NsState) -> tuple[str, dict | None]:
    """The past-dialog list, or the confirm of the picked one: both read the Mac's history,
    so the card shows a loading line first."""
    name = esc(mach["name"])
    ctx.tg.edit_message(ctx.chat_id, message_id, history.LOADING.format(name))
    result, items = history.fetch(ctx, mach["id"])
    if result != "ok":
        return history.failure_text(result, mach["name"]), {"inline_keyboard": [[
            {"text": "Retry", "callback_data": encode_ns(state, "")},
            {"text": "Back", "callback_data": encode_ns(NsState(mach["id"], None, None, None),
                                                        "")}]]}
    if state.page is not None:
        return _past_list(name, mach["id"], items, state.page)
    item = history.find(items, state.history)
    if item is None or not item.get("cwd"):
        text, markup = _past_list(name, mach["id"], items, 0)
        return f"{history.VANISHED} - pick again\n{text}", markup
    return _past_confirm(name, state, item)


def _machines(ctx) -> list[dict]:
    return ctx.core.call("GET", "/api/machines").get("machines") or []


# --- handlers --------------------------------------------------------------------------------


def handle_draft(ctx, message) -> None:
    """A plain owner message: open the card for it."""
    if ui.saves_default(message.get("text") or ""):
        ctx.tg.send_message(ctx.chat_id, ui.USE_MODEL_CHIP, reply_to=message["message_id"])
        return
    try:
        machines = _machines(ctx)
    except (CoreDown, CoreRefused):
        ctx.tg.send_message(ctx.chat_id, f"{ui.CORE_DOWN} - nothing started",
                            reply_to=message["message_id"])
        return
    online = [m for m in machines if ui.reachable(m)]
    if not online:
        ctx.tg.send_message(ctx.chat_id, f"{ui.unreachable_text(machines)} - nothing started",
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
        tg.edit_message(ctx.chat_id, card["message_id"], f"{ui.CORE_DOWN} - nothing started")
        return
    mach = next((m for m in machines if m["id"] == state.machine and ui.reachable(m)), None)
    past = state.page is not None or (state.history is not None and state.model is not None)
    if past and mach is not None:
        text, markup = _past_card(ctx, card["message_id"], mach, state)
    else:
        text, markup = _card(ctx, machines, state, draft)
    tg.edit_message(ctx.chat_id, card["message_id"], text, reply_markup=markup)


def _start(ctx, key, state: NsState, draft: str) -> None:
    tg, message_id = ctx.tg, key[1]
    past = state.history is not None
    if state.model is None or (not past and (state.folder is None or state.folder_hash is None)):
        tg.edit_message(ctx.chat_id, message_id, "Not started: the form is incomplete")
        return
    try:
        machines = _machines(ctx)
    except CoreRefused as err:
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {esc(err.detail)}")
        return
    except CoreDown:
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {ui.CORE_DOWN}")
        return
    mach = next((m for m in machines if m["id"] == state.machine and ui.reachable(m)), None)
    if mach is None:
        picked = next((m for m in machines if m["id"] == state.machine), None)
        tg.edit_message(ctx.chat_id, message_id,
                        f"Not started: {ui.unreachable_text(machines, picked)}")
        return
    if past:
        _start_past(ctx, key, mach, state, draft)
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
    _post(ctx, message_id, mach, body)


def _start_past(ctx, key, mach: dict, state: NsState, draft: str) -> None:
    """Start of a past dialog: read the history again and find the conversation by its hash
    (the list may have moved since the card was drawn), then POST with `resume_from`."""
    tg, message_id = ctx.tg, key[1]
    result, items = history.fetch(ctx, mach["id"])
    if result != "ok":
        _started.discard(key)  # nothing was posted: the card's Start must work again
        tg.edit_message(ctx.chat_id, message_id,
                        f"Not started: {history.failure_text(result, mach['name'])}",
                        reply_markup=_confirm_keyboard(state))
        return
    item = history.find(items, state.history)
    if item is None or not item.get("cwd"):
        _started.discard(key)
        text, markup = _past_list(esc(mach["name"]), mach["id"], items, 0)
        tg.edit_message(ctx.chat_id, message_id, f"{history.VANISHED} - pick again\n{text}",
                        reply_markup=markup)
        return
    try:
        running = history.running_as(history.live_sessions(ctx, mach["id"]),
                                     item["claude_session_id"])
    except (CoreDown, CoreRefused):
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {ui.CORE_DOWN}")
        return
    if running is not None:  # a second Claude on one conversation would fork it
        tg.edit_message(ctx.chat_id, message_id,
                        f"Not started: that conversation is running as cs-{running['id']}",
                        reply_markup={"inline_keyboard": [[{
                            "text": "Details",
                            "callback_data": nav.card(running["id"], nav.back_home())}]]})
        return
    body = {"machine_id": mach["id"], "cwd": item["cwd"], "model": _MODEL_BY_CODE[state.model],
            "effort": "high", "permission_mode": "auto", "prompt": draft, "title": None,
            "resume_from": item["claude_session_id"]}
    _post(ctx, message_id, mach, body,
          f" - continuing {esc(ui.short(history.title(item), 60))}")


def _post(ctx, message_id: int, mach: dict, body: dict, suffix: str = "") -> None:
    tg = ctx.tg
    try:
        created = ctx.core.call("POST", "/api/sessions", body)
    except CoreRefused as err:
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {esc(err.detail)}")
        return
    except CoreDown:  # the POST may have landed: the card must not say it did not
        tg.edit_message(ctx.chat_id, message_id, "May not have started - check /sessions")
        return
    session_id = created["session_id"]
    markup = history.started_markup(ctx, session_id)
    topic_id = _session_topic(ctx, session_id, mach["name"])
    link = topics.url(ctx.bot_username, topic_id) if topic_id is not None else None
    if link is not None and ctx.topic_id is None:  # the card sits outside the session's topic
        markup["inline_keyboard"].append([ui.url_button("Open topic", link)])
    tg.edit_message(ctx.chat_id, message_id,
                    f"Started cs-{session_id} on {esc(mach['name'])}{suffix}",
                    reply_markup=markup)


def _session_topic(ctx, session_id: int, machine_name: str) -> int | None:
    """The topic of a session just started, with topic mode on: the topic its card is in, bound
    to it; else one made for it, with a first line to type under. None with topic mode off, or
    when core or Telegram refuse - the session's first notice makes its topic then."""
    if not ctx.topics:
        return None
    try:
        if ctx.topic_id is not None:
            # the first binding wins: a topic already bound to another session stays its
            return ctx.core.bind_topic(ctx.chat_id, session_id,
                                       ctx.topic_id)["message_thread_id"]
        raw = unwrap(ctx.tg)
        topic_id = topics.ensure(ctx.core, raw, ctx.chat_id, session_id)
        raw.send_message(ctx.chat_id, f"cs-{session_id} started on {esc(machine_name)}",
                         message_thread_id=topic_id)
        return topic_id
    except (CoreDown, CoreRefused, *ui._TG_ERRORS) as err:
        log.warning("new session topic failed: %s", type(err).__name__)
        return None
