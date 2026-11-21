"""prompts.py - force-reply prompts: Type, Resume with a message, Update agent tag, New.

A prompt is a bot message with a force-reply markup, sent as a reply to whatever asked for
it. Its first line is its whole state - no core record, no memory - so a reply to it is
routed by reading that line back. Only the bot's own message is a prompt: the owner's text
that happens to read "cs-42 · type a message" is not.
"""

import re
from collections import namedtuple

from . import nav
from .tgapi import esc

PURPOSES = ("type", "resume", "tag", "new")
Prompt = namedtuple("Prompt", "purpose target")

NEW_LINE = "New session · send the prompt"

_LINES = {
    "type": re.compile(r"cs-(\d{1,10}) · type a message", re.ASCII),
    "resume": re.compile(r"cs-(\d{1,10}) · resume with a message", re.ASCII),
    # Greedy: a machine name that itself reads "(m3)" still yields the last id.
    "tag": re.compile(r".+ \(m(\d{1,10})\) · update agent to tag"),
    "new": re.compile(re.escape(NEW_LINE)),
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
    raise ValueError(f"unknown prompt purpose: {purpose}")


def send(ctx, purpose: str, target=None, reply_to=None, machine_name=None) -> int:
    """Send the prompt for `purpose` (`target` = session id, machine id, or None for new);
    the prompt's message id."""
    text, placeholder = _first_line(purpose, target, machine_name)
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


def route_reply(ctx, message: dict, prompt: Prompt) -> None:
    """The owner's reply to a prompt (T2 builds the routing)."""
    ctx.tg.send_message(ctx.chat_id, "Not built yet", reply_to=message["message_id"])


def handle(ctx, callback: dict, route) -> None:
    """`rr:<s>` - Resume with this message (T2 builds it)."""
    ctx.tg.answer_callback(callback["id"], "Not built yet")
