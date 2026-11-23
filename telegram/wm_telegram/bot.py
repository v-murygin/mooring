"""bot.py - the owner's side of the chat: update routing and the poll loop.

Only the owner is served: a message or a callback_query whose chat id OR from.id differs
from the owner's is dropped in silence.

This is the ONLY getUpdates consumer in the system: a second one would steal
updates that this loop then never sees.
"""

import http.client
import re
import time
import urllib.error
from dataclasses import dataclass

from . import (
    answer_buttons,
    history,
    home,
    lists,
    machines_view,
    nav,
    newsession,
    prompts,
    replies,
    schedules_view,
    sessions_view,
    settings_view,
)
from .core import Core
from .panel_input import PanelInput
from .tgapi import TelegramApi

# The command menu (setMyCommands, the owner's chat only), in menu order.
COMMANDS = (
    ("home", "Counts and shortcuts"),
    ("inbox", "Sessions that need input"),
    ("sessions", "Active sessions"),
    ("new", "Start a session"),
    ("history", "Continue a past conversation"),
    ("machines", "Machines, accounts, agent"),
    ("schedules", "Recurring sessions"),
    ("settings", "Quiet hours and notifications"),
    ("help", "What this bot does"),
)

HELP = (
    "<b>Tether</b>\n"
    "/home - counts and shortcuts\n"
    "/inbox - sessions that need input\n"
    "/sessions - active sessions\n"
    "/new - start a session, or just send the prompt\n"
    "/history - continue a past conversation\n"
    "/machines - machines, accounts, agent\n"
    "/schedules - recurring sessions\n"
    "/settings - quiet hours and notifications\n"
    "\n"
    "Reply to a session message to type into that session."
)

UNKNOWN = "Unknown button"
# `/start s42` and `/start m1`: the deep-link payloads that open a card.
_START_CARD = re.compile(r"([sm])(\d{1,10})", re.ASCII)


@dataclass
class BotContext:
    core: Core
    tg: TelegramApi
    chat_id: int
    panel: "PanelInput | None"
    panel_url: str
    # The numeric prefix of the bot token: a force-reply prompt is ours only when its
    # sender is this id.
    bot_id: int = 0


def is_owner(update: dict, chat_id: int) -> bool:
    """Whether `update` comes from the owner's chat."""
    callback = update.get("callback_query")
    if callback:
        chat = (callback.get("message") or {}).get("chat") or {}
        actor = callback.get("from") or {}
        # Both the chat the message lives in AND the human who tapped it must be
        # the owner: a forwarded message must never become someone else's console.
        return chat.get("id") == chat_id and actor.get("id") == chat_id
    message = update.get("message") or update.get("edited_message")
    if not message:
        return False
    # The sender too: were the chat ever a group, a member's message must not reach a session.
    return ((message.get("chat") or {}).get("id") == chat_id
            and (message.get("from") or {}).get("id") == chat_id)


def _command_name(text: str) -> str:
    """`/sessions@bot arg` -> `sessions`."""
    return text.split(None, 1)[0][1:].split("@", 1)[0].lower()


def _own(module, name: str):
    """An existing handler that decodes its own data: `(ctx, callback)`. Looked up at call
    time, so a test can replace it."""
    return lambda ctx, callback: getattr(module, name)(ctx, callback)


def _screen(module):
    """A screen module's `handle(ctx, callback, route)`, the data parsed by `nav` first."""
    def run(ctx, callback):
        try:
            route = nav.parse(callback.get("data") or "")
        except ValueError:
            ctx.tg.answer_callback(callback["id"], UNKNOWN)
            return
        module.handle(ctx, callback, route)
    return run


def _nop(ctx, callback) -> None:
    ctx.tg.answer_callback(callback["id"])


def _new_prompt(ctx, callback) -> None:
    ctx.tg.answer_callback(callback["id"])
    prompts.send(ctx, "new", reply_to=callback["message"]["message_id"])


# The first field of callback_data (the text before the first `:`) -> its handler.
CALLBACKS = {
    "ans": _own(answer_buttons, "handle_answer_callback"),
    "ns": _own(newsession, "handle_ns_callback"),
    "sw": _own(lists, "handle_switch_callback"),
    "swc": _own(lists, "handle_switch_callback"),
    "swx": _own(lists, "handle_switch_callback"),
    nav.NOP: _nop,
    "nw": _new_prompt,
    "h": _screen(home),
    **{prefix: _screen(sessions_view) for prefix in ("sl", "s", "sc", "sx", "sxc", "rn", "rp",
                                                      "tp", "sa", "su", "ts", "tsp")},
    **{prefix: _screen(machines_view) for prefix in ("ml", "m", "wd", "wdc", "wu", "wo",
                                                      "we")},
    **{prefix: _screen(history) for prefix in ("hm", "hi", "hg")},
    **{prefix: _screen(schedules_view) for prefix in ("tl", "t", "te", "tr", "trc", "td", "tdc")},
    "cf": _screen(settings_view),
    "rr": _screen(prompts),
}


def _start(ctx, payload: str) -> None:
    """`/start [payload]`: a card for `s<id>` / `m<id>`, the inbox, else Home - never a
    draft and never the help text."""
    card = _START_CARD.fullmatch(payload)
    if card is not None and 1 <= int(card[2]) <= nav.ID_MAX:
        if card[1] == "s":
            sessions_view.open_card(ctx, int(card[2]))
        else:
            machines_view.open_card(ctx, int(card[2]))
    elif payload == "inbox":
        sessions_view.open(ctx, "n")
    else:
        home.open(ctx)


def _command(ctx, message: dict, text: str) -> None:
    name = _command_name(text)
    parts = text.split(None, 1)
    payload = parts[1].strip() if len(parts) > 1 else ""
    if name == "start":
        _start(ctx, payload)
    elif name == "home":
        home.open(ctx)
    elif name == "inbox":
        sessions_view.open(ctx, "n")
    elif name == "sessions":
        sessions_view.open(ctx, "a")
    elif name == "new":
        prompts.send(ctx, "new", reply_to=message["message_id"])
    elif name == "history":
        history.open(ctx)
    elif name == "machines":
        machines_view.open(ctx)
    elif name == "schedules":
        schedules_view.open(ctx)
    elif name == "settings":
        settings_view.open(ctx)
    else:  # /help and any unknown command: never a draft
        ctx.tg.send_message(ctx.chat_id, HELP)


def handle_update(ctx: BotContext, update: dict) -> None:
    """Route one update. Anything not from the owner is dropped in silence."""
    if not is_owner(update, ctx.chat_id):
        return
    callback = update.get("callback_query")
    if callback:
        data = callback.get("data") or ""
        handler = CALLBACKS.get(data.split(":", 1)[0])
        if handler is None:
            ctx.tg.answer_callback(callback["id"], UNKNOWN)
        else:
            handler(ctx, callback)
        return
    message = update.get("message")
    if not message:  # an edited message is not a new one
        return
    if message.get("reply_to_message"):
        replies.handle_reply(ctx, message)
        return
    text = message.get("text")
    if not text:
        return
    if text.startswith("/"):
        _command(ctx, message, text)
        return
    newsession.handle_draft(ctx, message)


def poll_loop(ctx: BotContext, should_stop, log=print) -> None:
    """Long-poll getUpdates and route owner updates until should_stop().

    Transport errors (a long poll cut mid-body raises http.client's
    IncompleteRead, not an OSError) back off 5s and continue; a
    handler-erroring update is logged (update id and exception type, never its
    text) and skipped - the poll thread must never crash.
    """
    offset = None
    while not should_stop():
        try:
            updates = ctx.tg.get_updates(offset)
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as err:
            log(f"telegram poll error: {type(err).__name__}")
            time.sleep(5)
            continue
        for update in updates:
            update_id = update.get("update_id") if isinstance(update, dict) else None
            try:
                if update_id is not None:
                    # Advance past this update independent of whether handling
                    # succeeds, so one poison update is never re-fetched forever.
                    offset = update_id + 1
                handle_update(ctx, update)
            except Exception as err:  # noqa: BLE001 - never crash the poll thread
                log(f"telegram handler error on update {update_id}: {type(err).__name__}")
