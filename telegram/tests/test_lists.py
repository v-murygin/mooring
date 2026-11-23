"""The account Switch buttons."""

import pytest
from fake_core import FakeCore

from wm_telegram import bot, lists
from wm_telegram.bot import BotContext
from wm_telegram.core import Core

OWNER = 42
TOKEN = "telegram-token-for-tests"


@pytest.fixture
def core():
    fake = FakeCore().start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture(autouse=True)
def fresh_switched():
    lists._switched.clear()


@pytest.fixture
def ctx(core, tg):
    return BotContext(core=Core(core.url, TOKEN, timeout=2), tg=tg, chat_id=OWNER, panel=None,
                      panel_url="https://panel.example/")


def press(data):
    return {"update_id": 2, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": OWNER},
        "message": {"message_id": 9, "chat": {"id": OWNER}}}}


def account(number, email=None, alias=None, active=False):
    return {"number": number, "email": email, "alias": alias, "active": active,
            "usage": None, "login_expires_at": None}


STUDIO = {"id": 1, "name": "Mac Studio", "online": True, "non_ended_sessions": 3,
          "cswap_auto": True, "accounts": {
              "active": 2, "auto_running": True,
              "accounts": [account(1, "a@example.com"),
                           account(2, "b@example.com", "work", active=True),
                           account(3, alias="spare")]}}
BOOK = {"id": 2, "name": "Mac<Book>", "online": False, "non_ended_sessions": 0,
        "cswap_auto": None, "accounts": None}
AIR = {"id": 3, "name": "Air", "online": True, "non_ended_sessions": 0, "cswap_auto": False,
       "accounts": {"active": 1, "auto_running": False,
                    "accounts": [account(1, alias="home", active=True), account(2, "c@x.io")]}}


def every_callback_data(markup):
    return [b["callback_data"] for row in (markup or {}).get("inline_keyboard", [])
            for b in row if "callback_data" in b]


def test_switch_asks_with_the_warning_then_switches_once(ctx, core, tg):
    core.reply("GET", "/api/machines", 200, {"machines": [STUDIO, BOOK, AIR]})
    core.reply("POST", "/api/machines/1/switch-account", 201, {"command_id": "c-1"})

    bot.handle_update(ctx, press("sw:1:3"))
    assert not any(method == "POST" for method, _, _ in core.calls)
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["message_id"] == 9
    assert edit["text"] == ("Switching Mac Studio to #3 also switches its 3 other running "
                            "sessions, including ones you started yourself.")
    assert edit["reply_markup"] == {"inline_keyboard": [[
        {"text": "Switch", "callback_data": "swc:1:3"},
        {"text": "Cancel", "callback_data": "swx:1"}]]}

    bot.handle_update(ctx, press("swc:1:3"))
    posts = [(path, body) for method, path, body in core.calls if method == "POST"]
    assert posts == [("/api/machines/1/switch-account", {"account": 3})]
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"].startswith("Switching to #3 - sent\n<b>Mac Studio</b> · online")
    assert {"m:1", "ml", "h"} <= set(every_callback_data(edit["reply_markup"]))

    bot.handle_update(ctx, press("sw:3:2"))  # no other sessions: the short warning
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"] == "Switching Air to #2."


    # Every press is answered, so no button keeps spinning.
    assert [kw["callback_id"] for name, kw in tg.calls if name == "answer_callback"] == ["cb1"] * 3
    assert len([1 for method, _, _ in core.calls if method == "POST"]) == 1


def test_a_refused_switch_says_why(ctx, core, tg):
    core.reply("GET", "/api/machines", 200, {"machines": [STUDIO]})
    core.reply("POST", "/api/machines/1/switch-account", 404, {"detail": "machine <gone>"})
    bot.handle_update(ctx, press("swc:1:3"))
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"] == "Not switched: machine &lt;gone&gt;"

    bot.handle_update(ctx, press("sw:7:1"))  # a machine core no longer lists
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"] == "Not switched: machine not found"
    assert len([1 for method, _, _ in core.calls if method == "POST"]) == 1


def test_a_switch_core_cannot_answer_says_tethers_server(ctx, core, tg):
    core.stop()
    bot.handle_update(ctx, press("swc:1:3"))
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"] == "Tether's server is unreachable - not switched"


def test_a_malformed_switch_button_is_refused(ctx, core, tg):
    for data in ("sw:x:1", "swc:1", "sw:1:2:3", "swz"):
        bot.handle_update(ctx, press(data))
    assert core.calls == []
    assert [kw["text"] for name, kw in tg.calls if name == "answer_callback"] == (
        ["Unknown button"] * 4)


def test_switch_callback_data_stays_under_64_bytes(ctx, core, tg):
    big = {"id": 2147483647, "name": "M" * 60, "online": True, "non_ended_sessions": 1,
           "cswap_auto": False, "accounts": {
               "active": 1, "auto_running": False,
               "accounts": [account(1, active=True), account(99, "z@example.com")]}}
    core.reply("GET", "/api/machines", 200, {"machines": [big]})
    bot.handle_update(ctx, press("sw:2147483647:99"))
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    data = every_callback_data(edit["reply_markup"])
    assert data == ["swc:2147483647:99", "swx:2147483647"]
    assert all(len(d.encode("utf-8")) < 64 for d in data)


def test_a_double_tap_on_switch_posts_once(ctx, core, tg):
    core.reply("GET", "/api/machines", 200, {"machines": [STUDIO]})
    core.reply("POST", "/api/machines/1/switch-account", 201, {"command_id": "c-1"})
    bot.handle_update(ctx, press("swc:1:3"))
    bot.handle_update(ctx, press("swc:1:3"))
    assert len([1 for method, _, _ in core.calls if method == "POST"]) == 1
    assert [kw["text"] for name, kw in tg.calls if name == "answer_callback"] == [
        None, "Already sent"]
    edits = [kw["text"] for name, kw in tg.calls if name == "edit_message"]
    assert len(edits) == 1 and edits[0].startswith("Switching to #3 - sent\n")


def test_a_later_switch_from_the_same_card_posts_again(ctx, core, tg):
    core.reply("GET", "/api/machines", 200, {"machines": [STUDIO]})
    core.reply("GET", "/api/sessions", 200, {"sessions": []})
    core.reply("POST", "/api/machines/1/switch-account", 201, {"command_id": "c-1"})
    bot.handle_update(ctx, press("swc:1:3"))
    bot.handle_update(ctx, press("sw:1:3"))
    bot.handle_update(ctx, press("swc:1:3"))
    bot.handle_update(ctx, press("swc:1:3"))
    assert len([1 for method, _, _ in core.calls if method == "POST"]) == 2
    assert [kw["text"] for name, kw in tg.calls if name == "answer_callback"][-1] == "Already sent"


def test_cancel_returns_to_the_machine_card(ctx, core, tg):
    core.reply("GET", "/api/machines", 200, {"machines": [STUDIO]})
    core.reply("GET", "/api/sessions", 200, {"sessions": []})
    bot.handle_update(ctx, press("swx:1"))
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"].startswith("<b>Mac Studio</b> · online")
    assert "Cancelled" not in edit["text"]
    assert "m:1" in every_callback_data(edit["reply_markup"])
    assert not any(method == "POST" for method, _, _ in core.calls)
    assert [kw["text"] for name, kw in tg.calls if name == "answer_callback"] == [None]


def test_a_bare_swx_from_an_old_card_shows_the_machines_list(ctx, core, tg):
    core.reply("GET", "/api/machines", 200, {"machines": [STUDIO, BOOK]})
    bot.handle_update(ctx, press("swx"))
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"].startswith("<b>Machines</b>\n<b>Mac Studio</b>")
    assert every_callback_data(edit["reply_markup"]) == ["m:1", "m:2", "h"]


def test_an_out_of_range_cancel_is_refused(ctx, core, tg):
    for data in ("swx:0", "swx:2147483648", "swx:", "swx:x"):
        bot.handle_update(ctx, press(data))
    assert core.calls == []
    assert [kw["text"] for name, kw in tg.calls if name == "answer_callback"] == (
        ["Unknown button"] * 4)
