"""Update routing, the owner rule, the poll loop and the Bot API payloads."""

import http.client
import io
import json
import urllib.error

import pytest

from wm_telegram import answer_buttons, bot, lists, newsession, replies, tgapi
from wm_telegram.bot import BotContext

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
        (lists, "handle_command", "list"),
    ]:
        monkeypatch.setattr(module, attr, make(label))
    return seen


def message(text="hello", chat=OWNER, **extra):
    return {"update_id": 1, "message": {"message_id": 5, "chat": {"id": chat},
                                        "text": text, **extra}}


def callback(data, chat=OWNER, actor=OWNER):
    return {"update_id": 2, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": actor},
        "message": {"message_id": 9, "chat": {"id": chat}}}}


# --- the owner rule ---

def test_a_foreign_chat_is_dropped_silently(ctx, tg, handlers):
    bot.handle_update(ctx, message(chat=999))
    # The card lives in the owner's chat but a stranger tapped it.
    bot.handle_update(ctx, callback("ans:1:2:0", chat=OWNER, actor=999))
    bot.handle_update(ctx, callback("zz", chat=999, actor=OWNER))
    assert handlers == []
    assert tg.calls == []


def test_is_owner_reads_messages_and_callbacks_only():
    assert bot.is_owner(message(), OWNER)
    assert bot.is_owner({"edited_message": {"chat": {"id": OWNER}}}, OWNER)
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
    assert [(name, args[0].get("id") or args[0].get("message_id")
             if name != "list" else args[1]) for name, args in handlers] == [
        ("answer", "cb1"), ("ns", "cb1"), ("reply", 5),
        ("list", "sessions"), ("list", "machines"), ("draft", 5)]
    assert tg.calls == []


def test_start_and_help_answer_the_fixed_text(ctx, tg, handlers):
    bot.handle_update(ctx, message("/start"))
    bot.handle_update(ctx, message("/help"))
    assert [kw["text"] for kw in tg.sent()] == [bot.HELP, bot.HELP]
    assert handlers == []
    assert len(bot.HELP.splitlines()) == 3


def test_an_unknown_command_is_not_a_draft(ctx, tg, handlers):
    bot.handle_update(ctx, message("/nope"))
    assert handlers == []
    assert tg.sent()[0]["text"] == bot.HELP


def test_an_unknown_button_is_answered(ctx, tg, handlers):
    bot.handle_update(ctx, callback("zz"))
    assert tg.calls == [("answer_callback", {"callback_id": "cb1", "text": "Unknown button"})]


def test_a_non_text_message_and_an_edit_are_ignored(ctx, tg, handlers):
    bot.handle_update(ctx, {"message": {"message_id": 1, "chat": {"id": OWNER}}})
    bot.handle_update(ctx, {"edited_message": {"message_id": 1, "chat": {"id": OWNER},
                                               "text": "edit"}})
    assert handlers == [] and tg.calls == []


# --- the stubs ---

def test_every_stub_says_not_available_yet(ctx, tg):
    msg = {"message_id": 5}
    cb = {"id": "cb1"}
    replies.handle_reply(ctx, msg)
    lists.handle_command(ctx, msg, "sessions")
    answer_buttons.handle_other_reply(ctx, msg, {})
    newsession.handle_draft(ctx, msg)
    answer_buttons.handle_answer_callback(ctx, cb)
    newsession.handle_ns_callback(ctx, cb)
    assert [kw["text"] for kw in tg.sent()] == ["Not available yet"] * 4
    assert all(kw["reply_to"] == 5 for kw in tg.sent())
    answers = [kw for name, kw in tg.calls if name == "answer_callback"]
    assert answers == [{"callback_id": "cb1", "text": "Not available yet"}] * 2


def test_the_panel_input_stub_is_offline():
    from wm_telegram.panel_input import PanelInput
    panel = PanelInput("http://panel:8001", "tok")
    assert panel.send_text(1, "x") == "offline"
    assert panel.send_keys(1, "\r") == "offline"


# --- the poll loop ---

def run_loop(ctx, log, passes=1):
    state = {"n": 0}

    def stop():
        state["n"] += 1
        return state["n"] > passes

    bot.poll_loop(ctx, stop, log=log.append)


def test_a_handler_error_is_logged_without_the_message_text(ctx, tg, monkeypatch):
    def boom(_ctx, _message):
        raise RuntimeError("SECRET-TEXT")

    monkeypatch.setattr(newsession, "handle_draft", boom)
    seen = []
    monkeypatch.setattr(lists, "handle_command", lambda *a: seen.append(a))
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


def test_answer_callback_carries_the_text_only_when_given(api):
    api.answer_callback("c1")
    api.answer_callback("c2", "done")
    assert api.posts == [("answerCallbackQuery", {"callback_query_id": "c1"}),
                         ("answerCallbackQuery", {"callback_query_id": "c2", "text": "done"})]


def test_esc_escapes_markup_and_renders_none_as_empty():
    assert tgapi.esc("<a> & b") == "&lt;a&gt; &amp; b"
    assert tgapi.esc(None) == ""
    assert json.dumps(tgapi.esc(5)) == '"5"'
