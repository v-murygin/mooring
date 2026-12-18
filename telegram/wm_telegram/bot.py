"""bot.py - the linked chats' side of the bot: update routing and the poll loop.

Only private chats are served, and a linked one fully: an update whose chat is no private chat,
or whose sender is not that chat's user, is dropped in silence. An unlinked private chat gets
only what `link` gives it.

This is the ONLY getUpdates consumer in the system: a second one would steal
updates that this loop then never sees.
"""

import http.client
import re
import time
import urllib.error
from dataclasses import dataclass, replace

from . import (
    answer_buttons,
    continue_as,
    history,
    home,
    link,
    lists,
    live,
    machines_view,
    nav,
    newsession,
    prompts,
    question_form,
    replies,
    schedules_view,
    sessions_view,
    settings_view,
)
from .core import Core
from .panel_input import PanelInput
from .tgapi import TelegramApi, TopicSender

# The command menu (setMyCommands, per linked chat), in menu order.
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
    "<b>Mooring</b>\n"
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

# The bot's own commands: in a session's topic these open their screen there, any other
# `/word` is text for the session.
OWN_COMMANDS = frozenset(name for name, _ in COMMANDS) | {"start"}

UNKNOWN = "Unknown button"
# A photo, a file or any other media: the bot forwards none, the panel's composer uploads files.
NO_FILES = "Not sent - the bot takes text only. Attach images in the panel's composer"
MEDIA = ("photo", "document", "voice", "audio", "video", "video_note", "sticker", "animation")
# The poll loop's wait while there is no bot to poll.
IDLE_SECONDS = 5
# `/start s42` and `/start m1`: the deep-link payloads that open a card.
_START_CARD = re.compile(r"([sm])(\d{1,10})", re.ASCII)


@dataclass
class BotContext:
    core: Core
    # The bot of this turn and the chat of this update: the poll loop sets both.
    tg: TelegramApi
    chat_id: int
    panel: "PanelInput | None"
    panel_url: str
    # The numeric prefix of the bot token: a force-reply prompt is ours only when its
    # sender is this id.
    bot_id: int = 0
    # Whether the bot's private chats have topic mode on (getMe), and the bot's username.
    topics: bool = False
    bot_username: str | None = None
    # The Telegram topic this update came from: set only for a topic message while `topics`
    # is on, and then `tg` sends into that topic.
    topic_id: int | None = None


def private_chat(update: dict) -> int | None:
    """The chat id of an update from a private chat whose sender is that chat's own user, else
    None: groups, supergroups and channels, and anything that is no message or press."""
    callback = update.get("callback_query")
    if callback:
        chat = (callback.get("message") or {}).get("chat") or {}
        actor = callback.get("from") or {}
    else:
        message = update.get("message") or update.get("edited_message")
        if not message:
            return None
        chat, actor = message.get("chat") or {}, message.get("from") or {}
    chat_id = chat.get("id")
    if chat.get("type") != "private" or not isinstance(chat_id, int) or isinstance(chat_id, bool):
        return None
    return chat_id if actor.get("id") == chat_id else None


def is_owner(update: dict, chat_id: int) -> bool:
    """Whether `update` comes from the chat `chat_id`, sent by that chat's own user."""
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


def is_topic_root(reply: dict, topic_id: int) -> bool:
    """Whether `reply` is the topic's first message: Telegram links every message typed in a
    topic to it, so it is no reply the owner made."""
    return reply.get("message_id") == topic_id or "forum_topic_created" in reply


def _topic_id(source: dict) -> int | None:
    """The topic a Message lives in: only a topic message with a valid thread id."""
    tid = source.get("message_thread_id")
    if source.get("is_topic_message") is not True:
        return None
    if not isinstance(tid, int) or isinstance(tid, bool) or tid <= 0:
        return None
    return tid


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
    "aq": _own(question_form, "handle"),
    "ns": _own(newsession, "handle_ns_callback"),
    "sw": _own(lists, "handle_switch_callback"),
    "swc": _own(lists, "handle_switch_callback"),
    "swx": _own(lists, "handle_switch_callback"),
    nav.NOP: _nop,
    "nw": _new_prompt,
    "h": _screen(home),
    **{prefix: _screen(sessions_view) for prefix in ("sl", "s", "sc", "sx", "sxc", "rn", "rp",
                                                      "tp", "sa", "su", "ts", "tsp", "tt",
                                                      "cp", "cpc", "mc", "mca", "mci")},
    **{prefix: _screen(machines_view) for prefix in ("ml", "m", "wd", "wdc", "wu", "wo",
                                                      "we")},
    **{prefix: _screen(history) for prefix in ("hm", "hi", "hg")},
    **{prefix: _screen(schedules_view) for prefix in ("tl", "t", "te", "tr", "trc", "td", "tdc",
                                                         "tm")},
    **{prefix: _screen(live) for prefix in ("lx", "lxc", "lxn")},
    "cf": _screen(settings_view),
    "rr": _screen(prompts),
    **{prefix: _screen(continue_as) for prefix in ("pa", "pac", "pax")},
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


def dispatch(ctx: BotContext, linked, update: dict) -> None:
    """Route one update in its own chat: a linked chat's to `handle_update`, an unlinked private
    chat's to `link`. A message from an unknown chat looks the linked set up once more first; a
    press does not, so it never reaches core."""
    chat_id = private_chat(update)
    if chat_id is None:
        return
    ctx = replace(ctx, chat_id=chat_id)
    callback = update.get("callback_query")
    message = update.get("message")
    if ctx.topics:
        source = (callback.get("message") if callback else message) or {}
        tid = _topic_id(source)
        if tid is not None:
            ctx = replace(ctx, topic_id=tid, tg=TopicSender(ctx.tg, tid))
    if linked.contains(chat_id, refresh=False):
        handle_update(ctx, update)
    elif callback:
        link.refuse_callback(ctx, callback)
    elif not message:  # an edit
        return
    elif linked.contains(chat_id):
        handle_update(ctx, update)
    elif (message.get("text") or "").startswith("/") and _command_name(message["text"]) == "start":
        link.send_code(ctx, message["chat"])
    else:
        link.refuse_message(ctx, linked)


def handle_update(ctx: BotContext, update: dict) -> None:
    """Route one update of the chat `ctx.chat_id`. Anything else is dropped in silence."""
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
    if any(message.get(kind) for kind in MEDIA):
        ctx.tg.send_message(ctx.chat_id, NO_FILES, reply_to=message["message_id"])
        return
    reply = message.get("reply_to_message")
    if ctx.topic_id is not None:
        if reply and is_topic_root(reply, ctx.topic_id):
            reply = None  # Telegram's link to the topic's first message, not the owner's reply
        if reply is None:
            text = message.get("text")
            if not text:
                return
            if text.startswith("/") and _command_name(text) in OWN_COMMANDS:
                _command(ctx, message, text)  # the bot's menu wins, its screen opens here
            else:
                replies.handle_topic_text(ctx, message)
            return
    if reply:
        replies.handle_reply(ctx, message)
        return
    text = message.get("text")
    if not text:
        return
    if text.startswith("/"):
        _command(ctx, message, text)
        return
    newsession.handle_draft(ctx, message)


def poll_loop(ctx: BotContext, holder, linked, should_stop, log=print, sleep=None) -> None:
    """Long-poll getUpdates through the holder's bot and route each update until should_stop().

    The bot is read at the top of each turn: with none the loop waits IDLE_SECONDS, and the
    offset starts over when the bot is another bot (a long poll in flight ends within its own
    timeout). Transport errors (a long poll cut mid-body raises http.client's IncompleteRead,
    not an OSError) back off 5s and continue; a handler-erroring update is logged (update id and
    exception type, never its text) and skipped - the poll thread must never crash.
    """
    sleep = sleep or time.sleep
    offset, polled_bot = None, None
    while not should_stop():
        tg, bot_id = holder.current()
        if tg is None:
            sleep(IDLE_SECONDS)
            continue
        if bot_id != polled_bot:
            offset, polled_bot = None, bot_id
        profile = holder.profile()
        turn = replace(ctx, tg=tg, bot_id=bot_id, topics=profile.topics,
                       bot_username=profile.username)
        try:
            updates = tg.get_updates(offset)
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as err:
            log(f"telegram poll error: {type(err).__name__}")
            sleep(5)
            continue
        for update in updates:
            update_id = update.get("update_id") if isinstance(update, dict) else None
            try:
                if update_id is not None:
                    # Advance past this update independent of whether handling
                    # succeeds, so one poison update is never re-fetched forever.
                    offset = update_id + 1
                dispatch(turn, linked, update)
            except Exception as err:  # noqa: BLE001 - never crash the poll thread
                log(f"telegram handler error on update {update_id}: {type(err).__name__}")
