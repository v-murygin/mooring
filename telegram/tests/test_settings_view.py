"""The Settings screen: quiet hours presets and a level per notification kind."""

import pytest
from fake_core import FakeCore

from wm_telegram import bot, nav, settings_view
from wm_telegram.bot import BotContext
from wm_telegram.core import Core

OWNER = 42
KINDS = ["needs_input", "failed", "report", "paused", "machine_down", "machine_back",
         "restarted", "command_not_done", "watchdog", "schedule", "schedule_missed",
         "remote_action", "live"]


@pytest.fixture
def core():
    fake = FakeCore().start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def ctx(core, tg):
    return BotContext(core=Core(core.url, "token-for-tests", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url="https://panel.example/", bot_id=777)


def answer(quiet=None, now=False, watching=True, **levels):
    kinds = {k: "normal" for k in KINDS}
    kinds.update(levels)
    return {"settings": {"quiet": quiet, "kinds": kinds, "watching": watching}, "quiet_now": now,
            "tz": "America/New_York"}


def serve(core, state, put=None):
    """GET answers `state`; PUT answers `put` (default: the state it was given)."""
    def router(method, path, body):
        if path != "/api/telegram/settings":
            return None
        if method == "GET":
            return 200, state
        return put if put is not None else (200, state)
    core.router = router


def press(data, message_id=9):
    return {"update_id": 2, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": OWNER},
        "message": {"message_id": message_id, "chat": {"id": OWNER}}}}


def last_edit(tg):
    return [kw for name, kw in tg.calls if name == "edit_message"][-1]


def answers(tg):
    return [kw["text"] for name, kw in tg.calls if name == "answer_callback"]


def puts(core):
    return [body for method, _p, body in core.calls if method == "PUT"]


def buttons(markup):
    return [(b["text"], b["callback_data"]) for row in markup["inline_keyboard"] for b in row]


def test_settings_render_quiet_and_every_kind(core, ctx, tg):
    serve(core, answer({"start": "22:00", "end": "08:00"}, now=True, paused="silent",
                       report="off"))
    settings_view.open(ctx)
    sent = tg.sent()[0]
    assert "<b>Quiet hours</b> 22:00-08:00 New York · quiet now" in sent["text"]
    assert "normal = as Mooring sends it" in sent["text"]
    rows = sent["reply_markup"]["inline_keyboard"]
    assert [b["text"] for b in rows[0]] == ["Off", "• 22-08", "23-07", "00-08"]
    assert [b["callback_data"] for b in rows[0]] == ["cf:q:0", "cf:q:1", "cf:q:2", "cf:q:3"]
    kind_rows = buttons({"inline_keyboard": rows[1:-2]})
    assert [d for _t, d in kind_rows] == [f"cf:k:{c}" for c in nav.KINDS]
    assert ("Paused at limit: silent", "cf:k:p") in kind_rows
    assert ("Reports: off", "cf:k:r") in kind_rows
    assert ("Needs input: normal", "cf:k:n") in kind_rows
    assert ("Agent watchdog: normal", "cf:k:w") in kind_rows
    assert rows[-2] == [{"text": "Quiet while I watch in the panel: on", "callback_data": "cf:w"}]
    assert rows[-1] == [{"text": "Home", "callback_data": "h"}]
    assert all(len(d.encode()) < 64 for _t, d in buttons(sent["reply_markup"]))


def test_settings_lists_two_new_kinds(core, ctx, tg):
    serve(core, answer(schedule="silent"))
    settings_view.open(ctx)
    kind_rows = buttons({"inline_keyboard": tg.sent()[0]["reply_markup"]["inline_keyboard"][1:-2]})
    assert kind_rows[-5:-1] == [("Scheduled runs: silent", "cf:k:t"),
                                ("Scheduled run missed: normal", "cf:k:u"),
                                ("Remote actions: normal", "cf:k:a"),
                                ("Live status: normal", "cf:k:l")]
    assert nav.KINDS["t"] == "schedule" and nav.KINDS["u"] == "schedule_missed"
    # neither is never-off: both cycle through off, as core allows
    bot.handle_update(ctx, press("cf:k:t"))
    serve(core, answer(schedule_missed="silent"))
    bot.handle_update(ctx, press("cf:k:u"))
    assert puts(core) == [{"kinds": {"schedule": "off"}}, {"kinds": {"schedule_missed": "off"}}]


def test_a_preset_press_puts_the_window(core, ctx, tg):
    window = {"start": "23:00", "end": "07:00"}
    serve(core, answer(), put=(200, answer(window)))
    bot.handle_update(ctx, press("cf:q:2"))
    assert puts(core) == [{"quiet": window}]
    edit = last_edit(tg)
    assert "23:00-07:00" in edit["text"]
    assert ("• 23-07", "cf:q:2") in buttons(edit["reply_markup"])
    bot.handle_update(ctx, press("cf:q:0"))
    assert puts(core)[-1] == {"quiet": None}


@pytest.mark.parametrize("start,expected", [("normal", "silent"), ("silent", "off"),
                                            ("off", "normal")])
def test_a_kind_press_cycles_its_level(core, ctx, tg, start, expected):
    serve(core, answer(report=start))
    bot.handle_update(ctx, press("cf:k:r"))
    assert puts(core) == [{"kinds": {"report": expected}}]


@pytest.mark.parametrize("code,kind", [("n", "needs_input"), ("f", "failed"),
                                       ("d", "machine_down")])
def test_never_off_kinds_cycle_normal_and_silent_only(core, ctx, tg, code, kind):
    serve(core, answer(**{kind: "normal"}))
    bot.handle_update(ctx, press(f"cf:k:{code}"))
    serve(core, answer(**{kind: "silent"}))
    bot.handle_update(ctx, press(f"cf:k:{code}"))
    assert puts(core) == [{"kinds": {kind: "silent"}}, {"kinds": {kind: "normal"}}]


def test_a_refused_put_is_toasted(core, ctx, tg):
    serve(core, answer(), put=(400, {"detail": "report cannot be off"}))
    bot.handle_update(ctx, press("cf:k:r"))
    assert answers(tg) == ["report cannot be off"]
    assert not [1 for name, _kw in tg.calls if name == "edit_message"]


def test_core_down_leaves_settings_unchanged(core, ctx, tg):
    core.stop()
    bot.handle_update(ctx, press("cf:k:r"))
    bot.handle_update(ctx, press("cf:q:1"))
    assert answers(tg) == [settings_view.CORE_DOWN, settings_view.CORE_DOWN]
    assert settings_view.CORE_DOWN == "Mooring's server is unreachable - settings unchanged"
    assert not [1 for name, _kw in tg.calls if name == "edit_message"]
    bot.handle_update(ctx, press("cf"))
    edit = last_edit(tg)
    assert "settings unchanged" in edit["text"]
    assert ("Retry", "cf") in buttons(edit["reply_markup"])


@pytest.mark.parametrize("start,expected", [(True, False), (False, True)])
def test_the_watching_press_flips_it(core, ctx, tg, start, expected):
    serve(core, answer(watching=start), put=(200, answer(watching=expected)))
    bot.handle_update(ctx, press("cf:w"))
    assert puts(core) == [{"watching": expected}]
    label = f"Quiet while I watch in the panel: {'on' if expected else 'off'}"
    assert (label, "cf:w") in buttons(last_edit(tg)["reply_markup"])


def test_an_older_core_without_watching_gets_no_watching_row(core, ctx, tg):
    state = answer()
    del state["settings"]["watching"]
    serve(core, state)
    settings_view.open(ctx)
    rows = tg.sent()[0]["reply_markup"]["inline_keyboard"]
    assert "cf:w" not in [d for _t, d in buttons({"inline_keyboard": rows})]
    assert rows[-2] == [{"text": "Pull requests: normal", "callback_data": "cf:k:g"}]
    assert rows[-1] == [{"text": "Home", "callback_data": "h"}]


def test_settings_list_pull_requests_and_press_cycles_them(core, ctx, tg):
    serve(core, answer(pr="silent"))
    settings_view.open(ctx)
    kind_rows = buttons({"inline_keyboard": tg.sent()[0]["reply_markup"]["inline_keyboard"][1:-2]})
    assert kind_rows[-1] == ("Pull requests: silent", "cf:k:g")
    assert nav.KINDS["g"] == "pr"
    bot.handle_update(ctx, press("cf:k:g"))
    assert puts(core) == [{"kinds": {"pr": "off"}}]


def test_settings_say_whether_topic_mode_is_on(core, ctx, tg):
    serve(core, answer())
    bot.handle_update(ctx, press("cf"))
    assert "Topics</b> off - turn on topic mode for this bot in BotFather" in last_edit(tg)["text"]
    ctx.topics = True
    bot.handle_update(ctx, press("cf"))
    assert ("<b>Topics</b> on - each session's notices go to its own topic"
            in last_edit(tg)["text"])
    # a press that re-renders from core's answer keeps the line
    bot.handle_update(ctx, press(nav.settings_quiet(1)))
    assert "<b>Topics</b> on" in last_edit(tg)["text"]


def test_the_topics_line_follows_the_quiet_hours_line(core, ctx, tg):
    ctx.topics = True
    text, _ = settings_view.render(answer(), ctx.topics)
    assert text.index("<b>Quiet hours</b>") < text.index("<b>Topics</b>") < text.index(
        "<b>Notifications</b>")
