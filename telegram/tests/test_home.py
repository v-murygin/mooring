"""The Home screen: counts by display state, machine lines, the fixed grid, core down."""

import pytest
import worlds
from fake_core import Schedules

from wm_telegram import bot, home
from wm_telegram.bot import BotContext
from wm_telegram.core import Core, CoreDown

OWNER = 42


@pytest.fixture
def ctx(fake_core, tg):
    return BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url="https://panel.example")


def press(data="h", message_id=9, cb_id="cb1"):
    return {"callback_query": {"id": cb_id, "data": data, "from": {"id": OWNER},
                               "message": {"message_id": message_id, "chat": {"id": OWNER}}}}


def command(text, message_id=5):
    return {"message": {"message_id": message_id, "chat": {"id": OWNER}, "from": {"id": OWNER},
                        "text": text}}


def grid(counts=(0, 0, 0), schedules=0):
    """The Home keyboard; `schedules` None is the row without a count (its read failed)."""
    needs, running, every = counts
    return {"inline_keyboard": [
        [{"text": f"Needs input ({needs})", "callback_data": "sl:n:0:0"},
         {"text": f"Running ({running})", "callback_data": "sl:r:0:0"}],
        [{"text": f"All sessions ({every})", "callback_data": "sl:a:0:0"},
         {"text": "History", "callback_data": "hm:0:0"}],
        [{"text": "New session", "callback_data": "nw"},
         {"text": "Machines", "callback_data": "ml"}],
        [{"text": "Settings", "callback_data": "cf"},
         {"text": "Refresh", "callback_data": "h"}],
        [{"text": "Schedules" if schedules is None else f"Schedules ({schedules})",
          "callback_data": "tl:0"}],
    ]}


def gets(fake_core):
    return [path for method, path, _ in fake_core.calls if method == "GET"]


def test_home_counts_by_display_state_and_per_machine(ctx, tg, fake_core):
    machines = [worlds.machine(1, "Mac Studio", active=2),
                worlds.machine(2, "MacBook Air", online=False, active=1)]
    sessions = [worlds.session(10, 1, state="needs_input", kind="permission"),
                worlds.session(11, 1, state="running"),
                worlds.session(12, 1, state="starting"),
                worlds.session(13, 1, state="idle"),
                worlds.session(14, 1, state="idle"),
                worlds.session(15, 1, state="idle"),
                worlds.session(20, 2, state="needs_input", kind="question"),
                worlds.session(30, 1, state="ended")]
    worlds.serve(fake_core, machines, sessions)
    bot.handle_update(ctx, command("/home"))
    assert gets(fake_core) == ["/api/sessions?view=active", "/api/machines", "/api/schedules"]
    assert [name for name, _ in tg.calls] == ["send_message"]
    sent = tg.sent()[0]
    offline = worlds.tg_time(machines[1]["last_seen_at"], "r", "2h ago")
    assert sent["text"] == (
        "<b>Mooring</b>\n"
        "1 needs input · 2 running · 3 idle\n"
        "\n"
        "<b>Mac Studio</b> · online · #2\n"
        "1 needs input · 2 running · 3 idle\n"
        f"<b>MacBook Air</b> · offline {offline} · #1\n"
        "1 session, state unknown")
    # the offline session counts only in All sessions
    assert sent["reply_markup"] == grid((1, 2, 7))
    assert sent["reply_to"] is None


def test_home_grid_is_stable_with_zero_counts(ctx, tg, fake_core):
    worlds.serve(fake_core, [worlds.machine(1, "Mac Studio", accounts=None)], [])
    bot.handle_update(ctx, command("/start"))
    sent = tg.sent()[0]
    assert sent["text"] == ("<b>Mooring</b>\n0 need input · 0 running · 0 idle\n\n"
                            "<b>Mac Studio</b> · online\nNo sessions")
    assert sent["reply_markup"] == grid()
    # every cell of the grid is under Telegram's 64 bytes and none is empty
    for row in sent["reply_markup"]["inline_keyboard"][:4]:
        assert len(row) == 2


def test_home_with_no_machines_says_so(ctx, tg, fake_core):
    worlds.serve(fake_core, [], [])
    bot.handle_update(ctx, press())
    assert tg.calls == [
        ("edit_message", {"chat_id": OWNER, "message_id": 9,
                          "text": "<b>Mooring</b>\n0 need input · 0 running · 0 idle\n\n"
                                  "No machines paired - add one in the panel",
                          "reply_markup": grid()}),
        ("answer_callback", {"callback_id": "cb1", "text": None}),
    ]


def test_home_core_down_offers_retry(ctx, tg, fake_core):
    fake_core.stop()
    bot.handle_update(ctx, press())
    assert tg.calls == [
        ("edit_message", {"chat_id": OWNER, "message_id": 9, "text": "Mooring's server is unreachable",
                          "reply_markup": {"inline_keyboard": [
                              [{"text": "Retry", "callback_data": "h"}]]}}),
        ("answer_callback", {"callback_id": "cb1", "text": None}),
    ]


def test_home_core_refused_says_its_detail(ctx, tg, fake_core):
    fake_core.router = lambda method, path, body: (
        (500, {"detail": "db <down>"}) if path == "/api/machines" else None)
    home.open(ctx)
    sent = tg.sent()[0]
    assert sent["text"] == "Not done: db &lt;down&gt;"
    assert sent["reply_markup"] == {"inline_keyboard": [[{"text": "Retry", "callback_data": "h"}]]}


def test_refresh_edits_in_place(ctx, tg, fake_core):
    machines = [worlds.machine(1, "Mac Studio")]
    sessions = [worlds.session(10, 1, state="running")]
    worlds.serve(fake_core, machines, sessions)
    bot.handle_update(ctx, command("/home"))
    sessions.append(worlds.session(11, 1, state="needs_input", kind="ask"))
    bot.handle_update(ctx, press(message_id=100, cb_id="cb2"))
    assert [name for name, _ in tg.calls] == ["send_message", "edit_message", "answer_callback"]
    edit = tg.calls[1][1]
    assert edit["message_id"] == 100
    assert "1 needs input · 1 running · 0 idle" in edit["text"]
    assert edit["reply_markup"] == grid((1, 1, 2))
    assert tg.calls[2] == ("answer_callback", {"callback_id": "cb2", "text": None})


def test_a_second_home_command_deletes_the_first_screen(ctx, tg, fake_core):
    worlds.serve(fake_core, [], [])
    bot.handle_update(ctx, command("/home"))
    bot.handle_update(ctx, command("/home", message_id=6))
    assert [name for name, _ in tg.calls] == ["send_message", "send_message", "delete_message"]
    assert tg.calls[2][1] == {"chat_id": OWNER, "message_id": 100}


def test_home_has_schedules_row(ctx, tg, fake_core):
    """The fifth row, under the fixed 4x2 grid: the count is the enabled schedules only."""
    fake = Schedules()
    fake.add("Daily report")
    fake.add("Hourly", recurrence={"kind": "interval", "every_minutes": 60})
    fake.add("Paused one", enabled=False)
    worlds.serve(fake_core, [worlds.machine(1, "Mac Studio")], [], extra=fake.route)
    bot.handle_update(ctx, command("/home"))
    keyboard = tg.sent()[0]["reply_markup"]
    assert keyboard == grid(schedules=2)
    assert keyboard["inline_keyboard"][4] == [{"text": "Schedules (2)", "callback_data": "tl:0"}]


@pytest.mark.parametrize("status", [500, 404])
def test_home_survives_a_failing_schedules_read(ctx, tg, fake_core, status):
    """Only `/api/schedules` fails (a 500, or a core without the route): the whole grid is
    still sent and the Schedules row keeps its place, without a count."""
    machines = [worlds.machine(1, "Mac Studio")]
    sessions = [worlds.session(10, 1, state="needs_input", kind="ask")]
    worlds.serve(fake_core, machines, sessions, extra=lambda method, path, body: (
        (status, {"detail": "boom"}) if path == "/api/schedules" else None))
    bot.handle_update(ctx, command("/home"))
    sent = tg.sent()[0]
    assert sent["text"].startswith("<b>Mooring</b>\n1 needs input · 0 running · 0 idle")
    assert sent["reply_markup"] == grid((1, 0, 1), schedules=None)


def test_home_survives_core_down_on_the_schedules_read(ctx, tg, fake_core, monkeypatch):
    worlds.serve(fake_core, [worlds.machine(1, "Mac Studio")], [])
    real = ctx.core.call

    def call(method, path, body=None):
        if path == "/api/schedules":
            raise CoreDown("schedules read timed out")
        return real(method, path, body)
    monkeypatch.setattr(ctx.core, "call", call)
    bot.handle_update(ctx, press())
    assert tg.calls[0][1]["reply_markup"] == grid(schedules=None)
