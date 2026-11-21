"""The /sessions and /machines lists and the account Switch buttons."""

import pytest
from fake_core import FakeCore

from wm_telegram import bot, delivery, lists
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.lists import SEP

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


def command(text):
    return {"update_id": 1, "message": {"message_id": 5, "chat": {"id": OWNER},
                                        "from": {"id": OWNER}, "text": text}}


def press(data):
    return {"update_id": 2, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": OWNER},
        "message": {"message_id": 9, "chat": {"id": OWNER}}}}


def session(i, **extra):
    row = {"id": i, "title": None, "cwd": f"/Users/me/dev/proj{i}", "meta": {},
           "state": "running", "display_state": "running", "machine_name": "Mac Studio"}
    return {**row, **extra}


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


def test_sessions_and_machines_lists(ctx, core, tg):
    rows = [session(1, meta={"label": "Login <fix>"}, title="ignored"),
            session(2, title="Refactor & tidy"),
            session(3, state="needs_input", display_state="unknown - machine offline",
                    machine_name="MacBook")]
    rows += [session(i) for i in range(4, 26)]
    core.reply("GET", "/api/sessions", 200, {"sessions": rows})
    bot.handle_update(ctx, command("/sessions"))
    assert core.calls[0][:2] == ("GET", "/api/sessions?view=active")
    sent = tg.sent()[-1]
    lines = sent["text"].split("\n")
    assert lines[:4] == [
        "cs-1 · Login &lt;fix&gt; · running · Mac Studio",
        "cs-2 · Refactor &amp; tidy · running · Mac Studio",
        "cs-3 · proj3 · unknown - machine offline · MacBook",
        "cs-4 · proj4 · running · Mac Studio",
    ]
    assert len(lines) == 21 and lines[-1] == "and 5 more - open the panel"
    buttons = sent["reply_markup"]["inline_keyboard"]
    assert len(buttons) == 20 and all(len(row) == 1 for row in buttons)
    assert buttons[0] == [{"text": "Open cs-1", "url": "https://panel.example/sessions/1"}]
    assert buttons[19][0]["url"] == "https://panel.example/sessions/20"
    assert sent["reply_to"] == 5

    core.reply("GET", "/api/sessions", 200, {"sessions": []})
    bot.handle_update(ctx, command("/sessions"))
    assert tg.sent()[-1]["text"] == "No active sessions"
    assert tg.sent()[-1]["reply_markup"] is None

    core.reply("GET", "/api/machines", 200, {"machines": [STUDIO, BOOK, AIR]})
    bot.handle_update(ctx, command("/machines"))
    sent = tg.sent()[-1]
    assert sent["text"].split("\n") == [
        "Mac Studio · online · active #2 b@example.com · cswap auto",
        "Mac&lt;Book&gt; · offline",
        "Air · online · active #1 home",
    ]
    assert sent["reply_markup"] == {"inline_keyboard": [
        [{"text": "Mac Studio: #1", "callback_data": "sw:1:1"},
         {"text": "Mac Studio: #3", "callback_data": "sw:1:3"}],
        [{"text": "Air: #2", "callback_data": "sw:3:2"}],
    ]}


def test_lists_say_when_core_is_down(ctx, core, tg):
    core.stop()
    lists.handle_command(ctx, command("/sessions")["message"], "sessions")
    lists.handle_command(ctx, command("/machines")["message"], "machines")
    assert [kw["text"] for kw in tg.sent()] == ["Core is unreachable"] * 2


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
        {"text": "Cancel", "callback_data": "swx"}]]}

    bot.handle_update(ctx, press("swc:1:3"))
    posts = [(path, body) for method, path, body in core.calls if method == "POST"]
    assert posts == [("/api/machines/1/switch-account", {"account": 3})]
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"] == "Switching Mac Studio to #3 - sent"
    assert edit["reply_markup"] is None

    bot.handle_update(ctx, press("sw:3:2"))  # no other sessions: the short warning
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"] == "Switching Air to #2."

    bot.handle_update(ctx, press("swx"))
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    assert edit["text"] == "Cancelled" and edit["reply_markup"] is None

    # Every press is answered, so no button keeps spinning.
    assert [kw["callback_id"] for name, kw in tg.calls if name == "answer_callback"] == ["cb1"] * 4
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
    bot.handle_update(ctx, command("/machines"))
    data = every_callback_data(tg.sent()[-1]["reply_markup"])
    bot.handle_update(ctx, press("sw:2147483647:99"))
    edit = [kw for name, kw in tg.calls if name == "edit_message"][-1]
    data += every_callback_data(edit["reply_markup"])
    assert data == ["sw:2147483647:99", "swc:2147483647:99", "swx"]
    assert all(len(d.encode("utf-8")) < 64 for d in data)


def test_long_titles_and_machine_names_keep_sessions_under_telegrams_cap(ctx, core, tg):
    rows = [session(i, title="t" * 500, machine_name="m" * 300) for i in range(1, 26)]
    core.reply("GET", "/api/sessions", 200, {"sessions": rows})
    bot.handle_update(ctx, command("/sessions"))
    text = tg.sent()[-1]["text"]
    assert len(text) <= delivery.MESSAGE_LIMIT
    assert text.split("\n")[0] == SEP.join(["cs-1", "t" * 57 + "...", "running", "m" * 57 + "..."])


def test_a_double_tap_on_switch_posts_once(ctx, core, tg):
    core.reply("GET", "/api/machines", 200, {"machines": [STUDIO]})
    core.reply("POST", "/api/machines/1/switch-account", 201, {"command_id": "c-1"})
    bot.handle_update(ctx, press("swc:1:3"))
    bot.handle_update(ctx, press("swc:1:3"))
    assert len([1 for method, _, _ in core.calls if method == "POST"]) == 1
    assert [kw["text"] for name, kw in tg.calls if name == "answer_callback"] == [
        None, "Already sent"]
    edits = [kw["text"] for name, kw in tg.calls if name == "edit_message"]
    assert edits == ["Switching Mac Studio to #3 - sent"]
