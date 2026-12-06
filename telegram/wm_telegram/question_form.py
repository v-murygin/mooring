"""question_form.py - a whole AskUserQuestion answer, one step at a time in one message.

A dialog of several questions, or with a multi-select one, gets core's one Answer button
(`aq:<session>:<marker>:go`). The press turns that message into the first question; each step
edits the same message: a single-select option picks and moves on, a multi-select option ticks
itself and Next moves on, Other... asks for the text with a force reply, Back goes one step
back. The last step reviews every answer above Submit and Start over. Submit sends the whole
answer to core, which consumes the marker once and returns the answers; they go to the agent
through the panel as an answer button's decision does, and the message ends with the answers and
the time.

callback_data: `aq:<session>:<marker>:<op>`, `op` one of `go`, `p<q>.<i>` (pick), `t<q>.<i>`
(tick), `n<q>` (next), `o<q>` (other), `b<q>` (back; `q` is the step it leaves, the review
being one past the last question), `s` (submit) and `z` (start over). A press made on another
step than the one shown redraws the step shown.

The answer taken so far lives in this process only, keyed by the chat and the message: a
restart loses it, and the next press starts again from the first question. Log lines carry
ids and exception type names, never a text.
"""

import logging
import re
from dataclasses import dataclass, field

from . import answer_buttons, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

STARTED_AGAIN = "Started again: the answer so far was lost in a restart"
LOST_ANSWER = "The answer so far was lost in a restart - press Answer again"
ONE_LINE = "Send the answer as one line of text"
TICK_ONE = "Tick at least one, or press Other..."
OUT_OF_DATE = "That step was already left"
REVIEW = "Check your answers"
ANSWERED = "Answered"
# The panel and core take up to this many characters of free text per question.
OTHER_MAX_CHARS = 1000
LABEL_CHARS = 40
TICKED, UNTICKED = "☑", "☐"

log = logging.getLogger("wm-telegram")

_DATA = re.compile(r"aq:(\d{1,18}):(\d{1,18}):(go|[ptnob]\d(?:\.\d)?|s|z)", re.ASCII)


@dataclass
class Draft:
    session_id: int
    marker_id: int
    questions: list[dict]
    step: int = 0
    picks: list[set] = field(default_factory=list)
    others: list = field(default_factory=list)

    def __post_init__(self):
        self.picks = [set() for _ in self.questions]
        self.others = [None for _ in self.questions]


# (chat id, message id) -> the answer taken so far on that message
_drafts: dict[tuple[int, int], Draft] = {}
# (chat id, force-reply prompt id) -> (chat id, form message id, question index)
_prompts: dict[tuple[int, int], tuple[int, int, int]] = {}


def parse(data: str) -> tuple[int, int, str]:
    match = _DATA.fullmatch(data or "")
    if match is None:
        raise ValueError("not a question form button")
    return int(match.group(1)), int(match.group(2)), match.group(3)


def _data(d: Draft, op: str) -> str:
    return f"aq:{d.session_id}:{d.marker_id}:{op}"


def _answer_text(d: Draft, q: int) -> str:
    """One question's answer as the owner reads it (HTML): labels, then the text in quotes."""
    options = d.questions[q]["options"]
    parts = [esc(options[i]) for i in sorted(d.picks[q])]
    if d.others[q]:
        parts.append(f"“{esc(d.others[q])}”")
    return ", ".join(parts) or "-"


def _answered(d: Draft, q: int) -> bool:
    return bool(d.picks[q] or d.others[q])


def _summary(d: Draft) -> list[str]:
    return [f"{q + 1}. {esc(question['text'])} → {_answer_text(d, q)}"
            for q, question in enumerate(d.questions)]


def _question_screen(d: Draft) -> tuple[str, dict]:
    q = d.step
    question = d.questions[q]
    multi = question["multi"]
    lines = []
    if len(d.questions) > 1:
        lines.append(f"<b>Question {q + 1} of {len(d.questions)}</b>")
    lines.append(f"<b>{esc(question['text'])}</b>" if len(d.questions) == 1
                 else esc(question["text"]))
    lines.append("<i>Tick any, then Next</i>" if multi else "<i>Pick one</i>")
    if d.others[q]:
        lines.append(f"Other: “{esc(d.others[q])}”")
    options = []
    for i, label in enumerate(question["options"]):
        text = ui.short(label, LABEL_CHARS)
        if multi:
            options.append(ui.button(f"{TICKED if i in d.picks[q] else UNTICKED} {text}",
                                     _data(d, f"t{q}.{i}")))
        else:
            options.append(ui.button(text, _data(d, f"p{q}.{i}")))
    rows = [[button] for button in options]
    last = [ui.button("Other...", _data(d, f"o{q}"))]
    if q > 0:
        last.insert(0, ui.button("‹ Back", _data(d, f"b{q}")))
    rows.append(last)
    if multi:
        nxt = "Review ›" if q == len(d.questions) - 1 else "Next ›"
        rows.append([ui.button(nxt, _data(d, f"n{q}"), style="primary")])
    return "\n".join(lines), ui.keyboard(rows)


def _review_screen(d: Draft) -> tuple[str, dict]:
    text = "\n".join([f"<b>{REVIEW}</b>", *_summary(d)])
    last = len(d.questions)
    return text, ui.keyboard([
        [ui.button("Submit", _data(d, "s"), style="success")],
        [ui.button("‹ Back", _data(d, f"b{last}")), ui.button("Start over", _data(d, "z"))],
    ])


def _screen(d: Draft) -> tuple[str, dict]:
    return _review_screen(d) if d.step >= len(d.questions) else _question_screen(d)


def _read(ctx, session_id: int) -> dict:
    return ctx.core.call("GET", f"/api/sessions/{session_id}")


def _open_form(read: dict, marker_id: int) -> list[dict] | None:
    """The questions of the session's open dialog when it is still `marker_id`'s form."""
    session = read.get("session") or {}
    questions = (read.get("answer") or {}).get("questions")
    if session.get("state") != "needs_input" or not questions:
        return None
    if [m.get("id") for m in session.get("markers") or []] != [marker_id]:
        return None
    return questions


def _closed(ctx, callback: dict, key: tuple[int, int], text: str) -> None:
    _drafts.pop(key, None)
    ctx.tg.answer_callback(callback["id"], text)
    answer_buttons._tg_safe(ctx.tg.edit_reply_markup, ctx.chat_id,
                            callback["message"]["message_id"], None)


def _start(ctx, callback: dict, key, session_id: int, marker_id: int,
           toast: str | None = None) -> None:
    """Read the dialog from core and show its first question."""
    try:
        read = _read(ctx, session_id)
    except CoreRefused as err:
        if err.status == 404:
            _closed(ctx, callback, key, answer_buttons.NOT_OPEN)
        else:
            ctx.tg.answer_callback(callback["id"], answer_buttons.refusal_text(err))
        return
    except CoreDown:
        ctx.tg.answer_callback(callback["id"], answer_buttons.CORE_DOWN)
        return
    questions = _open_form(read, marker_id)
    if questions is None:
        _closed(ctx, callback, key, answer_buttons.NOT_OPEN)
        return
    draft = Draft(session_id, marker_id, questions)
    _drafts[key] = draft
    ui.show(ctx, callback, *_screen(draft), toast=toast)


def handle(ctx, callback: dict) -> None:
    message = callback.get("message") or {}
    try:
        session_id, marker_id, op = parse(callback.get("data") or "")
    except ValueError:
        ctx.tg.answer_callback(callback["id"], answer_buttons.UNKNOWN)
        return
    key = (ctx.chat_id, message.get("message_id"))
    draft = _drafts.get(key)
    if op == "go" or op == "z" or draft is None:
        toast = STARTED_AGAIN if draft is None and op not in ("go", "z") else None
        _start(ctx, callback, key, session_id, marker_id, toast)
        return
    if (draft.session_id, draft.marker_id) != (session_id, marker_id):
        _start(ctx, callback, key, session_id, marker_id)
        return
    if op == "s":
        if draft.step < len(draft.questions):
            ui.show(ctx, callback, *_screen(draft), toast=OUT_OF_DATE)
            return
        _submit(ctx, callback, key, draft)
        return
    kind, q, i = op[0], int(op[1]), int(op[3]) if len(op) > 2 else None
    if q != draft.step:
        ui.show(ctx, callback, *_screen(draft), toast=OUT_OF_DATE)
        return
    toast = None
    if kind == "b":
        draft.step = max(0, q - 1)
    elif kind == "o":
        _ask_other(ctx, callback, draft, q)
        return
    elif i is not None and i >= len(draft.questions[q]["options"]):
        ctx.tg.answer_callback(callback["id"], answer_buttons.UNKNOWN)
        return
    elif kind == "p":
        draft.picks[q], draft.others[q] = {i}, None
        draft.step += 1
    elif kind == "t":
        draft.picks[q] ^= {i}
    elif kind == "n":
        if _answered(draft, q):
            draft.step += 1
        else:
            toast = TICK_ONE
    ui.show(ctx, callback, *_screen(draft), toast=toast)


def _ask_other(ctx, callback: dict, draft: Draft, q: int) -> None:
    """A force reply asking for the text, recorded in core like an answer button's Other..."""
    form_id = callback["message"]["message_id"]
    prompt = ctx.tg.send_message(ctx.chat_id, answer_buttons.TYPE_YOUR_ANSWER, force_reply=True,
                                 reply_to=form_id)
    try:
        ctx.core.call("POST", "/api/telegram/prompts", {
            "chat_id": ctx.chat_id, "telegram_message_id": prompt["message_id"],
            "session_id": draft.session_id, "marker_id": draft.marker_id})
    except (CoreDown, CoreRefused):
        answer_buttons._tg_safe(ctx.tg.edit_message, ctx.chat_id, prompt["message_id"],
                                answer_buttons.PROMPT_NOT_RECORDED)
        ctx.tg.answer_callback(callback["id"], answer_buttons.CORE_DOWN)
        return
    _prompts[(ctx.chat_id, prompt["message_id"])] = (ctx.chat_id, form_id, q)
    ctx.tg.answer_callback(callback["id"])


def handles_reply(ctx, message: dict, target: dict) -> bool:
    """Take the owner's text for a form's Other... prompt; False when the prompt is no form's.
    A prompt whose form was lost in a restart is answered so, never typed as a single answer."""
    prompt_id = (message.get("reply_to_message") or {}).get("message_id")
    entry = _prompts.get((ctx.chat_id, prompt_id))

    def answer(text: str) -> None:
        ctx.tg.send_message(ctx.chat_id, text, reply_to=message["message_id"])

    if entry is None:
        try:
            read = _read(ctx, target["session_id"])
        except (CoreDown, CoreRefused):
            return False
        if _open_form(read, target["other_prompt"]["marker_id"]) is None:
            return False
        answer(LOST_ANSWER)
        return True
    _, form_id, q = entry
    draft = _drafts.get((ctx.chat_id, form_id))
    if draft is None:
        answer(LOST_ANSWER)
        return True
    text = (message.get("text") or "").strip()
    if not text or "\n" in text or len(text) > OTHER_MAX_CHARS:
        answer(ONE_LINE)
        return True
    del _prompts[(ctx.chat_id, prompt_id)]
    draft.others[q] = text
    if not draft.questions[q]["multi"]:
        draft.picks[q] = set()
        if draft.step == q:
            draft.step += 1
    ui.put(ctx, form_id, *_screen(draft))
    return True


def _submit(ctx, callback: dict, key, draft: Draft) -> None:
    """Send the whole answer: consume in core, hand it to the agent, end the message with the
    answers; a send that did not land reopens the dialog and keeps the review for a retry."""
    form_id = callback["message"]["message_id"]
    try:
        read = _read(ctx, draft.session_id)
    except CoreRefused as err:
        if err.status == 404:
            _closed(ctx, callback, key, answer_buttons.NOT_OPEN)
        else:
            ctx.tg.answer_callback(callback["id"], answer_buttons.refusal_text(err))
        return
    except CoreDown:
        ctx.tg.answer_callback(callback["id"], answer_buttons.CORE_DOWN)
        return
    if _open_form(read, draft.marker_id) is None:
        _closed(ctx, callback, key, answer_buttons.NOT_OPEN)
        return
    session = read["session"]
    generation = session["generation"]
    body = {"marker_id": draft.marker_id, "generation": generation,
            "answers": [{"picks": sorted(p), "other": o}
                        for p, o in zip(draft.picks, draft.others, strict=True)]}
    try:
        answer = answer_buttons._consume(ctx, draft.session_id, body)
    except CoreDown:
        answer_buttons._reopen(ctx, draft.session_id, draft.marker_id, generation)
        ctx.tg.answer_callback(callback["id"], answer_buttons.CORE_DOWN)
        return
    except CoreRefused as err:  # core's own reason: nothing was consumed, the review stays
        ctx.tg.answer_callback(callback["id"], answer_buttons.refusal_text(err))
        return
    if answer is None:
        _closed(ctx, callback, key, answer_buttons.NOT_OPEN)
        return

    # Consumed: as with an answer button, no Telegram failure may skip the send or the reopen.
    answer_buttons._tg_safe(ctx.tg.answer_callback, callback["id"])
    answer_buttons._tg_safe(ctx.tg.edit_reply_markup, ctx.chat_id, form_id, None)
    result = answer_buttons.send_answer(ctx, draft.session_id, answer)
    if result == "sent":
        _drafts.pop(key, None)
        text = "\n".join([*_summary(draft), "", answer_buttons.answered_line(ANSWERED)])
        answer_buttons._tg_safe(ui.put, ctx, form_id, text)
        return
    reopened = answer_buttons._reopen(ctx, draft.session_id, draft.marker_id, generation)
    note = answer_buttons._not_sent(result, draft.session_id, answer_buttons._machine(session),
                                    session.get("agent"))
    text, markup = _review_screen(draft)
    keep = reopened and result in answer_buttons._RETRYABLE
    if not keep:
        _drafts.pop(key, None)
    answer_buttons._tg_safe(ui.put, ctx, form_id, f"{text}\n\n{note}",
                            markup if keep else None)
