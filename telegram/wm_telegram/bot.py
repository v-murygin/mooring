"""bot.py - the owner's side of the chat: update routing and the poll loop.

Only the owner is served: a message or a callback_query whose chat id OR from.id differs
from the owner's is dropped in silence.

This is the ONLY getUpdates consumer in the system: a second one would steal
updates that this loop then never sees.
"""

import http.client
import time
import urllib.error
from dataclasses import dataclass

from . import answer_buttons, lists, newsession, replies
from .core import Core
from .panel_input import PanelInput
from .tgapi import TelegramApi

HELP = (
    "Notifications from workflow-murygin. Reply to a session message to type into it.\n"
    "/sessions - active sessions\n"
    "/machines - connected machines"
)


@dataclass
class BotContext:
    core: Core
    tg: TelegramApi
    chat_id: int
    panel: "PanelInput | None"
    panel_url: str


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


def handle_update(ctx: BotContext, update: dict) -> None:
    """Route one update. Anything not from the owner is dropped in silence."""
    if not is_owner(update, ctx.chat_id):
        return
    callback = update.get("callback_query")
    if callback:
        data = callback.get("data") or ""
        if data.startswith("ans:"):
            answer_buttons.handle_answer_callback(ctx, callback)
        elif data.startswith("ns:"):
            newsession.handle_ns_callback(ctx, callback)
        elif data.startswith("sw"):
            lists.handle_switch_callback(ctx, callback)
        else:
            ctx.tg.answer_callback(callback["id"], "Unknown button")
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
        name = _command_name(text)
        if name in ("sessions", "machines"):
            lists.handle_command(ctx, message, name)
        else:  # /start, /help, anything else
            ctx.tg.send_message(ctx.chat_id, HELP)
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
