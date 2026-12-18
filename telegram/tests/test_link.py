"""Linked chats: who the bot serves, what an unlinked private chat gets, and the command menu of
each chat that joins the linked set."""

import logging

import pytest
from fake_core import CODE, BotConfig

from wm_telegram import bot, home, link
from wm_telegram import main as tg_main
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.holder import BotHolder
from wm_telegram.link import LinkedChats

OWNER = 42
STRANGER = 555
TOKEN = "7000001:" + "A" * 35
CODE_TEXT = ("<b>Link this chat to Mooring</b>\n"
             f"Code: <code>{CODE}</code>\n"
             "Enter it in Mooring's panel: Settings &gt; Telegram &gt; Link a chat. "
             "It works once, within 10 minutes.")
RATE_TEXT = "A code was sent a moment ago - use that one, or try again in a few minutes."
NOT_LINKED = "This chat is not linked to Mooring. Send /start to get a link code."


class Clock:
    def __init__(self):
        self.now = 5000.0

    def __call__(self):
        return self.now


@pytest.fixture
def world(fake_core, tg):
    config = BotConfig(token=TOKEN, chats=[OWNER])
    fake_core.router = config.route
    core = Core(fake_core.url, "t", timeout=2)
    clock, new = Clock(), []
    linked = LinkedChats(core, on_new=new.append, clock=clock)
    linked.refresh()
    ctx = BotContext(core=core, tg=tg, chat_id=0, panel=None, panel_url="https://p",
                     bot_id=7000001)
    fake_core.calls.clear()
    return {"config": config, "linked": linked, "ctx": ctx, "clock": clock, "new": new,
            "core": fake_core}


def dispatch(world, update):
    bot.dispatch(world["ctx"], world["linked"], update)


def message(text, chat=STRANGER, kind="private", sender=None, **chat_fields):
    return {"update_id": 1, "message": {
        "message_id": 7, "chat": {"id": chat, "type": kind, **chat_fields},
        "from": {"id": chat if sender is None else sender}, "text": text}}


def callback(chat=STRANGER, kind="private", data="h"):
    return {"update_id": 2, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": chat},
        "message": {"message_id": 9, "chat": {"id": chat, "type": kind}}}}


def core_paths(world):
    return [path for _, path, _ in world["core"].calls]


@pytest.mark.parametrize("text", ["/start", "/start s42", "/start@mooring_bot"])
def test_start_in_an_unlinked_private_chat_sends_the_code_text(world, tg, caplog, text):
    caplog.set_level(logging.INFO, logger="wm-telegram")
    dispatch(world, message(text, first_name="Ann", last_name="Lee", username="ann"))
    assert world["config"].codes == [{"chat_id": STRANGER, "title": "Ann Lee (@ann)"}]
    assert [(kw["chat_id"], kw["text"], kw["parse_mode"]) for kw in tg.sent()] == [
        (STRANGER, CODE_TEXT, "HTML")]
    lines = [r.getMessage() for r in caplog.records]
    assert lines == ["link code sent"]


def test_a_chat_title_reads_as_telegram_gives_the_name():
    assert link.chat_title({"id": 1, "first_name": "Ann"}) == "Ann"
    assert link.chat_title({"id": 1, "first_name": "Ann", "username": "ann"}) == "Ann (@ann)"
    assert link.chat_title({"id": 1, "first_name": " ", "last_name": ""}) == "Chat 1"


def test_start_again_within_60s_or_past_the_cap_gets_the_rate_text(world, tg):
    world["config"].code_answer = (429, {"detail": RATE_TEXT})
    dispatch(world, message("/start", first_name="Ann"))
    assert [kw["text"] for kw in tg.sent()] == [RATE_TEXT]


def test_a_start_core_cannot_answer_says_so(world, tg, fake_core):
    fake_core.stop()
    dispatch(world, message("/start", first_name="Ann"))
    assert [kw["text"] for kw in tg.sent()] == [
        "Mooring's server is unreachable - send /start again"]


@pytest.mark.parametrize("update", [
    message("/start", chat=-100, kind="group", sender=STRANGER),
    message("/start", chat=-1001, kind="supergroup", sender=STRANGER),
    message("/start", chat=-1002, kind="channel", sender=STRANGER),
    message("/start", chat=OWNER, kind="group"),
    message("hello", chat=-100, kind="group", sender=OWNER),
    message("/start", chat=STRANGER, sender=OWNER),
    callback(chat=-100, kind="group"),
    callback(chat=OWNER, kind="supergroup"),
    {"update_id": 3, "channel_post": {"message_id": 1, "chat": {"id": -1002, "type": "channel"},
                                      "text": "/start"}},
    {"update_id": 4, "my_chat_member": {"chat": {"id": -100, "type": "group"}}},
], ids=["group", "supergroup", "channel", "owner-id-group", "owner-in-a-group",
        "forwarded-sender", "group-press", "supergroup-press", "channel-post", "member"])
def test_groups_supergroups_channels_ignored(world, tg, update):
    dispatch(world, update)
    assert tg.calls == []
    assert core_paths(world) == []


def test_a_word_ending_in_start_is_no_start(world, tg):
    dispatch(world, message("xstart"))
    assert [kw["text"] for kw in tg.sent()] == [NOT_LINKED]
    assert world["config"].codes == []


def test_unlinked_message_answered_at_most_once_an_hour(world, tg, caplog):
    caplog.set_level(logging.INFO, logger="wm-telegram")
    dispatch(world, message("hello"))
    world["clock"].now += 600
    dispatch(world, message("are you there"))
    dispatch(world, message("/home"))
    assert [kw["text"] for kw in tg.sent()] == [NOT_LINKED]
    world["clock"].now += 3000
    dispatch(world, message("hello again"))
    assert [kw["text"] for kw in tg.sent()] == [NOT_LINKED] * 2
    assert [kw["chat_id"] for kw in tg.sent()] == [STRANGER] * 2
    assert [r.getMessage() for r in caplog.records] == ["refused an unlinked chat"] * 2
    assert world["config"].codes == []


def test_unlinked_callback_toast_without_a_core_call(world, tg):
    dispatch(world, callback(data="h"))
    assert tg.calls == [("answer_callback", {"callback_id": "cb1",
                                             "text": "This chat is not linked to Mooring"})]
    assert core_paths(world) == []


def test_refresh_before_refuse_accepts_a_chat_linked_a_moment_ago(world, tg, monkeypatch):
    opened = []
    monkeypatch.setattr(home, "open", lambda ctx: opened.append(ctx.chat_id))
    world["config"].chats.append({"chat_id": STRANGER, "muted": False})
    dispatch(world, message("/start"))
    assert opened == [STRANGER]
    assert world["config"].codes == [] and tg.sent() == []
    assert core_paths(world) == ["/api/telegram/config"]
    dispatch(world, message("/home"))  # now cached: no second read
    assert opened == [STRANGER] * 2 and core_paths(world) == ["/api/telegram/config"]


def test_a_flood_from_strangers_costs_one_core_read_per_floor(world, tg):
    for stranger in range(1000, 1100):
        dispatch(world, message("hello", chat=stranger))
    assert core_paths(world) == ["/api/telegram/config"]
    assert len(tg.sent()) == 100  # each stranger still gets the not-linked line once
    world["clock"].now += link.LOOKUP_FLOOR_SECONDS
    world["config"].chats.append({"chat_id": 1000, "muted": False})
    assert world["linked"].contains(1000)
    assert core_paths(world) == ["/api/telegram/config"] * 2


def test_each_linked_chat_is_served_in_its_own_chat(world, tg):
    world["config"].chats.append({"chat_id": STRANGER, "muted": True})
    world["linked"].refresh()
    dispatch(world, message("/help", chat=OWNER))
    dispatch(world, message("/help", chat=STRANGER))
    assert [(kw["chat_id"], kw["text"]) for kw in tg.sent()] == [
        (OWNER, bot.HELP), (STRANGER, bot.HELP)]


def test_a_reply_in_a_second_chat_is_looked_up_in_that_chat(world, tg):
    world["config"].chats.append({"chat_id": STRANGER, "muted": False})
    world["linked"].refresh()
    world["core"].reply("GET", f"/api/telegram/messages/{STRANGER}/77", 404,
                        {"detail": "not found"})
    reply = message("fix it")
    reply["message"]["reply_to_message"] = {"message_id": 77, "text": "Fix login bug is done"}
    dispatch(world, reply)
    assert f"/api/telegram/messages/{STRANGER}/77" in core_paths(world)
    assert tg.sent() and {kw["chat_id"] for kw in tg.sent()} == {STRANGER}


def test_an_unlinked_chat_is_dropped_from_the_set(world, tg):
    world["config"].chats = []
    world["linked"].refresh()
    dispatch(world, callback(chat=OWNER))
    assert tg.calls == [("answer_callback", {"callback_id": "cb1",
                                             "text": "This chat is not linked to Mooring"})]


def test_commands_registered_once_per_new_chat(world, tg):
    held = BotHolder(make_client=lambda _token: tg)
    held.swap(TOKEN, 7000001, 1)
    linked = LinkedChats(world["ctx"].core,
                         on_new=lambda chat: tg_main.register_commands(held.client(), chat))
    linked.refresh()
    world["config"].chats.append({"chat_id": STRANGER, "muted": False})
    linked.refresh()
    linked.refresh()
    linked.use_env_chat(STRANGER)  # already linked: not new
    world["config"].chats = [{"chat_id": OWNER, "muted": False}]
    linked.refresh()
    menus = [kw["chat_id"] for name, kw in tg.calls if name == "set_my_commands"]
    assert menus == [OWNER, STRANGER]
    linked.use_env_chat(None)
    world["config"].chats.append({"chat_id": STRANGER, "muted": False})
    linked.refresh()  # it left the set, so it is new again
    assert [kw["chat_id"] for name, kw in tg.calls if name == "set_my_commands"] == [
        OWNER, STRANGER, STRANGER]
