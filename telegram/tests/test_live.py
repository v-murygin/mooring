"""The Stop button of a live status message: it asks in place, stops once per ask, and gives
the message its Stop button back."""

import pytest

from wm_telegram import bot, nav
from wm_telegram.bot import BotContext
from wm_telegram.core import Core

OWNER = 42
PANEL = "https://panel.example"
STOP_ROW = [{"text": "Stop", "callback_data": "lx:7", "style": "danger"}]
LINK_ROW = [{"text": "Show session", "callback_data": "sc:7"},
            {"text": "Open in panel", "url": f"{PANEL}/sessions/7"}]


@pytest.fixture
def ctx(fake_core, tg):
    return BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url=PANEL)


def press(data, cb_id="cb1", message_id=300):
    return {"callback_query": {"id": cb_id, "data": data, "from": {"id": OWNER},
                               "message": {"message_id": message_id, "chat": {"id": OWNER}}}}


def markups(tg):
    return [kw["reply_markup"] for name, kw in tg.calls if name == "edit_reply_markup"]


def answers(tg):
    return [kw["text"] for name, kw in tg.calls if name == "answer_callback"]


def stops(fake_core):
    return [path for method, path, _ in fake_core.calls if method == "POST"]


def test_the_codes_parse_and_fit():
    assert nav.parse(nav.live_stop(7)) == nav.Route("lx", {"s": 7})
    assert nav.parse(nav.live_stop(7, confirm=True)) == nav.Route("lxc", {"s": 7})
    assert nav.parse(nav.live_cancel(7)) == nav.Route("lxn", {"s": 7})
    assert len(nav.live_stop(nav.ID_MAX, confirm=True)) < nav.MAX_BYTES


def test_stop_asks_in_place_then_stops_once_and_gives_the_button_back(ctx, tg, fake_core):
    fake_core.router = lambda method, path, body: (201, {"command_id": "c1"})
    bot.handle_update(ctx, press("lx:7"))
    assert stops(fake_core) == []
    assert markups(tg) == [{"inline_keyboard": [[
        {"text": "Stop cs-7", "callback_data": "lxc:7", "style": "danger"},
        {"text": "Cancel", "callback_data": "lxn:7"}]]}]
    assert answers(tg) == [None]

    bot.handle_update(ctx, press("lxc:7", cb_id="cb2"))
    bot.handle_update(ctx, press("lxc:7", cb_id="cb3"))  # a double tap
    assert stops(fake_core) == ["/api/sessions/7/stop"]
    assert markups(tg)[-1] == {"inline_keyboard": [STOP_ROW, LINK_ROW]}
    assert answers(tg)[1:] == ["Stop sent", "Already sent"]

    bot.handle_update(ctx, press("lx:7", cb_id="cb4"))  # asking again asks anew
    bot.handle_update(ctx, press("lxc:7", cb_id="cb5"))
    assert len(stops(fake_core)) == 2


def test_cancel_gives_the_button_back(ctx, tg, fake_core):
    bot.handle_update(ctx, press("lx:7"))
    bot.handle_update(ctx, press("lxn:7", cb_id="cb2"))
    assert markups(tg)[-1] == {"inline_keyboard": [STOP_ROW, LINK_ROW]}
    assert stops(fake_core) == [] and answers(tg) == [None, None]


def test_a_refusal_is_toasted_and_core_down_keeps_the_confirm(ctx, tg, fake_core):
    fake_core.router = lambda method, path, body: (
        409, {"detail": "The session has already ended"})
    bot.handle_update(ctx, press("lxc:7"))
    assert answers(tg) == ["The session has already ended"]
    assert markups(tg)[-1] == {"inline_keyboard": [STOP_ROW, LINK_ROW]}
    fake_core.stop()
    tg.calls.clear()
    bot.handle_update(ctx, press("lxc:7", cb_id="cb2"))
    assert answers(tg) == ["Mooring's server is unreachable - not stopped"]
    assert markups(tg) == []
