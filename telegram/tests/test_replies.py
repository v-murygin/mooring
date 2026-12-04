"""Replies to session messages: the routing order, "Sent" only after the panel's ack,
and the panel input client's mapping of every answer."""

import re
from pathlib import Path

import pytest
from fake_core import FakeCore
from fake_panel import FakePanel

from wm_telegram import answer_buttons, bot, newsession, replies
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.panel_input import PanelInput
from wm_telegram.replies import BUILTIN_COMMANDS, DIALOG_KINDS, handle_reply, outcome_text

OWNER = 42
TOKEN = "telegram-token-for-tests"


class ScriptedCore(FakeCore):
    """FakeCore with the two reads a reply makes."""

    def lookup(self, telegram_message_id, *, session_id, origin="platform", state="running",
               needs_input_kind=None, open_markers=0, other_prompt=None):
        self.reply("GET", f"/api/telegram/messages/{OWNER}/{telegram_message_id}", 200, {
            "session_id": session_id, "origin": origin, "state": state,
            "needs_input_kind": needs_input_kind, "open_markers": open_markers,
            "other_prompt": other_prompt})

    def session(self, session_id, machine_name):
        self.reply("GET", f"/api/sessions/{session_id}", 200, {
            "session": {"id": session_id, "machine_name": machine_name},
            "events": [], "answer": None})


@pytest.fixture
def core():
    fake = ScriptedCore().start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def panel():
    fake = FakePanel().start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def ctx(core, panel, tg):
    return BotContext(core=Core(core.url, TOKEN, timeout=2), tg=tg, chat_id=OWNER,
                      panel=PanelInput(panel.url, TOKEN, timeout=2),
                      panel_url="https://panel.example")


@pytest.fixture
def seen(monkeypatch):
    """The two hand-offs to other modules, recorded instead of run."""
    calls = []
    monkeypatch.setattr(newsession, "handle_draft",
                        lambda ctx, message: calls.append(("draft", message["message_id"])))
    monkeypatch.setattr(answer_buttons, "handle_other_reply",
                        lambda ctx, message, target: calls.append(("other", target)))
    return calls


def reply(to=555, text="go on", markup=None, message_id=7):
    original = {"message_id": to, "chat": {"id": OWNER}}
    if markup is not None:
        original["reply_markup"] = markup
    message = {"message_id": message_id, "chat": {"id": OWNER}, "reply_to_message": original}
    if text is not None:
        message["text"] = text
    return message


ANSWER_BUTTONS = {"inline_keyboard": [[{"text": "Allow", "callback_data": "ans:42:3:allow"}],
                                      [{"text": "Open", "url": "https://panel.example/s/42"}]]}
OPEN_ONLY = {"inline_keyboard": [[{"text": "Open", "url": "https://panel.example/s/42"}]]}


def answers(tg):
    return [kw["text"] for kw in tg.sent()]


def test_reply_goes_to_the_input_route_and_says_sent_only_after_ack(ctx, core, panel, tg):
    core.lookup(555, session_id=42, origin="platform", state="running")
    panel.script = [(200, {"sent": True})]
    handle_reply(ctx, reply(to=555, text="go on"))
    assert panel.calls == [("POST", "/internal/sessions/42/input", {"text": "go on"})]
    assert panel.headers[0]["Authorization"] == f"Bearer {TOKEN}"
    assert tg.sent()[-1]["text"] == "Sent to cs-42"
    assert tg.sent()[-1]["reply_to"] == 7

    # The keys landed, so core hears of it (remote.py). Next the panel answers 503, and the
    # machine name comes from the session, fetched only now.
    assert [(m, p) for m, p, _ in core.calls if p.startswith("/api/sessions/")] == [
        ("POST", "/api/sessions/42/typed")]
    core.session(42, "Mac Studio")
    panel.script = [(503, {"reason": "offline"})]
    handle_reply(ctx, reply(to=555, text="go on"))
    assert tg.sent()[-1]["text"] == "Mac Studio is offline - not sent"
    assert core.calls[-1][:2] == ("GET", "/api/sessions/42")

    # The panel itself is down: never "offline", never "Sent".
    panel.stop()
    handle_reply(ctx, reply(to=555, text="go on"))
    assert tg.sent()[-1]["text"] == "Tether's panel is unreachable - not sent"
    assert not any(text.startswith("Sent") for text in answers(tg)[1:])
    assert [p for _, p, _ in core.calls].count("/api/sessions/42/typed") == 1


def test_reply_while_the_panel_types_answers_panel_is_typing(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    panel.script = [(409, {"reason": "panel_typing"})]
    handle_reply(ctx, reply())
    assert answers(tg) == ["Panel is typing - not sent"]


def test_offline_without_a_session_read_says_the_machine(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    core.reply("GET", "/api/sessions/42", 404, {"detail": "not found"})
    panel.script = [(503, {"reason": "offline"})]
    handle_reply(ctx, reply())
    assert answers(tg) == ["The machine is offline - not sent"]


def test_a_machine_name_is_escaped(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    core.session(42, "<b>&Mac")
    panel.script = [(503, {"reason": "offline"})]
    handle_reply(ctx, reply())
    assert answers(tg) == ["&lt;b&gt;&amp;Mac is offline - not sent"]



def test_type_into_works_without_reply_to_message(ctx, core, panel, tg):
    """Text typed in a topic replies to nothing: a dialog with no message above it is
    answered in the panel, and nothing is typed."""
    typed = {"message_id": 7, "chat": {"id": OWNER}, "text": "go on"}
    replies.type_into(ctx, typed, {"session_id": 42, "origin": "platform",
                                   "state": "needs_input", "needs_input_kind": "permission"})
    assert answers(tg) == [replies.ANSWER_IN_PANEL]
    assert tg.sent()[0]["reply_to"] == 7
    assert panel.calls == []

@pytest.mark.parametrize("kind", sorted(DIALOG_KINDS))
def test_reply_during_a_dialog_answers_use_the_buttons_above(ctx, core, panel, tg, kind):
    core.lookup(555, session_id=42, state="needs_input", needs_input_kind=kind, open_markers=1)
    handle_reply(ctx, reply(markup=ANSWER_BUTTONS))
    handle_reply(ctx, reply(markup=OPEN_ONLY))
    handle_reply(ctx, reply())
    assert answers(tg) == ["Use the buttons above", "Answer in the panel", "Answer in the panel"]
    assert all(kw["reply_to"] == 7 for kw in tg.sent())
    assert panel.calls == []


def test_the_dialog_kinds_are_the_four_with_buttons():
    assert DIALOG_KINDS == frozenset({"permission", "question", "elicitation", "notify"})


def test_reply_for_external_and_ended_sessions(ctx, core, panel, tg):
    core.lookup(555, session_id=42, state="ended")
    core.lookup(556, session_id=43, origin="external", state="running")
    handle_reply(ctx, reply(to=555))
    handle_reply(ctx, reply(to=556))
    assert answers(tg) == ["cs-42 has ended.",
                           "Read-only session - started outside the platform"]
    assert tg.sent()[0]["reply_markup"] == {"inline_keyboard": [[
        {"text": "Resume with this message", "callback_data": "rr:42", "style": "primary"},
        {"text": "Details", "callback_data": "sc:42"}]]}
    assert tg.sent()[1]["reply_markup"] is None
    assert all(kw["reply_to"] == 7 for kw in tg.sent())
    assert panel.calls == []


BOT = 7000001


@pytest.mark.parametrize("line, purpose", [
    ("cs-42 · type a message", "type"), ("cs-42 · resume with a message", "resume"),
    ("Mac Studio (m3) · update agent to tag", "tag"), ("New session · send the prompt", "new")])
def test_a_prompt_is_never_looked_up_in_core(core, panel, tg, seen, monkeypatch, line, purpose):
    # core never recorded a prompt: looking it up would 404 and turn every reply into a draft
    routed = []
    monkeypatch.setattr("wm_telegram.prompts.route_reply",
                        lambda ctx, message, prompt: routed.append((message["message_id"],
                                                                     prompt)))
    ctx = BotContext(core=Core(core.url, TOKEN, timeout=2), tg=tg, chat_id=OWNER,
                     panel=PanelInput(panel.url, TOKEN, timeout=2),
                     panel_url="https://panel.example", bot_id=BOT)
    message = reply(to=555)
    message["reply_to_message"].update({"from": {"id": BOT, "is_bot": True}, "text": line})
    handle_reply(ctx, message)
    assert [(message_id, prompt.purpose) for message_id, prompt in routed] == [(7, purpose)]
    assert core.calls == [] and panel.calls == [] and tg.sent() == [] and seen == []


def test_a_non_reply_message_starts_a_draft(ctx, core, panel, tg, seen):
    bot.handle_update(ctx, {"update_id": 1, "message": {
        "message_id": 9, "chat": {"id": OWNER}, "from": {"id": OWNER},
        "text": "fix the login bug"}})
    core.reply("GET", f"/api/telegram/messages/{OWNER}/777", 404, {"detail": "not found"})
    handle_reply(ctx, reply(to=777, message_id=10))
    assert seen == [("draft", 9), ("draft", 10)]
    assert panel.calls == [] and tg.sent() == []


def test_core_down_is_said_and_nothing_is_typed(ctx, core, panel, tg, seen):
    core.stop()
    handle_reply(ctx, reply())
    assert answers(tg) == ["Tether's server is unreachable - not sent"]
    assert panel.calls == [] and seen == []


def test_a_reply_to_an_other_prompt_goes_to_handle_other_reply(ctx, core, panel, tg, seen):
    # Before the ended and dialog checks: the prompt answers its own question.
    core.lookup(555, session_id=42, state="ended", other_prompt={"marker_id": 3})
    core.lookup(556, session_id=42, state="needs_input", needs_input_kind="question",
                other_prompt={"marker_id": 4})
    handle_reply(ctx, reply(to=555))
    handle_reply(ctx, reply(to=556, markup=ANSWER_BUTTONS))
    assert [name for name, _ in seen] == ["other", "other"]
    assert seen[0][1]["other_prompt"] == {"marker_id": 3}
    assert seen[0][1]["session_id"] == 42
    assert panel.calls == [] and tg.sent() == []


def test_a_multiline_reply_is_sent_as_one_text_then_enter(ctx, core, panel, tg):
    text = "a\nb; $(x)\n-- 'q'"
    core.lookup(555, session_id=42)
    handle_reply(ctx, reply(text=text))
    assert panel.calls == [("POST", "/internal/sessions/42/input", {"text": text})]
    assert answers(tg) == ["Sent to cs-42"]


def test_ask_kind_is_typed_into(ctx, core, panel, tg):
    core.lookup(555, session_id=42, state="needs_input", needs_input_kind="ask")
    handle_reply(ctx, reply(markup=ANSWER_BUTTONS))
    assert panel.calls == [("POST", "/internal/sessions/42/input", {"text": "go on"})]
    assert answers(tg) == ["Sent to cs-42"]


@pytest.mark.parametrize("kind", ["startup", "quota"])
def test_startup_and_quota_kinds_are_never_typed_into(ctx, core, panel, tg, kind):
    # A TUI menu waits there (folder trust, the usage limit): Enter would pick its default.
    core.lookup(555, session_id=42, state="needs_input", needs_input_kind=kind)
    handle_reply(ctx, reply(markup=ANSWER_BUTTONS))
    handle_reply(ctx, reply(markup=OPEN_ONLY))
    assert panel.calls == []
    assert answers(tg) == ["Open the terminal in the panel to answer this one."] * 2


def test_a_lookup_refusal_says_core_failed_or_why(ctx, core, panel, tg, seen):
    core.reply("GET", f"/api/telegram/messages/{OWNER}/555", 503, {"ok": False, "db": "down"})
    core.reply("GET", f"/api/telegram/messages/{OWNER}/556", 403, {"detail": "scope <owner>"})
    handle_reply(ctx, reply(to=555))
    handle_reply(ctx, reply(to=556))
    assert answers(tg) == ["Tether's server is unreachable - not sent", "Not sent: scope &lt;owner&gt;"]
    assert panel.calls == [] and seen == []


def test_a_dialog_the_agent_sees_first_is_refused_like_a_known_one(ctx, core, panel, tg):
    core.lookup(555, session_id=42, state="running")
    panel.script = [(409, {"reason": "dialog_open"})]
    handle_reply(ctx, reply(markup=ANSWER_BUTTONS))
    handle_reply(ctx, reply(markup=OPEN_ONLY))
    assert answers(tg) == ["Use the buttons above", "Answer in the panel"]
    assert len(panel.calls) == 2


def test_a_message_without_text_is_ignored(ctx, core, panel, tg, seen):
    handle_reply(ctx, reply(text=None))
    assert core.calls == [] and panel.calls == [] and tg.sent() == [] and seen == []


def test_outcome_text_covers_every_result():
    assert outcome_text("sent", 42, "Mac") == "Sent to cs-42"
    assert outcome_text("panel_typing", 42, "Mac") == "Panel is typing - not sent"
    assert outcome_text("offline", 42, "Mac") == "Mac is offline - not sent"
    assert outcome_text("not_typable", 42, "Mac") == (
        "This session cannot be typed into - open it in the panel")
    assert outcome_text("dialog_open", 42, "Mac") == (
        "A dialog is open - use the buttons above, or answer in the panel")
    assert outcome_text("dialog_changed", 42, "Mac") == (
        "The dialog on screen changed - answer in the panel")
    assert outcome_text("unreachable", 42, "Mac") == "Tether's panel is unreachable - not sent"
    assert outcome_text("core_unreachable", 42, "Mac") == "Tether's server is unreachable - not sent"


# --- the panel input client ---

@pytest.fixture
def client(panel):
    return PanelInput(panel.url + "/", TOKEN, timeout=0.5)


@pytest.mark.parametrize("status, body, result", [
    (200, {"sent": True}, "sent"),
    (409, {"reason": "panel_typing"}, "panel_typing"),
    (409, {"reason": "dialog_open"}, "dialog_open"),
    (409, {"reason": "dialog_changed"}, "dialog_changed"),
    (409, {"reason": "something_new"}, "unreachable"),
    (409, "not json", "unreachable"),
    (503, {"reason": "offline"}, "offline"),
    (404, {"reason": "not_typable"}, "not_typable"),
    (502, {"reason": "core_unreachable"}, "core_unreachable"),
    (502, {"reason": "panel_misconfigured"}, "unreachable"),
    (401, {"reason": "unauthorized"}, "unreachable"),
    (400, {"reason": "bad_request"}, "unreachable"),
    (500, "<html>boom</html>", "unreachable"),
])
def test_panel_input_maps_every_answer(client, panel, status, body, result):
    panel.script = [(status, body)]
    assert client.send_text(42, "hi") == result


def test_send_keys_bodies(client, panel):
    assert client.send_keys(42, "1") == "sent"
    assert client.send_keys(42, "\x1b[B\r", expect="Yes, allow once") == "sent"
    assert client.send_keys(42, "free text", enter=True) == "sent"
    assert [body for _, _, body in panel.calls] == [
        {"keys": "1"}, {"keys": "\x1b[B\r", "expect": "Yes, allow once"},
        {"keys": "free text", "enter": True}]
    assert all(path == "/internal/sessions/42/input" for _, path, _ in panel.calls)
    assert all(h["Authorization"] == f"Bearer {TOKEN}" for h in panel.headers)
    assert all(h["Content-Type"] == "application/json" for h in panel.headers)


def test_a_hung_or_absent_panel_is_unreachable_and_the_token_never_leaks(panel, capsys):
    panel.hang_seconds = 2
    hung = PanelInput(panel.url, TOKEN, timeout=0.2)
    assert hung.send_text(42, "hi") == "unreachable"
    absent = PanelInput("http://127.0.0.1:1", TOKEN, timeout=0.5)
    assert absent.send_keys(42, "1") == "unreachable"
    assert PanelInput("", TOKEN).send_text(42, "hi") == "unreachable"  # unset URL
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err


def test_a_partial_slash_command_is_never_typed(ctx, core, panel, tg):
    # Claude Code runs `/help` for a typed `/hel`.
    core.lookup(555, session_id=42)
    for text in ("/hel", "/hel \n", "/", "/knap"):
        handle_reply(ctx, reply(text=text))
    assert panel.calls == []
    refusal = ("Not sent - /{} is not a built-in command. "
               "Add a word after it to send a skill command")
    assert answers(tg) == [refusal.format(name) for name in ("hel", "hel", "", "knap")]


def test_an_exact_built_in_a_command_with_words_and_a_path_are_typed(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    texts = ["/compact", "/help ", "/review the diff", "/Users/me/a.png"]
    for text in texts:
        handle_reply(ctx, reply(text=text))
    assert [body["text"] for _, _, body in panel.calls] == texts
    assert answers(tg) == ["Sent to cs-42"] * 4


def test_a_lone_token_with_a_dot_is_text_not_a_command(ctx, core, panel, tg):
    # A command name never has a dot: `/notes.md` is a file name, typed as it is.
    core.lookup(555, session_id=42)
    texts = ["/notes.md", "/v1.2", "/.env"]
    for text in texts:
        handle_reply(ctx, reply(text=text))
    assert [body["text"] for _, _, body in panel.calls] == texts
    assert answers(tg) == ["Sent to cs-42"] * 3


def test_a_no_break_space_after_model_does_not_slip_through(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    handle_reply(ctx, reply(text="/model\u00a0haiku"))
    handle_reply(ctx, reply(text="/effort\u2003low"))
    assert panel.calls == []
    assert answers(tg) == ["Change the model with the model chip in the panel - it restarts the session safely"] * 2


def test_the_built_in_names_are_the_panels():
    source = Path(__file__).resolve().parents[2] / "panel/web/src/lib/builtinCommands.ts"
    assert BUILTIN_COMMANDS == set(re.findall(r"\{ name: '([^']+)'", source.read_text()))


def test_model_and_effort_are_never_typed(ctx, core, panel, tg):
    # Typed, they save the Mac's default model: the panel's chip restarts instead.
    core.lookup(555, session_id=42)
    for text in ("/model haiku", "/model", "/effort high", " /MODEL x"):
        handle_reply(ctx, reply(text=text))
    assert panel.calls == []
    chip = "Change the model with the model chip in the panel - it restarts the session safely"
    assert answers(tg) == [chip] * 4


def test_an_ended_session_is_not_offered_a_resume_with_model_or_effort(ctx, core, panel, tg):
    # The offer's button would resume with that text as claude's first prompt: `/model` saves
    # the Mac's default there too.
    core.lookup(555, session_id=42, state="ended")
    for text in ("/model haiku", "/effort", "\u00a0/MODEL\u2003x"):
        handle_reply(ctx, reply(text=text))
    chip = "Change the model with the model chip in the panel - it restarts the session safely"
    assert answers(tg) == [chip] * 3
    assert all(kw["reply_markup"] is None for kw in tg.sent())
    assert panel.calls == []
