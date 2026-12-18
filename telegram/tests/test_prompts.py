"""Force-reply prompts: their exact first lines, placeholders and the parser; where a reply
to each one goes; and Resume with this message under a reply to an ended session."""

import pytest
import worlds
from fake_panel import FakePanel

from wm_telegram import bot, newsession, prompts, replies
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.panel_input import PanelInput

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
    ("new", None, None, "New session · send the prompt", "What should the agent do?"),
    ("time", 5, None, "Schedule t5 · new time", "09:30"),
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
    ("Schedule t5 · new time\nNow: Daily - Every day at 09:00", prompts.Prompt("time", 5)),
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


# --- the replies to a prompt, and Resume with this message ---

TOKEN = "telegram-token-for-tests"


@pytest.fixture
def panel():
    fake = FakePanel().start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def live(fake_core, panel, tg):
    return BotContext(core=Core(fake_core.url, TOKEN, timeout=2), tg=tg, chat_id=OWNER,
                      panel=PanelInput(panel.url, TOKEN, timeout=2),
                      panel_url="https://panel.example", bot_id=BOT)


MACHINES = [worlds.machine(1, "Mac Studio")]


def world(fake_core, *sessions, posts=None):
    """Serve `sessions` on machine 1; `posts` maps a POST path to its (status, body)."""
    posts = {} if posts is None else posts

    def extra(method, path, body):
        return posts.get(path, (200, {})) if method == "POST" else None

    worlds.serve(fake_core, MACHINES, list(sessions), extra=extra)


def prompt_reply(line, text="go on"):
    """The owner's message 7, a reply to the bot's prompt 555 whose first line is `line`."""
    return {"message_id": 7, "chat": {"id": OWNER}, "from": {"id": OWNER}, "text": text,
            "reply_to_message": {"message_id": 555, "chat": {"id": OWNER},
                                 "from": {"id": BOT, "is_bot": True}, "text": line,
                                 "reply_markup": {"force_reply": True}}}


def press(data, owners_text="carry on"):
    """A press on message 300, the offer the bot sent as a reply to the owner's message 7."""
    offer = {"message_id": 300, "chat": {"id": OWNER}, "text": "cs-42 has ended."}
    if owners_text is not None:
        offer["reply_to_message"] = {"message_id": 7, "chat": {"id": OWNER},
                                     "from": {"id": OWNER}, "text": owners_text}
    return {"update_id": 3, "callback_query": {"id": "cb1", "data": data,
                                               "from": {"id": OWNER}, "message": offer}}


def posts(fake_core):
    return [(path, body) for method, path, body in fake_core.calls if method == "POST"]


def replies_of(tg):
    return [(kw["text"], kw["reply_markup"], kw["reply_to"]) for kw in tg.sent()]


DETAILS = {"inline_keyboard": [[{"text": "Details", "callback_data": "sc:42"}]]}


def test_a_reply_to_a_type_prompt_is_typed_like_a_notice_reply(live, fake_core, panel, tg):
    world(fake_core, worlds.session(42, 1, state="idle"),
          worlds.session(43, 1, state="ended"),
          worlds.session(44, 1, state="running", origin="external"))
    replies.handle_reply(live, prompt_reply("cs-42 · type a message", "go on"))
    replies.handle_reply(live, prompt_reply("cs-43 · type a message"))
    replies.handle_reply(live, prompt_reply("cs-44 · type a message"))
    replies.handle_reply(live, prompt_reply("cs-45 · type a message"))
    assert panel.calls == [("POST", "/internal/sessions/42/prompt", {"text": "go on"})]
    assert replies_of(tg) == [
        ("Sent to cs-42", None, 7),
        ("cs-43 has ended.", replies.ended_offer(43)[1], 7),
        ("Read-only session - started outside the platform", None, 7),
        ("cs-45 not found - not sent", None, 7)]
    # the prompt itself is never looked up: only the session is read
    assert not any("/api/telegram/messages" in path for _, path, _ in fake_core.calls)

    fake_core.stop()
    replies.handle_reply(live, prompt_reply("cs-42 · type a message"))
    assert tg.sent()[-1]["text"] == "Mooring's server is unreachable - not sent"
    assert len(panel.calls) == 1


@pytest.mark.parametrize("kind", sorted(replies.DIALOG_KINDS | replies.TERMINAL_KINDS))
def test_a_type_prompt_for_a_dialog_or_terminal_kind_is_refused_like_a_notice_reply(
        live, fake_core, panel, tg, kind):
    world(fake_core, worlds.session(42, 1, state="needs_input", kind=kind))
    replies.handle_reply(live, prompt_reply("cs-42 · type a message"))
    # a prompt carries no answer buttons, so a dialog is answered in the panel
    expected = (replies.ANSWER_IN_PANEL if kind in replies.DIALOG_KINDS
                else replies.NOT_STARTED)
    assert replies_of(tg) == [(expected, None, 7)]
    assert panel.calls == []


def test_a_reply_to_a_resume_prompt_resumes_with_the_text(live, fake_core, panel, tg):
    world(fake_core, worlds.session(42, 1, state="ended"))
    replies.handle_reply(live, prompt_reply("cs-42 · resume with a message", "a\nb; $(x)"))
    assert posts(fake_core) == [("/api/sessions/42/resume", {"message": "a\nb; $(x)"})]
    assert replies_of(tg) == [("Resume sent - cs-42", None, 7)]
    assert panel.calls == []


def test_a_resume_core_refuses_is_said(live, fake_core, tg):
    world(fake_core, worlds.session(42, 1, state="ended"),
          posts={"/api/sessions/42/resume": (409, {"detail": "The session is <still> running"})})
    replies.handle_reply(live, prompt_reply("cs-42 · resume with a message"))
    replies.handle_reply(live, prompt_reply("cs-9 · resume with a message"))
    assert replies_of(tg) == [("The session is &lt;still&gt; running", None, 7),
                              ("cs-9 not found - not resumed", None, 7)]
    assert len(posts(fake_core)) == 1

    fake_core.stop()
    replies.handle_reply(live, prompt_reply("cs-42 · resume with a message"))
    assert tg.sent()[-1]["text"] == "Mooring's server is unreachable - not resumed"


def test_a_reply_to_a_tag_prompt_posts_update_with_the_tag(live, fake_core, tg):
    world(fake_core)
    replies.handle_reply(live, prompt_reply("Mac<Studio> (m3) · update agent to tag",
                                            " v0.2.1\n"))
    assert posts(fake_core) == [("/api/machines/3/watchdog/commands",
                                 {"command": "update", "tag": "v0.2.1"})]
    assert replies_of(tg) == [("Update to v0.2.1 sent to Mac&lt;Studio&gt;", None, 7)]


def test_a_refused_tag_says_cores_reason(live, fake_core, tg):
    world(fake_core, posts={"/api/machines/3/watchdog/commands": (
        409, {"detail": "Mac Studio has no <watchdog>"})})
    replies.handle_reply(live, prompt_reply("Mac Studio (m3) · update agent to tag", "v0.2.1"))
    assert posts(fake_core) == [("/api/machines/3/watchdog/commands",
                                 {"command": "update", "tag": "v0.2.1"})]
    assert replies_of(tg) == [("Mac Studio has no &lt;watchdog&gt;", None, 7)]

    fake_core.stop()
    replies.handle_reply(live, prompt_reply("Mac Studio (m3) · update agent to tag", "v0.2.1"))
    assert tg.sent()[-1]["text"] == "Mooring's server is unreachable - not sent"


@pytest.mark.parametrize("text", ["latest", "0.2.1", "v0.2", "v0.2.1-rc1", "v0.2.1 v0.2.2",
                                  "v٠.2.1"])
def test_a_reply_that_is_not_a_tag_is_refused_without_a_post(live, fake_core, tg, text):
    # core's own rule (vX.Y.Z): nothing is posted for anything else
    replies.handle_reply(live, prompt_reply("Mac Studio (m3) · update agent to tag", text))
    assert fake_core.calls == []
    assert replies_of(tg) == [(prompts.NOT_A_TAG, None, 7)]


def test_a_reply_to_the_new_prompt_is_a_draft(live, fake_core, tg, monkeypatch):
    drafts = []
    monkeypatch.setattr(newsession, "handle_draft",
                        lambda ctx, message: drafts.append(message["text"]))
    replies.handle_reply(live, prompt_reply("New session · send the prompt", "fix the login"))
    assert drafts == ["fix the login"]
    assert fake_core.calls == [] and tg.calls == []


def test_resume_with_this_message_resumes_once(live, fake_core, tg):
    world(fake_core, worlds.session(42, 1, state="ended"))
    bot.handle_update(live, press("rr:42"))
    bot.handle_update(live, press("rr:42"))  # a double tap
    assert posts(fake_core) == [("/api/sessions/42/resume", {"message": "carry on"})]
    assert tg.calls == [
        ("edit_message", {"chat_id": OWNER, "message_id": 300, "text": "Resume sent - cs-42",
                          "reply_markup": DETAILS}),
        ("answer_callback", {"callback_id": "cb1", "text": None}),
        ("answer_callback", {"callback_id": "cb1", "text": "Already sent"})]


def test_resume_with_this_message_says_cores_refusal(live, fake_core, tg):
    world(fake_core, worlds.session(42, 1, state="ended"),
          posts={"/api/sessions/42/resume": (409, {"detail": "The session is still running"})})
    bot.handle_update(live, press("rr:42"))
    assert tg.calls == [
        ("edit_message", {"chat_id": OWNER, "message_id": 300,
                          "text": "cs-42 has ended - not resumed", "reply_markup": DETAILS}),
        ("answer_callback", {"callback_id": "cb1", "text": "The session is still running"})]

    fake_core.stop()
    another = press("rr:42")
    another["callback_query"]["message"]["message_id"] = 301  # an offer not pressed before
    bot.handle_update(live, another)
    assert tg.calls[-1] == ("answer_callback", {
        "callback_id": "cb1", "text": "Mooring's server is unreachable - not resumed"})


def test_resume_with_this_message_without_the_text_says_too_old(live, fake_core, tg):
    bot.handle_update(live, press("rr:42", owners_text=None))
    bot.handle_update(live, press("rr:42", owners_text=""))
    assert fake_core.calls == []
    assert tg.calls == [("answer_callback", {"callback_id": "cb1", "text": prompts.TOO_OLD})] * 2


def test_a_resume_of_a_row_without_its_own_settings_takes_the_machines_default(
        live, fake_core, tg):
    # an external row stores no model, effort or mode: core refuses a bare resume, so the
    # Mac's default model goes with it
    world(fake_core, worlds.session(42, 1, state="ended", origin="external", model=None,
                                    effort=None, permission_mode=None))
    replies.handle_reply(live, prompt_reply("cs-42 · resume with a message"))
    bot.handle_update(live, press("rr:42"))
    settings = {"model": "opus", "effort": "high", "permission_mode": "auto"}
    assert posts(fake_core) == [("/api/sessions/42/resume", {"message": "go on", **settings}),
                                ("/api/sessions/42/resume", {"message": "carry on", **settings})]
    assert [kw["text"] for name, kw in tg.calls if name == "send_message"] == [
        "Resume sent - cs-42"]


def test_a_resume_of_a_row_without_settings_on_a_silent_machine_says_why(live, fake_core, tg):
    worlds.serve(fake_core, [worlds.machine(1, "Mac Studio", agents=None)],
                 [worlds.session(42, 1, state="ended", origin="external", model=None,
                                 effort=None, permission_mode=None)])
    replies.handle_reply(live, prompt_reply("cs-42 · resume with a message"))
    assert posts(fake_core) == []
    assert [kw["text"] for name, kw in tg.calls if name == "send_message"] == [
        "Mac Studio has not reported its models - not resumed"]


def test_a_live_row_without_settings_is_posted_and_cores_reason_said(live, fake_core, tg):
    # core refuses a running session's resume before it looks at the settings
    world(fake_core, worlds.session(42, 1, state="running", origin="external", model=None,
                                    effort=None, permission_mode=None),
          posts={"/api/sessions/42/resume": (409, {"detail": "The session is still running"})})
    replies.handle_reply(live, prompt_reply("cs-42 · resume with a message"))
    assert posts(fake_core) == [("/api/sessions/42/resume", {"message": "go on"})]
    assert replies_of(tg) == [("The session is still running", None, 7)]


def test_a_resume_with_model_or_effort_is_refused_without_a_post(live, fake_core, tg):
    world(fake_core, worlds.session(42, 1, state="ended"))
    replies.handle_reply(live, prompt_reply("cs-42 · resume with a message", "/model haiku"))
    bot.handle_update(live, press("rr:42", owners_text=" /EFFORT low"))
    assert posts(fake_core) == []
    assert tg.calls[0][1]["text"] == replies.USE_MODEL_CHIP
    assert tg.calls[1] == ("answer_callback", {"callback_id": "cb1",
                                               "text": replies.USE_MODEL_CHIP})


def test_a_new_session_draft_with_model_or_effort_is_refused(live, fake_core, tg):
    replies.handle_reply(live, prompt_reply("New session · send the prompt", "/model opus"))
    assert fake_core.calls == []
    assert replies_of(tg) == [(replies.USE_MODEL_CHIP, None, 7)]
