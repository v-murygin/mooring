"""answer_buttons.py - answer buttons on a waiting session's message.

A button's `callback_data` is `ans:<session>:<marker id>:<choice>`, as core's `callbacks_for`
writes it; the choice token is opaque here and goes back to core unchanged. A press reads the
session first, then asks core to consume the marker (compare-and-set: a double tap, a stale
button and a press losing to the panel all get 409), and only then types core's keys through
the panel. The keyboard comes off before the keys go, so a second press cannot follow them.

An answer the panel could not deliver is reopened in core: the dialog is still open on the Mac,
and without the marker core would read the session as running. The card gets its keyboard back
only when the owner can usefully press again (the panel was busy, or the Mac or the panel was
away).

Every label comes from the card's own keyboard (core's words for the TUI's options).
"""

import re

from . import replies
from .core import CoreDown, CoreRefused
from .tgapi import esc

NOT_OPEN = "This question is no longer open"
CORE_DOWN = "Core is unreachable - not sent"
UNKNOWN = "Unknown button"
TYPE_YOUR_ANSWER = "Type your answer"
OTHER = "other"

# Results after which the dialog still waits for this answer: the owner may press again.
_RETRYABLE = frozenset({"panel_typing", "offline", "unreachable"})
_NOT_SENT_SUFFIX = " - not sent"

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


def _consume(ctx, session_id: int, body: dict) -> dict | None:
    """`{keys, expect}`, or None when core refuses (the question is no longer open).
    CoreDown passes through: then nobody knows whether the marker was consumed."""
    try:
        return ctx.core.call("POST", f"/api/sessions/{session_id}/answers", body)
    except CoreRefused:
        return None


def _reopen(ctx, session_id: int, marker_id: int, generation: int) -> bool:
    try:
        answer = ctx.core.call("POST", f"/api/sessions/{session_id}/answers/{marker_id}/reopen",
                               {"generation": generation})
    except (CoreDown, CoreRefused):
        return False
    return answer.get("reopened") is True


def _machine(session: dict) -> str:
    return session.get("machine_name") or replies.MACHINE_FALLBACK


def _not_sent(result: str, session_id: int, machine: str) -> str:
    """`Not sent: <outcome_text>` without its own trailing "- not sent" (HTML)."""
    text = replies.outcome_text(result, session_id, machine).removesuffix(_NOT_SENT_SUFFIX)
    if result != "offline":  # an offline text starts with the machine's own name
        text = text[:1].lower() + text[1:]
    return f"Not sent: {text}"


def _pressed_label(message: dict, data: str) -> str:
    keyboard = (message.get("reply_markup") or {}).get("inline_keyboard") or []
    for row in keyboard:
        for button in row:
            if button.get("callback_data") == data:
                return button.get("text") or ""
    return ""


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
        ctx.tg.edit_reply_markup(ctx.chat_id, card_id, None)

    try:
        read = _read_session(ctx, session_id)
    except CoreRefused as err:
        if err.status == 404:
            refuse(NOT_OPEN)
        else:
            ctx.tg.answer_callback(callback_id, CORE_DOWN)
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
    choices = [b.get("choice") for b in offer.get("buttons") or []]
    if marker_ids != [marker_id] or choice not in choices:
        refuse(NOT_OPEN)
        return
    generation = session["generation"]

    if choice == OTHER:
        prompt = ctx.tg.send_message(ctx.chat_id, TYPE_YOUR_ANSWER, force_reply=True,
                                     reply_to=card_id)
        try:
            ctx.core.call("POST", "/api/telegram/prompts", {
                "telegram_message_id": prompt["message_id"], "session_id": session_id,
                "marker_id": marker_id})
        except (CoreDown, CoreRefused):
            ctx.tg.answer_callback(callback_id, CORE_DOWN)
            return
        ctx.tg.answer_callback(callback_id)
        return

    try:
        answer = _consume(ctx, session_id, {"marker_id": marker_id, "choice": choice,
                                            "generation": generation})
    except CoreDown:
        # The consume may have landed: put the marker back, so the question stays open.
        _reopen(ctx, session_id, marker_id, generation)
        ctx.tg.answer_callback(callback_id, CORE_DOWN)
        return
    if answer is None:
        refuse(NOT_OPEN)
        return

    ctx.tg.edit_reply_markup(ctx.chat_id, card_id, None)
    result = ctx.panel.send_keys(session_id, answer["keys"], answer.get("expect"))
    original = esc(message.get("text"))
    if result == "sent":
        ctx.tg.edit_message(ctx.chat_id, card_id,
                            f"{original}\n\n{esc(_pressed_label(message, data))} - sent")
        ctx.tg.answer_callback(callback_id)
        return
    reopened = _reopen(ctx, session_id, marker_id, generation)
    ctx.tg.edit_message(ctx.chat_id, card_id,
                        f"{original}\n\n{_not_sent(result, session_id, _machine(session))}")
    if reopened and result in _RETRYABLE and message.get("reply_markup"):
        ctx.tg.edit_reply_markup(ctx.chat_id, card_id, message["reply_markup"])
    ctx.tg.answer_callback(callback_id)


def handle_other_reply(ctx, message: dict, target: dict) -> None:
    """The owner's text for an "Other..." prompt: select the free-text row, then type it."""
    text = message.get("text") or ""
    session_id = target["session_id"]
    marker_id = target["other_prompt"]["marker_id"]

    def answer(reply_text: str) -> None:
        ctx.tg.send_message(ctx.chat_id, reply_text, reply_to=message["message_id"])

    try:
        session = _read_session(ctx, session_id).get("session") or {}
    except CoreRefused:
        answer(NOT_OPEN)
        return
    except CoreDown:
        answer(CORE_DOWN)
        return
    generation = session.get("generation")
    body = {"marker_id": marker_id, "choice": OTHER, "generation": generation, "text": text}
    try:
        selection = _consume(ctx, session_id, body)
    except CoreDown:
        _reopen(ctx, session_id, marker_id, generation)
        answer(CORE_DOWN)
        return
    if selection is None:
        answer(NOT_OPEN)
        return

    machine = _machine(session)
    result = ctx.panel.send_keys(session_id, selection["keys"], selection.get("expect"))
    if result != "sent":
        _reopen(ctx, session_id, marker_id, generation)
        answer(replies.outcome_text(result, session_id, machine))
        return
    # One acked frame with no dialog guard: the question's marker on the Mac stays open until
    # this text is submitted, so a guarded route text would always be refused here.
    result = ctx.panel.send_keys(session_id, text, enter=True)
    answer(replies.outcome_text(result, session_id, machine))
