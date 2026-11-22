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

from . import nav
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


def _fact_line(fact) -> str:
    """Render one fact as its own line.

    Facts are written as "Label=value", so the label becomes a bold lead-in
    rather than reaching the owner as a literal `Plan=`. A fact with no `=` is
    emitted as plain prose - it has no label to promote.
    """
    label, sep, value = str(fact).partition("=")
    if not sep:
        return esc(fact)
    return f"<b>{esc(label)}</b>\n{esc(value.strip())}"


def _cut(fact, by: int, marker: str) -> str:
    """Shorten one fact's VALUE by `by` characters and mark it.

    Idempotent in the marker: a fact this has already cut gets the marker
    stripped before the next cut, so repeated passes leave one marker and not a
    row of them.
    """
    label, sep, value = str(fact).partition("=")
    value = value.strip()
    value = value.removesuffix(marker)
    keep = max(0, len(value) - by)
    return f"{label}{sep}{value[:keep].rstrip()}{marker}"


def build_message_text(title: str, text: str, facts: Sequence[str] = (),
                       limit: int = MESSAGE_LIMIT) -> str:
    """The message a notification becomes, guaranteed to fit `limit`. The cut is taken on the
    fact values before they are escaped and wrapped, never on the rendered HTML, where it could
    land inside a tag (a 400). The title and subject are trimmed last."""
    facts = list(facts)
    marker = _MARKER

    def render(current, subject):
        blocks = [f"<b>{esc(title)}</b>", esc(subject)]
        blocks.extend(_fact_line(fact) for fact in current)
        # A blank line between blocks: Telegram renders no margins, so this is
        # the only thing separating the title, the subject and each fact.
        return "\n\n".join(blocks)

    out = render(facts, text)
    while len(out) > limit and facts:
        longest = max(range(len(facts)),
                      key=lambda i: len(str(facts[i]).partition("=")[2]))
        value = str(facts[longest]).partition("=")[2].strip()
        if len(value) <= len(marker):
            break
        # `over` plus the marker, because escaping expands what it replaces and
        # the marker is added back. Each pass strictly shortens the longest
        # value, so it terminates.
        facts[longest] = _cut(facts[longest], (len(out) - limit) + len(marker), marker)
        out = render(facts, text)
    if len(out) > limit:
        # Nothing left in the facts to give. Drop them and trim the subject -
        # after which only the head carries a tag, so this cannot be malformed.
        out = render([], text)
        if len(out) > limit:
            over = len(out) - limit + len(marker)
            out = render([], text[:max(0, len(text) - over)].rstrip() + marker)
    return out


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


def deliver(core, tg, chat_id: int, row: dict) -> int | None:
    """Send one claimed notification row; returns its Telegram message id. Raises only what the
    send raises. A 400 for a row with buttons (e.g. BUTTON_URL_INVALID) is permanent, so the
    message is sent once more without a keyboard, the URL buttons listed as facts."""
    buttons = row.get("buttons") or []
    callbacks = row.get("callbacks") or []
    facts = list(row.get("facts") or [])

    def send(facts, markup):
        text = build_message_text(row.get("title"), row.get("text"), facts)
        result = tg.send_message(
            chat_id, text,
            reply_markup=markup,
            silent=bool(row.get("silent")),
            # A row that brings its own links as buttons is an alert, and a
            # preview card under it would only repeat one of them, larger.
            link_preview=not buttons,
        )
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if not isinstance(message_id, int) or isinstance(message_id, bool):
            raise GarbledAnswer("Telegram answered 200 without a message id")
        return message_id

    try:
        return send(facts, build_keyboard(buttons, callbacks, row.get("session_id")))
    except urllib.error.HTTPError as err:
        if err.code != 400 or build_keyboard(buttons, callbacks, row.get("session_id")) is None:
            raise
    facts.append("Note=Telegram refused this message's buttons, so their "
                 "links are listed instead.")
    facts.extend(f"Link={b['text']} - {b['url']}" for b in buttons)
    return send(facts, None)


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
        nid = row.get("id")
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
                    core.refused(nid)
                    log(f"outbox row #{nid} refused after {SEND_ATTEMPTS} refusals")
                except (CoreDown, CoreRefused) as err2:
                    log(f"outbox refused mark failed for #{nid}: {type(err2).__name__}")
            else:
                # Nothing reached Telegram, so giving the row back cannot
                # duplicate a message - it can only turn a loss into a retry.
                try:
                    core.release(nid)
                except (CoreDown, CoreRefused) as err2:
                    log(f"outbox release failed for #{nid}: {type(err2).__name__}")
            sleep_fn(_retry_after(err) or POLL_SECONDS)
            continue
        failures.pop(nid, None)
        try:
            core.delivered(nid, message_id)
        except (CoreDown, CoreRefused) as err:
            # The message is already in the owner's chat. Releasing here
            # instead would resend it - logging and leaving the row claimed is
            # the only safe answer to an ack that did not land.
            log(f"outbox ack failed for #{nid}: {type(err).__name__}")
        sleep_fn(SEND_GAP_SECONDS)
