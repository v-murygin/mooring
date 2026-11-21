"""Force-reply prompts: their exact first lines, placeholders and the parser."""

import pytest

from wm_telegram import prompts
from wm_telegram.bot import BotContext

OWNER = 42
BOT = 7000001


@pytest.fixture
def ctx(tg):
    return BotContext(core=None, tg=tg, chat_id=OWNER, panel=None,
                      panel_url="https://panel.example", bot_id=BOT)


CASES = [
    ("type", 42, None, "cs-42 · type a message", "Message for cs-42"),
    ("resume", 42, None, "cs-42 · resume with a message", "First message after resume"),
    ("tag", 3, "Mac Studio", "Mac Studio (m3) · update agent to tag", "v0.2.1"),
    ("new", None, None, "New session · send the prompt", "What should Claude do?"),
]


@pytest.mark.parametrize("purpose, target, name, line, placeholder", CASES)
def test_each_prompt_has_its_exact_first_line_and_placeholder(ctx, tg, purpose, target, name,
                                                              line, placeholder):
    message_id = prompts.send(ctx, purpose, target, reply_to=9, machine_name=name)
    assert message_id == 100
    assert tg.calls == [("send_message", {
        "chat_id": OWNER, "text": line, "reply_markup": None, "parse_mode": "HTML",
        "silent": False, "reply_to": 9, "force_reply": True, "link_preview": True,
        "force_reply_placeholder": placeholder})]
    assert purpose in prompts.PURPOSES


def test_a_hostile_machine_name_is_escaped_and_kept_on_one_line(ctx, tg):
    prompts.send(ctx, "tag", 2, machine_name="Mac<Book>\n& co")
    assert tg.sent()[0]["text"] == "Mac&lt;Book&gt; &amp; co (m2) · update agent to tag"
    with pytest.raises(ValueError):
        prompts.send(ctx, "other", 1)


def bot_message(text, sender=BOT):
    return {"message_id": 100, "from": {"id": sender, "is_bot": True}, "text": text}


@pytest.mark.parametrize("text, expected", [
    ("cs-42 · type a message", prompts.Prompt("type", 42)),
    ("cs-2147483647 · resume with a message", prompts.Prompt("resume", 2147483647)),
    # Telegram hands the text back unescaped
    ("Mac<Book> (m3) · update agent to tag", prompts.Prompt("tag", 3)),
    ("odd (m9) name (m3) · update agent to tag", prompts.Prompt("tag", 3)),
    ("New session · send the prompt", prompts.Prompt("new", None)),
    ("cs-5 · type a message\nsomething added below", prompts.Prompt("type", 5)),
])
def test_parse_reads_a_bot_prompt(ctx, text, expected):
    assert prompts.parse(ctx, bot_message(text)) == expected


@pytest.mark.parametrize("text", [
    "cs-42 · type a message", "New session · send the prompt",
    "Mac Studio (m3) · update agent to tag"])
def test_parse_ignores_the_owners_own_message_with_prompt_text(ctx, text):
    owners = {"message_id": 5, "from": {"id": OWNER, "is_bot": False}, "text": text}
    assert prompts.parse(ctx, owners) is None
    assert prompts.parse(ctx, {"message_id": 5, "text": text}) is None  # no sender at all


@pytest.mark.parametrize("text", [
    "Sent to cs-42", "Type your answer", "cs-42 · type a message please",
    "cs-42 - type a message", "cs-0 · type a message", "cs-2147483648 · resume with a message",
    "cs-٤٢ · type a message", " (m3) · update agent to tag", "", None])
def test_parse_ignores_other_bot_messages(ctx, text):
    assert prompts.parse(ctx, bot_message(text)) is None
    # a prompt line from another bot is not ours
    assert prompts.parse(ctx, bot_message("cs-42 · type a message", sender=BOT + 1)) is None


def test_without_a_bot_id_nothing_is_a_prompt(tg):
    blind = BotContext(core=None, tg=tg, chat_id=OWNER, panel=None, panel_url="")
    assert prompts.parse(blind, {"from": {"id": 0}, "text": "cs-42 · type a message"}) is None
