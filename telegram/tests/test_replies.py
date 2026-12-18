"""Replies to session messages: the routing order, "Sent" only after the panel's ack,
and the panel input client's mapping of every answer."""

import pytest
from fake_core import FakeCore
from fake_panel import FakePanel

from wm_telegram import answer_buttons, bot, newsession, replies, ui
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.panel_input import PanelInput
from wm_telegram.replies import DIALOG_KINDS, handle_reply, outcome_text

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

    def session(self, session_id, machine_name, agent="claude"):
        self.reply("GET", f"/api/sessions/{session_id}", 200, {
            "session": {"id": session_id, "machine_name": machine_name, "agent": agent},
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


def test_reply_sends_prompt(ctx, core, panel, tg):
    core.lookup(555, session_id=42, origin="platform", state="running")
    panel.script = [(200, {"sent": True})]
    handle_reply(ctx, reply(to=555, text="go on"))
    assert panel.calls == [("POST", "/internal/sessions/42/prompt", {"text": "go on"})]
    assert panel.headers[0]["Authorization"] == f"Bearer {TOKEN}"
    assert tg.sent()[-1]["text"] == "Sent to cs-42"
    assert tg.sent()[-1]["reply_to"] == 7
    assert not [p for _, p, _ in core.calls if p.endswith("/typed")]

    # The panel answers 503: the machine name comes from the session, fetched only now.
    core.session(42, "Mac Studio")
    panel.script = [(503, {"reason": "offline"})]
    handle_reply(ctx, reply(to=555, text="go on"))
    assert tg.sent()[-1]["text"] == "Mac Studio is offline - not sent"
    assert core.calls[-1][:2] == ("GET", "/api/sessions/42")

    # The panel itself is down: never "offline", never "Sent".
    panel.stop()
    handle_reply(ctx, reply(to=555, text="go on"))
    assert tg.sent()[-1]["text"] == "Mooring's panel is unreachable - not sent"
    assert not any(text.startswith("Sent") for text in answers(tg)[1:])


def test_busy_reply_text(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    panel.script = [(409, {"reason": "busy"})]
    handle_reply(ctx, reply())
    assert answers(tg) == ["cs-42 is busy - not sent"]


@pytest.mark.parametrize("agent, name", [
    ("claude", "Claude"), ("codex", "Codex"), ("opencode", "OpenCode"), ("goose", "goose")])
def test_a_stale_reply_names_the_agent_that_stopped(ctx, core, panel, tg, agent, name):
    core.lookup(555, session_id=42)
    core.session(42, "Mac", agent=agent)
    panel.script = [(409, {"reason": "stale"})]
    handle_reply(ctx, reply())
    assert answers(tg) == [f"cs-42 did not get that - {name} stopped - not sent"]


def test_a_stale_reply_without_a_session_read_says_the_agent(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    core.reply("GET", "/api/sessions/42", 404, {"detail": "not found"})
    panel.script = [(409, {"reason": "stale"})]
    handle_reply(ctx, reply())
    assert answers(tg) == ["cs-42 did not get that - the agent stopped - not sent"]


def test_a_model_command_reply_says_it_is_not_sent_and_is_sent_once(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    panel.script = [(400, {"reason": "model_command"})]
    handle_reply(ctx, reply())
    assert answers(tg) == [ui.USE_MODEL_CHIP]
    assert len(panel.calls) == 1


def test_a_reply_to_a_platformless_session_says_read_only(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    panel.script = [(404, {"reason": "not_platform"})]
    handle_reply(ctx, reply())
    assert answers(tg) == ["This session was started outside the platform - read-only"]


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
    assert answers(tg) == ["Mooring's server is unreachable - not sent"]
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


def test_a_multiline_reply_is_sent_as_one_prompt(ctx, core, panel, tg):
    text = "a\nb; $(x)\n-- 'q'"
    core.lookup(555, session_id=42)
    handle_reply(ctx, reply(text=text))
    assert panel.calls == [("POST", "/internal/sessions/42/prompt", {"text": text})]
    assert answers(tg) == ["Sent to cs-42"]


def test_ask_kind_is_typed_into(ctx, core, panel, tg):
    core.lookup(555, session_id=42, state="needs_input", needs_input_kind="ask")
    handle_reply(ctx, reply(markup=ANSWER_BUTTONS))
    assert panel.calls == [("POST", "/internal/sessions/42/prompt", {"text": "go on"})]
    assert answers(tg) == ["Sent to cs-42"]


def test_a_startup_marker_takes_no_reply(ctx, core, panel, tg):
    core.lookup(555, session_id=42, state="needs_input", needs_input_kind="startup")
    handle_reply(ctx, reply(markup=ANSWER_BUTTONS))
    handle_reply(ctx, reply(markup=OPEN_ONLY))
    assert panel.calls == []
    assert answers(tg) == ["The agent did not start - stop this session and start it again."] * 2


def test_a_quota_marker_takes_a_reply_as_a_prompt(ctx, core, panel, tg):
    core.lookup(555, session_id=42, state="needs_input", needs_input_kind="quota")
    handle_reply(ctx, reply())
    assert panel.calls == [("POST", "/internal/sessions/42/prompt", {"text": "go on"})]
    assert answers(tg) == ["Sent to cs-42"]


def test_a_lookup_refusal_says_core_failed_or_why(ctx, core, panel, tg, seen):
    core.reply("GET", f"/api/telegram/messages/{OWNER}/555", 503, {"ok": False, "db": "down"})
    core.reply("GET", f"/api/telegram/messages/{OWNER}/556", 403, {"detail": "scope <owner>"})
    handle_reply(ctx, reply(to=555))
    handle_reply(ctx, reply(to=556))
    assert answers(tg) == ["Mooring's server is unreachable - not sent", "Not sent: scope &lt;owner&gt;"]
    assert panel.calls == [] and seen == []


def test_a_message_without_text_is_ignored(ctx, core, panel, tg, seen):
    handle_reply(ctx, reply(text=None))
    assert core.calls == [] and panel.calls == [] and tg.sent() == [] and seen == []


def test_outcome_text_covers_every_result():
    assert outcome_text("sent", 42, "Mac") == "Sent to cs-42"
    assert outcome_text("busy", 42, "Mac") == "cs-42 is busy - not sent"
    assert outcome_text("stale", 42, "Mac") == "That request is no longer open - not sent"
    assert outcome_text("prompt_stale", 42, "Mac", "codex") == (
        "cs-42 did not get that - Codex stopped - not sent")
    assert outcome_text("prompt_stale", 42, "Mac") == (
        "cs-42 did not get that - the agent stopped - not sent")
    assert outcome_text("model_command", 42, "Mac") == ui.USE_MODEL_CHIP
    assert outcome_text("offline", 42, "Mac") == "Mac is offline - not sent"
    assert outcome_text("not_platform", 42, "Mac") == (
        "This session was started outside the platform - read-only")
    assert outcome_text("unreachable", 42, "Mac") == "Mooring's panel is unreachable - not sent"
    assert outcome_text("core_unreachable", 42, "Mac") == "Mooring's server is unreachable - not sent"
    assert outcome_text("rejected", 42, "Mac") == "cs-42 did not accept that - not sent"


def test_a_rejected_reply_says_it_was_not_accepted_and_is_not_offline(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    panel.script = [(400, {"reason": "too_long"})]
    handle_reply(ctx, reply())
    assert answers(tg) == ["cs-42 did not accept that - not sent"]
    assert len(panel.calls) == 1                      # never sent again


# --- the panel input client ---

@pytest.fixture
def client(panel):
    return PanelInput(panel.url + "/", TOKEN, timeout=0.5)


@pytest.mark.parametrize("status, body, result", [
    (200, {"sent": True}, "sent"),
    (409, {"reason": "stale"}, "stale"),
    (409, {"reason": "busy"}, "busy"),
    (409, {"reason": "panel_typing"}, "unreachable"),
    (409, {"reason": "something_new"}, "unreachable"),
    (409, "not json", "unreachable"),
    (503, {"reason": "offline"}, "offline"),
    (404, {"reason": "not_platform"}, "not_platform"),
    (400, {"reason": "bad_decision"}, "rejected"),
    (400, {"reason": "too_long"}, "rejected"),
    (400, {"reason": "bad_frame"}, "rejected"),
    (502, {"reason": "core_unreachable"}, "core_unreachable"),
    (502, {"reason": "panel_misconfigured"}, "unreachable"),
    (401, {"reason": "unauthorized"}, "unreachable"),
    (400, {"reason": "bad_request"}, "unreachable"),
    (500, "<html>boom</html>", "unreachable"),
])
def test_panel_input_maps_every_answer(client, panel, status, body, result):
    panel.script = [(status, body)]
    assert client.prompt(42, "hi") == ("prompt_stale" if result == "stale" else result)
    panel.script = [(status, body)]
    assert client.decide(42, "r1", decision="allow") == result
    panel.script = [(status, body)]
    assert client.interrupt(42) == result


def test_a_prompt_answers_stale_and_model_command_with_its_own_words(client, panel):
    panel.script = [(409, {"reason": "stale"})]
    assert client.prompt(42, "hi") == "prompt_stale"
    panel.script = [(400, {"reason": "model_command"})]
    assert client.prompt(42, "/model") == "model_command"
    panel.script = [(400, {"reason": "model_command"})]
    assert client.decide(42, "r1", decision="allow") == "rejected"


def test_panel_input_bodies(client, panel):
    assert client.prompt(42, "go on") == "sent"
    assert client.decide(42, "req-1", decision="allow_always") == "sent"
    assert client.decide(42, "req-2", answers={"Colour?": "Red"}) == "sent"
    assert client.interrupt(42) == "sent"
    assert panel.calls == [
        ("POST", "/internal/sessions/42/prompt", {"text": "go on"}),
        ("POST", "/internal/sessions/42/decide",
         {"request_id": "req-1", "decision": "allow_always"}),
        ("POST", "/internal/sessions/42/decide",
         {"request_id": "req-2", "answers": {"Colour?": "Red"}}),
        ("POST", "/internal/sessions/42/interrupt", None)]
    assert all(h["Authorization"] == f"Bearer {TOKEN}" for h in panel.headers)


def test_a_decision_and_answers_never_travel_together(client):
    with pytest.raises(ValueError):
        client.decide(42, "r1")
    with pytest.raises(ValueError):
        client.decide(42, "r1", decision="allow", answers={"q": "a"})


def test_a_hung_or_absent_panel_is_unreachable_and_the_token_never_leaks(panel, capsys):
    panel.hang_seconds = 2
    hung = PanelInput(panel.url, TOKEN, timeout=0.2)
    assert hung.prompt(42, "hi") == "unreachable"
    absent = PanelInput("http://127.0.0.1:1", TOKEN, timeout=0.5)
    assert absent.decide(42, "r1", decision="deny") == "unreachable"
    assert PanelInput("", TOKEN).prompt(42, "hi") == "unreachable"  # unset URL
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err


def test_a_lone_slash_command_is_a_prompt(ctx, core, panel, tg):
    # Nothing completes a command name now: the text goes to the agent as it is.
    core.lookup(555, session_id=42)
    texts = ["/hel", "/", "/knap", "/compact", "/review the diff", "/notes.md"]
    for text in texts:
        handle_reply(ctx, reply(text=text))
    assert [body["text"] for _, _, body in panel.calls] == texts
    assert all(path == "/internal/sessions/42/prompt" for _, path, _ in panel.calls)
    assert answers(tg) == ["Sent to cs-42"] * len(texts)


def test_a_no_break_space_after_model_does_not_slip_through(ctx, core, panel, tg):
    core.lookup(555, session_id=42)
    handle_reply(ctx, reply(text="/model\u00a0haiku"))
    handle_reply(ctx, reply(text="/effort\u2003low"))
    assert panel.calls == []
    assert answers(tg) == [ui.USE_MODEL_CHIP] * 2


def test_model_and_effort_are_never_typed(ctx, core, panel, tg):
    # Typed, they save the Mac's default model: the panel's chip restarts instead.
    core.lookup(555, session_id=42)
    for text in ("/model haiku", "/model", "/effort high", " /MODEL x"):
        handle_reply(ctx, reply(text=text))
    assert panel.calls == []
    chip = ui.USE_MODEL_CHIP
    assert answers(tg) == [chip] * 4


def test_an_ended_session_is_not_offered_a_resume_with_model_or_effort(ctx, core, panel, tg):
    # The offer's button would resume with that text as claude's first prompt: `/model` saves
    # the Mac's default there too.
    core.lookup(555, session_id=42, state="ended")
    for text in ("/model haiku", "/effort", "\u00a0/MODEL\u2003x"):
        handle_reply(ctx, reply(text=text))
    chip = ui.USE_MODEL_CHIP
    assert answers(tg) == [chip] * 3
    assert all(kw["reply_markup"] is None for kw in tg.sent())
    assert panel.calls == []
