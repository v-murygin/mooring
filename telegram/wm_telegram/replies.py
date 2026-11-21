"""replies.py - the owner's replies to session messages.

A reply to a message core sent about a session types the reply's text into that
session through the panel's input route. The checks run in a fixed order: the lookup
(an unknown message is a new-session draft), an "Other..." prompt, an ended session, a
read-only external one, an open dialog, and only then the panel. "Sent" is said only
after the panel answered that the agent acked the keys.

Every answer is a reply to the owner's message, in parse_mode HTML.
"""

from . import answer_buttons, newsession
from .core import CoreDown, CoreRefused
from .tgapi import esc

# The waiting kinds that put a dialog on screen: typing into one would confirm its
# highlighted default, so a reply never does.
DIALOG_KINDS = frozenset({"permission", "question", "elicitation", "notify"})

USE_BUTTONS = "Use the buttons above"
ANSWER_IN_PANEL = "Answer in the panel"
MACHINE_FALLBACK = "The machine"

_OUTCOMES = {
    "sent": "Sent to cs-{session_id}",
    "panel_typing": "Panel is typing - not sent",
    "offline": "{machine} is offline - not sent",
    "not_typable": "This session cannot be typed into - open it in the panel",
    "dialog_open": "A dialog is open - use the buttons above, or answer in the panel",
    "dialog_changed": "The dialog on screen changed - answer in the panel",
    "unreachable": "Panel unreachable - not sent",
}


def outcome_text(result: str, session_id: int, machine_name: str) -> str:
    """What the owner reads for one `PanelInput` result (HTML: the name is escaped)."""
    template = _OUTCOMES.get(result, _OUTCOMES["unreachable"])
    return template.format(session_id=session_id, machine=esc(machine_name))


def _has_answer_buttons(original: dict) -> bool:
    keyboard = (original.get("reply_markup") or {}).get("inline_keyboard") or []
    return any(str(button.get("callback_data", "")).startswith("ans:")
               for row in keyboard for button in row)


def _machine_name(ctx, session_id: int) -> str:
    try:
        session = ctx.core.call("GET", f"/api/sessions/{session_id}").get("session") or {}
    except (CoreDown, CoreRefused):
        return MACHINE_FALLBACK
    return session.get("machine_name") or MACHINE_FALLBACK


def handle_reply(ctx, message: dict) -> None:
    text = message.get("text")
    if not text:
        return
    original = message["reply_to_message"]

    def answer(reply_text: str) -> None:
        ctx.tg.send_message(ctx.chat_id, reply_text, reply_to=message["message_id"])

    try:
        target = ctx.core.call("GET", f"/api/telegram/messages/{original['message_id']}")
    except CoreRefused as err:
        if err.status == 404:  # not a session message: a reply is a new-session draft too
            newsession.handle_draft(ctx, message)
        else:
            answer(f"Not sent: {esc(err.detail)}")
        return
    except CoreDown:
        answer("Core is unreachable - not sent")
        return

    if target.get("other_prompt"):
        answer_buttons.handle_other_reply(ctx, message, target)
        return
    if target.get("state") == "ended":
        answer("Session ended - Resume from the panel")
        return
    if target.get("origin") == "external":
        answer("Read-only session - started outside the platform")
        return
    dialog_answer = USE_BUTTONS if _has_answer_buttons(original) else ANSWER_IN_PANEL
    if target.get("state") == "needs_input" and target.get("needs_input_kind") in DIALOG_KINDS:
        answer(dialog_answer)
        return

    session_id = target["session_id"]
    result = ctx.panel.send_text(session_id, text)
    if result == "dialog_open":  # the agent saw a dialog core did not know of yet
        answer(dialog_answer)
        return
    machine = _machine_name(ctx, session_id) if result == "offline" else MACHINE_FALLBACK
    answer(outcome_text(result, session_id, machine))
