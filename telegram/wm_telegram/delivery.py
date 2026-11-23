"""delivery.py - the notification outbox's one consumer, and the only holder of the bot token.

- A failed send is logged and the claim RELEASED: nothing was sent, so nothing duplicates. A
  failure about the bot, the chat or the transport never counts against the row; a row Telegram
  refuses SEND_ATTEMPTS times in a row is marked refused, so it cannot block the rows behind it.
- A sent row whose ack fails stays claimed, NEVER released (the lease expiry costs at most one
  late second copy).
- A core that cannot answer the claim is retried with backoff; nothing raises into the thread.

Log lines carry ids and exception type names, never titles or text.
"""

import http.client
import json
import time
import urllib.error
from collections.abc import Sequence

from . import nav, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

# Telegram's own cap on sendMessage `text`. Past it the API answers 400.
MESSAGE_LIMIT = 4096
# Wait after an empty claim, a failed claim and a failed send.
POLL_SECONDS = 5
# Wait after a delivered row. One row per claim, and Telegram rate limits a chat
# at ~20 messages a minute.
SEND_GAP_SECONDS = 1.0
# Consecutive refusals of one row before the loop stops giving it back.
SEND_ATTEMPTS = 5

_MARKER = " ... (cut)"


class GarbledAnswer(ValueError):
    """A 200 from Telegram without a usable `result`. A ValueError, like a body
    that is not JSON, so `_is_refusal` does not count it against the row."""


def _phrase(fact) -> str:
    """One fact as a phrase of the context line. A row queued as "Label=value" reads
    "Label value"."""
    label, sep, value = str(fact).partition("=")
    return f"{label.strip()} {value.strip()}" if sep else str(fact)


def _render(title: str, text: str, quote: str, facts: list[str]) -> str:
    """The headline in bold, the meaning, the quote as an expandable blockquote and the facts
    as one italic line, a single line break between them. An empty block is left out."""
    lines = [f"<b>{esc(title)}</b>"]
    if text.strip():
        lines.append(esc(text))
    if quote.strip():
        lines.append(f"<blockquote expandable>{esc(quote)}</blockquote>")
    context = " · ".join(fact for fact in facts if fact.strip())
    if context:
        lines.append(f"<i>{esc(context)}</i>")
    return "\n".join(lines)


def build_message_text(title: str, text: str, facts: Sequence[str] = (),
                       quote: str | None = None, limit: int = MESSAGE_LIMIT) -> str:
    """The message a notification becomes, guaranteed to fit `limit`. The cut is taken on the
    values before they are escaped and wrapped, never on the rendered HTML, where it could land
    inside a tag (a 400): the longest of the quote and the facts first, then the meaning, then
    the headline."""
    # title, text, quote, facts...
    pieces = [str(title or ""), str(text or ""), str(quote or ""), *map(_phrase, facts)]

    def render(values):
        return _render(values[0], values[1], values[2], values[3:])

    while len(render(pieces)) > limit:
        longer = [i for i in range(len(pieces)) if len(pieces[i]) > len(_MARKER)]
        if not longer:
            break
        rest = [i for i in longer if i >= 2]
        i = max(rest, key=lambda i: len(pieces[i])) if rest else max(longer)
        pieces[i] = _fit(pieces, i, render, limit)
    return render(pieces)


def _fit(pieces: list[str], i: int, render, limit: int) -> str:
    """The longest cut of `pieces[i]` (one marker at its end) with which the message fits, or
    the marker alone when none does."""
    value = pieces[i].removesuffix(_MARKER)

    def cut(keep: int) -> str:
        return value[:keep].rstrip() + _MARKER

    def fits(keep: int) -> bool:
        return len(render(pieces[:i] + [cut(keep)] + pieces[i + 1:])) <= limit

    low, high = 0, len(value) - 1
    if not fits(low):
        return _MARKER
    while low < high:  # the rendered length only grows with `keep`
        mid = (low + high + 1) // 2
        low, high = (mid, high) if fits(mid) else (low, mid - 1)
    return cut(low)


def build_keyboard(buttons: list[dict], callbacks: list[dict],
                   session_id: int | None = None) -> dict | None:
    """One inline keyboard: each callback `{text, data}` as its own row of one
    callback_data button, first, then ONE last row of the URL buttons `{text, url}`
    behind `[Details]` (`sc:<session id>`) when the row has a `session_id`. A row
    without one lists each URL button on its own row, as before. None when nothing."""
    rows = [[{"text": c["text"], "callback_data": c["data"]}] for c in callbacks]
    urls = [{"text": b["text"], "url": b["url"]} for b in buttons]
    if (isinstance(session_id, int) and not isinstance(session_id, bool)
            and 1 <= session_id <= nav.ID_MAX):
        rows.append([{"text": "Details", "callback_data": nav.send_card(session_id)}] + urls)
    else:
        rows.extend([u] for u in urls)
    return {"inline_keyboard": rows} if rows else None


REFUSED_BUTTONS = "Telegram refused this message's buttons, so their links are listed instead."


def _message_id(result) -> int:
    message_id = result.get("message_id") if isinstance(result, dict) else None
    if not isinstance(message_id, int) or isinstance(message_id, bool):
        raise GarbledAnswer("Telegram answered 200 without a message id")
    return message_id


def _post(tg, chat_id: int, row: dict, text: str, markup: dict | None,
          link_preview: bool) -> int:
    """Put one step of a thread in the chat; the id of the message it ended on. A first step,
    a row of no thread and a step with no earlier message are sent. Progress and success edit
    the thread's message (an edit makes no sound), sent silently in its place when Telegram
    no longer lets it be edited; a failure deletes it and is sent, so it makes a sound."""
    step, prior = row.get("thread_step"), row.get("thread_message_id")
    silent = bool(row.get("silent"))
    if prior is not None and step in ("progress", "final_ok"):
        try:
            # None is "message is not modified": the message already shows this step
            tg.edit_message(chat_id, prior, text, reply_markup=markup)
            return prior
        except urllib.error.HTTPError as err:
            if not ui.message_gone(err):
                raise
        silent = True
    elif prior is not None and step == "final_fail":
        tg.delete_message(chat_id, prior)  # False past 48 hours: it stays, the failure is sent
    return _message_id(tg.send_message(chat_id, text, reply_markup=markup, silent=silent,
                                       link_preview=link_preview))


def deliver(core, tg, chat_id: int, row: dict) -> int | None:
    """Deliver one claimed notification row; returns the Telegram message id it ended on.
    Raises only what Telegram raises. A 400 for a row with buttons (e.g. BUTTON_URL_INVALID)
    is permanent, so the message goes once more without a keyboard, the URL buttons listed
    under the meaning."""
    buttons = row.get("buttons") or []
    callbacks = row.get("callbacks") or []
    markup = build_keyboard(buttons, callbacks, row.get("session_id"))

    def post(text, markup):
        message = build_message_text(row.get("title"), text, row.get("facts") or [],
                                     quote=row.get("quote"))
        # A row that brings its own links as buttons is an alert, and a preview card under
        # it would only repeat one of them, larger.
        return _post(tg, chat_id, row, message, markup, link_preview=not buttons)

    try:
        return post(row.get("text"), markup)
    except urllib.error.HTTPError as err:
        if err.code != 400 or markup is None:
            raise
    links = [f"{b['text']} - {b['url']}" for b in buttons]
    text = "\n".join(line for line in (row.get("text"), REFUSED_BUTTONS, *links) if line)
    return post(text, None)


def _retry_after(err) -> float | None:
    """Telegram's `parameters.retry_after` seconds when `err` is a 429 that
    carries it, else None."""
    if not isinstance(err, urllib.error.HTTPError) or err.code != 429:
        return None
    try:
        body = json.loads(err.read().decode("utf-8", "replace"))
        seconds = body["parameters"]["retry_after"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return seconds if isinstance(seconds, (int, float)) and seconds > 0 else None


# 4xx answers about the bot or the chat, never about one row: a revoked token
# (401), a bot the owner blocked (403), a chat that does not exist (404, or a 400
# whose description says so, `_chat_not_found`).
CHAT_WIDE_CODES = frozenset({401, 403, 404})


def _chat_not_found(err) -> bool:
    """Whether a 400 is Telegram's "Bad Request: chat not found": a wrong
    WM_TELEGRAM_CHAT_ID, which every row would hit in turn."""
    if err.code != 400:
        return False
    try:
        body = json.loads(err.read().decode("utf-8", "replace"))
    except (OSError, ValueError, AttributeError):
        return False
    description = body.get("description") if isinstance(body, dict) else None
    return isinstance(description, str) and "chat not found" in description.lower()


def _is_refusal(err) -> bool:
    """Whether a failed send says the row itself is unsendable: a 4xx other than 429 and
    CHAT_WIDE_CODES, or an unexpected error. A transport failure, a 5xx, a 429, a chat-wide 4xx
    and a garbled 200 are about the moment or the chat, so an incident never marks every row
    refused in turn."""
    if isinstance(err, urllib.error.HTTPError):
        return (400 <= err.code < 500 and err.code != 429 and err.code not in CHAT_WIDE_CODES
                and not _chat_not_found(err))
    return not isinstance(err, (OSError, http.client.HTTPException, ValueError))


def delivery_loop(core, tg, chat_id: int, should_stop, sleep_fn=time.sleep,
                  log=print) -> None:
    """Drain the notification outbox into the owner's chat until should_stop(). One row per
    claim: 1 s after a send, POLL_SECONDS (or a 429's `retry_after`) after an empty or failed
    claim or a failed send, so an outage never becomes a spin."""
    chat_id = int(chat_id)
    failures: dict[int, int] = {}
    while not should_stop():
        try:
            row = core.claim()
        except (CoreDown, CoreRefused) as err:
            log(f"outbox claim error: {type(err).__name__}")
            sleep_fn(POLL_SECONDS)
            continue
        if row is None:
            sleep_fn(POLL_SECONDS)
            continue
        nid, row_chat = row.get("id"), row.get("chat_id")
        try:
            message_id = deliver(core, tg, chat_id, row)
        except Exception as err:  # noqa: BLE001 - never crash the delivery thread
            if _is_refusal(err):
                failures[nid] = failures.get(nid, 0) + 1
                log(f"outbox send refused for #{nid} ({failures[nid]}/{SEND_ATTEMPTS}): "
                    f"{type(err).__name__}")
            else:
                log(f"outbox send failed for #{nid}, will retry: {type(err).__name__}")
            if failures.get(nid, 0) >= SEND_ATTEMPTS:
                # Telegram refuses this row for good. Marked refused, core's claim
                # skips it, so it cannot block the rows behind it; it stays
                # counted in /api/health outbox_undelivered. A mark that does not
                # land leaves the row claimed until core's lease runs out.
                failures.pop(nid)
                try:
                    core.refused(nid, row_chat)
                    log(f"outbox row #{nid} refused after {SEND_ATTEMPTS} refusals")
                except (CoreDown, CoreRefused) as err2:
                    log(f"outbox refused mark failed for #{nid}: {type(err2).__name__}")
            else:
                # Nothing reached Telegram, so giving the row back cannot
                # duplicate a message - it can only turn a loss into a retry.
                try:
                    core.release(nid, row_chat)
                except (CoreDown, CoreRefused) as err2:
                    log(f"outbox release failed for #{nid}: {type(err2).__name__}")
            sleep_fn(_retry_after(err) or POLL_SECONDS)
            continue
        failures.pop(nid, None)
        try:
            core.delivered(nid, row_chat, message_id)
        except (CoreDown, CoreRefused) as err:
            # The message is already in the owner's chat. Releasing here
            # instead would resend it - logging and leaving the row claimed is
            # the only safe answer to an ack that did not land.
            log(f"outbox ack failed for #{nid}: {type(err).__name__}")
        sleep_fn(SEND_GAP_SECONDS)
