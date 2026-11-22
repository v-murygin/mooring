"""ui.py - how a screen reaches the chat, and the pieces every screen is built from.

A screen is a message the owner pulled. A press edits the screen it is on (`show`); a
command sends a fresh one at the bottom and deletes the previous command screen (best
effort, `open_screen`). A press is answered exactly once on every path. A slow press
answers first and shows a loading line (`loading`, then `put`).

When the message to edit is gone or can no longer be edited, the screen is sent as a new
message instead. A 429 is logged and, while the callback is unanswered, toasted; nothing
here retries or edits on a timer.
"""

import http.client
import logging
import re
import time
import urllib.error
from datetime import UTC, datetime

from . import nav
from .tgapi import error_description, esc, retry_after

log = logging.getLogger("wm-telegram")

# Telegram refuses a toast above 200 characters.
TOAST_CHARS = 200
CORE_DOWN = "Core is unreachable"
# `/model` and `/effort` as the first word of any text the bot would hand to Claude, typed or as
# a first prompt: either saves the Mac's default model or effort (spike S2). `\s` and `strip`
# cover any Unicode whitespace. The one place the rule lives; `replies` re-exports it.
SAVES_DEFAULT = re.compile(r"/(model|effort)(\s|$)", re.IGNORECASE)
USE_MODEL_CHIP = ("Change the model with the model chip in the panel - it restarts the session "
                  "safely")


def saves_default(text: str) -> bool:
    return SAVES_DEFAULT.match(text.strip()) is not None


_GONE = ("message to edit not found", "message can't be edited")
_TG_ERRORS = (urllib.error.URLError, OSError, ValueError, http.client.HTTPException)

# chat id -> message id of the last screen a command opened. The bot has a single poller
# thread, so plain containers need no lock.
_screens: dict[int, int] = {}
# (action, chat id, message id) of every confirm already acted on: the double-tap guard.
_done: set[tuple[str, int, int]] = set()


def _busy(err) -> str:
    seconds = retry_after(err)
    return f"Telegram is busy - try again in {seconds}s" if seconds else (
        "Telegram is busy - try again in a moment")


def _gone(err) -> bool:
    if not isinstance(err, urllib.error.HTTPError) or err.code != 400:
        return False
    description = error_description(err).lower()
    return any(text in description for text in _GONE)


def _failed(method: str, err) -> None:
    code = getattr(err, "code", None)
    log.warning("telegram %s failed: %s%s", method, type(err).__name__,
                f" {code}" if code else "")


def _write(ctx, message_id: int, text: str, markup: dict | None) -> int:
    """Edit `message_id`, or send the screen anew when that message is gone; the id of the
    message showing it. Raises whatever else Telegram raises."""
    try:
        ctx.tg.edit_message(ctx.chat_id, message_id, text, reply_markup=markup)
        return message_id
    except urllib.error.HTTPError as err:
        if not _gone(err):
            raise
    return ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup)["message_id"]


def show(ctx, callback: dict, text: str, markup: dict | None = None,
         toast: str | None = None) -> None:
    """Render a screen in place of the pressed message, then answer the press once."""
    try:
        _write(ctx, callback["message"]["message_id"], text, markup)
    except _TG_ERRORS as err:
        _failed("editMessageText", err)
        if getattr(err, "code", None) == 429:
            toast = _busy(err)
    ctx.tg.answer_callback(callback["id"], toast)


def loading(ctx, callback: dict, text: str) -> int:
    """Answer the press first, then turn the pressed message into `text` (no keyboard) while
    a slow call runs; the id of the message to `put` the result on."""
    ctx.tg.answer_callback(callback["id"])
    message_id = callback["message"]["message_id"]
    try:
        return _write(ctx, message_id, text, None)
    except _TG_ERRORS as err:
        _failed("editMessageText", err)
        return message_id


def put(ctx, message_id: int, text: str, markup: dict | None = None) -> int:
    """Replace a loading line with the result (the same fallback as `show`); the id of the
    message showing it."""
    try:
        return _write(ctx, message_id, text, markup)
    except _TG_ERRORS as err:
        _failed("editMessageText", err)
        return message_id


def open_screen(ctx, text: str, markup: dict | None = None) -> int:
    """Send a new screen at the bottom of the chat, then delete the previous command screen
    (best effort: older than 48 hours or already gone, it stays)."""
    message_id = ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup)["message_id"]
    previous = _screens.get(ctx.chat_id)
    _screens[ctx.chat_id] = message_id
    if previous is not None and previous != message_id:
        try:
            ctx.tg.delete_message(ctx.chat_id, previous)
        except _TG_ERRORS as err:
            _failed("deleteMessage", err)
    return message_id


def reply_card(ctx, reply_to: int, text: str, markup: dict | None = None) -> int:
    """Send a screen as a reply to `reply_to` (a notice); it is not a command screen."""
    return ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup,
                               reply_to=reply_to)["message_id"]


def once(action: str, chat_id: int, message_id: int) -> bool:
    """True the first time `action` is taken on this message, False after."""
    key = (action, chat_id, message_id)
    if key in _done:
        return False
    _done.add(key)
    return True


def release(action: str, chat_id: int, message_id: int) -> None:
    """Forget a `once` key, so the next press of `action` on this message is a first press."""
    _done.discard((action, chat_id, message_id))


# --- building blocks ---------------------------------------------------------------------------


def button(text: str, data: str, style: str | None = None) -> dict:
    assert len(data.encode()) < nav.MAX_BYTES, f"callback_data too long: {data}"
    out = {"text": text, "callback_data": data}
    if style is not None:
        out["style"] = style
    return out


def url_button(text: str, url: str) -> dict:
    return {"text": text, "url": url}


def keyboard(rows) -> dict | None:
    """An inline keyboard of the non-empty rows, or None when there are none."""
    kept = [list(row) for row in rows if row]
    return {"inline_keyboard": kept} if kept else None


def pager(make, page: int, pages: int) -> list:
    """`[< Prev] [n/N] [Next >]`, always three cells; an edge cell is `[·]` (nop)."""
    prev = button("< Prev", make(page - 1)) if page > 0 else button("·", nav.NOP)
    after = button("Next >", make(page + 1)) if page + 1 < pages else button("·", nav.NOP)
    return [prev, button(f"{page + 1}/{pages}", nav.NOP), after]


def short(text, n: int) -> str:
    """`text` cut to `n` characters, "..." marking the cut; None is ""."""
    value = "" if text is None else str(text)
    return value if len(value) <= n else value[:n - 3] + "..."


def age(iso: str | None, now: float | None = None) -> str:
    """How long ago `iso` was: "now", "45s", "4m", "3h", "2d"; "-" when unknown."""
    if not iso:
        return "-"
    try:
        then = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return "-"
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    seconds = int((time.time() if now is None else now) - then.timestamp())
    if seconds < 5:
        return "now"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def session_url(ctx, s: int) -> str:
    return f"{ctx.panel_url.rstrip('/')}/sessions/{s}"


def _retry_row(retry_data: str) -> list:
    row = [button("Retry", retry_data)]
    if retry_data != nav.home():
        row.append(button("Home", nav.home()))
    return row


def core_down(retry_data: str) -> tuple[str, dict]:
    """The screen for a core that did not answer: Retry the same press, or Home."""
    return CORE_DOWN, keyboard([_retry_row(retry_data)])


def refused(detail, retry_data: str) -> tuple[str, dict]:
    """The screen for a read core refused: its detail (escaped, cut), Retry, Home."""
    return f"Core refused: {esc(short(detail, TOAST_CHARS))}", keyboard([_retry_row(retry_data)])
