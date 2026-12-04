"""prompts.py - force-reply prompts: Type, Resume with a message, Update agent tag, New, a
schedule's Edit time.

A prompt's first line is its whole state, so a reply is routed by reading that line back; only
the bot's own message counts as a prompt. `rr:<s>` resumes an ended session with the text the
message replies to. A session with no stored model (external, `wm run`) is not resumed from a
prompt: the owner is pointed to its card.
"""

import re
from collections import namedtuple

from . import actions, nav, newsession, replies, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

PURPOSES = ("type", "resume", "tag", "new", "time")
Prompt = namedtuple("Prompt", "purpose target")

NEW_LINE = "New session · send the prompt"

_LINES = {
    "type": re.compile(r"cs-(\d{1,10}) · type a message", re.ASCII),
    "resume": re.compile(r"cs-(\d{1,10}) · resume with a message", re.ASCII),
    # Greedy: a machine name that itself reads "(m3)" still yields the last id.
    "tag": re.compile(r".+ \(m(\d{1,10})\) · update agent to tag"),
    "new": re.compile(re.escape(NEW_LINE)),
    "time": re.compile(r"Schedule t(\d{1,10}) · new time", re.ASCII),
}


def _first_line(purpose: str, target, machine_name) -> tuple[str, str]:
    """The prompt's text (HTML) and its input placeholder."""
    if purpose == "type":
        return f"cs-{target} · type a message", f"Message for cs-{target}"
    if purpose == "resume":
        return f"cs-{target} · resume with a message", "First message after resume"
    if purpose == "tag":
        name = " ".join(str(machine_name or "Machine").split())  # one line, whatever the name
        return f"{esc(name)} (m{target}) · update agent to tag", "v0.2.1"
    if purpose == "new":
        return NEW_LINE, "What should Claude do?"
    if purpose == "time":
        return f"Schedule t{target} · new time", "09:30"
    raise ValueError(f"unknown prompt purpose: {purpose}")


def send(ctx, purpose: str, target=None, reply_to=None, machine_name=None,
         detail: str | None = None) -> int:
    """Send the prompt for `purpose` (`target` = session, machine or schedule id, or None for
    new), with `detail` (HTML) on the lines below the first; the prompt's message id."""
    text, placeholder = _first_line(purpose, target, machine_name)
    if detail:
        text += "\n" + detail
    sent = ctx.tg.send_message(ctx.chat_id, text, reply_to=reply_to, force_reply=True,
                               force_reply_placeholder=placeholder)
    return sent["message_id"]


def parse(ctx, replied: dict) -> Prompt | None:
    """The prompt `replied` is, or None: only the bot's own message whose first line is one
    of the prompt lines exactly."""
    if not ctx.bot_id or (replied.get("from") or {}).get("id") != ctx.bot_id:
        return None
    line = (replied.get("text") or "").split("\n", 1)[0]
    for purpose, pattern in _LINES.items():
        match = pattern.fullmatch(line)
        if match is None:
            continue
        if purpose == "new":
            return Prompt(purpose, None)
        target = int(match[1])
        return Prompt(purpose, target) if 1 <= target <= nav.ID_MAX else None
    return None


# What a resume needs and a session without its own stored settings lacks.
_RESUME_SETTINGS = ("model", "effort", "permission_mode")
TOO_OLD = "This message is too old - send the text again"
ALREADY_SENT = "Already sent"
NOT_A_TAG = "Not a tag - send one like v0.2.1"
NOT_A_TIME = "Not a time - send one like 09:30"
_HHMM = re.compile(r"([01]?\d|2[0-3])[:.]([0-5]\d)", re.ASCII)
# core's own rule for an update tag (watchdog.TAG_RE)
_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+", re.ASCII)


def _session(ctx, s: int, not_done: str) -> tuple[dict | None, str]:
    """The session row of `s`, or None and what the owner reads instead (plain)."""
    try:
        return ctx.core.call("GET", f"/api/sessions/{s}").get("session") or {}, ""
    except CoreDown:
        return None, f"{ui.CORE_DOWN} - {not_done}"
    except CoreRefused as err:
        if err.status == 404:
            return None, f"cs-{s} not found - {not_done}"
        if err.status >= 500:
            return None, f"{ui.CORE_DOWN} - {not_done}"
        return None, ui.short(err.detail, ui.TOAST_CHARS)


def _needs_a_model(session: dict) -> bool:
    """An ended row with no settings of its own; a live one is refused by core as running."""
    return session.get("state") == "ended" and not all(
        session.get(key) for key in _RESUME_SETTINGS)


def _details(s: int) -> dict:
    return ui.keyboard([[ui.button("Details", nav.send_card(s))]])


def _model_first(s: int) -> tuple[str, dict]:
    """For a row with no model of its own: the card's Resume asks for one."""
    return (f"cs-{s} needs a model first - press Resume on its card",
            ui.keyboard([[ui.button("Session card", nav.card(s, nav.back_home()))]]))


def _type(ctx, message: dict, s: int) -> None:
    session, why = _session(ctx, s, "not sent")
    if session is None:
        ctx.tg.send_message(ctx.chat_id, esc(why), reply_to=message["message_id"])
        return
    replies.type_into(ctx, message, {
        "session_id": s, "origin": session.get("origin"), "state": session.get("state"),
        "needs_input_kind": session.get("needs_input_kind")})


def _resume(ctx, message: dict, s: int) -> None:
    def answer(text: str, markup: dict | None = None) -> None:
        ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup,
                            reply_to=message["message_id"])

    session, why = _session(ctx, s, "not resumed")
    if ui.saves_default(message["text"]):
        answer(replies.USE_MODEL_CHIP)
    elif session is None:
        answer(esc(why))
    elif _needs_a_model(session):
        answer(*_model_first(s))
    else:
        ok, text = actions.resume(ctx, s, message["text"])
        answer(f"Resume sent - cs-{s}" if ok else esc(text))


def _tag(ctx, message: dict, mid: int, line: str) -> None:
    tag = message["text"].strip()
    if not _TAG.fullmatch(tag):
        ctx.tg.send_message(ctx.chat_id, NOT_A_TAG, reply_to=message["message_id"])
        return
    machine = line.rsplit(f" (m{mid}) · update agent to tag", 1)[0]
    ok, text = actions.watchdog(ctx, mid, "update", machine, tag)
    reply = f"Update to {esc(tag)} sent to {esc(machine)}" if ok else esc(text)
    ctx.tg.send_message(ctx.chat_id, reply, reply_to=message["message_id"])


def _time(ctx, message: dict, t: int) -> None:
    """A schedule's new time of day: its rule as core has it now, with only `time` changed."""
    def answer(text: str, markup: dict | None = None) -> None:
        ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup,
                            reply_to=message["message_id"])

    match = _HHMM.fullmatch(message["text"].strip())
    if match is None:
        answer(NOT_A_TIME)
        return
    time = f"{int(match[1]):02d}:{match[2]}"
    path = f"/api/schedules/{t}"
    try:
        view = ctx.core.call("GET", path)["schedule"]
        name = f"<b>{esc(ui.short(view.get('name'), 60))}</b>"
        rule = view.get("recurrence") or {}
        if "time" not in rule:
            answer(f"{name} runs {esc((view.get('describe') or '').lower())} and has no time "
                   "of day - change it in the panel")
            return
        view = ctx.core.call("PATCH", path, {"recurrence": {**rule, "time": time}})["schedule"]
    except CoreDown:
        answer(f"{ui.CORE_DOWN} - not changed")
        return
    except CoreRefused as err:
        answer("Schedule not found - not changed" if err.status == 404
               else esc(ui.short(err.detail, ui.TOAST_CHARS)))
        return
    answer(f"Time set - {name}: {esc(view.get('describe') or '')}",
           ui.keyboard([[ui.button("Schedule card", nav.schedule(t, 0))]]))


def route_reply(ctx, message: dict, prompt: Prompt) -> None:
    """The owner's reply to a prompt (`message["text"]` is set; core never saw the prompt)."""
    if prompt.purpose == "type":
        _type(ctx, message, prompt.target)
    elif prompt.purpose == "resume":
        _resume(ctx, message, prompt.target)
    elif prompt.purpose == "tag":
        line = (message["reply_to_message"].get("text") or "").split("\n", 1)[0]
        _tag(ctx, message, prompt.target, line)
    elif prompt.purpose == "time":
        _time(ctx, message, prompt.target)
    else:
        newsession.handle_draft(ctx, message)


def handle(ctx, callback: dict, route) -> None:
    """`rr:<s>` - Resume with this message: the owner's text the pressed message replies to."""
    s = route.args["s"]
    pressed = callback["message"]
    text = (pressed.get("reply_to_message") or {}).get("text")
    if not text:
        ctx.tg.answer_callback(callback["id"], TOO_OLD)
        return
    if not ui.once("rr", ctx.chat_id, pressed["message_id"]):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    if ui.saves_default(text):
        ctx.tg.answer_callback(callback["id"], replies.USE_MODEL_CHIP)
        return
    session, why = _session(ctx, s, "not resumed")
    if session is None:
        ok = False
    elif _needs_a_model(session):
        ui.show(ctx, callback, *_model_first(s))
        return
    else:
        ok, why = actions.resume(ctx, s, text)
    if ok:
        ui.show(ctx, callback, f"Resume sent - cs-{s}", _details(s))
    else:  # the guard is spent: the card's own Resume buttons are the way to try again
        ui.show(ctx, callback, f"cs-{s} has ended - not resumed", _details(s), toast=why)
