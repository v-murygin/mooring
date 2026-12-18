"""ui.py - how a screen reaches the chat, and the pieces every screen is built from.

A press edits its screen (`show`); a command sends a fresh one and deletes the previous command
screen. A press is answered exactly once on every path; a slow one shows a loading line first. A
message that can no longer be edited is sent anew; nothing here retries on a timer.

A screen with a rich form (`rich.Screen`) is sent with sendRichMessage and edited with
editMessageText's `rich_message`. When Telegram refuses that (a 4xx other than 401 and 429) the plain
text goes instead, and a 404 to sendRichMessage turns rich off for the bot. An edit keeps the kind
of the message it edits: a plain screen over a rich message goes as rich paragraphs.
"""

import http.client
import logging
import re
import time
import urllib.error
from datetime import UTC, datetime

from . import nav, rich
from .tgapi import error_description, esc, method_unknown, retry_after, rich_refused, unwrap

log = logging.getLogger("wm-telegram")

# Telegram refuses a toast above 200 characters.
TOAST_CHARS = 200
CORE_DOWN = "Mooring's server is unreachable"
# `/model` and `/effort` as the first word of any text the bot would hand to Claude, typed or as
# a first prompt: either saves the Mac's default model or effort. `\s` and `strip`
# cover any Unicode whitespace. The one place the rule lives; `replies` re-exports it.
SAVES_DEFAULT = re.compile(r"/(model|effort)(\s|$)", re.IGNORECASE)
USE_MODEL_CHIP = ("Change the model with the model chip in the panel - it changes a running "
                  "session's model at once")
# The answer buttons of an approval: core sends the decision only, the bot words it; a plan
# approval (ExitPlanMode) words two of them for what they do.
DECISION_LABELS = {"allow": "Allow", "allow_always": "Always allow", "deny": "Deny"}
PLAN_TOOL = "ExitPlanMode"
PLAN_LABELS = {"allow": "Approve plan", "deny": "Keep planning"}
# The line for an agent that runs shell commands without asking, the panel's words.
GATES_WARNING = "{agent} runs shell commands without asking, in every mode"


def gates_warning(label: str, capabilities: dict | None) -> str | None:
    """The warning for an agent whose capabilities do not say `gates_commands` (a flag left out
    reads as false); None for one that asks, or while its capabilities are not known."""
    if capabilities is None or capabilities.get("gates_commands") is True:
        return None
    return GATES_WARNING.format(agent=label)


def update_text(label: str, machine_name: str, entry: dict | None) -> str | None:
    """The line for an agent older than its minimum version on the Mac (its entry's
    `below_min`); None for any other."""
    if not entry or entry.get("below_min") is not True:
        return None
    return f"Update {label} on {machine_name} - it needs {entry.get('min_version')} or later"


def decision_label(decision: str, tool_name: str | None = None, agent: str | None = None) -> str:
    """The button text of one decision of an approval of `tool_name` by `agent`; Codex's
    `allow_always` lasts the session only."""
    if tool_name == PLAN_TOOL and decision in PLAN_LABELS:
        return PLAN_LABELS[decision]
    if agent == "codex" and decision == "allow_always":
        return "Allow for this session"
    return DECISION_LABELS.get(decision, decision)


def saves_default(text: str) -> bool:
    return SAVES_DEFAULT.match(text.strip()) is not None


_GONE = ("message to edit not found", "message can't be edited")
_TG_ERRORS = (urllib.error.URLError, OSError, ValueError, http.client.HTTPException)

# chat id, or (chat id, topic id) in a topic -> message id of the last screen a command opened
# there. The bot has a single poller thread, so plain containers need no lock.
_screens: dict = {}
# (action, chat id, message id) of every confirm already acted on: the double-tap guard.
_done: set[tuple[str, int, int]] = set()
# (chat id, message id) of every message known to be rich: sent or edited rich here, or pressed
# while Telegram described it as rich.
_rich: set[tuple[int, int]] = set()


def _busy(err) -> str:
    seconds = retry_after(err)
    return f"Telegram is busy - try again in {seconds}s" if seconds else (
        "Telegram is busy - try again in a moment")


def message_gone(err) -> bool:
    """Whether Telegram refused an edit because the message is gone or can no longer be
    edited."""
    if not isinstance(err, urllib.error.HTTPError) or err.code != 400:
        return False
    description = error_description(err).lower()
    return any(text in description for text in _GONE)


def _failed(method: str, err) -> None:
    code = getattr(err, "code", None)
    log.warning("telegram %s failed: %s%s", method, type(err).__name__,
                f" {code}" if code else "")


def _rich_on(ctx) -> bool:
    return getattr(unwrap(ctx.tg), "rich_messages", False)


def _rich_refused(ctx, method: str, err) -> None:
    """Log a refused rich call; a sendRichMessage Telegram does not know turns rich off for this
    bot."""
    _failed(method, err)
    if method == "sendRichMessage" and method_unknown(err):
        unwrap(ctx.tg).rich_messages = False
        log.warning("telegram has no rich messages for this bot: screens go as plain text")


def _seen(ctx, message: dict) -> None:
    """Note the kind of a message Telegram just described (a pressed one)."""
    key = (ctx.chat_id, message.get("message_id"))
    if message.get("rich_message") is not None:
        _rich.add(key)
    elif message.get("text") is not None:
        _rich.discard(key)


def _send(ctx, text: str, markup: dict | None, reply_to: int | None = None) -> int:
    """Send a screen, rich when it has a rich form and Telegram takes it; its message id."""
    html = getattr(text, "rich", None)
    if html is not None and _rich_on(ctx):
        try:
            message_id = ctx.tg.send_rich_message(ctx.chat_id, html, reply_markup=markup,
                                                  reply_to=reply_to)["message_id"]
            _rich.add((ctx.chat_id, message_id))
            return message_id
        except urllib.error.HTTPError as err:
            if not rich_refused(err):
                raise
            _rich_refused(ctx, "sendRichMessage", err)
    kw = {} if reply_to is None else {"reply_to": reply_to}
    return ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup, **kw)["message_id"]


def _edit(ctx, message_id: int, text: str, markup: dict | None) -> None:
    """Edit a message into a screen, keeping a rich message rich; the plain text when Telegram
    refuses the rich edit. Raises whatever else Telegram raises."""
    key = (ctx.chat_id, message_id)
    html = getattr(text, "rich", None)
    if html is None and key in _rich:
        html = rich.from_plain(text)
    if html is not None and _rich_on(ctx):
        try:
            ctx.tg.edit_rich_message(ctx.chat_id, message_id, html, reply_markup=markup)
            _rich.add(key)
            return
        except urllib.error.HTTPError as err:
            if message_gone(err) or not rich_refused(err):
                raise
            _rich_refused(ctx, "editMessageText", err)
    ctx.tg.edit_message(ctx.chat_id, message_id, text, reply_markup=markup)
    _rich.discard(key)


def edit(ctx, message: dict, text: str, markup: dict | None = None) -> None:
    """Edit the pressed `message` into a screen (rich or plain, as `_edit`); raises what
    Telegram raises."""
    _seen(ctx, message)
    _edit(ctx, message["message_id"], text, markup)


def _write(ctx, message_id: int, text: str, markup: dict | None) -> int:
    """Edit `message_id`, or send the screen anew when that message is gone; the id of the
    message showing it. Raises whatever else Telegram raises."""
    try:
        _edit(ctx, message_id, text, markup)
        return message_id
    except urllib.error.HTTPError as err:
        if not message_gone(err):
            raise
    return _send(ctx, text, markup)


def show(ctx, callback: dict, text: str, markup: dict | None = None,
         toast: str | None = None) -> None:
    """Render a screen in place of the pressed message, then answer the press once."""
    _seen(ctx, callback["message"])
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
    _seen(ctx, callback["message"])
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
    message_id = _send(ctx, text, markup)
    key = ctx.chat_id if ctx.topic_id is None else (ctx.chat_id, ctx.topic_id)
    previous = _screens.get(key)
    _screens[key] = message_id
    if previous is not None and previous != message_id:
        try:
            ctx.tg.delete_message(ctx.chat_id, previous)
        except _TG_ERRORS as err:
            _failed("deleteMessage", err)
    return message_id


def reply_card(ctx, reply_to: int, text: str, markup: dict | None = None) -> int:
    """Send a screen as a reply to `reply_to` (a notice); it is not a command screen."""
    return _send(ctx, text, markup, reply_to=reply_to)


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


def _at(iso) -> datetime | None:
    if not iso:
        return None
    try:
        then = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return then if then.tzinfo is not None else then.replace(tzinfo=UTC)


def age(iso: str | None, now: float | None = None) -> str:
    """How long ago `iso` was: "now", "45s", "4m", "3h", "2d"; "-" when unknown."""
    then = _at(iso)
    if then is None:
        return "-"
    seconds = int((time.time() if now is None else now) - then.timestamp())
    if seconds < 5:
        return "now"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def tg_time(unix: float, fmt: str, fallback: str) -> str:
    """Telegram's `<tg-time>`: the client shows the moment `unix` relative ("r", "22 minutes
    ago") or as a date and time in the reader's zone ("dt"); an old client shows `fallback`."""
    return f'<tg-time unix="{int(unix)}" format="{fmt}">{esc(fallback)}</tg-time>'


def ago(iso: str | None, now: float | None = None) -> str:
    """How long ago `iso` was as a relative `<tg-time>`, "4m ago" (or "now") for an old client;
    "-" when unknown."""
    then = _at(iso)
    if then is None:
        return "-"
    text = age(iso, now)
    return tg_time(then.timestamp(), "r", text if text == "now" else f"{text} ago")


ASLEEP_HINT = "open its lid, or turn on Remote access in the Mooring app"


def reachable(machine: dict) -> bool:
    """A machine that runs commands now: online and not asleep (a Power Nap beat is online)."""
    return bool(machine.get("online")) and not machine.get("asleep")


def machine_state(machine: dict) -> str:
    """`online`, `asleep 2h ago` or `offline 5m ago` (without the age when never seen)."""
    if reachable(machine):
        return "online"
    since = ago(machine.get("last_seen_at"))
    word = "asleep" if machine.get("asleep") else "offline"
    return word if since == "-" else f"{word} {since}"


def unreachable_text(machines: list[dict], machine: dict | None = None) -> str:
    """Why nothing starts: the asleep machine named with what wakes it, else `not online`."""
    asleep = [m for m in ([machine] if machine else machines) if m and m.get("asleep")]
    if asleep:
        return f"{esc(short(asleep[0].get('name'), 60))} is asleep - {ASLEEP_HINT}"
    return "That machine is not online" if machine else "No machine is online"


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
    return f"Not done: {esc(short(detail, TOAST_CHARS))}", keyboard([_retry_row(retry_data)])
