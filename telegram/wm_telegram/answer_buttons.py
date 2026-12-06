"""answer_buttons.py - answer buttons on a waiting session's message.

`callback_data` is `ans:<session>:<marker id>:<choice>`: the choice is a decision core offers
(`allow`, `allow_always`, `deny`), the index of an option of a single single-select question, or
`other`. A press asks core to consume the marker (409 for a double tap, a stale button or a press
that lost to the panel), takes the keyboard off, then sends core's answer to the agent through
the panel and ends the message with what was chosen and when ("✔️ Allow · 10:42"). After the
consume every Telegram call is guarded, so nothing stops the decision or the reopen; an answer
the panel could not deliver is reopened in core.

"Other..." on an approval is a deny: the owner's reply is sent as the agent's next prompt.
"""

import http.client
import logging
import re
import time
from datetime import UTC, datetime

from . import replies, rich, sessions_view, ui
from .core import CoreDown, CoreRefused
from .delivery import MESSAGE_LIMIT
from .tgapi import esc

NOT_OPEN = "This question is no longer open"
CORE_DOWN = f"{ui.CORE_DOWN} - not sent"
UNKNOWN = "Unknown button"
TYPE_YOUR_ANSWER = "Type your answer"
PROMPT_NOT_RECORDED = "This prompt was not recorded - press Other... again"
# Both texts an "Other..." prompt can carry: a reply to either is never a new-session draft.
PROMPT_TEXTS = frozenset({TYPE_YOUR_ANSWER, PROMPT_NOT_RECORDED})
OTHER = "other"
ANSWERED = "✔️"

# Results after which the dialog still waits for this answer: the owner may press again.
_RETRYABLE = frozenset({"busy", "rejected", "offline", "unreachable", "core_unreachable"})
_NOT_SENT_SUFFIX = " - not sent"
_CUT = " ... (cut)"
# What a Telegram call raises (tgapi): HTTPError and URLError are OSErrors, a garbled answer
# is a ValueError, a cut body an http.client.HTTPException.
_TG_ERRORS = (OSError, ValueError, http.client.HTTPException)

log = logging.getLogger("wm-telegram")

_DATA = re.compile(r"ans:(\d{1,18}):(\d{1,18}):([0-9a-z_]{1,32})")


def parse_answer(data: str) -> tuple[int, int, str]:
    """`ans:<session>:<marker id>:<choice>` -> (session id, marker id, choice token)."""
    match = _DATA.fullmatch(data or "")
    if match is None:
        raise ValueError("not an answer button")
    return int(match.group(1)), int(match.group(2)), match.group(3)


def _read_session(ctx, session_id: int) -> dict:
    """`{session, answer}` from core; CoreDown / CoreRefused pass through."""
    return ctx.core.call("GET", f"/api/sessions/{session_id}")


def _choices(offer: dict) -> list[str]:
    """The choices a press may carry: an approval's decisions and, when it can be denied,
    `other`; for one single-select question the option indexes; nothing for any other dialog."""
    decisions = [b.get("decision") for b in offer.get("buttons") or []]
    if decisions:
        return decisions + ([OTHER] if "deny" in decisions else [])
    questions = offer.get("questions") or []
    if len(questions) == 1 and not questions[0].get("multi"):
        return [str(i) for i in range(len(questions[0].get("options") or []))]
    return []


def refusal_text(err: CoreRefused) -> str:
    """What the owner reads for a core refusal (plain text): only 404 and 409 mean the
    question is closed, a 5xx is core failing, anything else is core's own reason."""
    if err.status in (404, 409):
        return NOT_OPEN
    if err.status >= 500:
        return CORE_DOWN
    return f"Not sent: {err.detail}"


def _consume(ctx, session_id: int, body: dict) -> dict | None:
    """`{request_id, decision}` or `{request_id, answers}`, or None when the question is no
    longer open (409, 404).
    CoreDown passes through, and a 5xx is raised as CoreDown: then nobody knows whether the
    marker was consumed. Any other refusal passes through as CoreRefused: nothing was consumed."""
    try:
        return ctx.core.call("POST", f"/api/sessions/{session_id}/answers", body)
    except CoreRefused as err:
        if err.status in (404, 409):
            return None
        if err.status >= 500:
            raise CoreDown(f"answers: core answered {err.status}") from err
        raise


def send_answer(ctx, session_id: int, answer: dict) -> str:
    """Hand core's answer to the agent through the panel: one `PanelInput` result word."""
    if "decision" in answer:
        return ctx.panel.decide(session_id, answer["request_id"], decision=answer["decision"])
    return ctx.panel.decide(session_id, answer["request_id"], answers=answer["answers"])


def _reopen(ctx, session_id: int, marker_id: int, generation: int) -> bool:
    try:
        answer = ctx.core.call("POST", f"/api/sessions/{session_id}/answers/{marker_id}/reopen",
                               {"generation": generation})
    except (CoreDown, CoreRefused):
        return False
    return answer.get("reopened") is True


def _tg_safe(call, *args, **kwargs) -> None:
    """One Telegram call whose failure must not stop the flow (after a consume, the keys and
    the reopen always run): it is logged by method and exception type, never content."""
    try:
        call(*args, **kwargs)
    except _TG_ERRORS as err:
        log.info("telegram %s failed: %s", call.__name__, type(err).__name__)


def _card_text(message: dict, suffix: str) -> str:
    """The card's own text (escaped) and `suffix` (HTML), the text cut so the edit stays
    under Telegram's cap."""
    body = esc(message.get("text"))
    if len(body) + len(suffix) <= MESSAGE_LIMIT:
        return f"{body}{suffix}"
    body = body[:max(0, MESSAGE_LIMIT - len(suffix) - len(_CUT))]
    amp = body.rfind("&", -4)  # never end inside an entity (&amp; &lt; &gt;)
    if amp != -1 and ";" not in body[amp:]:
        body = body[:amp]
    return f"{body}{_CUT}{suffix}"


def _machine(session: dict) -> str:
    return session.get("machine_name") or replies.MACHINE_FALLBACK


def _not_sent(result: str, session_id: int, machine: str, agent: str | None) -> str:
    """`Not sent: <outcome_text>` without its own trailing "- not sent" (HTML)."""
    text = replies.outcome_text(result, session_id, machine, agent).removesuffix(_NOT_SENT_SUFFIX)
    if result not in ("offline", "unreachable", "core_unreachable"):  # these start with a name
        text = text[:1].lower() + text[1:]
    return f"Not sent: {text}"


def _result_text(message: dict, read: dict, suffix: str) -> str:
    """The pressed message with `suffix`: a notice keeps its own text; a rich session card,
    whose text Telegram does not hand back, is the card again from `read` (the body read before
    the answer), in both forms."""
    if message.get("rich_message") is not None:
        return rich.append(sessions_view.card_screen(read), suffix)
    return _card_text(message, suffix)


def _pressed_label(message: dict, data: str) -> str:
    keyboard = (message.get("reply_markup") or {}).get("inline_keyboard") or []
    for row in keyboard:
        for button in row:
            if button.get("callback_data") == data:
                return button.get("text") or ""
    return ""


def _label(message: dict, data: str, choice: str, session: dict) -> str:
    """What the answered line says was chosen: a plan approval's own words for allow and deny,
    else the pressed button's text."""
    markers = session.get("markers") or []
    tool = markers[0].get("tool_name") if len(markers) == 1 else None
    if tool == ui.PLAN_TOOL and choice in ui.PLAN_LABELS:
        return ui.PLAN_LABELS[choice]
    return _pressed_label(message, data)


def answered_line(label: str, now: float | None = None) -> str:
    """`✔️ <label> · <time>` (HTML): the line an answered notice ends with. The time is a
    `<tg-time>`, which the reader's client shows in the reader's zone; its text, read where
    the tag is not drawn, is the time in UTC."""
    at = int(time.time() if now is None else now)
    fallback = f"{datetime.fromtimestamp(at, UTC):%H:%M} UTC"
    return f"{ANSWERED} {esc(label)} · {ui.tg_time(at, 't', fallback)}"


def handle_answer_callback(ctx, callback: dict) -> None:
    callback_id = callback["id"]
    message = callback.get("message") or {}
    card_id = message.get("message_id")
    data = callback.get("data") or ""
    try:
        session_id, marker_id, choice = parse_answer(data)
    except ValueError:
        ctx.tg.answer_callback(callback_id, UNKNOWN)
        return

    def refuse(text: str) -> None:
        ctx.tg.answer_callback(callback_id, text)
        _tg_safe(ctx.tg.edit_reply_markup, ctx.chat_id, card_id, None)

    try:
        read = _read_session(ctx, session_id)
    except CoreRefused as err:
        if err.status == 404:
            refuse(NOT_OPEN)
        else:
            ctx.tg.answer_callback(callback_id, refusal_text(err))
        return
    except CoreDown:
        ctx.tg.answer_callback(callback_id, CORE_DOWN)
        return
    session = read.get("session") or {}
    offer = read.get("answer") or {}
    if session.get("state") != "needs_input" or offer.get("reason"):
        refuse(offer.get("reason") or NOT_OPEN)
        return
    marker_ids = [m.get("id") for m in session.get("markers") or []]
    if marker_ids != [marker_id] or choice not in _choices(offer):
        refuse(NOT_OPEN)
        return
    generation = session["generation"]

    if choice == OTHER:
        prompt = ctx.tg.send_message(ctx.chat_id, TYPE_YOUR_ANSWER, force_reply=True,
                                     reply_to=card_id)
        try:
            ctx.core.call("POST", "/api/telegram/prompts", {
                "chat_id": ctx.chat_id, "telegram_message_id": prompt["message_id"],
                "session_id": session_id, "marker_id": marker_id})
        except (CoreDown, CoreRefused):
            # Unrecorded, the prompt's reply finds no session (replies reads PROMPT_TEXTS).
            _tg_safe(ctx.tg.edit_message, ctx.chat_id, prompt["message_id"], PROMPT_NOT_RECORDED)
            ctx.tg.answer_callback(callback_id, CORE_DOWN)
            return
        ctx.tg.answer_callback(callback_id)
        return

    body = {"marker_id": marker_id, "generation": generation}
    if choice.isdigit():  # an option of the one single-select question
        body["answers"] = [{"picks": [int(choice)], "other": None}]
    else:
        body["decision"] = choice
    try:
        answer = _consume(ctx, session_id, body)
    except CoreDown:
        # The consume may have landed: put the marker back, so the question stays open.
        _reopen(ctx, session_id, marker_id, generation)
        ctx.tg.answer_callback(callback_id, CORE_DOWN)
        return
    except CoreRefused as err:  # core's own reason: nothing was consumed, the keyboard stays
        ctx.tg.answer_callback(callback_id, refusal_text(err))
        return
    if answer is None:
        refuse(NOT_OPEN)
        return

    # The marker is consumed. The callback is answered before the panel call, which can block
    # for 10-15 s, and no Telegram failure from here on may skip the decision or the reopen.
    _tg_safe(ctx.tg.answer_callback, callback_id)
    _tg_safe(ctx.tg.edit_reply_markup, ctx.chat_id, card_id, None)
    result = send_answer(ctx, session_id, answer)
    if result == "sent":
        _tg_safe(ui.edit, ctx, message,
                 _result_text(message, read,
                              f"\n\n{answered_line(_label(message, data, choice, session))}"))
        return
    reopened = _reopen(ctx, session_id, marker_id, generation)
    not_sent = _not_sent(result, session_id, _machine(session), session.get("agent"))
    _tg_safe(ui.edit, ctx, message, _result_text(message, read, f"\n\n{not_sent}"))
    if reopened and result in _RETRYABLE and message.get("reply_markup"):
        _tg_safe(ctx.tg.edit_reply_markup, ctx.chat_id, card_id, message["reply_markup"])


def handle_other_reply(ctx, message: dict, target: dict) -> None:
    """The owner's text for an "Other..." prompt on an approval: deny it, then send the text as
    the agent's next prompt."""
    text = message.get("text") or ""
    session_id = target["session_id"]
    marker_id = target["other_prompt"]["marker_id"]

    def answer(reply_text: str) -> None:
        ctx.tg.send_message(ctx.chat_id, reply_text, reply_to=message["message_id"])

    try:
        session = _read_session(ctx, session_id).get("session") or {}
    except CoreRefused as err:
        answer(esc(refusal_text(err)))
        return
    except CoreDown:
        answer(CORE_DOWN)
        return
    generation = session.get("generation")
    body = {"marker_id": marker_id, "generation": generation, "decision": "deny"}
    try:
        denial = _consume(ctx, session_id, body)
    except CoreDown:
        _reopen(ctx, session_id, marker_id, generation)
        answer(CORE_DOWN)
        return
    except CoreRefused as err:  # nothing was consumed
        answer(esc(refusal_text(err)))
        return
    if denial is None:
        answer(NOT_OPEN)
        return

    machine = _machine(session)
    result = send_answer(ctx, session_id, denial)
    if result != "sent":
        _reopen(ctx, session_id, marker_id, generation)
        answer(replies.outcome_text(result, session_id, machine, session.get("agent")))
        return
    result = ctx.panel.prompt(session_id, text)
    outcome = replies.outcome_text(result, session_id, machine, session.get("agent"))
    # The denial landed and cannot be taken back: say so when only the text did not.
    answer(outcome if result == "sent" else f"Denied. {outcome}")
