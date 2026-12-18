"""Screen helpers: edit in place, the gone-message fallback, 429s, command screens, the
double-tap guard, building blocks; and the core actions over a fixture world."""

import io
import json
import logging
import urllib.error
from dataclasses import replace
from datetime import UTC, datetime

import pytest
import worlds

from wm_telegram import actions, nav, ui
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.tgapi import TopicSender

OWNER = 42


@pytest.fixture
def ctx(tg):
    return BotContext(core=None, tg=tg, chat_id=OWNER, panel=None,
                      panel_url="https://panel.example/")


def press(data="h", message_id=9, cb_id="cb1"):
    return {"id": cb_id, "data": data, "from": {"id": OWNER},
            "message": {"message_id": message_id, "chat": {"id": OWNER}}}


def tg_error(code, description, retry=None):
    body = {"ok": False, "error_code": code, "description": description}
    if retry is not None:
        body["parameters"] = {"retry_after": retry}
    return urllib.error.HTTPError("u", code, "x", None, io.BytesIO(json.dumps(body).encode()))


def names(tg):
    return [name for name, _ in tg.calls]


MARKUP = ui.keyboard([[ui.button("Home", "h")]])


def test_show_edits_then_answers_once(ctx, tg):
    ui.show(ctx, press(), "<b>Home</b>", MARKUP, toast="Stop sent")
    assert tg.calls == [
        ("edit_message", {"chat_id": OWNER, "message_id": 9, "text": "<b>Home</b>",
                          "reply_markup": MARKUP}),
        ("answer_callback", {"callback_id": "cb1", "text": "Stop sent"}),
    ]


@pytest.mark.parametrize("description", ["Bad Request: message to edit not found",
                                         "Bad Request: message can't be edited"])
def test_show_falls_back_to_a_new_message_when_the_edit_target_is_gone(ctx, tg, description):
    tg.edit_fail_next(tg_error(400, description), 1)
    ui.show(ctx, press(), "screen", MARKUP)
    assert names(tg) == ["edit_message", "send_message", "answer_callback"]
    sent = tg.sent()[0]
    assert (sent["text"], sent["reply_markup"], sent["reply_to"]) == ("screen", MARKUP, None)
    assert tg.calls[-1] == ("answer_callback", {"callback_id": "cb1", "text": None})


def test_another_refused_edit_is_logged_not_resent_and_still_answered(ctx, tg, caplog):
    tg.edit_fail_next(tg_error(400, "Bad Request: can't parse entities"), 1)
    with caplog.at_level(logging.WARNING, logger="wm-telegram"):
        ui.show(ctx, press(), "screen", toast="t")
    assert names(tg) == ["edit_message", "answer_callback"]
    assert tg.calls[-1][1]["text"] == "t"
    assert "HTTPError 400" in caplog.text and "screen" not in caplog.text


def test_a_429_on_show_is_toasted_and_not_retried(ctx, tg, caplog):
    tg.edit_fail_next(tg_error(429, "Too Many Requests: retry after 7", retry=7), 1)
    with caplog.at_level(logging.WARNING, logger="wm-telegram"):
        ui.show(ctx, press(), "screen", MARKUP, toast="ignored")
    assert names(tg) == ["edit_message", "answer_callback"]
    assert tg.calls[-1][1] == {"callback_id": "cb1",
                               "text": "Telegram is busy - try again in 7s"}
    assert "editMessageText" in caplog.text and "429" in caplog.text

    # a 429 on the fallback send is the same answer
    tg.calls.clear()
    tg.edit_fail_next(tg_error(400, "Bad Request: message to edit not found"), 1)
    tg.fail_next(tg_error(429, "Too Many Requests", retry=3), 1)
    ui.show(ctx, press(), "screen")
    assert names(tg) == ["edit_message", "send_message", "answer_callback"]
    assert tg.calls[-1][1]["text"] == "Telegram is busy - try again in 3s"


def test_a_transport_failure_on_show_still_answers(ctx, tg):
    tg.edit_fail_next(urllib.error.URLError("down"), 1)
    ui.show(ctx, press(), "screen")
    assert names(tg) == ["edit_message", "answer_callback"]


def test_loading_answers_before_the_edit(ctx, tg):
    message_id = ui.loading(ctx, press(), "Loading history from Mac Studio...")
    assert message_id == 9
    assert tg.calls == [
        ("answer_callback", {"callback_id": "cb1", "text": None}),
        ("edit_message", {"chat_id": OWNER, "message_id": 9,
                          "text": "Loading history from Mac Studio...", "reply_markup": None}),
    ]
    assert ui.put(ctx, message_id, "done", MARKUP) == 9
    assert tg.calls[-1] == ("edit_message", {"chat_id": OWNER, "message_id": 9, "text": "done",
                                             "reply_markup": MARKUP})


def test_loading_and_put_fall_back_to_a_new_message(ctx, tg):
    gone = tg_error(400, "Bad Request: message to edit not found")
    tg.edit_fail_next(gone, 1)
    message_id = ui.loading(ctx, press(), "Starting...")
    assert names(tg) == ["answer_callback", "edit_message", "send_message"]
    assert message_id == 100
    tg.edit_fail_next(tg_error(400, "Bad Request: message can't be edited"), 1)
    assert ui.put(ctx, message_id, "Started") == 101
    assert tg.sent()[-1]["text"] == "Started"
    # a 429 on the late edit is logged only: the press was answered long ago
    tg.edit_fail_next(tg_error(429, "Too Many Requests", retry=2), 1)
    assert ui.put(ctx, 101, "again") == 101
    assert names(tg).count("answer_callback") == 1


def test_open_screen_deletes_the_previous_command_screen(ctx, tg):
    first = ui.open_screen(ctx, "one", MARKUP)
    assert names(tg) == ["send_message"]
    assert tg.sent()[0]["reply_to"] is None
    second = ui.open_screen(ctx, "two")
    assert (first, second) == (100, 101)
    assert tg.calls[1:] == [
        ("send_message", tg.sent()[1]),
        ("delete_message", {"chat_id": OWNER, "message_id": 100}),
    ]
    # a reply card is not a command screen: the next command deletes 101, not it
    assert ui.reply_card(ctx, 55, "card", MARKUP) == 102
    assert tg.sent()[-1]["reply_to"] == 55
    ui.open_screen(ctx, "three")
    assert tg.calls[-1] == ("delete_message", {"chat_id": OWNER, "message_id": 101})


def test_a_failed_delete_is_ignored(ctx, tg, monkeypatch):
    ui.open_screen(ctx, "one")
    tg.delete_ok = False  # Telegram's 400: older than 48 hours, or already gone
    assert ui.open_screen(ctx, "two") == 101

    def down(chat_id, message_id):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(tg, "delete_message", down)
    assert ui.open_screen(ctx, "three") == 102
    assert [kw["text"] for kw in tg.sent()] == ["one", "two", "three"]
    assert ui._screens[OWNER] == 102



def test_a_screen_in_a_topic_replaces_only_that_topics_screen(ctx, tg):
    topic = replace(ctx, topic_id=77, tg=TopicSender(tg, 77))
    assert ui.open_screen(ctx, "main") == 100
    assert ui.open_screen(topic, "first in 77") == 101
    assert ui.open_screen(topic, "second in 77") == 102
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [None, 77, 77]
    assert [kw for name, kw in tg.calls if name == "delete_message"] == [
        {"chat_id": OWNER, "message_id": 101}]
    assert ui._screens[OWNER] == 100 and ui._screens[(OWNER, 77)] == 102

def test_once_is_true_only_the_first_time():
    assert ui.once("sxc", OWNER, 9)
    assert not ui.once("sxc", OWNER, 9)
    assert ui.once("sxc", OWNER, 10)  # another message
    assert ui.once("wdc", OWNER, 9)   # another action on the same message
    assert ui.once("sxc", 7, 9)       # another chat


def test_release_makes_the_next_once_a_first_press():
    assert ui.once("sxc", OWNER, 9)
    ui.release("sxc", OWNER, 10)  # another message: the guard on 9 stays
    assert not ui.once("sxc", OWNER, 9)
    ui.release("sxc", OWNER, 9)
    assert ui.once("sxc", OWNER, 9)
    ui.release("never", OWNER, 1)  # forgetting an unknown key is fine


def test_pager_keeps_three_cells():
    def make(p):
        return nav.sessions("a", 0, p)

    assert ui.pager(make, 0, 1) == [
        {"text": "·", "callback_data": "nop"}, {"text": "1/1", "callback_data": "nop"},
        {"text": "·", "callback_data": "nop"}]
    assert ui.pager(make, 0, 3) == [
        {"text": "·", "callback_data": "nop"}, {"text": "1/3", "callback_data": "nop"},
        {"text": "Next >", "callback_data": "sl:a:0:1"}]
    assert ui.pager(make, 1, 3) == [
        {"text": "< Prev", "callback_data": "sl:a:0:0"},
        {"text": "2/3", "callback_data": "nop"},
        {"text": "Next >", "callback_data": "sl:a:0:2"}]
    assert ui.pager(make, 2, 3)[2] == {"text": "·", "callback_data": "nop"}
    assert ui.pager(make, 2, 3)[0]["callback_data"] == "sl:a:0:1"


NOW = datetime(2026, 11, 21, 12, 0, 0, tzinfo=UTC).timestamp()


@pytest.mark.parametrize("iso, expected", [
    ("2026-11-21T12:00:00+00:00", "now"),
    ("2026-11-21T11:59:57.500000+00:00", "now"),
    ("2026-11-21T12:00:30+00:00", "now"),       # a clock ahead of ours
    ("2026-11-21T11:59:15+00:00", "45s"),
    ("2026-11-21T11:55:30+00:00", "4m"),
    ("2026-11-21T07:00:00-02:00", "3h"),        # another offset, the same instant rule
    ("2026-11-21T09:00:00", "3h"),              # no offset: UTC
    ("2026-11-19T11:00:00Z", "2d"),
    (None, "-"), ("", "-"), ("yesterday", "-"),
])
def test_age_renders_each_unit(iso, expected):
    assert ui.age(iso, now=NOW) == expected


def test_age_reads_the_clock_without_now():
    assert ui.age(worlds.iso_ago(270)) == "4m"


def test_tg_time_escapes_the_fallback_and_truncates_unix():
    assert ui.tg_time(1796085472.9, "dt", "Mon <9> & co") == (
        '<tg-time unix="1796085472" format="dt">Mon &lt;9&gt; &amp; co</tg-time>')


@pytest.mark.parametrize("iso, expected", [
    ("2026-11-21T11:55:30+00:00", '<tg-time unix="1795262130" format="r">4m ago</tg-time>'),
    ("2026-11-21T09:00:00", '<tg-time unix="1795251600" format="r">3h ago</tg-time>'),
    ("2026-11-21T12:00:00+00:00", '<tg-time unix="1795262400" format="r">now</tg-time>'),
    (None, "-"), ("yesterday", "-"),
])
def test_ago_is_a_relative_tg_time(iso, expected):
    assert ui.ago(iso, now=NOW) == expected


def test_building_blocks(ctx):
    assert ui.button("Stop", "sxc:1:h", style="danger") == {
        "text": "Stop", "callback_data": "sxc:1:h", "style": "danger"}
    assert ui.button("Home", "h") == {"text": "Home", "callback_data": "h"}
    with pytest.raises(AssertionError):
        ui.button("x", "x" * 64)
    assert ui.url_button("Open", "https://p/x") == {"text": "Open", "url": "https://p/x"}
    assert ui.keyboard([[], []]) is None
    assert ui.keyboard([[ui.button("a", "h")], []]) == {
        "inline_keyboard": [[{"text": "a", "callback_data": "h"}]]}
    assert ui.short("abcdef", 5) == "ab..." and ui.short("abc", 5) == "abc"
    assert ui.short(None, 5) == ""
    assert ui.session_url(ctx, 42) == "https://panel.example/sessions/42"


def test_core_down_and_refused_offer_retry_and_home():
    text, markup = ui.core_down("sl:n:0:0")
    assert text == "Mooring's server is unreachable"
    assert markup == {"inline_keyboard": [[{"text": "Retry", "callback_data": "sl:n:0:0"},
                                           {"text": "Home", "callback_data": "h"}]]}
    assert ui.core_down("h")[1] == {"inline_keyboard": [[{"text": "Retry",
                                                          "callback_data": "h"}]]}
    text, markup = ui.refused("bad <thing>" + "x" * 300, "m:1")
    assert text.startswith("Not done: bad &lt;thing&gt;x") and text.endswith("...")
    assert markup["inline_keyboard"][0][0] == {"text": "Retry", "callback_data": "m:1"}


# --- actions over a fixture world ---


@pytest.fixture
def world(fake_core, tg):
    machines = [worlds.machine(1, "Mac Studio", has_watchdog=True)]
    sessions = [worlds.session(42, 1, state="ended"), worlds.session(43, 1)]

    def posts(method, path, body):
        if method != "POST":
            return None
        if path == "/api/sessions/43/resume":
            return 409, {"detail": "The session is still running"}
        if path.endswith("/watchdog/commands") and body.get("command") == "update" and (
                body.get("tag") == "bad"):
            return 400, {"detail": "update needs a tag like v0.2.0"}
        return 201, {"ok": True}

    worlds.serve(fake_core, machines, sessions, extra=posts)
    return BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url="https://panel.example")


def test_actions_post_once_and_say_cores_answer(world, fake_core):
    assert actions.stop(world, 43) == (True, "Stop sent")
    assert actions.resume(world, 42) == (True, "Resume sent")
    assert actions.resume(world, 42, "go on") == (True, "Resume sent")
    assert actions.resume(world, 42, model="sonnet") == (True, "Resume sent")
    assert actions.resume(world, 42, "go on", model="opus") == (True, "Resume sent")
    assert actions.resume(world, 43) == (False, "The session is still running")
    sent = "Sent - MacBook's watchdog picks it up shortly"
    assert actions.watchdog(world, 1, "restart", "MacBook") == (True, sent)
    assert actions.watchdog(world, 1, "update", "MacBook", "v0.2.2") == (True, sent)
    assert actions.watchdog(world, 1, "update", "MacBook", "bad") == (
        False, "update needs a tag like v0.2.0")
    assert [(path, body) for method, path, body in fake_core.calls if method == "POST"] == [
        ("/api/sessions/43/stop", {}),
        ("/api/sessions/42/resume", {}),
        ("/api/sessions/42/resume", {"message": "go on"}),
        ("/api/sessions/42/resume", {"model": "sonnet", "effort": "high",
                                     "permission_mode": "auto"}),
        ("/api/sessions/42/resume", {"message": "go on", "model": "opus", "effort": "high",
                                     "permission_mode": "auto"}),
        ("/api/sessions/43/resume", {}),
        ("/api/machines/1/watchdog/commands", {"command": "restart"}),
        ("/api/machines/1/watchdog/commands", {"command": "update", "tag": "v0.2.2"}),
        ("/api/machines/1/watchdog/commands", {"command": "update", "tag": "bad"}),
    ]
    fake_core.stop()
    assert actions.stop(world, 43) == (False, "Mooring's server is unreachable - not stopped")
    assert actions.resume(world, 42) == (False, "Mooring's server is unreachable - not resumed")
    assert actions.watchdog(world, 1, "stop", "MacBook") == (
        False, "Mooring's server is unreachable - not sent")


def test_the_model_chip_text_says_it_changes_a_running_session():
    assert ui.USE_MODEL_CHIP == ("Change the model with the model chip in the panel - it changes "
                                 "a running session's model at once")


@pytest.mark.parametrize("efforts, expected", [
    (["low", "medium", "high", "max"], "high"),
    (["low", "medium"], "medium"),
    (["low"], "low"),
    ([], "high"),
    (None, "high"),
    (["xhigh", "max"], "xhigh"),
    (["max", "xhigh"], "max"),
    (["high"], "high"),
])
def test_effort_for_is_high_or_the_nearest_the_model_offers(efforts, expected):
    assert actions.effort_for(efforts) == expected


def test_resume_session_takes_the_default_model_of_a_row_without_one(world, fake_core):
    bare = {"id": 42, "machine_id": 1, "agent": "claude", "state": "ended", "model": None,
            "effort": None, "permission_mode": None, "machine_name": "Mac Studio"}
    assert actions.resume_session(world, bare, "go on") == (True, "Resume sent")
    assert actions.resume_session(world, {**bare, "model": "sonnet", "effort": "low",
                                          "permission_mode": "plan"}, account=3) == (
        True, "Resume sent")
    live = {**bare, "state": "running"}  # core refuses it as running; no lookup is made
    assert actions.resume_session(world, live) == (True, "Resume sent")
    assert [(p, b) for m, p, b in fake_core.calls if m == "POST"] == [
        ("/api/sessions/42/resume", {"message": "go on", "model": "opus", "effort": "high",
                                     "permission_mode": "auto"}),
        ("/api/sessions/42/resume", {"account": 3}),
        ("/api/sessions/42/resume", {}),
    ]


def test_resume_session_says_when_the_machine_reported_no_models(world, fake_core):
    inner = fake_core.router

    def router(method, path, body):
        if (method, path) == ("GET", "/api/machines"):
            _, answer = inner(method, path, body)
            return 200, {"machines": [{**m, "agents": None} for m in answer["machines"]]}
        return inner(method, path, body)

    fake_core.router = router
    bare = {"id": 42, "machine_id": 1, "agent": "claude", "state": "ended", "model": None,
            "effort": None, "permission_mode": None, "machine_name": "Mac Studio"}
    assert actions.resume_session(world, bare) == (
        False, "Mac Studio has not reported its models - not resumed")
    assert not [1 for m, p, b in fake_core.calls if m == "POST"]


def test_resume_session_takes_the_agents_default_model_and_mode(world, fake_core):
    inner = fake_core.router

    def router(method, path, body):
        if (method, path) == ("GET", "/api/machines"):
            _, answer = inner(method, path, body)
            return 200, {"machines": [{**m, "agents": [*m["agents"], worlds.codex_agent()]}
                                      for m in answer["machines"]]}
        return inner(method, path, body)

    fake_core.router = router
    bare = {"id": 42, "machine_id": 1, "agent": "codex", "state": "ended", "model": None,
            "effort": None, "permission_mode": None, "machine_name": "Mac Studio"}
    assert actions.resume_session(world, bare) == (True, "Resume sent")
    # Codex keeps no `auto`: the nearest safe mode it keeps
    assert [(p, b) for m, p, b in fake_core.calls if m == "POST"] == [
        ("/api/sessions/42/resume", {"model": "gpt-5.5-codex", "effort": "high",
                                     "permission_mode": "auto_edit"})]


def test_the_fixture_world_answers_like_core(world, fake_core):
    core = world.core
    machines = core.call("GET", "/api/machines")["machines"]
    assert [(m["id"], m["non_ended_sessions"], m["online"]) for m in machines] == [(1, 1, True)]
    active = core.call("GET", "/api/sessions?view=active")["sessions"]
    assert [(s["id"], s["display_state"], s["machine_name"], s["account"]) for s in active] == [
        (43, "running", "Mac Studio", None)]
    assert [s["id"] for s in core.call("GET", "/api/sessions?view=ended")["sessions"]] == [42]
    assert core.call("GET", "/api/sessions?view=active&state=idle")["sessions"] == []
    assert core.call("GET", "/api/sessions?view=active&machine_id=2")["sessions"] == []
    card = core.call("GET", "/api/sessions/42")
    assert card["session"]["display_state"] == "ended" and card["answer"]["buttons"] == []
    with pytest.raises(Exception, match="not found"):
        core.call("GET", "/api/sessions/99")
