"""Rich screens: the rich HTML blocks, the rich Bot API calls, and how `ui` sends and edits a
screen rich, falls back to its plain text when Telegram refuses, remembers a bot without rich
messages and keeps the kind of the message it edits. The keyboards are the plain ones."""

import io
import json
import urllib.error

import pytest
import worlds
from conftest import FakeTelegram

from wm_telegram import bot, machines_view, rich, sessions_view, tgapi, ui
from wm_telegram.bot import BotContext
from wm_telegram.core import Core

OWNER = 42
STUDIO = worlds.machine(1, "Mac Studio", has_watchdog=False, accounts=(1, 2))
AIR = worlds.machine(2, "MacBook Air", online=False)
SESSIONS = [worlds.session(42, 1, state="running", title="fix flaky tests",
                           report="all green\nshipped", report_status="done"),
            worlds.session(51, 2, state="ended", title="refactor <auth>")]


@pytest.fixture
def ctx(fake_core, tg):
    worlds.serve(fake_core, [STUDIO, AIR], SESSIONS)
    tg.rich_messages = True
    return BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url="https://panel.example")


def tg_error(code, description):
    body = {"ok": False, "error_code": code, "description": description}
    return urllib.error.HTTPError("u", code, "x", None, io.BytesIO(json.dumps(body).encode()))


def command(text):
    return {"message": {"message_id": 5, "chat": {"id": OWNER}, "from": {"id": OWNER},
                        "text": text}}


def press(data, message_id=9, rich_message=True):
    message = {"message_id": message_id, "chat": {"id": OWNER}}
    if rich_message:
        message["rich_message"] = {"blocks": []}
    else:
        message["text"] = "old screen"
    return {"callback_query": {"id": "cb1", "data": data, "from": {"id": OWNER},
                               "message": message}}


def calls(tg, name):
    return [kw for n, kw in tg.calls if n == name]


def names(tg):
    return [n for n, _ in tg.calls if n != "answer_callback"]


# --- the blocks --------------------------------------------------------------------------------


def test_a_screen_is_its_plain_text_and_carries_the_rich_form():
    text = rich.screen("<b>A</b>\nb", rich.title("A"), rich.line("b"))
    assert text == "<b>A</b>\nb"
    assert text.rich == "<p><b>A</b></p><p>b</p>"


def test_table_is_striped_compact_with_a_header_and_a_spanning_row():
    html = rich.table([("a", "b"), ("wide",)], head=("H1", "H2"))
    assert html == ('<table striped compact><tr><th>H1</th><th>H2</th></tr>'
                    '<tr><td>a</td><td>b</td></tr><tr><td colspan="2">wide</td></tr></table>')


def test_details_closed_and_open():
    assert rich.details("More", "<p>x</p>") == "<details><summary>More</summary><p>x</p></details>"
    assert rich.details("S", "", open=True).startswith("<details open>")


def test_append_extends_both_forms_and_a_plain_str_stays_plain():
    joined = rich.append(rich.screen("card", "<p>card</p>"), "\n\nYes - sent")
    assert joined == "card\n\nYes - sent"
    assert joined.rich == "<p>card</p><p>Yes - sent</p>"
    assert not hasattr(rich.append("card", "!"), "rich")


# --- the Bot API calls -------------------------------------------------------------------------


@pytest.fixture
def api(monkeypatch):
    api = tgapi.TelegramApi("bot-token")
    api.posts = []

    def post(method, payload):
        api.posts.append((method, payload))
        return {"message_id": 1}

    monkeypatch.setattr(api, "_post", post)
    return api


def test_send_rich_message_posts_the_html_with_markup_reply_and_topic(api):
    api.send_rich_message(1, rich.screen("x", "<p>x</p>").rich, reply_markup={"k": 1},
                          reply_to=7, message_thread_id=9)
    assert api.posts == [("sendRichMessage", {
        "chat_id": 1, "rich_message": {"html": "<p>x</p>"}, "reply_markup": {"k": 1},
        "reply_parameters": {"message_id": 7, "allow_sending_without_reply": True},
        "message_thread_id": 9})]


def test_edit_rich_message_is_edit_message_text_with_rich_message_and_no_text(api):
    api.edit_rich_message(1, 5, "<p>x</p>", reply_markup={"k": 1})
    assert api.posts == [("editMessageText", {
        "chat_id": 1, "message_id": 5, "rich_message": {"html": "<p>x</p>"},
        "reply_markup": {"k": 1}})]


def test_a_rich_edit_that_changes_nothing_is_none(monkeypatch):
    api = tgapi.TelegramApi("bot-token")

    def post(method, payload):
        raise tg_error(400, "Bad Request: message is not modified")

    monkeypatch.setattr(api, "_post", post)
    assert api.edit_rich_message(1, 5, "<p>x</p>") is None


def test_a_new_client_takes_rich_messages():
    assert tgapi.TelegramApi("bot-token").rich_messages is True


def test_topic_sender_sends_rich_into_its_topic_and_falls_back_when_it_is_gone():
    tg = FakeTelegram()
    tg.rich_fail_next(tg_error(400, "Bad Request: message thread not found"), 1)
    tgapi.TopicSender(tg, 77).send_rich_message(OWNER, "<p>x</p>", reply_markup=None)
    sends = calls(tg, "send_rich_message")
    assert [s.get("message_thread_id") for s in sends] == [77, None]


def test_rich_refused_is_a_4xx_other_than_401_and_429():
    assert tgapi.rich_refused(tg_error(400, "Bad Request: can't parse rich message"))
    assert tgapi.rich_refused(tg_error(404, "Not Found"))
    assert not tgapi.rich_refused(tg_error(401, "Unauthorized"))  # the bot's token: plain meets it
    assert not tgapi.rich_refused(tg_error(429, "Too Many Requests"))
    assert not tgapi.rich_refused(tg_error(502, "Bad Gateway"))
    assert not tgapi.rich_refused(OSError("down"))


# --- the screens -------------------------------------------------------------------------------


def test_sessions_list_is_sent_rich_with_a_table_and_the_plain_keyboard(ctx, tg):
    bot.handle_update(ctx, command("/sessions"))
    sent = calls(tg, "send_rich_message")
    assert len(sent) == 1 and calls(tg, "send_message") == []
    html = sent[0]["html"]
    assert html.startswith("<p><b>Active</b>")
    assert "<table striped compact><tr><th>Session</th><th>State</th></tr>" in html
    assert "cs-42 fix flaky tests" in html
    _, markup = sessions_view.render_list(ctx, "a", 0, 0)
    assert sent[0]["reply_markup"] == markup


def test_session_card_is_rich_with_fields_report_and_details(ctx, tg):
    bot.handle_update(ctx, command("/start s42"))
    html = calls(tg, "send_rich_message")[0]["html"]
    assert html.startswith("<p><b>cs-42 fix flaky tests</b></p><table striped compact>")
    assert "<tr><td>Machine</td><td>Mac Studio</td></tr>" in html
    assert "<tr><td>Model</td><td>opus · high · auto</td></tr>" in html
    assert ("<details open><summary><b>Last report - done</b></summary>"
            "<p>all green</p><p>shipped</p></details>") in html
    assert "<details><summary>More</summary>" in html


def test_card_values_are_escaped_in_the_rich_form(ctx, tg):
    bot.handle_update(ctx, command("/start s51"))
    html = calls(tg, "send_rich_message")[0]["html"]
    assert "refactor &lt;auth&gt;" in html and "<auth>" not in html


def test_machines_list_and_card_are_rich(ctx, tg):
    bot.handle_update(ctx, command("/machines"))
    html = calls(tg, "send_rich_message")[0]["html"]
    assert html.startswith("<p><b>Machines</b></p><table striped compact>")
    assert "<td><b>Mac Studio</b></td><td>online · #2 · 1 session</td>" in html
    bot.handle_update(ctx, command("/start m2"))
    card = calls(tg, "send_rich_message")[1]["html"]
    assert "<th>#</th><th>Account</th><th>5h</th><th>7d</th>" in card
    assert "<p>1. Asleep or lid closed?" in card
    assert "<details><summary>Versions</summary>" in card


def test_every_rich_screen_keeps_the_plain_keyboard(ctx, tg):
    plain = FakeTelegram()
    plain_ctx = BotContext(core=ctx.core, tg=plain, chat_id=OWNER, panel=None,
                           panel_url=ctx.panel_url)
    for text in ("/sessions", "/inbox", "/start s42", "/start s51", "/machines", "/start m1",
                 "/start m2"):
        bot.handle_update(ctx, command(text))
        bot.handle_update(plain_ctx, command(text))
    rich_markups = [kw["reply_markup"] for kw in calls(tg, "send_rich_message")]
    plain_markups = [kw["reply_markup"] for kw in calls(plain, "send_message")]
    assert rich_markups == plain_markups and len(rich_markups) == 7


def test_a_press_on_a_rich_card_edits_it_rich(ctx, tg):
    bot.handle_update(ctx, press("s:42:h"))
    edit = calls(tg, "edit_rich_message")
    assert len(edit) == 1 and edit[0]["message_id"] == 9
    assert edit[0]["html"].startswith("<p><b>cs-42")
    assert calls(tg, "edit_message") == []


def test_a_plain_screen_over_a_rich_message_stays_rich(ctx, tg):
    bot.handle_update(ctx, press("sx:42:h"))  # the Stop question has no rich form of its own
    edit = calls(tg, "edit_rich_message")
    assert len(edit) == 1
    assert edit[0]["html"].startswith("<p><b>Stop cs-42 fix flaky tests?</b></p><p>The Claude")
    assert calls(tg, "edit_message") == []


def test_a_plain_screen_over_a_plain_message_stays_plain(ctx, tg):
    bot.handle_update(ctx, press("sx:42:h", rich_message=False))
    assert names(tg) == ["edit_message"]


def test_a_rich_screen_over_a_plain_message_tries_rich_first(ctx, tg):
    bot.handle_update(ctx, press("ml", rich_message=False))
    assert names(tg) == ["edit_rich_message"]
    # Telegram took it: the message is rich now, and the next plain screen keeps it so
    tg.calls.clear()
    ui.put(ctx, 9, "Loading...")
    assert names(tg) == ["edit_rich_message"]


# --- the fallback ------------------------------------------------------------------------------


def test_a_refused_rich_send_goes_as_plain_text_and_rich_stays_on(ctx, tg):
    tg.rich_fail_next(tg_error(400, "Bad Request: can't parse rich message"), 1)
    bot.handle_update(ctx, command("/start s42"))
    assert names(tg) == ["send_rich_message", "send_message"]
    plain = calls(tg, "send_message")[0]
    assert plain["text"].startswith("<b>cs-42 fix flaky tests</b>\nRunning")
    assert plain["reply_markup"] == calls(tg, "send_rich_message")[0]["reply_markup"]
    assert tg.rich_messages is True


def test_an_unknown_rich_method_turns_rich_off_for_the_bot(ctx, tg):
    tg.rich_fail_next(tg_error(404, "Not Found"), 1)
    bot.handle_update(ctx, command("/machines"))
    assert names(tg) == ["send_rich_message", "send_message"]
    assert tg.rich_messages is False
    tg.calls.clear()
    bot.handle_update(ctx, command("/sessions"))
    bot.handle_update(ctx, press("s:42:h", message_id=100))
    assert "send_rich_message" not in names(tg) and "edit_rich_message" not in names(tg)
    assert names(tg)[0] == "send_message" and "edit_message" in names(tg)


def test_a_bot_behind_a_topic_sender_is_remembered_on_the_raw_client(ctx, tg):
    tg.rich_fail_next(tg_error(404, "Not Found"), 1)
    topic_ctx = BotContext(core=ctx.core, tg=tgapi.TopicSender(tg, 77), chat_id=OWNER,
                           panel=None, panel_url=ctx.panel_url, topic_id=77)
    sessions_view.open_card(topic_ctx, 42)
    assert tg.rich_messages is False
    assert calls(tg, "send_message")[0]["message_thread_id"] == 77


def test_a_refused_rich_edit_goes_as_plain_text(ctx, tg):
    tg.rich_edit_fail_next(tg_error(400, "Bad Request: can't parse rich message"), 1)
    bot.handle_update(ctx, press("s:42:h"))
    assert names(tg) == ["edit_rich_message", "edit_message"]
    assert calls(tg, "edit_message")[0]["text"].startswith("<b>cs-42")
    assert tg.rich_messages is True


def test_a_rich_edit_of_a_gone_message_sends_the_screen_anew_rich(ctx, tg):
    tg.rich_edit_fail_next(tg_error(400, "Bad Request: message to edit not found"), 1)
    bot.handle_update(ctx, press("s:42:h"))
    assert names(tg) == ["edit_rich_message", "send_rich_message"]


def test_a_rate_limited_rich_edit_is_not_a_refusal(ctx, tg):
    tg.rich_edit_fail_next(tg_error(429, "Too Many Requests"), 1)
    bot.handle_update(ctx, press("s:42:h"))
    assert names(tg) == ["edit_rich_message"]
    assert calls(tg, "answer_callback")[0]["text"].startswith("Telegram is busy")


def test_a_switch_from_a_rich_machine_card_edits_rich(ctx, tg):
    bot.handle_update(ctx, press("sw:1:1"))
    edit = calls(tg, "edit_rich_message")
    assert len(edit) == 1 and edit[0]["html"].startswith("<p>Switching Mac Studio to #1")
    assert edit[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "swc:1:1"


def test_screens_without_rich_messages_on_the_bot_are_plain(fake_core):
    worlds.serve(fake_core, [STUDIO], SESSIONS)
    tg = FakeTelegram()
    plain_ctx = BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                           panel=None, panel_url="https://panel.example")
    machines_view.open(plain_ctx)
    assert names(tg) == ["send_message"]


def test_rich_form_keeps_time_tags():
    from wm_telegram import rich, ui
    tag = ui.tg_time(1700000000, "r", "4m ago")
    made = rich.screen(f"seen {tag}", rich.line(f"seen {tag}"))
    assert tag in str(made) and tag in made.rich
    assert tag in rich.from_plain(f"seen {tag}")
