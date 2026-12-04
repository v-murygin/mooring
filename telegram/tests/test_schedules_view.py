"""The Schedules list and card, run now / pause / delete, and the presets of a session card."""

import pytest
import worlds
from fake_core import NO_PROMPT, Schedules, in_seconds

from wm_telegram import bot, nav, schedules_view, ui
from wm_telegram.bot import BotContext
from wm_telegram.core import Core

OWNER = 42
PANEL = "https://panel.example"
# Mon Nov 23 2026 09:00 and Sun Nov 22 09:00 in New York (EST, UTC-5).
MON_9 = "2026-11-23T14:00:00+00:00"
SUN_9 = "2026-11-22T14:00:00+00:00"
FAR = "2027-01-04T14:00:00+00:00"  # Mon Jan 4 2027 09:00 New York


@pytest.fixture
def ctx(fake_core, tg):
    return BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url=PANEL)


@pytest.fixture
def world(fake_core):
    """The schedules fake plus one online and one offline machine, and session 42 (which has
    a first prompt) and 43 (which has none)."""
    fake = Schedules(
        machines={1: {"name": "Mac Studio", "online": True},
                  2: {"name": "MacBook Air", "online": False}},
        sessions={42: {"machine_id": 1, "cwd": "/Users/me/dev/proj42", "title": "Nightly tests",
                       "start_prompt": "run the tests", "model": "opus", "effort": "high",
                       "permission_mode": "auto"},
                  43: {"machine_id": 1, "cwd": "/Users/me/dev/proj43", "title": None,
                       "start_prompt": None, "model": "opus", "effort": "high",
                       "permission_mode": "auto"}})
    fake_core.router = fake.route
    return fake


def press(data, message_id=9, cb_id="cb1"):
    return {"callback_query": {"id": cb_id, "data": data, "from": {"id": OWNER},
                               "message": {"message_id": message_id, "chat": {"id": OWNER}}}}


def command(text):
    return {"message": {"message_id": 5, "chat": {"id": OWNER}, "from": {"id": OWNER},
                        "text": text}}


def edits(tg):
    return [kw for name, kw in tg.calls if name == "edit_message"]


def answers(tg):
    return [kw["text"] for name, kw in tg.calls if name == "answer_callback"]


def rows(markup):
    """Each keyboard row as (text, callback_data or url) pairs."""
    return [[(b["text"], b.get("callback_data") or b.get("url")) for b in row]
            for row in markup["inline_keyboard"]]


def writes(fake_core):
    return [(method, path, body) for method, path, body in fake_core.calls if method != "GET"]


# --- the list ----------------------------------------------------------------------------------


def test_list_lines_and_buttons(ctx, tg, fake_core, world):
    world.add("Daily report", next_run_at=in_seconds(14 * 3600 + 30))
    world.add("Weekly digest", recurrence={"kind": "daily", "time": "08:30", "days": [1]},
              enabled=False)
    world.add("Board review", recurrence={"kind": "once", "date": "2026-11-02", "time": "09:00"},
              enabled=False, tz="Europe/Berlin")
    world.add("Hourly <sync>", recurrence={"kind": "interval", "every_minutes": 60},
              next_run_at=in_seconds(45 * 60 + 30))
    bot.handle_update(ctx, command("/schedules"))
    sent = tg.sent()[0]
    assert worlds.untag(sent["text"]).split("\n") == [
        "<b>Schedules</b> · 1-4 of 4",
        "",
        "<b>Board review</b> - Once on Mon Nov 2 at 09:00 (Berlin) - finished",
        "<b>Daily report</b> - Every day at 09:00 - next in 14h",
        "<b>Hourly &lt;sync&gt;</b> - Every 1 h - next in 45m",
        "<b>Weekly digest</b> - Mon at 08:30 - paused",
    ]
    assert rows(sent["reply_markup"]) == [
        [("Board review", "t:3:0")], [("Daily report", "t:1:0")], [("Hourly <sync>", "t:4:0")],
        [("Weekly digest", "t:2:0")], [("Home", "h")]]
    assert sent["text"].split("\n")[3] == (
        "<b>Daily report</b> - Every day at 09:00 - next "
        + worlds.tg_time(world.rows[1]["next_run_at"], "r", "in 14h"))


def test_list_pages_by_eight_and_clamps(ctx, tg, fake_core, world):
    for n in range(10):
        world.add(f"job {n:02d}")
    bot.handle_update(ctx, press("tl:1"))
    edit = edits(tg)[0]
    assert edit["text"].startswith("<b>Schedules</b> · 9-10 of 10\n\n<b>job 08</b>")
    assert rows(edit["reply_markup"])[-2:] == [
        [("< Prev", "tl:0"), ("2/2", "nop"), ("·", "nop")], [("Home", "h")]]
    bot.handle_update(ctx, press("tl:7"))  # past the end: the last page
    assert edits(tg)[1]["text"] == edit["text"]


def test_empty_list_and_core_down(ctx, tg, fake_core, world):
    bot.handle_update(ctx, press("tl:0"))
    assert edits(tg)[0]["text"] == f"<b>Schedules</b>\n\n{schedules_view.EMPTY}"
    assert rows(edits(tg)[0]["reply_markup"]) == [[("Home", "h")]]
    fake_core.stop()
    bot.handle_update(ctx, press("tl:0"))
    assert edits(tg)[1]["text"] == "Tether's server is unreachable"
    assert rows(edits(tg)[1]["reply_markup"]) == [[("Retry", "tl:0"), ("Home", "h")]]


# --- the card ----------------------------------------------------------------------------------


def test_card_text_and_last_runs(ctx, tg, fake_core, world):
    view = world.add("Daily report", next_run_at=FAR, prompt="check <logs> " + "x" * 300)
    runs = [world.run(1, MON_9, session_id=42, display_state="running"),
            world.run(1, SUN_9, status="missed", reason="Mac Studio stayed offline"),
            world.run(1, "2026-11-21T14:00:00+00:00", status="waiting", reason="offline"),
            world.run(1, "2026-11-20T14:00:00+00:00", status="started", session_id=40,
                      manual=True, display_state="ended"),
            world.run(1, "2026-11-19T14:00:00+00:00", status="skipped",
                      reason="previous run cs-39 still running"),
            world.run(1, "2026-11-18T14:00:00+00:00", status="failed", reason="hidden sixth")]
    world.runs[1] = runs
    bot.handle_update(ctx, press("t:1:0"))
    edit = edits(tg)[0]
    lines = edit["text"].split("\n")
    prompt = "check &lt;logs&gt; " + "x" * 187 + "..."
    assert lines[:6] == [
        "<b>Daily report</b>",
        "Every day at 09:00",
        "Mac Studio · opus · high · auto",
        "<code>/Users/me/dev/proj</code>",
        f"Prompt: {prompt}",
        ("If it cannot run: skip a run while the last one is still going; runs when the Mac is "
         "back within 12 h"),
    ]
    relative = worlds.tg_time(FAR, "r", "in ").removesuffix("</tg-time>")
    assert lines[6].startswith(f"Next: {worlds.tg_time(FAR, 'dt', 'Mon Jan 4 09:00')} ({relative}")
    assert worlds.untag(lines[6]).startswith("Next: Mon Jan 4 09:00 (in ")
    assert worlds.untag(lines[6]).endswith("d)")
    assert lines[9] == worlds.tg_time(MON_9, "dt", "Mon 09:00") + " - started cs-42 (running)"
    assert [worlds.untag(line) for line in lines[7:]] == [
        "",
        "<b>Last runs</b>",
        "Mon 09:00 - started cs-42 (running)",
        "Sun 09:00 - missed, Mac Studio stayed offline",
        "Sat 09:00 - waiting, Mac Studio offline",
        "Fri 09:00 - run now, started cs-40 (ended)",
        "Thu 09:00 - skipped, previous run cs-39 still running",
    ]
    assert rows(edit["reply_markup"]) == [
        [("Pause", "te:1:0:0"), ("Run now", "tr:1:0"), ("Delete", "td:1:0")],
        [("Edit time", "tm:1:0"), ("Open in panel", f"{PANEL}/schedules/1"), ("Refresh", "t:1:0")],
        [("Back", "tl:0"), ("Home", "h")]]
    assert view["id"] == 1 and answers(tg) == [None]


def test_card_words_for_paused_wait_and_no_catch_up(ctx, tg, fake_core, world):
    world.add("Weekly", enabled=False, overlap="wait", catch_up_minutes=0, worktree=True)
    bot.handle_update(ctx, press("t:1:3"))
    text = edits(tg)[0]["text"]
    assert "Mac Studio · opus · high · auto · new worktree" in text
    assert ("If it cannot run: wait for the last run to finish its turn; a missed run is skipped\nPaused\n\n"
            "<b>Last runs</b>\nNo runs yet") in text
    assert rows(edits(tg)[0]["reply_markup"])[0][0] == ("Resume", "te:1:3:1")
    assert rows(edits(tg)[0]["reply_markup"])[-1] == [("Back", "tl:3"), ("Home", "h")]


def test_a_once_that_ran_is_finished_not_paused(ctx, tg, fake_core, world):
    """core stores a `once` disabled after its due: no Resume, which would only answer 400."""
    world.add("Board review", recurrence={"kind": "once", "date": "2026-11-02", "time": "09:00"},
              enabled=False, runs=[world.run(1, "2026-11-02T14:00:00+00:00", session_id=7,
                                             display_state="ended")])
    bot.handle_update(ctx, press("t:1:0"))
    edit = edits(tg)[0]
    assert "\nFinished\n" in edit["text"]
    assert rows(edit["reply_markup"])[0] == [("Run now", "tr:1:0"), ("Delete", "td:1:0")]
    # a once still ahead and paused is paused, with Resume
    world.add("Later", recurrence={"kind": "once", "date": "2099-01-01", "time": "09:00"},
              enabled=False)
    bot.handle_update(ctx, press("t:2:0"))
    assert "\nPaused\n" in edits(tg)[1]["text"]
    assert rows(edits(tg)[1]["reply_markup"])[0][0] == ("Resume", "te:2:0:1")


def test_a_done_once_with_a_waiting_run_shows_waiting(ctx, tg, fake_core, world):
    """core keeps a `once` disabled while its due waits for the Mac: that is not Finished."""
    world.add("Air once", machine_id=2,
              recurrence={"kind": "once", "date": "2026-11-02", "time": "09:00"}, enabled=False,
              runs=[world.run(1, "2026-11-02T14:00:00+00:00", status="waiting", reason="offline")])
    bot.handle_update(ctx, press("t:1:0"))
    edit = edits(tg)[0]
    assert "\nWaiting - MacBook Air offline\n" in edit["text"]
    assert "Finished" not in edit["text"]
    assert "Mon 09:00 - waiting, MacBook Air offline" in worlds.untag(edit["text"])
    assert rows(edit["reply_markup"])[0] == [
        ("Pause", "te:1:0:0"), ("Run now", "tr:1:0"), ("Delete", "td:1:0")]
    bot.handle_update(ctx, press("tl:0", cb_id="cb2"))
    assert edits(tg)[1]["text"].endswith(
        "<b>Air once</b> - Once on Mon Nov 2 at 09:00 - waiting")


def test_pause_of_a_done_once_cancels_its_waiting_run(ctx, tg, fake_core, world):
    """core cancels a waiting run on `enabled: false` even when the row is already disabled."""
    world.add("Air once", machine_id=2,
              recurrence={"kind": "once", "date": "2026-11-02", "time": "09:00"}, enabled=False,
              runs=[world.run(1, "2026-11-02T14:00:00+00:00", status="waiting", reason="offline")])
    bot.handle_update(ctx, press("te:1:0:0"))
    assert writes(fake_core) == [("PATCH", "/api/schedules/1", {"enabled": False})]
    assert answers(tg) == ["Paused"]
    edit = edits(tg)[0]
    assert "\nFinished\n" in edit["text"]
    assert rows(edit["reply_markup"])[0] == [("Run now", "tr:1:0"), ("Delete", "td:1:0")]


def test_a_deleted_schedule_card_says_not_found(ctx, tg, fake_core, world):
    bot.handle_update(ctx, press("t:5:2"))
    assert edits(tg)[0]["text"] == "Schedule not found"
    assert rows(edits(tg)[0]["reply_markup"]) == [[("Schedules", "tl:2"), ("Home", "h")]]


# --- actions -----------------------------------------------------------------------------------


def test_pause_resume_patch_enabled(ctx, tg, fake_core, world):
    """The button names the state it asks for, so a double tap of Pause sends the same
    idempotent `{"enabled": false}` twice and never resumes (no guard)."""
    world.add("Daily report")
    bot.handle_update(ctx, press("te:1:0:0"))
    bot.handle_update(ctx, press("te:1:0:0", cb_id="cb2"))  # a double tap of Pause
    assert writes(fake_core) == [("PATCH", "/api/schedules/1", {"enabled": False})] * 2
    assert answers(tg) == ["Paused", "Paused"]
    assert world.rows[1]["enabled"] is False
    assert rows(edits(tg)[0]["reply_markup"])[0][0] == ("Resume", "te:1:0:1")
    assert "\nPaused\n" in edits(tg)[0]["text"]
    bot.handle_update(ctx, press("te:1:0:1", cb_id="cb3"))
    bot.handle_update(ctx, press("te:1:0:0", cb_id="cb4"))  # Pause again after the Resume
    assert writes(fake_core)[2:] == [("PATCH", "/api/schedules/1", {"enabled": True}),
                                     ("PATCH", "/api/schedules/1", {"enabled": False})]
    assert answers(tg)[2:] == ["Resumed", "Paused"]


def test_pause_again_after_a_resume_elsewhere(ctx, tg, fake_core, world):
    """Paused here, resumed in the panel, Refresh, Pause: a second PATCH, not "Already sent"."""
    world.add("Daily report")
    bot.handle_update(ctx, press("te:1:0:0"))
    world.rows[1].update(enabled=True, next_run_at=in_seconds(3600))  # the panel resumed it
    bot.handle_update(ctx, press("t:1:0", cb_id="cb2"))
    assert rows(edits(tg)[1]["reply_markup"])[0][0] == ("Pause", "te:1:0:0")
    bot.handle_update(ctx, press("te:1:0:0", cb_id="cb3"))
    assert writes(fake_core) == [("PATCH", "/api/schedules/1", {"enabled": False})] * 2
    assert answers(tg) == ["Paused", None, "Paused"]


def test_pause_refused_or_unreachable_can_be_pressed_again(ctx, tg, fake_core, world):
    world.add("Board review", recurrence={"kind": "once", "date": "2026-11-02", "time": "09:00"},
              enabled=False)
    bot.handle_update(ctx, press("te:1:0:1"))  # a stale Resume of a finished once
    bot.handle_update(ctx, press("te:1:0:1", cb_id="cb2"))
    assert answers(tg) == ["That time has passed", "That time has passed"]
    assert len(writes(fake_core)) == 2


def test_run_now_confirm_posts_once(ctx, tg, fake_core, world):
    world.add("Daily report")
    bot.handle_update(ctx, press("tr:1:0"))
    ask = edits(tg)[0]
    assert ask["text"] == "Start <b>Daily report</b> now on Mac Studio?"
    assert ask["reply_markup"] == {"inline_keyboard": [[
        {"text": "Start now", "callback_data": "trc:1:0", "style": "primary"},
        {"text": "Cancel", "callback_data": "t:1:0"}]]}
    assert writes(fake_core) == []
    bot.handle_update(ctx, press("trc:1:0", cb_id="cb2"))
    bot.handle_update(ctx, press("trc:1:0", cb_id="cb3"))
    assert writes(fake_core) == [("POST", "/api/schedules/1/run", {})]
    assert answers(tg) == [None, "Started cs-900", schedules_view.ALREADY_SENT]
    assert "run now, started cs-900 (starting)" in edits(tg)[1]["text"]
    # a fresh ask on the same card is a first press again
    bot.handle_update(ctx, press("tr:1:0", cb_id="cb4"))
    bot.handle_update(ctx, press("trc:1:0", cb_id="cb5"))
    assert len(writes(fake_core)) == 2


def test_run_now_offline_shows_cores_text(ctx, tg, fake_core, world):
    world.add("Air job", machine_id=2)
    bot.handle_update(ctx, press("trc:1:0"))
    assert answers(tg) == ["MacBook Air is offline"]
    assert edits(tg)[0]["text"].startswith("<b>Air job</b>")  # the card, re-rendered
    bot.handle_update(ctx, press("trc:1:0", cb_id="cb2"))  # nothing ran: not "Already sent"
    assert answers(tg)[1] == "MacBook Air is offline"


def test_a_refusal_worded_like_core_down_is_still_a_refusal(ctx, tg, fake_core, world):
    """The core-down branch is decided by the failure, not by the toast's words."""
    world.add("Daily report")
    detail = f"{ui.CORE_DOWN} - says a proxy"
    fake_core.router = lambda method, path, body: (
        (409, {"detail": detail}) if method != "GET" else world.route(method, path, body))
    bot.handle_update(ctx, press("trc:1:0"))
    bot.handle_update(ctx, press("tdc:1:0", cb_id="cb2"))
    assert answers(tg) == [detail, detail]
    assert [e["text"].split("\n")[0] for e in edits(tg)] == ["<b>Daily report</b>"] * 2


def test_run_now_core_down_keeps_the_confirm(ctx, tg, fake_core, world):
    fake_core.stop()
    bot.handle_update(ctx, press("trc:1:0"))
    assert tg.calls == [("answer_callback", {"callback_id": "cb1",
                                             "text": "Tether's server is unreachable - not started"})]


def test_delete_confirm_posts_once(ctx, tg, fake_core, world):
    world.add("Daily report")
    world.add("Other", next_run_at=in_seconds(14 * 3600 + 30))
    bot.handle_update(ctx, press("td:1:0"))
    ask = edits(tg)[0]
    assert ask["text"] == ("Delete <b>Daily report</b>? Its past runs stay in the sessions "
                           "list.")
    assert ask["reply_markup"] == {"inline_keyboard": [[
        {"text": "Delete", "callback_data": "tdc:1:0", "style": "danger"},
        {"text": "Cancel", "callback_data": "t:1:0"}]]}
    bot.handle_update(ctx, press("tdc:1:0", cb_id="cb2"))
    bot.handle_update(ctx, press("tdc:1:0", cb_id="cb3"))
    assert writes(fake_core) == [("DELETE", "/api/schedules/1", None)]
    assert answers(tg) == [None, "Schedule deleted", schedules_view.ALREADY_SENT]
    assert worlds.untag(edits(tg)[1]["text"]) == "<b>Schedules</b> · 1-1 of 1\n\n" + (
        "<b>Other</b> - Every day at 09:00 - next in 14h")


def test_delete_of_a_gone_schedule_toasts_and_shows_not_found(ctx, tg, fake_core, world):
    bot.handle_update(ctx, press("tdc:4:0"))
    assert answers(tg) == ["not found"]
    assert edits(tg)[0]["text"] == "Schedule not found"


# --- presets from a session card ---------------------------------------------------------------


def _session_world(fake_core, world, origin="platform"):
    machines = [worlds.machine(1, "Mac Studio")]
    sessions = [worlds.session(42, 1, state="idle", title="Nightly tests", origin=origin)]
    worlds.serve(fake_core, machines, sessions, extra=world.route)


@pytest.mark.parametrize("origin, shown", [("platform", True), ("local", True),
                                           ("external", False)])
def test_session_card_offers_schedule_for_platform_and_local(ctx, tg, fake_core, world, origin,
                                                              shown):
    _session_world(fake_core, world, origin)
    bot.handle_update(ctx, press("s:42:la.0.0"))
    two = rows(edits(tg)[0]["reply_markup"])[-2]
    assert two[:2] == [("Open in panel", f"{PANEL}/sessions/42"), ("Refresh", "s:42:la.0.0")]
    assert (two[2:] == [("Schedule", "ts:42:la.0.0")]) is shown
    assert len(two) == (3 if shown else 2)


def test_presets_post_from_session_once(ctx, tg, fake_core, world):
    _session_world(fake_core, world)
    bot.handle_update(ctx, press("ts:42:la.0.0"))
    screen = edits(tg)[0]
    assert screen["text"] == ("<b>Repeat cs-42 on a schedule</b>\nThe same machine, folder, "
                              "model and first prompt. Times are New York time.")
    assert rows(screen["reply_markup"]) == [
        [("Every day 09:00", "tsp:42:d"), ("Weekdays 09:00", "tsp:42:w")],
        [("Mondays 09:00", "tsp:42:m"), ("Every hour", "tsp:42:h")],
        [("Custom in the panel", f"{PANEL}/schedules/new?from=42")],
        [("Cancel", "s:42:la.0.0")]]
    assert writes(fake_core) == []
    bot.handle_update(ctx, press("tsp:42:w", cb_id="cb2"))
    bot.handle_update(ctx, press("tsp:42:w", cb_id="cb3"))
    bot.handle_update(ctx, press("tsp:42:h", cb_id="cb4"))  # another preset on the same screen
    assert writes(fake_core) == [("POST", "/api/schedules", {
        "from_session": 42, "recurrence": {"kind": "daily", "time": "09:00",
                                           "days": [1, 2, 3, 4, 5]}})]
    assert answers(tg) == [None, None, schedules_view.ALREADY_SENT, schedules_view.ALREADY_SENT]
    done = edits(tg)[1]
    assert done["text"].startswith("Scheduled <b>Nightly tests</b> - next <tg-time unix=")
    assert worlds.untag(done["text"]).endswith("(in 10h)")
    assert rows(done["reply_markup"]) == [[("Open schedule", "t:1:0")]]
    assert world.rows[1]["created_by"] == "telegram"


@pytest.mark.parametrize("code, rule", [
    ("d", {"kind": "daily", "time": "09:00"}),
    ("m", {"kind": "daily", "time": "09:00", "days": [1]}),
    ("h", {"kind": "interval", "every_minutes": 60}),
])
def test_each_preset_posts_its_rule(ctx, tg, fake_core, world, code, rule):
    _session_world(fake_core, world)
    bot.handle_update(ctx, press(f"tsp:42:{code}"))
    assert writes(fake_core) == [("POST", "/api/schedules", {"from_session": 42,
                                                             "recurrence": rule})]


def test_preset_core_400_shown(ctx, tg, fake_core, world):
    _session_world(fake_core, world)
    bot.handle_update(ctx, press("tsp:43:d"))
    assert answers(tg) == [NO_PROMPT]
    assert edits(tg) == []  # the presets stay: Custom in the panel is the way on
    bot.handle_update(ctx, press("tsp:43:d", cb_id="cb2"))  # nothing was made: not "Already sent"
    assert answers(tg)[1] == NO_PROMPT
    fake_core.stop()
    bot.handle_update(ctx, press("tsp:42:d", message_id=11, cb_id="cb3"))
    assert answers(tg)[2] == "Tether's server is unreachable - not scheduled"


# --- edit time ---------------------------------------------------------------------------------


BOT = 7000001


@pytest.fixture
def bctx(ctx):
    from dataclasses import replace
    return replace(ctx, bot_id=BOT)


def time_reply(text, line="Schedule t1 · new time"):
    """The owner's message 7, a reply to the bot's time prompt 555."""
    return {"message": {"message_id": 7, "chat": {"id": OWNER}, "from": {"id": OWNER},
                        "text": text,
                        "reply_to_message": {"message_id": 555, "chat": {"id": OWNER},
                                             "from": {"id": BOT, "is_bot": True},
                                             "text": line + "\nNow: Every day at 09:00",
                                             "reply_markup": {"force_reply": True}}}}


def test_an_interval_schedule_has_no_edit_time(ctx, tg, fake_core, world):
    world.add("Hourly", recurrence={"kind": "interval", "every_minutes": 60})
    bot.handle_update(ctx, press("t:1:0"))
    assert rows(edits(tg)[0]["reply_markup"])[1] == [("Open in panel", f"{PANEL}/schedules/1"),
                                                     ("Refresh", "t:1:0")]


def test_edit_time_asks_for_the_time_with_a_force_reply(bctx, tg, fake_core, world):
    world.add("Daily report", recurrence={"kind": "daily", "time": "09:00", "days": [1, 2]})
    bot.handle_update(bctx, press("tm:1:0"))
    sent = tg.sent()[0]
    assert sent["text"] == ("Schedule t1 · new time\nNow: <b>Daily report</b> - Mon, Tue at "
                            "09:00\nSend the new time as HH:MM, New York time.")
    assert sent["force_reply"] is True and sent["force_reply_placeholder"] == "09:30"
    assert sent["reply_to"] == 9 and answers(tg) == [None]
    assert writes(fake_core) == []


def test_edit_time_of_a_gone_schedule_toasts(bctx, tg, fake_core, world):
    bot.handle_update(bctx, press("tm:5:0"))
    assert answers(tg) == ["Schedule not found"] and tg.sent() == []


@pytest.mark.parametrize(("text", "time"), [("9:30", "09:30"), (" 21:05\n", "21:05"),
                                            ("07.45", "07:45"), ("00:00", "00:00")])
def test_a_reply_patches_the_rule_with_the_new_time(bctx, tg, fake_core, world, text, time):
    world.add("Daily report", recurrence={"kind": "daily", "time": "09:00", "days": [1, 2]})
    bot.handle_update(bctx, time_reply(text))
    assert writes(fake_core) == [("PATCH", "/api/schedules/1", {
        "recurrence": {"kind": "daily", "time": time, "days": [1, 2]}})]
    reply = tg.sent()[0]
    assert reply["text"] == f"Time set - <b>Daily report</b>: Mon, Tue at {time}"
    assert rows(reply["reply_markup"]) == [[("Schedule card", "t:1:0")]]
    assert reply["reply_to"] == 7


def test_a_once_and_a_monthly_rule_keep_their_other_fields(bctx, tg, fake_core, world):
    world.add("Once", recurrence={"kind": "once", "date": "2027-01-04", "time": "09:00"})
    world.add("Monthly", recurrence={"kind": "monthly", "day": -1, "time": "09:00"})
    bot.handle_update(bctx, time_reply("10:15"))
    bot.handle_update(bctx, time_reply("10:15", line="Schedule t2 · new time"))
    assert [body for _, _, body in writes(fake_core)] == [
        {"recurrence": {"kind": "once", "date": "2027-01-04", "time": "10:15"}},
        {"recurrence": {"kind": "monthly", "day": -1, "time": "10:15"}}]


@pytest.mark.parametrize("text", ["24:00", "9:7", "930", "nine", "09:30 please", "٠٩:٣٠"])
def test_a_reply_that_is_not_a_time_is_refused_without_a_write(bctx, tg, fake_core, world,
                                                                 text):
    world.add("Daily report")
    bot.handle_update(bctx, time_reply(text))
    assert writes(fake_core) == []
    assert tg.sent()[0]["text"] == "Not a time - send one like 09:30"


def test_a_time_for_an_interval_rule_or_a_gone_schedule_is_said(bctx, tg, fake_core, world):
    world.add("Hourly", recurrence={"kind": "interval", "every_minutes": 60})
    bot.handle_update(bctx, time_reply("09:30"))
    bot.handle_update(bctx, time_reply("09:30", line="Schedule t9 · new time"))
    assert writes(fake_core) == []
    assert [kw["text"] for kw in tg.sent()] == [
        "<b>Hourly</b> runs every 1 h and has no time of day - change it in the panel",
        "Schedule not found - not changed"]


def test_a_refused_or_unreachable_time_change_is_said(bctx, tg, fake_core, world):
    world.add("Daily report")
    real = fake_core.router
    fake_core.router = lambda method, path, body: (
        (400, {"detail": "recurrence.time must be <HH:MM>"}) if method == "PATCH"
        else real(method, path, body))
    bot.handle_update(bctx, time_reply("09:30"))
    assert tg.sent()[0]["text"] == "recurrence.time must be &lt;HH:MM&gt;"
    fake_core.stop()
    bot.handle_update(bctx, time_reply("09:30"))
    assert tg.sent()[1]["text"] == "Tether's server is unreachable - not changed"


def test_schedule_callbacks_under_64_bytes():
    big = nav.ID_MAX
    longest_back = nav.back_list("x", big, 99)
    datas = [nav.schedules(99), nav.schedule(big, 99), nav.schedule_enable(big, 99, True),
             nav.schedule_enable(big, 99, False), nav.schedule_run(big, 99),
             nav.schedule_run(big, 99, confirm=True), nav.schedule_delete(big, 99),
             nav.schedule_delete(big, 99, confirm=True), nav.schedule_presets(big, longest_back),
             nav.schedule_time(big, 99), *(nav.schedule_preset(big, k) for k in nav.PRESETS)]
    assert all(len(d.encode()) < nav.MAX_BYTES for d in datas)
    assert nav.schedule_delete(big, 99, confirm=True) == "tdc:2147483647:99"
    assert len(nav.schedule_delete(big, 99, confirm=True)) == 17
    assert len(nav.schedule_preset(big, "d")) == 16
    assert max(len(d) for d in datas) == len(f"ts:{big}:{longest_back}") == 30
    for d in datas:  # each one is a screen button the router knows
        assert nav.parse(d).prefix == d.split(":", 1)[0]
        assert d.split(":", 1)[0] in bot.CALLBACKS
    assert ui.button("x", nav.schedule_delete(big, 99, confirm=True))
