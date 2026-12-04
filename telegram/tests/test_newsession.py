"""The new-session short form: draft -> machine -> account -> folder -> model -> confirm."""

import pytest
import worlds
from fake_panel import FakePanel

from wm_telegram import nav, newsession
from wm_telegram.bot import BotContext
from wm_telegram.core import Core, CoreDown
from wm_telegram.newsession import MODELS, NsState, decode_ns, encode_ns, folder_hash
from wm_telegram.panel_input import PanelInput

OWNER = 42
DRAFT = "fix the <login> bug & more"
FOLDERS = ["/Users/o/Development/x", "/Users/o/Development/a b", "/Users/o/y"]


def machine(mid, name, online=True, active=3, accounts=(3, 4), folders=FOLDERS, others=0,
            asleep=False):
    return {"id": mid, "name": name, "online": online, "asleep": asleep,
            "recent_folders": list(folders),
            "non_ended_sessions": others,
            "accounts": {"active": active, "auto_running": False,
                         "accounts": [{"number": n} for n in accounts]}}


@pytest.fixture
def world(fake_core):
    fake_core.machines = [machine(1, "Studio"), machine(2, "MacBook")]
    fake_core.posts = []

    def router(method, path, body):
        if (method, path) == ("GET", "/api/machines"):
            return 200, {"machines": fake_core.machines}
        if (method, path) == ("POST", "/api/sessions"):
            fake_core.posts.append(body)
            return 201, {"session_id": 9, "command_id": "c1"}
        return None

    fake_core.router = router
    return fake_core


@pytest.fixture
def ctx(world, tg):
    return BotContext(core=Core(world.url, "tok"), tg=tg, chat_id=OWNER, panel=None,
                      panel_url="https://panel.example")


@pytest.fixture(autouse=True)
def fresh_started():
    newsession._started.clear()


def draft_message(text=DRAFT):
    return {"message_id": 5, "chat": {"id": OWNER}, "text": text}


def card(tg):
    """The kwargs of the latest card write (send or edit)."""
    writes = [kw for name, kw in tg.calls if name in ("send_message", "edit_message")]
    return writes[-1]


def buttons(markup):
    return [b for row in (markup or {}).get("inline_keyboard", []) for b in row]


def tap(ctx, tg, label, message_id=100, draft=DRAFT, cb_id="cb"):
    button = next(b for b in buttons(card(tg)["reply_markup"]) if b["text"].startswith(label))
    return press(ctx, button["callback_data"], message_id, draft, cb_id)


def press(ctx, data, message_id=100, draft=DRAFT, cb_id="cb"):
    message = {"message_id": message_id, "chat": {"id": OWNER}}
    if draft is not None:
        message["reply_to_message"] = {"message_id": 5, "text": draft}
    newsession.handle_ns_callback(ctx, {"id": cb_id, "data": data, "from": {"id": OWNER},
                                        "message": message})


def answers(tg):
    return [kw["text"] for name, kw in tg.calls if name == "answer_callback"]


def test_form_steps_and_defaults(ctx, tg, world):
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["reply_to"] == 5
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == ["Studio", "MacBook"]
    tap(ctx, tg, "MacBook")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Keep #3", "#4", "Continue a past dialog"]
    tap(ctx, tg, "Keep #3")
    folder_buttons = buttons(card(tg)["reply_markup"])
    assert [b["text"] for b in folder_buttons] == [
        "x", "a b", "y", "Other folder", "Continue a past dialog"]
    for path in FOLDERS:
        assert path in card(tg)["text"]
    other = folder_buttons[-2]["url"]
    assert other.startswith("https://panel.example/new?prompt=fix%20the") and "&machine=2" in other
    tap(ctx, tg, "a b")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Opus (default)", "Fable", "Sonnet", "Haiku"]
    tap(ctx, tg, "Opus")
    confirm = card(tg)
    assert [b["text"] for b in buttons(confirm["reply_markup"])] == ["Start", "Cancel"]
    for part in ("MacBook", "#3", "/Users/o/Development/a b", "Opus", "effort high, mode auto"):
        assert part in confirm["text"]
    assert world.posts == []
    tap(ctx, tg, "Start")
    assert world.posts == [{"machine_id": 2, "cwd": "/Users/o/Development/a b", "model": "opus",
                            "effort": "high", "permission_mode": "auto", "prompt": DRAFT,
                            "title": None}]
    final = card(tg)
    assert final["text"] == "Started cs-9 on MacBook"
    assert [b["text"] for b in buttons(final["reply_markup"])] == ["Type", "Details", "Open"]


def test_single_online_machine_skips_the_step(ctx, tg, world):
    world.machines = [machine(1, "Studio", online=False), machine(2, "MacBook")]
    newsession.handle_draft(ctx, draft_message())
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Keep #3", "#4", "Continue a past dialog"]
    assert ":m2:" in buttons(card(tg)["reply_markup"])[0]["callback_data"]


def test_no_machine_online(ctx, tg, world):
    world.machines = [machine(1, "Studio", online=False)]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == "No machine is online - nothing started"
    assert card(tg)["reply_markup"] is None


def test_a_mac_asleep_is_named_with_what_wakes_it(ctx, tg, world):
    world.machines = [machine(1, "Studio", online=False),
                      machine(2, "MacBook", online=False, asleep=True)]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == (
        "MacBook is asleep - open its lid, or turn on Keep awake with the lid closed in the "
        "Tether app - nothing started")


def test_a_power_nap_beat_is_not_a_machine_to_start_on(ctx, tg, world):
    world.machines = [machine(2, "MacBook", asleep=True)]      # online, but a dark wake
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"].startswith("MacBook is asleep - ")


def test_another_account_sends_switch_to_and_shows_the_warning(ctx, tg, world):
    world.machines = [machine(2, "MacBook", others=2)]
    newsession.handle_draft(ctx, draft_message())
    assert "2 other running sessions" in card(tg)["text"]
    tap(ctx, tg, "#4")
    tap(ctx, tg, "a b")
    tap(ctx, tg, "Sonnet")
    assert ("Switching MacBook to #4 also switches its 2 other running sessions, "
            "including ones you started yourself.") in card(tg)["text"]
    tap(ctx, tg, "Start")
    assert world.posts[0]["switch_to"] == 4 and world.posts[0]["model"] == "sonnet"


def test_callback_data_stays_under_64_bytes():
    for model in [None] + [code for code, _, _ in MODELS]:
        for step in ("", "go", "x"):
            state = NsState(2147483647, 99, 5, model, folder_hash("/some/where"))
            data = encode_ns(state, step)
            assert len(data.encode()) < 64
            assert decode_ns(data) == (state, step)
            past = NsState(2147483647, None, None, model, history="0123456789")
            data = encode_ns(past, step)
            assert len(data.encode()) < 64
            assert decode_ns(data) == (past, step)
    for page in (0, 99):
        listing = NsState(2147483647, None, None, None, page=page)
        data = encode_ns(listing, "")
        assert len(data.encode()) < 64
        assert decode_ns(data) == (listing, "")
    assert encode_ns(NsState(2, 3, 4, "o", "1a2b3c"), "go") == "ns:m2:a3:p4.1a2b3c:o:go"
    assert encode_ns(NsState(1, None, None, "o", history="0123456789abcdef"[:10]), "go") == (
        "ns:m1:h0123456789:o:go")
    assert encode_ns(NsState(1, None, None, None, page=3), "") == "ns:m1:l3:"
    # "h" alone is still the Haiku model, not a history token
    assert decode_ns("ns:m1:p0.1a2b3c:h:go") == (NsState(1, None, 0, "h", "1a2b3c"), "go")


def test_folder_is_re_asked_when_the_recent_list_moved(ctx, tg, world):
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
    tap(ctx, tg, "Keep #3")
    tap(ctx, tg, "a b")
    tap(ctx, tg, "Opus")
    world.machines = [machine(2, "MacBook", folders=["/new"] + FOLDERS)]
    tap(ctx, tg, "Start")
    assert world.posts == []
    assert "The recent folders changed - pick the folder again" in card(tg)["text"]
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])][:2] == ["new", "x"]
    # the card is not stuck: its new Start works
    tap(ctx, tg, "new")
    tap(ctx, tg, "Start")
    assert world.posts[0]["cwd"] == "/new"


def test_cancel_drops_the_card(ctx, tg, world):
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
    tap(ctx, tg, "Keep #3")
    tap(ctx, tg, "a b")
    tap(ctx, tg, "Opus")
    tap(ctx, tg, "Cancel")
    assert card(tg)["text"] == "Cancelled - nothing started"
    assert card(tg)["reply_markup"] is None
    assert world.posts == []


def test_an_expired_draft_answers_too_old(ctx, tg, world):
    press(ctx, "ns:m2:", draft=None)
    assert answers(tg) == ["This message is too old - send the prompt again"]
    assert not [1 for name, _ in tg.calls if name in ("send_message", "edit_message")]


def test_decode_refuses_garbage(ctx, tg):
    for bad in ["", "ns", "ns:", "xx:m2:", "ns:mx:", "ns:m2:z:", "ns:m2:p4:", "ns:m2:p4.zzzzzz:",
                "ns:m2:a3:m2:", "ns:m2:o:a3:", "ns:m0:", "ns:m99999999999:", "ns:a3:",
                # a past dialog never carries an account or a folder, and its hash is 10 hex
                "ns:m2:a3:h0123456789:", "ns:m2:p4.1a2b3c:h0123456789:",
                "ns:m2:h0123456789:a3:", "ns:m2:h0123456789:p4.1a2b3c:",
                "ns:m2:hzz:", "ns:m2:h012345678:", "ns:m2:h0123456789a:", "ns:m2:hABCDEF0123:",
                "ns:m2:h0123456789:h0123456789:", "ns:h0123456789:",
                # the list page stands alone after the machine
                "ns:m2:l0:go", "ns:m2:l0:o:", "ns:m2:a3:l0:", "ns:m2:l100:", "ns:m2:lx:",
                "ns:m2:l0:h0123456789:", "ns:m2:h0123456789:l0:", "ns:l0:"]:
        with pytest.raises(ValueError):
            decode_ns(bad)
    press(ctx, "ns:garbage")
    assert answers(tg) == ["Expired - send the prompt again"]


def test_a_double_tap_on_start_starts_one_session(ctx, tg, world):
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
    tap(ctx, tg, "Keep #3")
    tap(ctx, tg, "a b")
    tap(ctx, tg, "Opus")
    go = next(b for b in buttons(card(tg)["reply_markup"]) if b["text"] == "Start")["callback_data"]
    edits_before = len([1 for name, _ in tg.calls if name == "edit_message"])
    press(ctx, go, cb_id="first")
    press(ctx, go, cb_id="second")
    assert len(world.posts) == 1
    assert answers(tg)[-1] == "Already started"
    edits = [kw for name, kw in tg.calls if name == "edit_message"][edits_before:]
    assert edits[0]["text"] == "Starting..." and edits[0]["reply_markup"] is None
    assert edits[-1]["text"] == "Started cs-9 on MacBook"


def test_a_core_refusal_says_not_started(ctx, tg, world):
    world.router_inner = world.router

    def router(method, path, body):
        if (method, path) == ("POST", "/api/sessions"):
            return 409, {"detail": "machine is busy"}
        return world.router_inner(method, path, body)

    world.router = router
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
    tap(ctx, tg, "Keep #3")
    tap(ctx, tg, "x")
    tap(ctx, tg, "Opus")
    tap(ctx, tg, "Start")
    assert card(tg)["text"] == "Not started: machine is busy"


def _to_confirm(ctx, tg):
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
    tap(ctx, tg, "Keep #3")
    tap(ctx, tg, "a b")
    tap(ctx, tg, "Opus")
    return {b["text"]: b["callback_data"] for b in buttons(card(tg)["reply_markup"])}


def test_cancel_after_start_does_not_say_nothing_started(ctx, tg, world):
    confirm = _to_confirm(ctx, tg)
    press(ctx, confirm["Start"], cb_id="go")
    press(ctx, confirm["Cancel"], cb_id="cancel")  # from the same keyboard, before the edit
    assert len(world.posts) == 1
    assert answers(tg)[-1] == "Already started"
    assert card(tg)["text"] == "Started cs-9 on MacBook"


def test_core_down_before_anything_starts_says_tethers_server(ctx, tg, world):
    confirm = _to_confirm(ctx, tg)
    world.stop()
    press(ctx, confirm["Start"])
    assert card(tg)["text"] == "Not started: Tether's server is unreachable"
    newsession.handle_draft(ctx, draft_message())
    assert tg.sent()[-1]["text"] == "Tether's server is unreachable - nothing started"
    assert world.posts == []


def test_core_down_on_the_start_post_says_it_may_have_started(ctx, tg, world, monkeypatch):
    confirm = _to_confirm(ctx, tg)
    real = ctx.core.call

    def call(method, path, body=None):
        if (method, path) == ("POST", "/api/sessions"):
            real(method, path, body)  # it lands, and the answer is lost
            raise CoreDown("POST /api/sessions: timed out")
        return real(method, path, body)

    monkeypatch.setattr(ctx.core, "call", call)
    press(ctx, confirm["Start"])
    assert len(world.posts) == 1
    assert card(tg)["text"] == "May not have started - check /sessions"
    press(ctx, confirm["Start"], cb_id="again")
    assert len(world.posts) == 1 and answers(tg)[-1] == "Already started"


# --- continue a past dialog ---

PAST = [{"claude_session_id": f"{n:08d}-2222-4000-8000-000000000000",
         "cwd": None if n == 2 else f"/Users/o/past{n}", "title": f"past <{n}>",
         "last_at": None} for n in (1, 2, 3)]


@pytest.fixture
def panel():
    fake = FakePanel().start()
    fake.items = list(PAST)
    fake.router = lambda method, path, body: (200, {"items": fake.items})
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def past_ctx(world, panel, tg):
    return BotContext(core=Core(world.url, "tok"), tg=tg, chat_id=OWNER,
                      panel=PanelInput(panel.url, "tg-token", timeout=2),
                      panel_url="https://panel.example")


def _to_past_list(ctx, tg):
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
    tap(ctx, tg, "Continue a past dialog")


def test_continue_a_past_dialog_lists_history_then_starts_with_the_draft(past_ctx, tg, world,
                                                                        panel):
    ctx = past_ctx
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
    tap(ctx, tg, "Keep #3")  # the folder step offers it too
    assert buttons(card(tg)["reply_markup"])[-1] == {
        "text": "Continue a past dialog", "callback_data": "ns:m2:l0:"}
    before = len(tg.calls)
    tap(ctx, tg, "Continue a past dialog")
    calls = tg.calls[before:]
    assert calls[0][0] == "answer_callback"
    assert calls[1][1]["text"] == "Loading history from MacBook..."
    assert [path for _, path, _ in panel.calls] == ["/internal/machines/2/history"]
    listing = card(tg)
    # only conversations with a folder can be continued
    assert listing["text"].split("\n") == [
        "MacBook: continue which past dialog? 1-2 of 2",
        "1. past &lt;1&gt; · past1 · -", "2. past &lt;3&gt; · past3 · -"]
    first = nav.history_hash(PAST[0]["claude_session_id"])
    assert [(b["text"], b["callback_data"]) for b in buttons(listing["reply_markup"])] == [
        ("past <1>", f"ns:m2:h{first}:"),
        ("past <3>", f"ns:m2:h{nav.history_hash(PAST[2]['claude_session_id'])}:"),
        ("Back", "ns:m2:")]
    tap(ctx, tg, "past <1>")  # account and folder are skipped: straight to the model
    assert card(tg)["text"] == "MacBook: which model?"
    tap(ctx, tg, "Fable")
    confirm = card(tg)
    assert confirm["text"].split("\n") == [
        "Machine: MacBook", "Continues: past &lt;1&gt;", "Folder: /Users/o/past1",
        "Model: Fable", "effort high, mode auto", "The draft is sent as the first message."]
    assert [(b["text"], b["callback_data"]) for b in buttons(confirm["reply_markup"])] == [
        ("Start", f"ns:m2:h{first}:f:go"), ("Cancel", f"ns:m2:h{first}:f:x")]
    assert world.posts == []
    tap(ctx, tg, "Start")
    assert world.posts == [{"machine_id": 2, "cwd": "/Users/o/past1", "model": "fable",
                            "effort": "high", "permission_mode": "auto", "prompt": DRAFT,
                            "title": None, "resume_from": PAST[0]["claude_session_id"]}]
    assert card(tg)["text"] == "Started cs-9 on MacBook - continuing past &lt;1&gt;"


def test_the_past_dialog_list_pages_by_eight(past_ctx, tg, panel):
    panel.items = [{**PAST[0], "claude_session_id": f"{n:08d}-3333-4000-8000-000000000000",
                    "title": f"t{n}"} for n in range(10)]
    _to_past_list(past_ctx, tg)
    assert card(tg)["text"].startswith("MacBook: continue which past dialog? 1-8 of 10")
    pager = card(tg)["reply_markup"]["inline_keyboard"][-2]
    assert [b["callback_data"] for b in pager] == ["nop", "nop", "ns:m2:l1:"]
    tap(past_ctx, tg, "Next >")
    assert card(tg)["text"].split("\n")[:2] == [
        "MacBook: continue which past dialog? 9-10 of 10", "9. t8 · past1 · -"]


def test_the_past_dialog_list_shows_when_as_a_tg_time(past_ctx, tg, panel):
    last_at = worlds.iso_ago(3700)
    panel.items = [{**PAST[0], "last_at": last_at}]
    _to_past_list(past_ctx, tg)
    assert card(tg)["text"].split("\n")[1] == (
        "1. past &lt;1&gt; · past1 · " + worlds.tg_time(last_at, "r", "1h ago"))


def test_past_dialog_start_re_resolves_and_re_asks_when_the_item_moved(past_ctx, tg, world,
                                                                     panel):
    ctx = past_ctx
    _to_past_list(ctx, tg)
    tap(ctx, tg, "past <1>")
    tap(ctx, tg, "Opus")
    panel.items = [PAST[2]]  # the conversation dropped out of the Mac's list
    tap(ctx, tg, "Start")
    assert world.posts == []
    assert card(tg)["text"].split("\n")[:2] == [
        "That conversation is no longer in the list - pick again",
        "MacBook: continue which past dialog? 1-1 of 1"]
    # the card is not stuck: picking again starts the one still listed
    tap(ctx, tg, "past <3>")
    tap(ctx, tg, "Opus")
    tap(ctx, tg, "Start")
    assert [p["resume_from"] for p in world.posts] == [PAST[2]["claude_session_id"]]


def test_past_dialog_start_refuses_a_conversation_that_runs(past_ctx, tg, world, panel):
    ctx = past_ctx
    _to_past_list(ctx, tg)
    tap(ctx, tg, "past <1>")
    tap(ctx, tg, "Opus")
    inner = world.router

    def router(method, path, body):
        if method == "GET" and path.startswith("/api/sessions?view=active&machine_id=2"):
            return 200, {"sessions": [{"id": 77, "claude_session_id":
                                       PAST[0]["claude_session_id"]}]}
        return inner(method, path, body)

    world.router = router
    tap(ctx, tg, "Start")
    assert world.posts == []
    assert card(tg)["text"] == "Not started: that conversation is running as cs-77"
    assert buttons(card(tg)["reply_markup"]) == [{"text": "Details", "callback_data": "s:77:h"}]


def test_a_past_dialog_list_the_mac_does_not_answer_offers_retry(past_ctx, tg, panel, world):
    panel.router = lambda method, path, body: (503, {"reason": "offline"})
    _to_past_list(past_ctx, tg)
    assert card(tg)["text"] == "MacBook is offline - no history"
    assert [(b["text"], b["callback_data"]) for b in buttons(card(tg)["reply_markup"])] == [
        ("Retry", "ns:m2:l0:"), ("Back", "ns:m2:")]
    panel.router = lambda method, path, body: (200, {"items": PAST})
    tap(past_ctx, tg, "Retry")
    tap(past_ctx, tg, "past <1>")
    tap(past_ctx, tg, "Opus")
    panel.router = lambda method, path, body: (504, {"reason": "timeout"})
    tap(past_ctx, tg, "Start")
    assert world.posts == []
    assert card(tg)["text"] == "Not started: MacBook did not answer in 10 s"
    panel.router = lambda method, path, body: (200, {"items": PAST})
    tap(past_ctx, tg, "Start")  # nothing was posted, so Start works again
    assert len(world.posts) == 1


def test_the_started_card_offers_type_details_and_open(ctx, tg, world):
    confirm = _to_confirm(ctx, tg)
    press(ctx, confirm["Start"])
    assert card(tg)["reply_markup"] == {"inline_keyboard": [[
        {"text": "Type", "callback_data": "tp:9"},
        {"text": "Details", "callback_data": "s:9:h"},
        {"text": "Open", "url": "https://panel.example/sessions/9"}]]}


# --- topic mode: a started session gets its topic at once ------------------------------------

TOPIC = 77


@pytest.fixture
def topic_world(world):
    from fake_core import Topics
    world.topics = Topics()
    inner = world.router

    def router(method, path, body):
        return world.topics.route(method, path, body) or inner(method, path, body)

    world.router = router
    return world


def _topic_ctx(ctx, tg, topic_id=None):
    from dataclasses import replace

    from wm_telegram.tgapi import TopicSender
    sender = TopicSender(tg, topic_id) if topic_id is not None else tg
    return replace(ctx, topics=True, bot_username="tether_test_bot", topic_id=topic_id,
                   tg=sender)


def test_start_from_a_topic_binds_that_topic_to_the_session(ctx, tg, topic_world):
    tctx = _topic_ctx(ctx, tg, TOPIC)
    confirm = _to_confirm(tctx, tg)
    press(tctx, confirm["Start"])
    assert topic_world.topics.bound == {(OWNER, 9): TOPIC}
    assert not [1 for name, _ in tg.calls if name == "create_forum_topic"]
    final = card(tg)
    assert final["text"] == "Started cs-9 on MacBook"
    assert [b["text"] for b in buttons(final["reply_markup"])] == ["Type", "Details", "Open"]


def test_start_from_the_main_chat_makes_the_session_topic(ctx, tg, topic_world):
    tctx = _topic_ctx(ctx, tg)
    confirm = _to_confirm(tctx, tg)
    press(tctx, confirm["Start"])
    assert topic_world.topics.bound == {(OWNER, 9): 9000}
    first = [kw for kw in tg.sent() if kw.get("message_thread_id") == 9000]
    assert [kw["text"] for kw in first] == ["cs-9 started on MacBook"]
    final = card(tg)
    assert final["text"] == "Started cs-9 on MacBook"
    assert final["reply_markup"]["inline_keyboard"][-1] == [
        {"text": "Open topic", "url": "https://t.me/tether_test_bot/9000"}]


def test_a_topic_bound_to_another_session_still_starts(ctx, tg, topic_world):
    topic_world.topics.bound[(OWNER, 5)] = TOPIC  # a second Start in a session's topic
    tctx = _topic_ctx(ctx, tg, TOPIC)
    confirm = _to_confirm(tctx, tg)
    press(tctx, confirm["Start"])
    assert len(topic_world.posts) == 1
    assert topic_world.topics.bound == {(OWNER, 5): TOPIC}
    assert card(tg)["text"] == "Started cs-9 on MacBook"


def test_a_failed_topic_make_still_reports_the_start(ctx, tg, topic_world):
    import urllib.error
    tg.fail_topic_next(urllib.error.HTTPError("u", 400, "Bad Request", {}, None), 1)
    tctx = _topic_ctx(ctx, tg)
    confirm = _to_confirm(tctx, tg)
    press(tctx, confirm["Start"])
    assert topic_world.topics.bound == {}
    final = card(tg)
    assert final["text"] == "Started cs-9 on MacBook"
    assert [b["text"] for b in buttons(final["reply_markup"])] == ["Type", "Details", "Open"]


def test_topic_mode_off_makes_no_topic_call(ctx, tg, topic_world):
    confirm = _to_confirm(ctx, tg)
    press(ctx, confirm["Start"])
    assert topic_world.topics.binds == []
    assert not [1 for name, _ in tg.calls if name == "create_forum_topic"]
