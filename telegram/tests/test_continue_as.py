"""The paused notice's `Continue as #N`: an unpinned session switches the Mac's active account,
a pinned one is stopped and resumed on the chosen account."""

import html
import types

import pytest
import worlds

from wm_telegram import bot, continue_as
from wm_telegram.bot import BotContext
from wm_telegram.core import Core

OWNER = 42
NOTICE = ("Paused at the usage limit - cs-42 fix tests\n"
          "It can go on after the limit resets, or on another account.")
MARKUP = {"inline_keyboard": [[{"text": "Continue as #1", "callback_data": "pa:42:1"},
                               {"text": "Continue as #3", "callback_data": "pa:42:3"}]]}
ASK_MARKUP = {"inline_keyboard": [[{"text": "Switch", "callback_data": "pac:42:1"},
                                   {"text": "Cancel", "callback_data": "pax:42"}]]}
WARNING = ("Switching Mac Studio to #1 also switches its 2 other running sessions, including "
           "ones you started yourself.")


class Clock:
    """The time `continue_as` waits on: a sleep only moves it."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(continue_as, "time",
                        types.SimpleNamespace(monotonic=fake.monotonic, sleep=fake.sleep))
    return fake


@pytest.fixture(autouse=True)
def fresh_asked():
    continue_as._asked.clear()


@pytest.fixture
def ctx(fake_core, tg):
    return BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url="https://panel.example")


class World:
    """Core for session 42 on Mac Studio (accounts 1, 2, 3; 2 active). A stop ends the session
    after `ends_after` reads of it; `None` never."""

    def __init__(self, fake_core, state="idle", account=None, ends_after=1, others=1, refuse=None):
        self.fake_core = fake_core
        self.row = worlds.session(42, 1, state=state, title="fix tests", account=account)
        self.machine = worlds.machine(1, "Mac Studio", active=2, accounts=(1, 2, 3),
                                      non_ended_sessions=others)
        self.ends_after = ends_after
        self.refuse = refuse or {}
        self.reads_since_stop = None
        fake_core.router = self.route

    def route(self, method, path, body):
        if path in self.refuse:
            return self.refuse[path]
        if (method, path) == ("GET", "/api/machines"):
            return 200, {"machines": [self.machine]}
        if (method, path) == ("GET", "/api/sessions/42"):
            if self.reads_since_stop is not None:
                self.reads_since_stop += 1
                if self.ends_after is not None and self.reads_since_stop > self.ends_after:
                    self.row.update(state="ended")
            return 200, worlds.detail({**self.row, "machine_name": "Mac Studio"})
        if (method, path) == ("POST", "/api/sessions/42/stop"):
            self.reads_since_stop = 0
            return 201, {"command_id": 1}
        if (method, path) == ("POST", "/api/sessions/42/resume"):
            self.row.update(state="starting")
            return 201, {"command_id": 2}
        if method == "POST":
            return 201, {"command_id": 3}
        return None

    def posts(self):
        return [(path, body) for method, path, body in self.fake_core.calls if method == "POST"]


def press(data="pa:42:1", message_id=300, text=NOTICE, cb_id="cb1", markup=MARKUP):
    message = {"message_id": message_id, "chat": {"id": OWNER}, "text": text,
               "reply_markup": markup}
    return {"update_id": 1, "callback_query": {"id": cb_id, "data": data, "from": {"id": OWNER},
                                               "message": message}}


def edits(tg):
    return [kw for name, kw in tg.calls if name == "edit_message"]


def answers(tg):
    return [kw["text"] for name, kw in tg.calls if name == "answer_callback"]


def confirm(ctx, tg, data="pac:42:1", cb_id="cb2"):
    """Press a button of the warning the last press put on the notice."""
    asked = edits(tg)[-1]
    # Telegram hands the bot the message's plain text, not the HTML the bot wrote
    bot.handle_update(ctx, press(data, text=html.unescape(asked["text"]), cb_id=cb_id,
                                 markup=asked["reply_markup"]))


def switch(ctx, tg, data="pa:42:1"):
    """The two presses an unpinned session's Continue as takes: the ask, then Switch."""
    bot.handle_update(ctx, press(data))
    confirm(ctx, tg, data.replace("pa:", "pac:", 1))


def test_an_unpinned_session_asks_before_it_switches_the_machine(ctx, tg, fake_core, clock):
    world = World(fake_core, others=3)
    bot.handle_update(ctx, press())
    assert world.posts() == []  # nothing is switched by the first press
    assert [(e["message_id"], e["text"], e["reply_markup"]) for e in edits(tg)] == [
        (300, f"{NOTICE}\n\n{WARNING}", ASK_MARKUP)]
    assert answers(tg) == [None]


def test_a_machine_with_no_other_session_asks_with_the_short_warning(ctx, tg, fake_core, clock):
    World(fake_core, others=1)
    bot.handle_update(ctx, press())
    assert edits(tg)[0]["text"] == f"{NOTICE}\n\nSwitching Mac Studio to #1."


def test_cancel_brings_the_notice_and_its_buttons_back(ctx, tg, fake_core, clock):
    world = World(fake_core, others=3)
    bot.handle_update(ctx, press())
    confirm(ctx, tg, "pax:42")
    assert world.posts() == []
    assert [(e["text"], e["reply_markup"]) for e in edits(tg)][-1] == (NOTICE, MARKUP)
    assert answers(tg) == [None, None]


def test_cancel_after_a_restart_rebuilds_the_account_buttons(ctx, tg, fake_core, clock):
    """The bot forgot the notice's buttons (it restarted): they come from the session."""
    World(fake_core, others=3)
    bot.handle_update(ctx, press())
    continue_as._asked.clear()
    confirm(ctx, tg, "pax:42")
    assert edits(tg)[-1]["text"] == NOTICE
    assert edits(tg)[-1]["reply_markup"] == {"inline_keyboard": [
        [{"text": "Continue as #1 user1", "callback_data": "pa:42:1"}],
        [{"text": "Continue as #3 user3", "callback_data": "pa:42:3"}],
        [{"text": "Show session", "callback_data": "sc:42"}]]}


def test_an_unpinned_session_switches_the_machines_active_account(ctx, tg, fake_core, clock):
    world = World(fake_core, others=3)
    switch(ctx, tg)
    assert world.posts() == [("/api/machines/1/switch-account", {"account": 1})]
    said = (f"{NOTICE}\n\nSwitched Mac Studio to #1 - send a message to go on. It also "
            "switched its 2 other running sessions, including ones you started yourself.")
    assert [(e["message_id"], e["text"], e["reply_markup"]) for e in edits(tg)][-1] == (
        300, said, None)
    assert answers(tg) == [None, None]


def test_a_confirmed_switch_of_a_session_that_ended_says_to_resume_it(ctx, tg, fake_core, clock):
    world = World(fake_core, state="ended", others=0)
    switch(ctx, tg)
    assert world.posts() == [("/api/machines/1/switch-account", {"account": 1})]
    assert edits(tg)[-1]["text"] == (
        f"{NOTICE}\n\nSwitched Mac Studio to #1 - Resume cs-42 to go on.")


def test_a_session_pinned_since_the_ask_is_not_switched(ctx, tg, fake_core, clock):
    world = World(fake_core, others=3)
    bot.handle_update(ctx, press())
    world.row.update(account=2)
    confirm(ctx, tg)
    assert world.posts() == []
    assert edits(tg)[-1]["text"] == (
        f"{NOTICE}\n\ncs-42 is pinned to #2 now - press Continue as again.")
    assert edits(tg)[-1]["reply_markup"] == MARKUP


def test_a_machine_with_no_other_running_session_says_no_more(ctx, tg, fake_core, clock):
    World(fake_core, others=1)
    switch(ctx, tg)
    assert edits(tg)[-1]["text"] == (
        f"{NOTICE}\n\nSwitched Mac Studio to #1 - send a message to go on.")


def test_the_notice_text_is_escaped(ctx, tg, fake_core, clock):
    World(fake_core)
    bot.handle_update(ctx, press(text="cs-42 <b>&</b>"))
    assert edits(tg)[0]["text"].startswith("cs-42 &lt;b&gt;&amp;&lt;/b&gt;\n\nSwitching")
    confirm(ctx, tg)
    assert edits(tg)[-1]["text"].startswith("cs-42 &lt;b&gt;&amp;&lt;/b&gt;\n\nSwitched")


def test_a_refused_switch_says_why_and_keeps_the_buttons(ctx, tg, fake_core, clock):
    World(fake_core, refuse={"/api/machines/1/switch-account": (409, {"detail": "cswap is busy"})})
    switch(ctx, tg)
    assert [(e["text"], e["reply_markup"]) for e in edits(tg)][-1] == (
        f"{NOTICE}\n\nNot switched: cswap is busy", MARKUP)
    bot.handle_update(ctx, press(cb_id="cb3"))  # the guard was released: it may be asked again
    assert answers(tg)[-1] is None
    assert edits(tg)[-1]["reply_markup"] == ASK_MARKUP


def test_continue_as_account_restarts(ctx, tg, fake_core, clock):
    """A pinned session is stopped, waited for and resumed with the chosen account."""
    world = World(fake_core, account=2, ends_after=2)
    bot.handle_update(ctx, press("pa:42:3"))
    assert world.posts() == [("/api/sessions/42/stop", {}),
                             ("/api/sessions/42/resume", {"account": 3})]
    assert not [1 for _, p, _ in fake_core.calls if "switch-account" in p]  # the Mac stays put
    went_on = (f"{NOTICE}\n\ncs-42 went on as #3 - it resumed on that account. "
               "Send a message to go on.")
    assert [(e["text"], e["reply_markup"]) for e in edits(tg)] == [
        (f"{NOTICE}\n\nStopping cs-42 to go on as #3...", None), (went_on, None)]
    assert clock.sleeps == [continue_as.POLL_SECONDS] * 2


def test_a_pinned_session_that_already_ended_is_only_resumed(ctx, tg, fake_core, clock):
    world = World(fake_core, state="ended", account=2)
    bot.handle_update(ctx, press("pa:42:1"))
    assert world.posts() == [("/api/sessions/42/resume", {"account": 1})]
    assert "cs-42 went on as #1" in edits(tg)[-1]["text"]
    assert clock.sleeps == []


def test_continue_as_account_stop_fails_says_why(ctx, tg, fake_core, clock):
    world = World(fake_core, account=2,
                  refuse={"/api/sessions/42/stop": (409, {"detail": "The machine is offline"})})
    bot.handle_update(ctx, press("pa:42:3"))
    assert world.posts() == [("/api/sessions/42/stop", {})]
    assert edits(tg)[-1]["text"] == f"{NOTICE}\n\nNot switched: The machine is offline"
    assert edits(tg)[-1]["reply_markup"] == MARKUP


def test_a_session_that_does_not_end_in_30_seconds_is_not_resumed(ctx, tg, fake_core, clock):
    world = World(fake_core, account=2, ends_after=None)
    bot.handle_update(ctx, press("pa:42:3"))
    assert world.posts() == [("/api/sessions/42/stop", {})]
    assert clock.now >= continue_as.WAIT_SECONDS == 30
    assert edits(tg)[-1]["text"] == (
        f"{NOTICE}\n\ncs-42 did not end within 30 s - not resumed on #3. "
        "Press the button again once it has ended.")
    assert edits(tg)[-1]["reply_markup"] == MARKUP


def test_a_refused_resume_says_the_session_stopped_and_why(ctx, tg, fake_core, clock):
    world = World(fake_core, account=2, refuse={
        "/api/sessions/42/resume": (400, {"detail": "account 3 is not signed in"})})
    bot.handle_update(ctx, press("pa:42:3"))
    assert [p for p, _ in world.posts()] == ["/api/sessions/42/stop", "/api/sessions/42/resume"]
    assert edits(tg)[-1]["text"] == (
        f"{NOTICE}\n\ncs-42 stopped, but it did not resume on #3: account 3 is not signed in")
    assert edits(tg)[-1]["reply_markup"] == MARKUP


def test_a_double_press_acts_once(ctx, tg, fake_core, clock):
    world = World(fake_core)
    bot.handle_update(ctx, press())
    asked = edits(tg)[-1]
    for cb_id in ("cb2", "cb3"):
        bot.handle_update(ctx, press("pac:42:1", text=html.unescape(asked["text"]),
                                     cb_id=cb_id,
                                     markup=asked["reply_markup"]))
    assert len(world.posts()) == 1
    assert answers(tg) == [None, None, "Already sent"]


def test_core_down_says_nothing_was_done(ctx, tg, fake_core, clock):
    World(fake_core)
    fake_core.stop()
    for data in ("pa:42:1", "pac:42:1"):
        bot.handle_update(ctx, press(data))
    assert answers(tg) == ["Mooring's server is unreachable - not switched"] * 2
    assert edits(tg) == []


def test_a_session_core_does_not_know_is_toasted(ctx, tg, fake_core, clock):
    fake_core.router = lambda method, path, body: (404, {"detail": "not found"})
    bot.handle_update(ctx, press())
    assert answers(tg) == ["cs-42 not found - not switched"]
    assert edits(tg) == []


def test_a_codex_session_is_stopped_and_resumed_on_the_account_never_switched(
        ctx, tg, fake_core, clock):
    """cswap's switch is Claude's: a Codex session goes on by a resume, whether or not pinned."""
    world = World(fake_core)
    world.row["agent"] = "codex"
    world.machine["agents"] = [*world.machine["agents"], worlds.codex_agent()]
    world.machine["accounts"] += [worlds.account(1, active=True, agent="codex"),
                                  worlds.account(2, agent="codex")]
    bot.handle_update(ctx, press("pa:42:2"))
    assert world.posts() == [("/api/sessions/42/stop", {}),
                             ("/api/sessions/42/resume", {"account": 2})]
    assert "cs-42 went on as #2" in edits(tg)[-1]["text"]
