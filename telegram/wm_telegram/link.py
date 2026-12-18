"""link.py - the chats linked to the bot, and what an unlinked private chat gets.

The linked set is core's (`GET /api/telegram/config`). It is cached here, refreshed by the config
loop every 30 s and once more before a message from an unknown chat is refused, so a chat linked
a moment ago is never told it is not linked. A linked chat has full control; an unlinked one gets
a link code for /start, the not-linked line at most once an hour for anything else, and a toast
for a press. The bot logs that it did so, never what the chat wrote.
"""

import logging
import threading
import time

from . import ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

log = logging.getLogger("wm-telegram")

CODE_TEXT = ("<b>Link this chat to Mooring</b>\n"
             "Code: <code>{code}</code>\n"
             "Enter it in Mooring's panel: Settings &gt; Telegram &gt; Link a chat. "
             "It works once, within 10 minutes.")
RATE_TEXT = "A code was sent a moment ago - use that one, or try again in a few minutes."
NOT_LINKED = "This chat is not linked to Mooring. Send /start to get a link code."
NOT_LINKED_TOAST = "This chat is not linked to Mooring"
NOT_LINKED_EVERY_SECONDS = 3600
# At most one look-up in core for unknown chats in this window: a flood of messages from
# strangers costs no more core reads than one.
LOOKUP_FLOOR_SECONDS = 5


def chat_title(chat: dict) -> str:
    """A private chat's name as Telegram gives it: "Ann Lee (@ann)"."""
    name = " ".join(part.strip() for part in (chat.get("first_name"), chat.get("last_name"))
                    if isinstance(part, str) and part.strip())
    username = chat.get("username")
    if isinstance(username, str) and username:
        name = f"{name} (@{username})" if name else f"@{username}"
    return name or f"Chat {chat.get('id')}"


class LinkedChats:
    """The chats the bot serves: core's linked chats, plus the env chat while the service runs
    on its env pair. `on_new(chat_id)` runs once for each chat that joins the set."""

    def __init__(self, core, on_new=None, clock=time.monotonic):
        self._core = core
        self._on_new = on_new or (lambda _chat_id: None)
        self._clock = clock
        self._lock = threading.Lock()
        self._chats: list[dict] = []
        self._env_chat: int | None = None
        self._ids: set[int] = set()
        self._told: dict[int, float] = {}
        self._looked_up_at: float | None = None

    def contains(self, chat_id: int, refresh: bool = True) -> bool:
        """Whether `chat_id` is linked; an unknown chat is looked up in core once more first
        unless `refresh` is False or another unknown chat was looked up within
        LOOKUP_FLOOR_SECONDS."""
        now = self._clock()
        with self._lock:
            if chat_id in self._ids or not refresh:
                return chat_id in self._ids
            if self._looked_up_at is not None and now - self._looked_up_at < LOOKUP_FLOOR_SECONDS:
                return False
            self._looked_up_at = now
        self.refresh()
        with self._lock:
            return chat_id in self._ids

    def refresh(self) -> bool:
        """Read the linked chats from core; False when core did not answer."""
        try:
            config = self._core.telegram_config()
        except (CoreDown, CoreRefused):
            return False
        self.update(config.get("chats") or [])
        return True

    def update(self, chats: list[dict]) -> None:
        self._apply(chats=[dict(chat) for chat in chats])

    def use_env_chat(self, chat_id: int | None) -> None:
        self._apply(env_chat=chat_id)

    def _apply(self, **change) -> None:
        with self._lock:
            if "chats" in change:
                self._chats = change["chats"]
            if "env_chat" in change:
                self._env_chat = change["env_chat"]
            ids = {chat["chat_id"] for chat in self._chats}
            if self._env_chat is not None:
                ids.add(self._env_chat)
            new = sorted(ids - self._ids)
            self._ids = ids
        for chat_id in new:
            self._on_new(chat_id)

    def tell_due(self, chat_id: int) -> bool:
        """Whether an unlinked chat may get the not-linked line now: once an hour at most."""
        now = self._clock()
        with self._lock:
            last = self._told.get(chat_id)
            if last is not None and now - last < NOT_LINKED_EVERY_SECONDS:
                return False
            self._told[chat_id] = now
            return True


def send_code(ctx, chat: dict) -> None:
    """`/start` in an unlinked private chat: a fresh code from core, or why there is none."""
    try:
        answer = ctx.core.link_code(ctx.chat_id, chat_title(chat))
    except CoreRefused as err:
        text = RATE_TEXT if err.status == 429 else esc(f"Not done: {err.detail}")
        ctx.tg.send_message(ctx.chat_id, text)
        return
    except CoreDown:
        ctx.tg.send_message(ctx.chat_id, f"{ui.CORE_DOWN} - send /start again")
        return
    ctx.tg.send_message(ctx.chat_id, CODE_TEXT.format(code=esc(answer.get("code"))))
    log.info("link code sent")


def refuse_message(ctx, linked: LinkedChats) -> None:
    """Any other message from an unlinked private chat."""
    if not linked.tell_due(ctx.chat_id):
        return
    ctx.tg.send_message(ctx.chat_id, NOT_LINKED)
    log.info("refused an unlinked chat")


def refuse_callback(ctx, callback: dict) -> None:
    """A press in an unlinked chat: a toast, nothing else."""
    ctx.tg.answer_callback(callback["id"], NOT_LINKED_TOAST)
