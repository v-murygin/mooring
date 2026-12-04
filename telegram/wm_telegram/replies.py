"""replies.py - the owner's replies to session messages.

A reply to a prompt is routed by the prompt (`prompts.route_reply`). A reply to a session message
types its text through the panel after checks in a fixed order: the lookup, an "Other..." prompt,
`/model` or `/effort`, an ended session, a read-only external one, an open dialog, a startup or
usage-limit menu, a lone `/word` that is no built-in command. "Sent" only after the agent acked.
"""

import re

from . import actions, answer_buttons, nav, newsession, prompts, question_form, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

# The waiting kinds that put a dialog on screen: typing into one would confirm its
# highlighted default, so a reply never does.
DIALOG_KINDS = frozenset({"permission", "question", "elicitation", "notify"})
# The waiting kinds a TUI menu answers with no spool marker behind it (the folder-trust dialog
# at startup, the usage-limit menu): text plus Enter would pick its highlighted option, and no
# button answers it, so a reply is never typed and nothing goes to the panel.
TERMINAL_KINDS = frozenset({"startup", "quota"})

# A reply that is one `/word` and nothing else: Claude Code completes a partial name to its
# menu's top entry on Enter (`/hel` ran `/help`), and the bot has no list to
# complete from, so only an exact built-in is typed. A dot makes it text, not a command. The names of the panel's vetted list
# (`panel/web/src/lib/builtinCommands.ts`; a test keeps the two equal).
LONE_COMMAND = re.compile(r"/([\w:-]*)\s*", re.ASCII)
BUILTIN_COMMANDS = frozenset({"add-dir", "agents", "clear", "compact", "config", "context", "code-review", "cost",
    "doctor", "export", "help", "hooks", "init", "mcp", "memory", "permissions", "plugin",
    "pr-comments", "review", "rewind", "security-review", "status", "todos", "usage"})
# `/model` and `/effort`, typed or sent as a resume message, save the Mac's default model or
# effort: never sent, with words after them or not, in any case (`ui.saves_default`).
SAVES_DEFAULT = ui.SAVES_DEFAULT
USE_MODEL_CHIP = ui.USE_MODEL_CHIP
# The bot has no skill list to check a name against, so a lone skill name is refused with the way
# round it; a token with a dot is no command name (`/notes.md`) and is typed as text.
NOT_A_COMMAND = ("Not sent - /{name} is not a built-in command. "
                 "Add a word after it to send a skill command")

USE_BUTTONS = "Use the buttons above"
ANSWER_IN_PANEL = "Answer in the panel"
OPEN_TERMINAL = "Open the terminal in the panel to answer this one."
MACHINE_FALLBACK = "The machine"

_OUTCOMES = {
    "sent": "Sent to cs-{session_id}",
    "panel_typing": "Panel is typing - not sent",
    "offline": "{machine} is offline - not sent",
    "not_typable": "This session cannot be typed into - open it in the panel",
    "dialog_open": "A dialog is open - use the buttons above, or answer in the panel",
    "dialog_changed": "The dialog on screen changed - answer in the panel",
    "unreachable": "Tether's panel is unreachable - not sent",
    "core_unreachable": f"{ui.CORE_DOWN} - not sent",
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
    """Type the owner's reply into the session `target` describes (`session_id`, `origin`,
    `state`, `needs_input_kind`), unless its state says a reply must not be typed there."""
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
        answer(OPEN_TERMINAL)
        return

    lone = LONE_COMMAND.fullmatch(text)
    if lone is not None and lone[1] not in BUILTIN_COMMANDS:
        answer(NOT_A_COMMAND.format(name=esc(lone[1])))
        return
    result = ctx.panel.send_text(session_id, text)
    if result == "sent":
        actions.typed(ctx, session_id)
    if result == "dialog_open":  # the agent saw a dialog core did not know of yet
        answer(dialog_answer)
        return
    machine = _machine_name(ctx, session_id) if result == "offline" else MACHINE_FALLBACK
    answer(outcome_text(result, session_id, machine))
