"""The Machines list, the Machine card and the agent watchdog controls."""

import pytest
import worlds
from fake_core import FakeCore

from wm_telegram import bot, machines_view, nav, prompts
from wm_telegram.bot import BotContext
from wm_telegram.core import Core

OWNER = 42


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


def press(data, message_id=9):
    return {"update_id": 2, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": OWNER},
        "message": {"message_id": message_id, "chat": {"id": OWNER}}}}


def last_edit(tg):
    return [kw for name, kw in tg.calls if name == "edit_message"][-1]


def answers(tg):
    return [kw["text"] for name, kw in tg.calls if name == "answer_callback"]


def data_of(markup):
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


def labels(markup):
    return [[b["text"] for b in row] for row in markup["inline_keyboard"]]


def posts(core):
    return [(path, body) for method, path, body in core.calls if method == "POST"]


def watchdog_world(core, machines, sessions=(), status=None, post=(201, {"created": True})):
    status = status or {"heartbeat": {"at": worlds.iso_ago(20), "age_seconds": 20,
                                      "version": "0.2.1", "pid": 5, "state": "ok"},
                        "commands": [{"id": 1, "command": "restart", "status": "done",
                                      "finished_at": worlds.iso_ago(3 * 3600)}], "events": []}

    def extra(method, path, body):
        if path.endswith("/watchdog") and method == "GET":
            return 200, status
        if path.endswith("/watchdog/commands") and method == "POST":
            return post
        return None
    worlds.serve(core, list(machines), list(sessions), extra=extra)


def test_machines_list_one_button_per_machine(ctx, core, tg):
    studio = worlds.machine(1, "Mac <Studio>", accounts=(1, 2), active=2)
    air = worlds.machine(2, "MacBook Air", online=False, accounts=None)
    sessions = [worlds.session(1, 1), worlds.session(2, 1, state="idle"),
                worlds.session(3, 2), worlds.session(4, 2, state="ended")]
    worlds.serve(core, [studio, air], sessions)
    bot.handle_update(ctx, press("ml"))
    edit = last_edit(tg)
    offline = worlds.tg_time(air["last_seen_at"], "r", "2h ago")
    assert edit["text"] == ("<b>Machines</b>\n"
                            "<b>Mac &lt;Studio&gt;</b> · online · #2 · 2 sessions\n"
                            f"<b>MacBook Air</b> · offline {offline} · 1 session")
    assert labels(edit["reply_markup"]) == [["Mac <Studio>"], ["MacBook Air"], ["Home"]]
    assert data_of(edit["reply_markup"]) == ["m:1", "m:2", "h"]

    # the command entry sends a new screen
    machines_view.open(ctx)
    assert tg.sent()[-1]["text"] == edit["text"]


def test_machine_card_text(ctx, core, tg):
    studio = worlds.machine(1, "Mac Studio")
    studio["accounts"] = [
        worlds.account(1, email="a@x.com", five_hour=34.4, seven_day=12),
        worlds.account(2, email="b@y.com", active=True, five_hour=80, seven_day=40)]
    sessions = [worlds.session(1, 1, state="needs_input"), worlds.session(2, 1),
                worlds.session(3, 1, state="starting"), worlds.session(4, 1, state="idle")]
    worlds.serve(core, [studio], sessions)
    bot.handle_update(ctx, press("m:1"))
    seen = worlds.tg_time(studio["last_seen_at"], "r", "12s ago")
    assert last_edit(tg)["text"] == (
        f"<b>Mac Studio</b> · online · seen {seen}\n"
        "Agent 0.2.1 · cswap 0.29.0 · cswap auto off\n"
        "<b>Accounts</b>\n"
        "#1 · a@x.com · 5h 34% · 7d 12%\n"
        "#2 · b@y.com · active · 5h 80% · 7d 40%\n"
        "<b>Sessions</b> 1 needs input · 2 running · 1 idle\n"
        "No agent watchdog installed")
    assert answers(tg) == [None]

    # offline: the sessions' state is unknown, the age is the last sighting
    worlds.serve(core, [worlds.machine(1, "Mac Studio", online=False)], sessions)
    bot.handle_update(ctx, press("m:1"))
    text = last_edit(tg)["text"]
    assert worlds.untag(text).startswith("<b>Mac Studio</b> · offline · seen 2h ago\n")
    assert "<b>Sessions</b> 4 active, state unknown (offline)" in text

    # no accounts report, no auto-switch entry, no sessions
    worlds.serve(core, [worlds.machine(1, "Mac Studio", accounts=None,
                                        agents=worlds.claude_agents(auto_switch=None))], [])
    bot.handle_update(ctx, press("m:1"))
    text = last_edit(tg)["text"]
    assert "<b>Accounts</b> no report yet" in text
    assert "<b>Sessions</b> none active" in text and "cswap auto -" in text

    aliased = worlds.machine(1, "Mac Studio")
    aliased["accounts"][0]["label"] = "<work>"
    worlds.serve(core, [aliased], [])
    bot.handle_update(ctx, press("m:1"))
    text = last_edit(tg)["text"]
    assert "#1 · &lt;work&gt; · 5h - · 7d -" in text

    # a machine core does not list
    bot.handle_update(ctx, press("m:9"))
    edit = last_edit(tg)
    assert edit["text"] == "Machine not found"
    assert data_of(edit["reply_markup"]) == ["ml", "h"]


def test_switch_buttons_skip_the_active_account(ctx, core, tg):
    studio = worlds.machine(1, "Mac Studio", accounts=(1, 2, 3), active=2)
    worlds.serve(core, [studio], [])
    bot.handle_update(ctx, press("m:1"))
    markup = last_edit(tg)["reply_markup"]
    assert labels(markup)[1] == ["Switch to user1", "Switch to user3"]
    assert data_of(markup)[2:4] == ["sw:1:1", "sw:1:3"]
    assert "sw:1:2" not in data_of(markup)

    worlds.serve(core, [worlds.machine(1, "Mac Studio", accounts=(1, 2, 3, 4, 5), active=1)], [])
    bot.handle_update(ctx, press("m:1"))
    assert [len(r) for r in labels(last_edit(tg)["reply_markup"])] == [2, 2, 2, 3]


def test_watchdog_rows_only_with_a_watchdog(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "A", has_watchdog=True),
                          worlds.machine(2, "B", has_watchdog=False)])
    bot.handle_update(ctx, press("m:1"))
    edit = last_edit(tg)
    assert worlds.untag(edit["text"]).endswith(
        "<b>Agent watchdog</b> beat 20s ago · 0.2.1 · last: restart done 3h ago")
    assert edit["text"].count('<tg-time unix="') == 3  # seen, beat, last command
    assert {"wd:1:r", "wu:1"} <= set(data_of(edit["reply_markup"]))
    assert labels(edit["reply_markup"])[0] == ["Sessions here", "History"]
    assert data_of(edit["reply_markup"])[:2] == ["sl:a:1:0", "hm:1:0"]
    assert labels(edit["reply_markup"])[-1] == ["Machines", "Refresh", "Home"]

    bot.handle_update(ctx, press("m:2"))
    edit = last_edit(tg)
    assert edit["text"].endswith("No agent watchdog installed")
    assert not [d for d in data_of(edit["reply_markup"]) if d.startswith(("wd", "wu"))]
    # the status was read only for the machine that has a watchdog
    assert [p for _, p, _ in core.calls if p.endswith("/watchdog")] == ["/api/machines/1/watchdog"]


def test_watchdog_with_no_heartbeat_or_a_refused_read(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "A", has_watchdog=True)],
                   status={"heartbeat": None, "commands": [], "events": []})
    bot.handle_update(ctx, press("m:1"))
    assert last_edit(tg)["text"].endswith("<b>Agent watchdog</b> no heartbeat")

    worlds.serve(core, [worlds.machine(1, "A", has_watchdog=True)], [],
                 extra=lambda m, p, b: (500, {"detail": "boom"}) if p.endswith("/watchdog")
                 else None)
    bot.handle_update(ctx, press("m:1"))
    assert last_edit(tg)["text"].endswith("<b>Agent watchdog</b> status unavailable")


def test_stop_or_start_agent_by_online_state(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "On", has_watchdog=True),
                          worlds.machine(2, "Off", online=False, has_watchdog=True)])
    bot.handle_update(ctx, press("m:1"))
    online = data_of(last_edit(tg)["reply_markup"])
    assert "wd:1:t" in online and "wd:1:s" not in online
    bot.handle_update(ctx, press("m:2"))
    offline = data_of(last_edit(tg)["reply_markup"])
    assert "wd:2:s" in offline and "wd:2:t" not in offline


@pytest.mark.parametrize("c, word, text", [
    ("r", "Restart", ("Restart the agent on <b>Mac Studio</b>? Running sessions keep running "
                      "in tmux.")),
    ("t", "Stop", ("Stop the agent on <b>Mac Studio</b>? Sessions keep running but nothing "
                   "reports until it starts again.")),
    ("s", "Start", "Start the agent on <b>Mac Studio</b>?")])
def test_watchdog_asks_before_it_posts(ctx, core, tg, c, word, text):
    watchdog_world(core, [worlds.machine(1, "Mac Studio", has_watchdog=True)])
    bot.handle_update(ctx, press(f"wd:1:{c}"))
    edit = last_edit(tg)
    assert edit["text"] == text
    assert labels(edit["reply_markup"]) == [[word, "Cancel"]]
    assert data_of(edit["reply_markup"]) == [f"wdc:1:{c}", "m:1"]
    assert posts(core) == []


def test_watchdog_confirm_then_one_post(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "Mac Studio", has_watchdog=True)])
    bot.handle_update(ctx, press("wdc:1:r"))
    bot.handle_update(ctx, press("wdc:1:r"))
    assert posts(core) == [("/api/machines/1/watchdog/commands", {"command": "restart"})]
    assert answers(tg) == ["Sent - Mac Studio's watchdog picks it up shortly", "Already sent"]
    edits = [kw for name, kw in tg.calls if name == "edit_message"]
    assert len(edits) == 1 and edits[0]["text"].startswith("<b>Mac Studio</b> · online")

    # Stop and Start map to their words; another card is another guard
    bot.handle_update(ctx, press("wdc:1:t", message_id=10))
    bot.handle_update(ctx, press("wdc:1:s", message_id=11))
    assert [b["command"] for _, b in posts(core)] == ["restart", "stop", "start"]


def test_a_second_restart_from_the_same_card_posts_again(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "Mac Studio", has_watchdog=True)])
    bot.handle_update(ctx, press("wd:1:r"))
    bot.handle_update(ctx, press("wdc:1:r"))
    bot.handle_update(ctx, press("wdc:1:r"))  # a double tap of that Confirm
    assert len(posts(core)) == 1
    # minutes later: the owner presses Restart on the same card again, then Confirm
    bot.handle_update(ctx, press("wd:1:r"))
    bot.handle_update(ctx, press("wdc:1:r"))
    bot.handle_update(ctx, press("wdc:1:r"))
    assert len(posts(core)) == 2
    assert answers(tg).count("Sent - Mac Studio's watchdog picks it up shortly") == 2
    assert answers(tg).count("Already sent") == 2


def test_a_watchdog_refusal_is_toasted(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "Mac Studio", has_watchdog=True)],
                   post=(409, {"detail": "this machine has no watchdog"}))
    bot.handle_update(ctx, press("wdc:1:r"))
    assert answers(tg) == ["this machine has no watchdog"]
    assert last_edit(tg)["text"].startswith("<b>Mac Studio</b>")  # the card is back
    bot.handle_update(ctx, press("wdc:1:r"))  # a refused press is not a sent one
    assert len(posts(core)) == 2 and answers(tg)[-1] == "this machine has no watchdog"


def test_switch_buttons_name_the_account_as_the_owner_calls_it(ctx, core, tg):
    studio = worlds.machine(1, "Mac Studio", accounts=(1, 2, 3, 4), active=1)
    others = studio["accounts"]
    others[1]["label"] = " work "
    others[2]["label"] = "sam.lee@example.com"
    others[3]["label"] = ""
    worlds.serve(core, [studio], [])
    bot.handle_update(ctx, press("m:1"))
    markup = last_edit(tg)["reply_markup"]
    assert labels(markup)[1:3] == [["Switch to work", "Switch to sam.lee"],
                                   ["Switch to account 4"]]
    assert data_of(markup)[2:5] == ["sw:1:2", "sw:1:3", "sw:1:4"]


def two_agent_studio():
    studio = worlds.machine(1, "Mac Studio", active=2, accounts=(1, 2))
    studio["agents"] = [*studio["agents"], worlds.codex_agent()]
    studio["accounts"] += [worlds.account(1, active=True, alias="work", agent="codex",
                                          five_hour=10, seven_day=3),
                           worlds.account(2, alias="spare", agent="codex", signed_in=False)]
    return studio


def test_the_card_lists_the_agents_and_the_accounts_of_each(ctx, core, tg):
    worlds.serve(core, [two_agent_studio()], [])
    bot.handle_update(ctx, press("m:1"))
    text = last_edit(tg)["text"]
    assert text.split("\n")[1:9] == [
        "Agent 0.2.1 · cswap 0.29.0 · cswap auto off",
        "Agents Claude 2.1.329 · Codex 0.151.0",
        "<b>Accounts</b>",
        "<b>Claude</b>",
        "#1 · user1@example.com · 5h - · 7d -",
        "#2 · user2@example.com · active · 5h - · 7d -",
        "<b>Codex</b>",
        "#1 · work · active · 5h 10% · 7d 3%"]
    assert "#2 · spare · signed out · 5h - · 7d -" in text
    # only Claude's accounts are switched by cswap
    assert [d for d in data_of(last_edit(tg)["reply_markup"]) if d.startswith("sw:")] == ["sw:1:1"]


def test_a_signed_out_agent_is_marked(ctx, core, tg):
    studio = two_agent_studio()
    studio["agents"][1]["signed_in"] = False
    worlds.serve(core, [studio], [])
    bot.handle_update(ctx, press("m:1"))
    assert "Agents Claude 2.1.329 · Codex 0.151.0 (signed out)" in last_edit(tg)["text"]


def test_one_agent_is_not_named_on_the_card(ctx, core, tg):
    worlds.serve(core, [worlds.machine(1, "Mac Studio")], [])
    bot.handle_update(ctx, press("m:1"))
    text = last_edit(tg)["text"]
    assert "Agents " not in text and "<b>Claude</b>" not in text


def test_a_confirm_core_cannot_answer_posts_nothing(ctx, core, tg):
    core.stop()
    bot.handle_update(ctx, press("wdc:1:r"))
    assert last_edit(tg)["text"] == "Mooring's server is unreachable"
    assert data_of(last_edit(tg)["reply_markup"]) == ["wd:1:r", "h"]


def test_a_confirm_for_a_machine_core_no_longer_lists_posts_nothing(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "Mac Studio", has_watchdog=True)])
    bot.handle_update(ctx, press("wdc:8:r"))
    assert posts(core) == [] and last_edit(tg)["text"] == "Machine not found"


DETAIL = "step 1: uv tool install rc=1\n" + "x" * 4000 + "\n<error> & done"


@pytest.mark.parametrize("data, path", [("wo:12", "/api/watchdog/commands/12"),
                                        ("we:7", "/api/watchdog/events/7")])
def test_details_reply_has_the_last_3000_chars_escaped_in_pre(ctx, core, tg, data, path):
    core.reply("GET", path, 200, {"detail": DETAIL})
    bot.handle_update(ctx, press(data, message_id=31))
    assert [(m, p) for m, p, _ in core.calls] == [("GET", path)]
    assert answers(tg) == [None]
    sent = tg.sent()
    assert len(sent) == 1 and sent[0]["reply_to"] == 31
    tail = DETAIL[-3000:].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    assert sent[0]["text"] == f"<b>Details</b>\n<pre>{tail}</pre>"
    assert sent[0]["text"].endswith("&lt;error&gt; &amp; done</pre>")


@pytest.mark.parametrize("answer", [(404, {"detail": "not found"}), (200, {"detail": None}),
                                    (200, {"detail": "  "})], ids=["404", "null", "blank"])
def test_unknown_id_toast(ctx, core, tg, answer):
    core.reply("GET", "/api/watchdog/commands/12", *answer)
    bot.handle_update(ctx, press("wo:12"))
    assert answers(tg) == ["These details are no longer kept"]
    assert tg.sent() == []


def test_details_core_cannot_answer_is_toasted(ctx, core, tg):
    core.reply("GET", "/api/watchdog/events/7", 403, {"detail": "scope <read>"})
    bot.handle_update(ctx, press("we:7"))
    core.stop()
    bot.handle_update(ctx, press("we:7"))
    assert answers(tg) == ["Not done: scope <read>", "Mooring's server is unreachable"]
    assert tg.sent() == []


def test_update_sends_the_tag_prompt(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "Mac <Studio>", has_watchdog=True)])
    bot.handle_update(ctx, press("wu:1"))
    sent = tg.sent()
    assert len(sent) == 1
    assert sent[0]["text"] == "Mac &lt;Studio&gt; (m1) · update agent to tag"
    assert sent[0]["force_reply"] is True and sent[0]["reply_to"] == 9
    assert sent[0]["force_reply_placeholder"] == "v0.2.1"
    assert prompts.parse(ctx, {"from": {"id": 777}, "text": "Mac <Studio> (m1) · update agent "
                                                            "to tag"}) == ("tag", 1)
    assert answers(tg) == [None] and posts(core) == []

    bot.handle_update(ctx, press("wu:8"))  # a machine core no longer lists
    assert len(tg.sent()) == 1 and answers(tg)[-1] == "Machine not found"


def test_core_down_on_the_card_offers_retry(ctx, core, tg):
    core.stop()
    bot.handle_update(ctx, press("m:1"))
    edit = last_edit(tg)
    assert edit["text"] == "Mooring's server is unreachable"
    assert data_of(edit["reply_markup"]) == ["m:1", "h"]
    bot.handle_update(ctx, press("ml"))
    assert data_of(last_edit(tg)["reply_markup"]) == ["ml", "h"]
    bot.handle_update(ctx, press("wd:1:r"))
    assert data_of(last_edit(tg)["reply_markup"]) == ["wd:1:r", "h"]


def test_a_refused_read_is_said(ctx, core, tg):
    core.reply("GET", "/api/machines", 500, {"detail": "db <down>"})
    bot.handle_update(ctx, press("m:1"))
    edit = last_edit(tg)
    assert edit["text"] == "Not done: db &lt;down&gt;"
    assert data_of(edit["reply_markup"]) == ["m:1", "h"]


def test_callback_data_stays_under_64_bytes_at_the_largest_ids(ctx, core, tg):
    big = worlds.machine(nav.ID_MAX, "M" * 80, accounts=(1, 9999), active=1, has_watchdog=True)
    watchdog_world(core, [big])
    bot.handle_update(ctx, press(f"m:{nav.ID_MAX}"))
    data = data_of(last_edit(tg)["reply_markup"])
    assert f"sw:{nav.ID_MAX}:9999" in data
    assert all(len(d.encode()) < 64 for d in data)


HELP_1 = "1. Asleep or lid closed? Wake it. Sessions keep their state and show again."
HELP_2 = ("2. Restarted? After a reboot the agent starts only after you log in at the Mac "
          "(FileVault).")


def _beat(seconds):
    return {"heartbeat": {"at": worlds.iso_ago(seconds), "age_seconds": seconds,
                          "version": "0.2.1", "pid": 5, "state": "ok"},
            "commands": [], "events": []}


def test_offline_machine_card_shows_help_lines(ctx, core, tg):
    # no watchdog: lines 1 and 2 only
    watchdog_world(core, [worlds.machine(1, "Mac Studio", online=False)])
    bot.handle_update(ctx, press("m:1"))
    assert last_edit(tg)["text"].endswith(
        f"No agent watchdog installed\n{HELP_1}\n{HELP_2}")
    # a fresh watchdog beat adds the Restart hint
    watchdog_world(core, [worlds.machine(1, "Mac Studio", online=False, has_watchdog=True)],
                   status=_beat(20))
    bot.handle_update(ctx, press("m:1"))
    text = last_edit(tg)["text"]
    assert text.endswith(f"{HELP_1}\n{HELP_2}\nWatchdog alive - Restart below")
    assert "wd:1:r" in data_of(last_edit(tg)["reply_markup"])
    # a stale beat, no beat, or an unreadable status: no hint
    for status in (_beat(300), {"heartbeat": None, "commands": [], "events": []}):
        watchdog_world(core, [worlds.machine(1, "Mac Studio", online=False, has_watchdog=True)],
                       status=status)
        bot.handle_update(ctx, press("m:1"))
        text = last_edit(tg)["text"]
        assert text.endswith(f"{HELP_1}\n{HELP_2}") and "Watchdog alive" not in text


def test_asleep_machine_card_says_asleep_and_what_wakes_it(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "MacBook", online=False, asleep=True)])
    bot.handle_update(ctx, press("m:1"))
    text = last_edit(tg)["text"]
    assert "<b>MacBook</b> · asleep · seen" in text
    assert text.endswith(
        "Asleep: nothing starts or answers until it wakes. Sessions keep their state.\n"
        "To reach it, open its lid, or turn on Remote access in the Mooring app.")
    assert HELP_1 not in text
    bot.handle_update(ctx, press("ml:0"))
    assert "<b>MacBook</b> · asleep " in last_edit(tg)["text"]


def test_online_card_has_no_help(ctx, core, tg):
    watchdog_world(core, [worlds.machine(1, "Mac Studio", has_watchdog=True)], status=_beat(20))
    bot.handle_update(ctx, press("m:1"))
    text = last_edit(tg)["text"]
    assert "Asleep or lid closed" not in text and "Watchdog alive" not in text


def test_an_empty_accounts_report_is_none_not_no_report(ctx, core, tg):
    worlds.serve(core, [worlds.machine(1, "Mac Studio", accounts=())], [])
    text, _ = machines_view.render_card(ctx, 1)
    assert "<b>Accounts</b> none" in text and "no report yet" not in text
    assert "<p><b>Accounts</b> none</p>" in text.rich  # the rich form says the same


def test_the_rich_card_lists_the_agents_and_marks_a_signed_out_one(ctx, core, tg):
    studio = two_agent_studio()
    studio["agents"][1]["signed_in"] = False
    worlds.serve(core, [studio], [])
    text, _ = machines_view.render_card(ctx, 1)
    assert "<p>Agents Claude 2.1.329 · Codex 0.151.0 (signed out)</p>" in text.rich
