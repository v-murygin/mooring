"""delivery.py - the notification outbox's one consumer. A claim is one delivery: one notice to
one linked chat, sent through the bot the holder runs at that turn.

- A failed send is logged and the claim RELEASED: nothing was sent, so nothing duplicates. A
  failure about the bot or the transport never counts against the row; a row Telegram refuses
  SEND_ATTEMPTS times in a row is marked refused, so it cannot block the rows behind it. A chat
  Telegram will not deliver to (the user blocked the bot, the chat is gone) refuses that delivery
  at once, so it cannot be claimed first again and hold up the other chats.
- A sent row whose ack fails stays claimed, NEVER released (the lease expiry costs at most one
  late second copy).
- A core that cannot answer the claim is retried with backoff; nothing raises into the thread.
- With topic mode on, a row whose `topic` core filled goes to its session's topic, made and bound
  on its first notice and made again when the owner deleted it. A topic that cannot be made,
  bound or sent into for a reason about the topic sends the notice to the main chat on the same
  turn; so does a createForumTopic Telegram rate limits (429) without a `retry_after` (with one,
  the main-chat send is held too and the row released). Only the main-chat send decides
  that a chat is gone. An idle turn deletes the topics of archived sessions, SWEEP_BATCH at a
  time; a 429 on that cleanup holds the bot like any other (tgapi's pacer).
- A 429 seen by any call of the bot, in this loop or the poll loop, holds the bot: until it
  passes every send fails at once as a 429 and the row is released, uncounted.

Log lines carry ids and exception type names, never titles or text.
"""

import http.client
import time
import urllib.error
from collections.abc import Sequence

from . import nav, topics, ui
from .core import CoreDown, CoreRefused
from .tgapi import error_description, esc, retry_after, topic_gone

# Telegram's own cap on sendMessage `text`. Past it the API answers 400.
MESSAGE_LIMIT = 4096
# Wait after an empty claim, a failed claim and a failed send.
POLL_SECONDS = 5
# Wait after a delivered row. One row per claim, and Telegram rate limits a chat
# at ~20 messages a minute.
SEND_GAP_SECONDS = 1.0
# Consecutive refusals of one row before the loop stops giving it back.
SEND_ATTEMPTS = 5
# Topics of archived sessions deleted per idle turn, SEND_GAP_SECONDS apart.
SWEEP_BATCH = 5

_MARKER = " ... (cut)"


class GarbledAnswer(ValueError):
    """A 200 from Telegram without a usable `result`. A ValueError, like a body
    that is not JSON, so `_verdict` does not count it against the row."""


# The labels of the facts rows were queued with before they became phrases ("Age=15 min").
LEGACY_LABELS = frozenset({"Machine", "Last heartbeat", "Age", "Downtime", "Due"})


def _phrase(fact) -> str:
    """One fact as a phrase of the context line. A row queued as "Label=value" with one of the
    LEGACY_LABELS reads "Label value"; any other "=" is part of the phrase."""
    label, sep, value = str(fact).partition("=")
    return f"{label} {value.strip()}" if sep and label in LEGACY_LABELS else str(fact)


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


SHOW_SESSION = "Show session"


def build_keyboard(buttons: list[dict], callbacks: list[dict],
                   session_id: int | None = None) -> dict | None:
    """One inline keyboard: each callback `{text, data, style?}` as its own row of one
    callback_data button, first, then ONE last row of the URL buttons `{text, url}`
    behind `[Show session]` (`sc:<session id>`) when the row has a `session_id`. A row
    without one lists each URL button on its own row. None when nothing."""
    rows = [[{"text": c["text"], "callback_data": c["data"],
              **({"style": c["style"]} if c.get("style") else {})}] for c in callbacks]
    urls = [{"text": b["text"], "url": b["url"]} for b in buttons]
    if (isinstance(session_id, int) and not isinstance(session_id, bool)
            and 1 <= session_id <= nav.ID_MAX):
        rows.append([{"text": SHOW_SESSION, "callback_data": nav.send_card(session_id)}] + urls)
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
          link_preview: bool, topic_id: int | None = None) -> int:
    """Put one step of a thread in the chat; the id of the message it ended on. A first step,
    a row of no thread and a step with no earlier message are sent, into `topic_id` when one is
    given. Progress and success edit the thread's message (an edit makes no sound), sent
    silently in its place when Telegram no longer lets it be edited; a failure deletes it and
    is sent, so it makes a sound; a first step with an earlier message deletes that one and is
    sent with the row's own sound."""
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
    elif prior is not None and step in ("first", "final_fail"):
        # a failure, or a thread starting its message over (a live status message's new turn):
        # the old message goes and the new one is sent at the bottom. False past 48 hours: it
        # stays, and the new one is sent anyway.
        tg.delete_message(chat_id, prior)
    sent = tg.send_message(chat_id, text, reply_markup=markup, silent=silent,
                           link_preview=link_preview, message_thread_id=topic_id)
    return _message_id(sent)


def _no_topic(err) -> bool:
    """Whether a failure making or binding a topic sends the notice to the main chat."""
    if isinstance(err, CoreRefused):
        return err.status in (404, 409)  # chat unlinked, session archived, topic taken
    if isinstance(err, urllib.error.HTTPError):  # 400, 403, 429: the main-chat send decides
        return err.code < 500 and err.code not in BOT_WIDE_CODES
    return False  # CoreDown, transport errors, a 5xx: release (via _verdict)


def _topic_or_none(make):
    """The topic `make()` answers, or None (the main chat) when it fails for a reason about the
    topic, or Telegram's answer to making one carries no topic id; any other failure raises."""
    try:
        return make()
    except ValueError:  # a garbled createForumTopic answer: the main-chat send decides
        return None
    except (CoreRefused, urllib.error.HTTPError) as err:
        if _no_topic(err):
            return None
        raise


def deliver(core, tg, row: dict, topics_on: bool = False) -> int | None:
    """Deliver one claimed delivery to its chat (`row["chat_id"]`); returns the Telegram message
    id it ended on. Raises what Telegram raises, and CoreDown or a 5xx CoreRefused while a topic
    is bound. A 400 for a row with buttons (e.g. BUTTON_URL_INVALID) is permanent, so the
    message goes once more without a keyboard, the URL buttons listed under the meaning.

    With `topics_on` and a `topic` on the row the notice goes to the session's topic. A topic
    Telegram says is gone is made again and the notice sent there once, buttons and all; any
    other 400 or a 403 in a topic sends it to the main chat and keeps the binding, so only the
    main-chat send decides that a chat is gone."""
    chat_id, session_id = row["chat_id"], row.get("session_id")
    buttons = row.get("buttons") or []
    callbacks = row.get("callbacks") or []
    markup = build_keyboard(buttons, callbacks, session_id)
    topic = row.get("topic") if topics_on else None
    topic_id = None
    if topic:
        topic_id = _topic_or_none(lambda: topics.ensure(core, tg, chat_id, session_id, topic))

    def post(text, markup, tid):
        message = build_message_text(row.get("title"), text, row.get("facts") or [],
                                     quote=row.get("quote"))
        # A row that brings its own links as buttons is an alert, and a preview card under
        # it would only repeat one of them, larger.
        return _post(tg, chat_id, row, message, markup, link_preview=not buttons,
                     topic_id=tid)

    def attempt(tid):
        try:
            return post(row.get("text"), markup, tid)
        except urllib.error.HTTPError as err:
            if (err.code != 400 or markup is None or _chat_gone(err)
                    or (tid is not None and topic_gone(err))):
                raise
        links = [f"{b['text']} - {b['url']}" for b in buttons]
        text = "\n".join(line for line in (row.get("text"), REFUSED_BUTTONS, *links) if line)
        return post(text, None, tid)

    try:
        return attempt(topic_id)
    except urllib.error.HTTPError as err:
        if topic_id is None or err.code not in (400, 403):
            raise
        if topic_gone(err):  # deleted by hand: never resent without its buttons
            new = _topic_or_none(lambda: topics.recreate(
                core, tg, chat_id, session_id, topic_id, topic["name"]))
            return attempt(new)  # once; a second failure goes to the loop
        return attempt(None)  # any other 400, or a 403, in a topic: the main chat decides


# 4xx answers about the bot, never about one row or one chat: a revoked token (401) or one
# Telegram does not know (404). Every chat would hit them in turn.
BOT_WIDE_CODES = frozenset({401, 404})


def _chat_gone(err) -> bool:
    """Whether Telegram will not deliver to this chat at all: a 403 (the user blocked the bot,
    or it was removed) or a 400 "chat not found"."""
    if not isinstance(err, urllib.error.HTTPError):
        return False
    return err.code == 403 or (
        err.code == 400 and "chat not found" in error_description(err).lower())


def _verdict(err) -> str:
    """What a failed send means for its delivery. "refuse": the chat refuses it, mark it refused
    now. "count": the row itself is unsendable (a 4xx other than 429 and BOT_WIDE_CODES, or an
    unexpected error), refused after SEND_ATTEMPTS in a row. "release": a transport failure, a
    5xx, a 429, a bot-wide 4xx or a garbled 200 is about the moment or the bot, so an incident
    never marks every row refused in turn; so is a core that cannot bind a topic (CoreDown or a
    5xx)."""
    if isinstance(err, CoreDown) or (isinstance(err, CoreRefused) and err.status >= 500):
        return "release"
    if isinstance(err, urllib.error.HTTPError):
        if _chat_gone(err):
            return "refuse"
        if 400 <= err.code < 500 and err.code != 429 and err.code not in BOT_WIDE_CODES:
            return "count"
        return "release"
    return "release" if isinstance(err, (OSError, http.client.HTTPException, ValueError)) \
        else "count"


def sweep(core, tg, sleep_fn, log) -> Exception | None:
    """Delete up to SWEEP_BATCH topics of archived sessions, each with its binding,
    SEND_GAP_SECONDS apart. A topic already gone, or a chat Telegram refuses, drops the binding
    too; any other failure ends this sweep, keeps the binding for a later idle turn and is
    returned, so the loop can hold the next sweep back for a 429's `retry_after`."""
    try:
        bindings = core.archived_topics(SWEEP_BATCH)
    except (CoreDown, CoreRefused) as err:
        log(f"topic sweep failed: {type(err).__name__}")
        return err
    for binding in bindings:
        session_id = binding.get("session_id")
        try:
            chat_id, topic_id = binding["chat_id"], binding["message_thread_id"]
            try:
                tg.delete_forum_topic(chat_id, topic_id)  # False: already gone
            except urllib.error.HTTPError as err:
                if not _chat_gone(err):
                    raise
            core.drop_topic(chat_id, session_id, topic_id)
        except Exception as err:  # noqa: BLE001 - never crash the delivery thread
            log(f"topic sweep failed for session {session_id}: {type(err).__name__}")
            return err
        sleep_fn(SEND_GAP_SECONDS)
    return None


def delivery_loop(core, holder, should_stop, sleep_fn=time.sleep, log=print,
                  clock=time.monotonic) -> None:
    """Drain the notification outbox through the holder's bot, each delivery to its own chat,
    until should_stop(). One row per claim: 1 s after a send, POLL_SECONDS (or a 429's
    `retry_after`) after a failed send, POLL_SECONDS after an empty or failed claim, so an outage
    never becomes a spin. With no bot nothing is claimed. With topic mode on, an empty claim
    sweeps the topics of archived sessions first; a 429 that ends the sweep holds the next sweep
    back for its `retry_after`, and the bot's pacer holds the sends meanwhile."""
    failures: dict[tuple, int] = {}
    sweep_after = 0.0
    while not should_stop():
        tg = holder.client()
        profile = holder.profile()
        if tg is None:
            sleep_fn(POLL_SECONDS)
            continue
        try:
            row = core.claim()
        except (CoreDown, CoreRefused) as err:
            log(f"outbox claim error: {type(err).__name__}")
            sleep_fn(POLL_SECONDS)
            continue
        if row is None:
            if profile.topics and clock() >= sweep_after:
                wait = retry_after(sweep(core, tg, sleep_fn, log))
                if wait:
                    sweep_after = clock() + wait
            sleep_fn(POLL_SECONDS)
            continue
        nid, row_chat = row.get("id"), row.get("chat_id")
        key = (nid, row_chat)
        try:
            message_id = deliver(core, tg, row, topics_on=profile.topics)
        except Exception as err:  # noqa: BLE001 - never crash the delivery thread
            verdict = _verdict(err)
            if verdict == "refuse":
                failures.pop(key, None)
                log(f"outbox row #{nid} refused: Telegram refuses the chat "
                    f"({type(err).__name__} {err.code})")
            elif verdict == "count":
                failures[key] = failures.get(key, 0) + 1
                log(f"outbox send refused for #{nid} ({failures[key]}/{SEND_ATTEMPTS}): "
                    f"{type(err).__name__}")
            else:
                log(f"outbox send failed for #{nid}, will retry: {type(err).__name__}")
            if verdict == "refuse" or failures.get(key, 0) >= SEND_ATTEMPTS:
                # Telegram refuses this delivery for good. Marked refused, core's claim
                # skips it, so it cannot block the rows behind it; it stays
                # counted in /api/health outbox_undelivered. A mark that does not
                # land leaves the row claimed until core's lease runs out.
                failures.pop(key, None)
                try:
                    core.refused(nid, row_chat)
                    if verdict == "count":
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
            # a refusal was Telegram's answer about one chat: the next delivery need not wait
            sleep_fn(SEND_GAP_SECONDS if verdict == "refuse" else retry_after(err) or POLL_SECONDS)
            continue
        failures.pop(key, None)
        try:
            core.delivered(nid, row_chat, message_id)
        except (CoreDown, CoreRefused) as err:
            # The message is already in the chat. Releasing here
            # instead would resend it - logging and leaving the row claimed is
            # the only safe answer to an ack that did not land.
            log(f"outbox ack failed for #{nid}: {type(err).__name__}")
        sleep_fn(SEND_GAP_SECONDS)
