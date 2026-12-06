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
- A notice goes rich (sendRichMessage) while the bot has rich messages; when Telegram refuses
  the rich form it goes as plain HTML, and when Telegram refuses the HTML too, as plain text.
  An edit of a thread's message tries the rich form first and then the HTML; no form is
  stored anywhere. A needs-input notice with answer buttons always goes plain HTML.
- A row with a `document` (a report's full summary) is followed by that document, silently,
  in the chat and topic the notice landed in. A failed document send is logged and changes
  nothing about the notice's delivery.

Log lines carry ids and exception type names, never titles or text.
"""

import http.client
import time
import urllib.error
from collections.abc import Sequence

from . import actions, nav, topics, ui
from .core import CoreDown, CoreRefused
from .tgapi import (
    error_description,
    esc,
    method_unknown,
    retry_after,
    rich_refused,
    topic_gone,
    unwrap,
)

# Telegram's own cap on sendMessage `text`. Past it the API answers 400.
MESSAGE_LIMIT = 4096
# Telegram's cap on a rich message's content.
RICH_LIMIT = 32768
# Wait after an empty claim, a failed claim and a failed send.
POLL_SECONDS = 5
# Wait after a delivered row. One row per claim, and Telegram rate limits a chat
# at ~20 messages a minute.
SEND_GAP_SECONDS = 1.0
# Consecutive refusals of one row before the loop stops giving it back.
SEND_ATTEMPTS = 5
# Topics of archived sessions deleted per idle turn, SEND_GAP_SECONDS apart.
SWEEP_BATCH = 5
# Telegram's cap on a document's caption.
DOCUMENT_CAPTION = 1024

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


def _render_rich(title: str, text: str, quote: str, facts: list[str]) -> str:
    """The rich form: the headline as a bold paragraph, the meaning as one paragraph a line, the
    quote folded under Details and the facts as one italic paragraph."""
    blocks = [f"<p><b>{esc(title)}</b></p>"]
    blocks += [f"<p>{esc(line)}</p>" for line in text.split("\n") if line.strip()]
    if quote.strip():
        blocks.append(f"<details><summary>Details</summary><blockquote>{esc(quote)}"
                      "</blockquote></details>")
    context = " · ".join(fact for fact in facts if fact.strip())
    if context:
        blocks.append(f"<p><i>{esc(context)}</i></p>")
    return "".join(blocks)


def _render_text(title: str, text: str, quote: str, facts: list[str]) -> str:
    """The plain-text form, for a message sent without parse_mode: the same blocks, unescaped."""
    context = " · ".join(fact for fact in facts if fact.strip())
    return "\n".join(block for block in (title, text, quote, context) if block.strip())


def build_message_text(title: str, text: str, facts: Sequence[str] = (),
                       quote: str | None = None, limit: int = MESSAGE_LIMIT,
                       shape=_render) -> str:
    """The message a notification becomes, guaranteed to fit `limit`: plain HTML, or with
    `shape` the rich form (`_render_rich`) or plain text (`_render_text`). The cut is taken on
    the values before they are escaped and wrapped, never on the rendered HTML, where it could
    land inside a tag (a 400): the longest of the quote and the facts first, then the meaning,
    then the headline."""
    # title, text, quote, facts...
    pieces = [str(title or ""), str(text or ""), str(quote or ""), *map(_phrase, facts)]

    def render(values):
        return shape(values[0], values[1], values[2], values[3:])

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


# How many buttons share a row, by the longest label in it: three short ones fit a phone's
# width, two medium ones, a long one stands alone.
ROW_FITS = ((3, 10), (2, 16))


def _pack(buttons: list[dict]) -> list[list[dict]]:
    """Buttons in order, as many to a row as ROW_FITS allows."""
    rows: list[list[dict]] = []
    for button in buttons:
        if rows:
            row = rows[-1]
            longest = max(len(b["text"]) for b in [*row, button])
            if any(len(row) < n and longest <= width for n, width in ROW_FITS):
                row.append(button)
                continue
        rows.append([button])
    return rows


def build_keyboard(buttons: list[dict], callbacks: list[dict],
                   session_id: int | None = None) -> dict | None:
    """One inline keyboard: the callbacks `{text, data, style?}` first, as callback_data buttons
    packed into rows by ROW_FITS, then ONE last row of the URL buttons `{text, url}` behind
    `[Show session]` (`sc:<session id>`) when the row has a `session_id`. A row without one
    lists each URL button on its own row. None when nothing."""
    rows = _pack([{"text": c["text"], "callback_data": c["data"],
                   **({"style": c["style"]} if c.get("style") else {})} for c in callbacks])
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


class Forms:
    """One notice's text in its three forms, each fitted to its own limit when asked. `rich_ok`
    False keeps the notice plain whatever the bot can do."""

    def __init__(self, title, text, facts, quote, rich_ok=True):
        self._values = (title, text, facts, quote)
        self.rich_ok = rich_ok

    def _build(self, shape, limit) -> str:
        title, text, facts, quote = self._values
        return build_message_text(title, text, facts, quote=quote, limit=limit, shape=shape)

    def rich(self) -> str:
        return self._build(_render_rich, RICH_LIMIT)

    def html(self) -> str:
        return self._build(_render, MESSAGE_LIMIT)

    def text(self) -> str:
        return self._build(_render_text, MESSAGE_LIMIT)


def html_refused(err) -> bool:
    """True for the 400 Telegram answers to HTML it cannot parse ("can't parse entities"): the
    only refusal that plain text, the same message without parse_mode, does not meet again."""
    return (isinstance(err, urllib.error.HTTPError) and err.code == 400
            and "can't parse" in error_description(err).lower())


def _rich_on(tg) -> bool:
    return getattr(unwrap(tg), "rich_messages", False)


def _falls_back(tg, err, topic_id: int | None, log, what: str, send: bool = True) -> bool:
    """Whether a refused rich call goes again in plain HTML: a 4xx other than 401 and 429 that is not
    about the chat or a gone topic, which the plain call would only meet again. Logged; a 404
    to sendRichMessage (Telegram does not know rich messages) turns rich off for the bot."""
    if not rich_refused(err) or _chat_gone(err) or (topic_id is not None and topic_gone(err)):
        return False
    log(f"{what}: rich form refused ({type(err).__name__} {err.code}), trying HTML")
    if send and method_unknown(err):
        unwrap(tg).rich_messages = False
    return True


def _send(tg, chat_id: int, forms: Forms, markup: dict | None, silent: bool,
          link_preview: bool, topic_id: int | None, log, what: str) -> dict:
    """Send a notice, rich while the bot has rich messages, then plain HTML when Telegram
    refuses the rich form, then plain text when it cannot parse the HTML either. Raises the
    last refusal."""
    if forms.rich_ok and _rich_on(tg):
        try:
            return tg.send_rich_message(chat_id, forms.rich(), reply_markup=markup,
                                        message_thread_id=topic_id, silent=silent)
        except urllib.error.HTTPError as err:
            if not _falls_back(tg, err, topic_id, log, what):
                raise
    try:
        return tg.send_message(chat_id, forms.html(), reply_markup=markup, silent=silent,
                               link_preview=link_preview, message_thread_id=topic_id)
    except urllib.error.HTTPError as err:
        if not html_refused(err):
            raise
        log(f"{what}: HTML refused ({type(err).__name__} {err.code}), trying plain text")
    return tg.send_message(chat_id, forms.text(), reply_markup=markup, parse_mode=None,
                           silent=silent, link_preview=link_preview,
                           message_thread_id=topic_id)


def _edit(tg, chat_id: int, message_id: int, forms: Forms, markup: dict | None, log,
          what: str) -> None:
    """Edit a thread's message: rich while the bot has rich messages, plain HTML when Telegram
    refuses the rich edit. Nothing records which form the message is, so a rich edit of a plain
    message, refused, lands plain. Raises what else Telegram raises, a gone message included."""
    if forms.rich_ok and _rich_on(tg):
        try:
            # None is "message is not modified": the message already shows this step
            tg.edit_rich_message(chat_id, message_id, forms.rich(), reply_markup=markup)
            return
        except urllib.error.HTTPError as err:
            if ui.message_gone(err) or not _falls_back(tg, err, None, log, what, send=False):
                raise
    tg.edit_message(chat_id, message_id, forms.html(), reply_markup=markup)


def _post(tg, chat_id: int, row: dict, forms: Forms, markup: dict | None,
          link_preview: bool, topic_id: int | None = None, log=print) -> int:
    """Put one step of a thread in the chat; the id of the message it ended on. A first step,
    a row of no thread and a step with no earlier message are sent, into `topic_id` when one is
    given. Progress and success edit the thread's message (an edit makes no sound), sent
    silently in its place when Telegram no longer lets it be edited; a failure deletes it and
    is sent, so it makes a sound; a first step with an earlier message deletes that one and is
    sent with the row's own sound."""
    step, prior = row.get("thread_step"), row.get("thread_message_id")
    silent = bool(row.get("silent"))
    what = f"outbox row #{row.get('id')}"
    if prior is not None and step in ("progress", "final_ok"):
        try:
            _edit(tg, chat_id, prior, forms, markup, log, what)
            return prior
        except urllib.error.HTTPError as err:
            if not ui.message_gone(err):
                raise
        silent = True
    elif prior is not None and step in ("first", "final_fail"):
        # a failure, or a thread starting over (a live status's next turn): the new message goes
        # to the bottom; past 48 hours delete answers False, the old one stays, the new is sent
        tg.delete_message(chat_id, prior)
    sent = _send(tg, chat_id, forms, markup, silent, link_preview, topic_id, log, what)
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


def deliver(core, tg, row: dict, topics_on: bool = False, log=print) -> int | None:
    """Deliver one claimed delivery to its chat (`row["chat_id"]`); returns the Telegram message
    id it ended on. Raises what Telegram raises, and CoreDown or a 5xx CoreRefused while a topic
    is bound. A 400 for a row with buttons (e.g. BUTTON_URL_INVALID) is permanent, so the
    message goes once more without a keyboard, the URL buttons listed under the meaning.

    With `topics_on` and a `topic` on the row the notice goes to the session's topic. A topic
    Telegram says is gone is made again and the notice sent there once, buttons and all; any
    other 400 or a 403 in a topic sends it to the main chat and keeps the binding, so only the
    main-chat send decides that a chat is gone.

    A row with a `document` is followed by it (`send_report`) where the notice landed."""
    message_id, landed = _deliver(core, tg, row, topics_on, log)
    if row.get("document"):
        send_report(tg, row, landed, log)
    return message_id


def send_report(tg, row: dict, topic_id: int | None, log) -> None:
    """Send a report's full summary as `report-<session id>.md`, silently, into `topic_id` of
    the row's chat, uploaded from memory, captioned with the session's name. A failure is
    logged with ids and the exception type only, and never raised."""
    topic = row.get("topic") or {}
    session_id = row.get("session_id")
    caption = topic.get("name") or f"Session {session_id}"
    try:
        tg.send_document(row["chat_id"], f"report-{session_id}.md",
                         str(row["document"]).encode("utf-8"), "text/markdown",
                         caption=caption[:DOCUMENT_CAPTION], message_thread_id=topic_id,
                         silent=True)
    except Exception as err:  # noqa: BLE001 - the notice is delivered whatever this does
        code = getattr(err, "code", None)
        log(f"outbox row #{row.get('id')}: report document failed for session {session_id}: "
            f"{type(err).__name__}{f' {code}' if isinstance(code, int) else ''}")


# The largest account number `nav` carries in a button.
MAX_ACCOUNT = 9999


def _session_of(core, session_id: int) -> dict:
    return core.call("GET", f"/api/sessions/{session_id}").get("session") or {}


def account_buttons(core, session_id: int) -> list[dict]:
    """One `Continue as #<n>` for each signed-in account of the session's agent on its machine
    but the one it runs on: its own when it is pinned, else the agent's active one. An
    unpinned session whose agent has no active account gets none, as in the panel."""
    session = _session_of(core, session_id)
    machines = core.call("GET", "/api/machines").get("machines") or []
    machine = next((m for m in machines if m.get("id") == session.get("machine_id")), {})
    agent = session["agent"]
    current = session.get("account")
    if current is None:
        active = actions.active_account(machine, agent)
        current = active["id"] if active else None
    if current is None:
        return []
    found = []
    for account in actions.accounts(machine, agent):
        number = account.get("id")
        if (not isinstance(number, int) or isinstance(number, bool) or number == current
                or not account.get("signed_in") or not 1 <= number <= MAX_ACCOUNT):
            continue
        label = actions.account_name(account) if account.get("label") else ""
        text = f"Continue as #{number}" + (f" {ui.short(label, 20)}" if label else "")
        found.append({"text": text, "data": nav.continue_as(session_id, number)})
    return found


def _notice_marker(callbacks: list[dict]) -> int | None:
    """The marker id the notice's `ans:<session>:<marker id>:<choice>` buttons name."""
    for callback in callbacks:
        parts = str(callback.get("data", "")).split(":")
        if len(parts) == 4 and parts[0] == "ans" and parts[2].isdigit():
            return int(parts[2])
    return None


def _plan_labels(core, session_id: int, callbacks: list[dict]) -> list[dict]:
    """The approval's buttons worded for a plan, when the notice's own marker is the one open
    ExitPlanMode request of the session (a stale notice keeps core's words)."""
    markers = _session_of(core, session_id).get("markers") or []
    if (len(markers) != 1 or markers[0].get("tool_name") != ui.PLAN_TOOL
            or markers[0].get("id") != _notice_marker(callbacks)):
        return callbacks
    labelled = []
    for callback in callbacks:
        decision = str(callback.get("data", "")).rsplit(":", 1)[-1]
        text = ui.PLAN_LABELS.get(decision, callback.get("text"))
        labelled.append({**callback, "text": text})
    return labelled


def _with_session_state(core, row: dict, callbacks: list[dict], log) -> list[dict]:
    """`callbacks` with what only the session's own state says: a paused notice's account
    buttons, a plan approval's wording. A core that cannot answer leaves them as they are; the
    log line carries the ids and the error type only."""
    session_id = row.get("session_id")
    if not isinstance(session_id, int) or isinstance(session_id, bool):
        return callbacks
    try:
        if row.get("kind") == "paused":
            return [*callbacks, *account_buttons(core, session_id)]
        if row.get("kind") == "needs_input" and any(
                str(c.get("data", "")).startswith("ans:") for c in callbacks):
            return _plan_labels(core, session_id, callbacks)
    except (CoreDown, CoreRefused) as err:
        log(f"outbox row #{row.get('id')}: cs-{session_id} state not read, buttons as core "
            f"wrote them ({type(err).__name__})")
    return callbacks


def _deliver(core, tg, row: dict, topics_on: bool, log) -> tuple[int, int | None]:
    """`deliver` without the document: the message id and the topic it landed in (None for the
    main chat)."""
    chat_id, session_id = row["chat_id"], row.get("session_id")
    buttons = row.get("buttons") or []
    callbacks = row.get("callbacks") or []
    callbacks = _with_session_state(core, row, callbacks, log)
    markup = build_keyboard(buttons, callbacks, session_id)
    topic = row.get("topic") if topics_on else None
    topic_id = None
    if topic:
        topic_id = _topic_or_none(lambda: topics.ensure(core, tg, chat_id, session_id, topic))

    # A press on an answer or account button edits the notice from its own text, which Telegram
    # hands back only for a plain message, so a notice that carries them stays plain.
    rich_ok = not (row.get("kind") in ("needs_input", "paused") and callbacks)

    def post(text, markup, tid):
        forms = Forms(row.get("title"), text, row.get("facts") or [], row.get("quote"), rich_ok)
        # A row that brings its own links as buttons is an alert, and a preview card under
        # it would only repeat one of them, larger.
        return _post(tg, chat_id, row, forms, markup, link_preview=not buttons,
                     topic_id=tid, log=log), tid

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
            message_id = deliver(core, tg, row, topics_on=profile.topics, log=log)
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
