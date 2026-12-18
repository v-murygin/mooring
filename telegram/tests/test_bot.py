"""Update routing, the chat rule, the poll loop and the Bot API payloads."""

import http.client
import io
import json
import urllib.error
from dataclasses import replace

import pytest
import worlds
from fake_core import Topics

from wm_telegram import (
    answer_buttons,
    bot,
    continue_as,
    history,
    home,
    lists,
    live,
    machines_view,
    nav,
    newsession,
    prompts,
    replies,
    schedules_view,
    sessions_view,
    settings_view,
    tgapi,
)
from wm_telegram.bot import BotContext
from wm_telegram.core import Core as CoreClient
from wm_telegram.holder import BotHolder
from wm_telegram.link import LinkedChats

OWNER = 42


class Core:
    pass


@pytest.fixture
def ctx(tg):
    return BotContext(core=Core(), tg=tg, chat_id=OWNER, panel=None,
                      panel_url="https://panel.example")


@pytest.fixture
def handlers(monkeypatch):
    """Every stub entry point replaced by a recorder."""
    seen = []

    def make(name):
        return lambda *args: seen.append((name, args[1:]))

    for module, attr, label in [
        (answer_buttons, "handle_answer_callback", "answer"),
        (newsession, "handle_ns_callback", "ns"),
        (newsession, "handle_draft", "draft"),
        (replies, "handle_reply", "reply"),
        (lists, "handle_switch_callback", "switch"),
    ]:
        monkeypatch.setattr(module, attr, make(label))
    for module, label in [(home, "home"), (sessions_view, "sessions"),
                          (machines_view, "machines"), (history, "history"),
                          (settings_view, "settings"), (prompts, "prompts"),
                          (schedules_view, "schedules"), (live, "live"),
                          (continue_as, "continue_as")]:
        monkeypatch.setattr(module, "handle", make(f"{label}.handle"))
        for entry in ("open", "open_card"):
            if hasattr(module, entry):
                monkeypatch.setattr(module, entry, make(f"{label}.{entry}"))
    return seen


def message(text="hello", chat=OWNER, **extra):
    return {"update_id": 1, "message": {"message_id": 5, "chat": {"id": chat, "type": "private"},
                                        "from": {"id": OWNER}, "text": text, **extra}}


def callback(data, chat=OWNER, actor=OWNER):
    return {"update_id": 2, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": actor},
        "message": {"message_id": 9, "chat": {"id": chat, "type": "private"}}}}


# --- the owner rule ---

def test_a_foreign_chat_is_dropped_silently(ctx, tg, handlers):
    bot.handle_update(ctx, message(chat=999))
    # The card lives in the owner's chat but a stranger tapped it.
    bot.handle_update(ctx, callback("ans:1:2:0", chat=OWNER, actor=999))
    bot.handle_update(ctx, callback("zz", chat=999, actor=OWNER))
    # A message in the owner's chat from someone else (the chat a group), plain or a reply.
    stranger = message(**{"from": {"id": 999}})
    bot.handle_update(ctx, stranger)
    bot.handle_update(ctx, message(**{"from": {"id": 999},
                                      "reply_to_message": {"message_id": 3}}))
    bot.handle_update(ctx, {"update_id": 4, "message": {"message_id": 6, "chat": {"id": OWNER},
                                                        "text": "no sender"}})
    assert handlers == []
    assert tg.calls == []


def test_is_owner_reads_messages_and_callbacks_only():
    assert bot.is_owner(message(), OWNER)
    assert bot.is_owner({"edited_message": {"chat": {"id": OWNER}, "from": {"id": OWNER}}},
                        OWNER)
    assert bot.is_owner(callback("x"), OWNER)
    assert not bot.is_owner(message(chat=1), OWNER)
    assert not bot.is_owner({"update_id": 3}, OWNER)
    assert not bot.is_owner({"callback_query": {"id": "c"}}, OWNER)


# --- routing ---

def test_updates_reach_the_handler_their_shape_names(ctx, tg, handlers):
    bot.handle_update(ctx, callback("ans:1:2:0"))
    bot.handle_update(ctx, callback("ns:m1"))
    reply = message("typed", reply_to_message={"message_id": 3})
    bot.handle_update(ctx, reply)
    bot.handle_update(ctx, message("/sessions"))
    bot.handle_update(ctx, message("/machines@wm_bot"))
    bot.handle_update(ctx, message("fix the login bug"))
    assert [name for name, _ in handlers] == [
        "answer", "ns", "reply", "sessions.open", "machines.open", "draft"]
    assert [args[0].get("id") or args[0].get("message_id") for name, args in handlers
            if name in ("answer", "ns", "reply", "draft")] == ["cb1", "cb1", 5, 5]
    assert handlers[3][1] == ("a",)
    assert tg.calls == []


def test_start_opens_home_and_help_answers_the_help_text(ctx, tg, handlers):
    bot.handle_update(ctx, message("/start"))
    assert handlers == [("home.open", ())]
    assert tg.calls == []  # never the help text and never a draft
    bot.handle_update(ctx, message("/help"))
    assert [(kw["text"], kw["parse_mode"]) for kw in tg.sent()] == [(bot.HELP, "HTML")]
    assert bot.HELP == (
        "<b>Mooring</b>\n"
        "/home - counts and shortcuts\n"
        "/inbox - sessions that need input\n"
        "/sessions - active sessions\n"
        "/new - start a session, or just send the prompt\n"
        "/history - continue a past conversation\n"
        "/machines - machines, accounts, agent\n"
        "/schedules - recurring sessions\n"
        "/settings - quiet hours and notifications\n"
        "\n"
        "Reply to a session message to type into that session.")
    assert len(handlers) == 1


@pytest.mark.parametrize("text, expected", [
    ("/start s42", ("sessions.open_card", (42,))),
    ("/start m1", ("machines.open_card", (1,))),
    ("/start inbox", ("sessions.open", ("n",))),
    ("/start@wm_bot s7", ("sessions.open_card", (7,))),
    ("/start garbage", ("home.open", ())),
    ("/start s0", ("home.open", ())),
    ("/start s2147483648", ("home.open", ())),
    ("/start s42x", ("home.open", ())),
    ("/start x42", ("home.open", ())),
    ("/start S42", ("home.open", ())),
    ("/start Inbox", ("home.open", ())),
])
def test_start_payloads_open_their_screens(ctx, tg, handlers, text, expected):
    bot.handle_update(ctx, message(text))
    assert handlers == [expected]
    assert tg.calls == []


@pytest.mark.parametrize("command, expected", [
    ("/home", ("home.open", ())),
    ("/inbox", ("sessions.open", ("n",))),
    ("/sessions", ("sessions.open", ("a",))),
    ("/history", ("history.open", ())),
    ("/machines", ("machines.open", ())),
    ("/settings", ("settings.open", ())),
    ("/HOME@wm_bot", ("home.open", ())),
])
def test_each_command_opens_its_screen(ctx, tg, handlers, command, expected):
    bot.handle_update(ctx, message(command))
    assert handlers == [expected]
    assert tg.calls == []


def test_new_sends_the_new_session_prompt_as_a_reply(ctx, tg, handlers):
    bot.handle_update(ctx, message("/new"))
    assert handlers == []
    assert tg.calls == [("send_message", {
        "chat_id": OWNER, "text": "New session · send the prompt", "reply_markup": None,
        "parse_mode": "HTML", "silent": False, "reply_to": 5, "force_reply": True,
        "link_preview": True, "force_reply_placeholder": "What should the agent do?"})]


def test_an_unknown_command_is_not_a_draft(ctx, tg, handlers):
    bot.handle_update(ctx, message("/nope"))
    assert handlers == []
    assert tg.sent()[0]["text"] == bot.HELP


def test_an_unknown_button_is_answered(ctx, tg, handlers):
    bot.handle_update(ctx, callback("zz"))
    assert tg.calls == [("answer_callback", {"callback_id": "cb1", "text": "Unknown button"})]


SCREEN_PRESSES = [
    (nav.home(), "home"),
    (nav.sessions("n", 0, 1), "sessions"),
    (nav.card(42, "la.0.0"), "sessions"),
    (nav.send_card(42), "sessions"),
    (nav.stop(42, "h"), "sessions"),
    (nav.stop(42, "m1", confirm=True), "sessions"),
    (nav.resume_now(42, "h"), "sessions"),
    (nav.resume_prompt(42), "sessions"),
    (nav.type_prompt(42), "sessions"),
    (nav.continue_in_panel(42, "h"), "sessions"),
    (nav.continue_in_panel(42, "h", confirm=True), "sessions"),
    (nav.continue_on_mac(42, "h"), "sessions"),
    (nav.continue_on_mac_after(42, "h"), "sessions"),
    (nav.continue_on_mac_now(42, "h"), "sessions"),
    (nav.archive(42, "lx.0.0"), "sessions"),
    (nav.unarchive(42, "le.1.0"), "sessions"),
    (nav.machines(), "machines"),
    (nav.machine(1), "machines"),
    (nav.watchdog(1, "r"), "machines"),
    (nav.watchdog(1, "t", confirm=True), "machines"),
    (nav.update_prompt(1), "machines"),
    (nav.command_details(12), "machines"),
    (nav.event_details(7), "machines"),
    (nav.history(0, 0), "history"),
    (nav.history_item(1, "0123456789", 2), "history"),
    (nav.history_go(1, "0123456789"), "history"),
    (nav.settings(), "settings"),
    (nav.settings_quiet(2), "settings"),
    (nav.settings_kind("r"), "settings"),
    (nav.resume_reply(42), "prompts"),
    (nav.schedule_presets(42, "h"), "sessions"),
    (nav.schedule_preset(42, "d"), "sessions"),
    (nav.topic(42), "sessions"),
    (nav.continue_as(42, 3), "continue_as"),
    (nav.continue_as_confirm(42, 3), "continue_as"),
    (nav.continue_as_cancel(42), "continue_as"),
    (nav.schedules(0), "schedules"),
    (nav.schedule(1, 0), "schedules"),
    (nav.schedule_enable(1, 0, False), "schedules"),
    (nav.schedule_run(1, 0), "schedules"),
    (nav.schedule_run(1, 0, confirm=True), "schedules"),
    (nav.schedule_delete(1, 0), "schedules"),
    (nav.schedule_delete(1, 0, confirm=True), "schedules"),
    (nav.schedule_time(1, 0), "schedules"),
    (nav.live_stop(1), "live"),
    (nav.live_stop(1, confirm=True), "live"),
    (nav.live_cancel(1), "live"),
]


@pytest.mark.parametrize("data, module", SCREEN_PRESSES, ids=[d for d, _ in SCREEN_PRESSES])
def test_every_new_prefix_reaches_its_module(ctx, tg, handlers, data, module):
    bot.handle_update(ctx, callback(data))
    assert len(handlers) == 1
    name, (pressed, route) = handlers[0]
    assert name == f"{module}.handle"
    assert pressed["id"] == "cb1" and route == nav.parse(data)
    assert tg.calls == []  # the module answers the press, not the router


def test_every_prefix_in_the_table_is_reachable(ctx, tg, handlers):
    prefixes = {data.split(":", 1)[0] for data, _ in SCREEN_PRESSES}
    assert set(bot.CALLBACKS) == prefixes | {"ans", "aq", "ns", "sw", "swc", "swx", "nop", "nw"}


@pytest.mark.parametrize("data", ["sw:1:3", "swc:1:3", "swx", "swx:1"])
def test_switch_buttons_still_reach_lists(ctx, tg, handlers, data):
    bot.handle_update(ctx, callback(data))
    assert [name for name, _ in handlers] == ["switch"]


@pytest.mark.parametrize("data", ["s:0:h", "sl:z:0:0", "h:1", "cf:q:9", "hi:1:xyz:0",
                                  "s:1:h" + "0" * 60])
def test_a_malformed_screen_button_is_answered_unknown(ctx, tg, handlers, data):
    bot.handle_update(ctx, callback(data))
    assert handlers == []
    assert tg.calls == [("answer_callback", {"callback_id": "cb1", "text": "Unknown button"})]


def test_nop_is_answered_silently(ctx, tg, handlers):
    bot.handle_update(ctx, callback("nop"))
    assert handlers == []
    assert tg.calls == [("answer_callback", {"callback_id": "cb1", "text": None})]


def test_nw_sends_the_new_session_prompt(ctx, tg, handlers):
    bot.handle_update(ctx, callback("nw"))
    assert handlers == []
    assert tg.calls == [
        ("answer_callback", {"callback_id": "cb1", "text": None}),
        ("send_message", {
            "chat_id": OWNER, "text": "New session · send the prompt", "reply_markup": None,
            "parse_mode": "HTML", "silent": False, "reply_to": 9, "force_reply": True,
            "link_preview": True, "force_reply_placeholder": "What should the agent do?"}),
    ]


def test_a_non_text_message_and_an_edit_are_ignored(ctx, tg, handlers):
    bot.handle_update(ctx, {"message": {"message_id": 1, "chat": {"id": OWNER},
                                        "from": {"id": OWNER}}})
    bot.handle_update(ctx, {"edited_message": {"message_id": 1, "chat": {"id": OWNER},
                                               "from": {"id": OWNER}, "text": "edit"}})
    assert handlers == [] and tg.calls == []


@pytest.mark.parametrize("media", [
    {"photo": [{"file_id": "p1", "width": 90, "height": 90}], "caption": "this is broken"},
    {"document": {"file_id": "d1", "file_name": "crash.log", "mime_type": "text/plain"}},
    {"voice": {"file_id": "v1", "duration": 3}},
    {"audio": {"file_id": "a1", "duration": 30}},
    {"video": {"file_id": "m1", "duration": 5, "width": 90, "height": 90}},
    {"video_note": {"file_id": "n1", "duration": 5, "length": 90}},
    {"sticker": {"file_id": "s1", "width": 90, "height": 90, "type": "regular"}},
    {"animation": {"file_id": "g1", "duration": 2, "width": 90, "height": 90}},
])
@pytest.mark.parametrize("reply", [False, True])
def test_a_photo_or_file_is_answered_with_the_panel(ctx, tg, handlers, media, reply):
    """The bot forwards no files: a photo, a document or any other media, sent or replied to
    a session notice, is answered instead of dropped, and nothing is typed."""
    extra = {"reply_to_message": {"message_id": 3, "text": "cs-42 needs input"}} if reply else {}
    update = {"message": {"message_id": 5, "chat": {"id": OWNER}, "from": {"id": OWNER},
                          **media, **extra}}
    bot.handle_update(ctx, update)
    assert handlers == []
    assert [(kw["chat_id"], kw["text"], kw["reply_to"]) for kw in tg.sent()] == [
        (OWNER, "Not sent - the bot takes text only. Attach images in the panel's composer",
         5)]


# --- the poll loop ---

def run_loop(ctx, log, passes=1, topics=False):
    state = {"n": 0}

    def stop():
        state["n"] += 1
        return state["n"] > passes

    held = BotHolder(make_client=lambda _token: ctx.tg)
    held.swap("7000001:" + "A" * 35, 7000001, 1)
    if topics:
        held.set_profile(True, "mooring_test_bot")
    linked = LinkedChats(None)
    linked.update([{"chat_id": OWNER, "muted": False}])
    bot.poll_loop(ctx, held, linked, stop, log=log.append)


def test_the_poll_loop_serves_through_the_holders_bot(ctx, tg, monkeypatch):
    seen = []
    monkeypatch.setattr(sessions_view, "open", lambda c, *a: seen.append((c.chat_id, c.bot_id)))
    tg.updates = [message("/sessions")]
    run_loop(ctx, [])
    assert seen == [(OWNER, 7000001)]


def test_the_poll_loop_carries_the_bots_topic_mode(ctx, tg, monkeypatch):
    seen = []
    monkeypatch.setattr(sessions_view, "open",
                        lambda c, *a: seen.append((c.topics, c.bot_username, c.topic_id)))
    tg.updates = [message("/sessions")]
    run_loop(ctx, [])
    tg.updates = [message("/sessions")]
    run_loop(ctx, [], topics=True)
    assert seen == [(False, None, None), (True, "mooring_test_bot", None)]


def test_an_unlinked_chat_in_the_poll_loop_reaches_no_screen(ctx, tg, monkeypatch):
    seen = []
    monkeypatch.setattr(sessions_view, "open", lambda c, *a: seen.append(c))
    tg.updates = [message("/sessions", chat=999)]  # sent by OWNER into another chat
    run_loop(ctx, [])
    assert seen == [] and tg.sent() == []


def test_a_handler_error_is_logged_without_the_message_text(ctx, tg, monkeypatch):
    def boom(_ctx, _message):
        raise RuntimeError("SECRET-TEXT")

    monkeypatch.setattr(newsession, "handle_draft", boom)
    seen = []
    monkeypatch.setattr(sessions_view, "open", lambda *a: seen.append(a))
    tg.updates = [message("SECRET-TEXT"),
                  {**message("/sessions"), "update_id": 8}]
    log = []
    run_loop(ctx, log)
    assert len(log) == 1 and "RuntimeError" in log[0] and "SECRET" not in log[0]
    assert len(seen) == 1  # the loop went on to the next update


def test_the_offset_advances_past_a_poison_update(ctx, tg, monkeypatch):
    monkeypatch.setattr(newsession, "handle_draft",
                        lambda *a: (_ for _ in ()).throw(ValueError("x")))
    tg.updates = [{**message("a"), "update_id": 10}]
    run_loop(ctx, [], passes=2)
    offsets = [kw["offset"] for name, kw in tg.calls if name == "get_updates"]
    assert offsets == [None, 11]


def test_a_transport_error_backs_off_and_continues(ctx, tg, monkeypatch):
    sleeps = []
    monkeypatch.setattr(bot.time, "sleep", sleeps.append)

    def down(offset, timeout=50):
        raise urllib.error.URLError("down")

    tg.get_updates = down
    log = []
    run_loop(ctx, log)
    assert sleeps == [5]
    assert log == ["telegram poll error: URLError"]


def test_a_long_poll_cut_mid_body_backs_off_and_continues(ctx, tg, monkeypatch):
    sleeps = []
    monkeypatch.setattr(bot.time, "sleep", sleeps.append)

    def cut(offset, timeout=50):
        raise http.client.IncompleteRead(b"{")

    tg.get_updates = cut
    log = []
    run_loop(ctx, log)
    assert sleeps == [5]
    assert log == ["telegram poll error: IncompleteRead"]


# --- Bot API payloads ---

@pytest.fixture
def api(monkeypatch):
    api = tgapi.TelegramApi("bot-token")
    posts = []

    def post(method, payload):
        posts.append((method, payload))
        return {"message_id": 1}

    monkeypatch.setattr(api, "_post", post)
    api.posts = posts
    return api


def test_send_message_maps_its_flags_to_the_bot_api(api):
    api.send_message(1, "hi", reply_markup={"inline_keyboard": []}, silent=True,
                     reply_to=4, link_preview=False)
    method, payload = api.posts[0]
    assert method == "sendMessage"
    assert payload == {
        "chat_id": 1, "text": "hi", "parse_mode": "HTML",
        "disable_notification": True,
        "link_preview_options": {"is_disabled": True},
        "reply_markup": {"inline_keyboard": []},
        "reply_parameters": {"message_id": 4, "allow_sending_without_reply": True},
    }


def test_send_message_defaults_add_nothing_optional(api):
    api.send_message(1, "hi")
    assert api.posts[0][1] == {"chat_id": 1, "text": "hi", "parse_mode": "HTML"}


def test_force_reply_sets_the_markup_and_excludes_a_keyboard(api):
    api.send_message(1, "type it", force_reply=True)
    assert api.posts[0][1]["reply_markup"] == {"force_reply": True}
    with pytest.raises(ValueError):
        api.send_message(1, "x", reply_markup={"inline_keyboard": []}, force_reply=True)


def test_a_force_reply_placeholder_rides_in_the_force_reply_markup(api):
    api.send_message(1, "cs-4 · type a message", force_reply=True,
                     force_reply_placeholder="Message for cs-4")
    assert api.posts[0][1]["reply_markup"] == {
        "force_reply": True, "input_field_placeholder": "Message for cs-4"}
    with pytest.raises(ValueError):
        api.send_message(1, "x", force_reply_placeholder="p")


def test_delete_message_says_false_on_a_400_and_raises_the_rest(monkeypatch):
    api = tgapi.TelegramApi("t")
    posts, failures = [], []

    def post(method, payload):
        posts.append((method, payload))
        if failures:
            raise failures.pop(0)
        return True

    monkeypatch.setattr(api, "_post", post)
    assert api.delete_message(1, 2) is True
    assert posts == [("deleteMessage", {"chat_id": 1, "message_id": 2})]
    failures.append(telegram_error(400, "Bad Request: message can't be deleted"))
    assert api.delete_message(1, 2) is False
    failures.append(telegram_error(429, "Too Many Requests", retry=4))
    with pytest.raises(urllib.error.HTTPError):
        api.delete_message(1, 2)
    failures.append(urllib.error.URLError("down"))
    with pytest.raises(urllib.error.URLError):
        api.delete_message(1, 2)


def test_set_my_commands_scopes_the_menu_to_the_chat(api):
    api.set_my_commands([("home", "Counts and shortcuts"), ("help", "What this bot does")], 42)
    assert api.posts == [("setMyCommands", {
        "commands": [{"command": "home", "description": "Counts and shortcuts"},
                     {"command": "help", "description": "What this bot does"}],
        "scope": {"type": "chat", "chat_id": 42}})]


def telegram_error(code, description, retry=None):
    body = {"ok": False, "error_code": code, "description": description}
    if retry is not None:
        body["parameters"] = {"retry_after": retry}
    return urllib.error.HTTPError("u", code, "x", None, io.BytesIO(json.dumps(body).encode()))


def test_error_description_and_retry_after_read_one_body_any_number_of_times(monkeypatch):
    err = telegram_error(429, "Too Many Requests: retry after 9", retry=9)
    assert tgapi.retry_after(err) == 9
    assert tgapi.error_description(err) == "Too Many Requests: retry after 9"
    assert tgapi.retry_after(err) == 9
    assert tgapi.retry_after(telegram_error(400, "Bad Request")) is None
    assert tgapi.retry_after(telegram_error(429, "no parameters")) is None
    assert tgapi.error_description(urllib.error.URLError("down")) == ""
    garbled = urllib.error.HTTPError("u", 502, "x", None, io.BytesIO(b"<html>"))
    assert tgapi.error_description(garbled) == "" and tgapi.retry_after(garbled) is None

    # the edit's own "not modified" check reads the body first; the description survives it
    api = tgapi.TelegramApi("t")
    gone = telegram_error(400, "Bad Request: message to edit not found")

    def post(method, payload):
        raise gone

    monkeypatch.setattr(api, "_post", post)
    with pytest.raises(urllib.error.HTTPError) as raised:
        api.edit_message(1, 2, "x")
    assert tgapi.error_description(raised.value) == "Bad Request: message to edit not found"


def test_an_edit_that_changed_nothing_returns_none(monkeypatch):
    api = tgapi.TelegramApi("t")

    def post(method, payload):
        raise urllib.error.HTTPError("u", 400, "Bad Request", None, io.BytesIO(
            b'{"description":"Bad Request: message is not modified"}'))

    monkeypatch.setattr(api, "_post", post)
    assert api.edit_message(1, 2, "same") is None
    assert api.edit_reply_markup(1, 2) is None


def test_any_other_edit_error_is_raised(monkeypatch):
    api = tgapi.TelegramApi("t")

    def post(method, payload):
        raise urllib.error.HTTPError("u", 400, "Bad Request", None, io.BytesIO(
            b'{"description":"Bad Request: message to edit not found"}'))

    monkeypatch.setattr(api, "_post", post)
    with pytest.raises(urllib.error.HTTPError):
        api.edit_message(1, 2, "x")


def test_get_me_and_get_chat_payloads(api):
    api.get_me()
    api.get_chat(42)
    assert api.posts == [("getMe", {}), ("getChat", {"chat_id": 42})]


def test_answer_callback_carries_the_text_only_when_given(api):
    api.answer_callback("c1")
    api.answer_callback("c2", "done")
    assert api.posts == [("answerCallbackQuery", {"callback_query_id": "c1"}),
                         ("answerCallbackQuery", {"callback_query_id": "c2", "text": "done"})]


def test_esc_escapes_markup_and_renders_none_as_empty():
    assert tgapi.esc("<a> & b") == "&lt;a&gt; &amp; b"
    assert tgapi.esc(None) == ""
    assert json.dumps(tgapi.esc(5)) == '"5"'


# --- topics: a session's Telegram topic in a chat with topic mode on ---

BOT = 7000001
TOPIC = 77


class Panel:
    """The panel input client: every prompt is recorded and acked."""

    def __init__(self):
        self.typed = []

    def prompt(self, session_id, text):
        self.typed.append((session_id, text))
        return "sent"


@pytest.fixture
def topics():
    return Topics()


@pytest.fixture
def world(fake_core, topics):
    """Sessions 5 and 6 on one machine, core's topic routes and the messages lookup: a
    message id in `lookups` answers its session's reply target, any other one 404."""
    lookups = {}

    def extra(method, path, body):
        answer = topics.route(method, path, body)
        if answer is not None:
            return answer
        prefix = f"/api/telegram/messages/{OWNER}/"
        if method == "GET" and path.startswith(prefix):
            session_id = lookups.get(int(path.removeprefix(prefix)))
            if session_id is None:
                return 404, {"detail": "not found"}
            return 200, {"session_id": session_id, "origin": "platform", "state": "running",
                         "needs_input_kind": None, "open_markers": 0, "other_prompt": None}
        return None

    worlds.serve(fake_core, [worlds.machine(1, "Mac Studio")],
                 [worlds.session(5, 1), worlds.session(6, 1)], extra=extra)
    return lookups


@pytest.fixture
def tctx(tg, fake_core, world):
    return BotContext(core=CoreClient(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=Panel(), panel_url="https://panel.example", bot_id=BOT,
                      topics=True)


@pytest.fixture
def drafts(monkeypatch):
    seen = []
    monkeypatch.setattr(newsession, "handle_draft",
                        lambda ctx, message: seen.append(message["message_id"]))
    return seen


def linked_chats():
    linked = LinkedChats(None)
    linked.update([{"chat_id": OWNER, "muted": False}])
    return linked


def in_topic(update, thread=TOPIC, is_topic=True):
    """`update` with its Message in the topic `thread`; `is_topic` None leaves the flag out."""
    source = update.get("callback_query", {}).get("message") or update["message"]
    source["message_thread_id"] = thread
    if is_topic is not None:
        source["is_topic_message"] = is_topic
    return update


def topic_calls(fake_core):
    return [path for _, path, _ in fake_core.calls if path.startswith("/api/telegram/topics")]


def no_thread(tg):
    return all("message_thread_id" not in kw for kw in tg.sent())


@pytest.mark.parametrize("thread, is_topic", [
    (True, True), (0, True), (-1, True), ("7", True), (None, True),
    (TOPIC, None), (TOPIC, False)])
def test_dispatch_reads_the_topic_id_only_when_valid(tctx, tg, fake_core, monkeypatch,
                                                     thread, is_topic):
    seen = []
    real = bot.handle_update
    monkeypatch.setattr(bot, "handle_update", lambda c, u: (seen.append(c), real(c, u)))
    bot.dispatch(tctx, linked_chats(), in_topic(message("/help"), thread, is_topic))
    assert [(c.topic_id, c.tg is tg) for c in seen] == [(None, True)]
    assert [kw["text"] for kw in tg.sent()] == [bot.HELP] and no_thread(tg)
    assert topic_calls(fake_core) == []


def test_topics_off_ignores_message_thread_id(tctx, tg, fake_core, topics, drafts):
    topics.bound[(OWNER, 5)] = TOPIC
    off = replace(tctx, topics=False)
    bot.dispatch(off, linked_chats(), in_topic(message("fix the login bug")))
    bot.dispatch(off, linked_chats(), in_topic(message("/help")))
    assert drafts == [5]
    assert no_thread(tg) and topic_calls(fake_core) == []
    assert off.panel.typed == []


def test_topics_on_a_main_chat_message_is_todays_path(tctx, tg, fake_core, drafts):
    bot.dispatch(tctx, linked_chats(), message("fix the login bug"))
    assert drafts == [5]
    assert no_thread(tg) and topic_calls(fake_core) == []


def test_an_unbound_thread_without_is_topic_message_behaves_as_today(tctx, tg, fake_core,
                                                                    world, drafts):
    world[55] = 6  # the message 55 is a notice of cs-6
    update = in_topic(message("go on", reply_to_message={"message_id": 55,
                                                         "chat": {"id": OWNER}}),
                      thread=55, is_topic=None)
    bot.dispatch(tctx, linked_chats(), update)
    assert tctx.panel.typed == [(6, "go on")]
    assert [kw["text"] for kw in tg.sent()] == ["Sent to cs-6"]
    # a press whose message names a thread but is no topic message answers in the main chat
    bot.dispatch(tctx, linked_chats(), in_topic(callback("nw"), is_topic=None))
    assert tg.sent()[-1]["text"] == "New session · send the prompt"
    assert no_thread(tg) and topic_calls(fake_core) == [] and drafts == []


def test_text_in_a_bound_topic_types_into_its_session(tctx, tg, fake_core, topics, drafts):
    topics.bound[(OWNER, 5)] = TOPIC
    bot.dispatch(tctx, linked_chats(), in_topic(message("go on")))
    assert tctx.panel.typed == [(5, "go on")]
    sent = tg.sent()[-1]
    assert (sent["text"], sent["message_thread_id"], sent["reply_to"]) == (
        "Sent to cs-5", TOPIC, 5)
    assert topic_calls(fake_core) == [f"/api/telegram/topics/{OWNER}/by-id/{TOPIC}"]
    assert drafts == []


@pytest.mark.parametrize("root", [{"message_id": TOPIC},
                                  {"message_id": 1, "forum_topic_created": {"name": "cs-5"}}])
def test_a_topic_root_reply_is_not_a_reply(tctx, tg, fake_core, topics, drafts, root):
    topics.bound[(OWNER, 5)] = TOPIC
    bot.dispatch(tctx, linked_chats(), in_topic(message("go on", reply_to_message=root)))
    assert tctx.panel.typed == [(5, "go on")]
    assert not any(path.startswith("/api/telegram/messages/") for _, path, _ in fake_core.calls)
    assert drafts == []


def test_a_real_reply_in_a_topic_still_routes_as_a_reply(tctx, tg, fake_core, topics, world,
                                                        drafts):
    topics.bound[(OWNER, 5)] = TOPIC
    prompt = {"message_id": 300, "from": {"id": BOT}, "text": "cs-6 · type a message"}
    bot.dispatch(tctx, linked_chats(), in_topic(message("go on", reply_to_message=prompt)))
    world[301] = 6
    notice = {"message_id": 301, "from": {"id": BOT}, "text": "cs-6 needs input"}
    bot.dispatch(tctx, linked_chats(), in_topic(message("more", reply_to_message=notice)))
    assert tctx.panel.typed == [(6, "go on"), (6, "more")]
    assert [kw["message_thread_id"] for kw in tg.sent()] == [TOPIC, TOPIC]
    assert ("GET", f"/api/telegram/messages/{OWNER}/301", None) in fake_core.calls
    assert topic_calls(fake_core) == [] and drafts == []


def test_a_reply_to_a_non_notice_in_a_bound_topic_types_into_its_session(tctx, tg, fake_core,
                                                                         topics, drafts):
    topics.bound[(OWNER, 5)] = TOPIC
    sent_line = {"message_id": 300, "from": {"id": BOT}, "text": "Sent to cs-5"}
    bot.dispatch(tctx, linked_chats(), in_topic(message("again", reply_to_message=sent_line)))
    assert tctx.panel.typed == [(5, "again")]
    assert ("GET", f"/api/telegram/messages/{OWNER}/300", None) in fake_core.calls
    assert drafts == []


def test_a_reply_in_an_unbound_topic_is_a_draft(tctx, tg, fake_core, drafts):
    own = {"message_id": 300, "from": {"id": OWNER}, "text": "earlier"}
    bot.dispatch(tctx, linked_chats(), in_topic(message("again", reply_to_message=own)))
    assert drafts == [5]
    assert tctx.panel.typed == [] and tg.sent() == []


def test_text_in_an_unbound_topic_is_a_new_session_draft(tctx, tg, fake_core, drafts):
    bot.dispatch(tctx, linked_chats(), in_topic(message("fix the login bug")))
    assert drafts == [5]
    assert tctx.panel.typed == [] and tg.sent() == []
    assert topic_calls(fake_core) == [f"/api/telegram/topics/{OWNER}/by-id/{TOPIC}"]


def test_a_draft_card_in_an_unbound_topic_is_sent_into_it(tctx, tg, fake_core):
    fake_core_router = fake_core.router

    def router(method, path, body):
        if (method, path) == ("GET", "/api/machines"):
            return 200, {"machines": [{"id": 1, "name": "Studio", "online": True,
                                       "recent_folders": ["/x"], "accounts": [],
                                       "agents": worlds.claude_agents()}]}
        return fake_core_router(method, path, body)

    fake_core.router = router
    bot.dispatch(tctx, linked_chats(), in_topic(message("fix the login bug")))
    sent = tg.sent()
    assert [(kw["text"].split("\n")[0], kw["message_thread_id"]) for kw in sent] == [
        ("Studio: which folder?", TOPIC)]


@pytest.mark.parametrize("command", ["/home", "/sessions", "/start", "/help@mooring_test_bot"])
def test_a_command_in_a_topic_opens_its_screen_in_that_topic(tctx, tg, fake_core, topics,
                                                            command):
    topics.bound[(OWNER, 5)] = TOPIC
    bot.dispatch(tctx, linked_chats(), in_topic(message(command)))
    assert [kw["message_thread_id"] for kw in tg.sent()] == [TOPIC]
    assert tctx.panel.typed == [] and topic_calls(fake_core) == []


@pytest.mark.parametrize("text, typed, answer", [
    ("/compact", [(5, "/compact")], "Sent to cs-5"),
    ("/review-pr 12", [(5, "/review-pr 12")], "Sent to cs-5"),
    ("/nope", [(5, "/nope")], "Sent to cs-5"),
])
def test_a_slash_word_in_a_topic_is_a_prompt_to_the_session(tctx, tg, topics, text,
                                                           typed, answer):
    topics.bound[(OWNER, 5)] = TOPIC
    bot.dispatch(tctx, linked_chats(), in_topic(message(text)))
    assert tctx.panel.typed == typed
    assert [(kw["text"], kw["message_thread_id"]) for kw in tg.sent()] == [(answer, TOPIC)]


def test_model_in_a_topic_answers_use_the_model_chip(tctx, tg, topics):
    topics.bound[(OWNER, 5)] = TOPIC
    bot.dispatch(tctx, linked_chats(), in_topic(message("/model opus")))
    assert tctx.panel.typed == []
    assert [(kw["text"], kw["message_thread_id"]) for kw in tg.sent()] == [
        (replies.USE_MODEL_CHIP, TOPIC)]


def test_a_press_in_a_topic_answers_in_that_topic(tctx, tg, topics):
    topics.bound[(OWNER, 5)] = TOPIC
    bot.dispatch(tctx, linked_chats(), in_topic(callback(nav.send_card(5))))
    sent = tg.sent()
    assert len(sent) == 1 and sent[0]["text"].startswith("<b>cs-5")
    assert (sent[0]["message_thread_id"], sent[0]["reply_to"]) == (TOPIC, 9)


def test_core_down_in_a_topic_answers_core_down(tctx, tg, fake_core, drafts):
    fake_core.stop()
    bot.dispatch(tctx, linked_chats(), in_topic(message("go on")))
    assert [(kw["text"], kw["message_thread_id"]) for kw in tg.sent()] == [
        (answer_buttons.CORE_DOWN, TOPIC)]
    assert tctx.panel.typed == [] and drafts == []


def test_a_refused_topic_lookup_answers_its_reason(tctx, tg, fake_core, drafts):
    fake_core.router = lambda method, path, body: (400, {"detail": "bad <id>"})
    bot.dispatch(tctx, linked_chats(), in_topic(message("go on")))
    assert [(kw["text"], kw["message_thread_id"]) for kw in tg.sent()] == [
        ("Not sent: bad &lt;id&gt;", TOPIC)]
    assert tctx.panel.typed == [] and drafts == []


def test_media_in_a_topic_answers_no_files_in_that_topic(tctx, tg, topics):
    topics.bound[(OWNER, 5)] = TOPIC
    update = in_topic(message(None, photo=[{"file_id": "p1", "width": 9, "height": 9}]))
    bot.dispatch(tctx, linked_chats(), update)
    assert [(kw["text"], kw["message_thread_id"]) for kw in tg.sent()] == [(bot.NO_FILES, TOPIC)]
    assert tctx.panel.typed == []


def test_own_commands_are_the_menu_and_start():
    assert {name for name, _ in bot.COMMANDS} | {"start"} == bot.OWN_COMMANDS
    assert bot.is_topic_root({"message_id": TOPIC}, TOPIC)
    assert bot.is_topic_root({"message_id": 3, "forum_topic_created": {}}, TOPIC)
    assert not bot.is_topic_root({"message_id": 3, "text": "Sent to cs-5"}, TOPIC)
