"""replies.py - the owner's replies to session messages.

A reply to a prompt is routed by the prompt (`prompts.route_reply`). A reply to a session message
goes to the agent as its next prompt, through the panel, after checks in a fixed order: the lookup,
an "Other..." prompt, `/model` or `/effort`, an ended session, a read-only external one, an open
dialog, a startup marker. A text that is one `/word` is a prompt like any other. "Sent" only after
the agent acked.
"""

from . import answer_buttons, nav, newsession, prompts, question_form, ui
from .actions import agent_label
from .core import CoreDown, CoreRefused
from .tgapi import esc

# The waiting kinds that hold a request the buttons answer: a reply is not its answer, so a
# reply never goes to the agent as a prompt.
DIALOG_KINDS = frozenset({"permission", "question", "elicitation", "notify"})
# The waiting kind with no request behind it and no button: Claude did not start, and Stop
# clears it, so a reply goes nowhere.
TERMINAL_KINDS = frozenset({"startup"})

# `/model` and `/effort`, typed or sent as a resume message, save the Mac's default model or
# effort: never sent, with words after them or not, in any case (`ui.saves_default`).
SAVES_DEFAULT = ui.SAVES_DEFAULT
USE_MODEL_CHIP = ui.USE_MODEL_CHIP

USE_BUTTONS = "Use the buttons above"
ANSWER_IN_PANEL = "Answer in the panel"
NOT_STARTED = "The agent did not start - stop this session and start it again."
MACHINE_FALLBACK = "The machine"

_OUTCOMES = {
    "sent": "Sent to cs-{session_id}",
    "busy": "cs-{session_id} is busy - not sent",
    "stale": "That request is no longer open - not sent",
    "prompt_stale": "cs-{session_id} did not get that - {agent} stopped - not sent",
    "rejected": "cs-{session_id} did not accept that - not sent",
    "model_command": USE_MODEL_CHIP,
    "offline": "{machine} is offline - not sent",
    "not_platform": "This session was started outside the platform - read-only",
    "unreachable": "Mooring's panel is unreachable - not sent",
    "core_unreachable": f"{ui.CORE_DOWN} - not sent",
}


def outcome_text(result: str, session_id: int, machine_name: str, agent: str | None = None) -> str:
    """What the owner reads for one `PanelInput` result (HTML: the names are escaped)."""
    template = _OUTCOMES.get(result, _OUTCOMES["unreachable"])
    name = agent_label(agent) if agent else "the agent"
    return template.format(session_id=session_id, machine=esc(machine_name), agent=esc(name))


def _has_answer_buttons(original: dict) -> bool:
    keyboard = (original.get("reply_markup") or {}).get("inline_keyboard") or []
    return any(str(button.get("callback_data", "")).startswith("ans:")
               for row in keyboard for button in row)


def _session_names(ctx, session_id: int) -> tuple[str, str | None]:
    """The session's machine name and agent, read only when a reply has to name them."""
    try:
        session = ctx.core.call("GET", f"/api/sessions/{session_id}").get("session") or {}
    except (CoreDown, CoreRefused):
        return MACHINE_FALLBACK, None
    return session.get("machine_name") or MACHINE_FALLBACK, session.get("agent")


def ended_offer(s: int) -> tuple[str, dict]:
    """What a reply to an ended session gets: resume with that very text, or the card."""
    return f"cs-{s} has ended.", ui.keyboard([[
        ui.button("Resume with this message", nav.resume_reply(s), style="primary"),
        ui.button("Details", nav.send_card(s))]])


def handle_reply(ctx, message: dict) -> None:
    text = message.get("text")
    if not text:
        return
    original = message["reply_to_message"]
    prompt = prompts.parse(ctx, original)
    if prompt is not None:  # core never recorded a prompt: its first line says what it is
        prompts.route_reply(ctx, message, prompt)
        return

    def answer(reply_text: str) -> None:
        ctx.tg.send_message(ctx.chat_id, reply_text, reply_to=message["message_id"])

    try:
        target = ctx.core.call(
            "GET", f"/api/telegram/messages/{ctx.chat_id}/{original['message_id']}")
    except CoreRefused as err:
        if err.status != 404:
            answer(esc(answer_buttons.refusal_text(err)))
        elif original.get("text") in answer_buttons.PROMPT_TEXTS:  # a prompt core never recorded
            answer(answer_buttons.PROMPT_NOT_RECORDED)
        elif ctx.topic_id is not None:  # no session message, in a topic: the topic's session
            handle_topic_text(ctx, message)
        else:  # not a session message: a reply is a new-session draft too
            newsession.handle_draft(ctx, message)
        return
    except CoreDown:
        answer(answer_buttons.CORE_DOWN)
        return

    if target.get("other_prompt"):
        if not question_form.handles_reply(ctx, message, target):
            answer_buttons.handle_other_reply(ctx, message, target)
        return
    type_into(ctx, message, target)


def handle_topic_text(ctx, message: dict) -> None:
    """Text typed in a session's topic: typed into that session with a reply's checks. In a topic
    bound to no session it is a new session's draft, whose Start binds the topic."""
    def answer(reply_text: str) -> None:
        ctx.tg.send_message(ctx.chat_id, reply_text, reply_to=message["message_id"])

    try:
        target = ctx.core.topic_target(ctx.chat_id, ctx.topic_id)
    except CoreRefused as err:
        if err.status == 404:
            newsession.handle_draft(ctx, message)
        else:
            answer(esc(answer_buttons.refusal_text(err)))
        return
    except CoreDown:
        answer(answer_buttons.CORE_DOWN)
        return
    type_into(ctx, message, target)


def type_into(ctx, message: dict, target: dict) -> None:
    """Send the owner's reply to the session `target` describes (`session_id`, `origin`,
    `state`, `needs_input_kind`) as its next prompt, unless its state says a reply must not go
    there."""
    text = message["text"]
    original = message.get("reply_to_message") or {}  # text typed in a topic replies to none

    def answer(reply_text: str, markup: dict | None = None) -> None:
        ctx.tg.send_message(ctx.chat_id, reply_text, reply_markup=markup,
                            reply_to=message["message_id"])

    session_id = target["session_id"]
    if ui.saves_default(text):  # before the ended offer: its button would resume with this text
        answer(USE_MODEL_CHIP)
        return
    if target.get("state") == "ended":
        answer(*ended_offer(session_id))
        return
    if target.get("origin") == "external":
        answer("Read-only session - started outside the platform")
        return
    dialog_answer = USE_BUTTONS if _has_answer_buttons(original) else ANSWER_IN_PANEL
    waiting = target.get("needs_input_kind") if target.get("state") == "needs_input" else None
    if waiting in DIALOG_KINDS:
        answer(dialog_answer)
        return
    if waiting in TERMINAL_KINDS:
        answer(NOT_STARTED)
        return

    result = ctx.panel.prompt(session_id, text)
    machine, agent = (_session_names(ctx, session_id) if result in ("offline", "prompt_stale")
                      else (MACHINE_FALLBACK, None))
    answer(outcome_text(result, session_id, machine, agent))
