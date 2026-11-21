"""The new-session short form: draft -> machine -> account -> folder -> model -> confirm."""

import pytest

from wm_telegram import newsession
from wm_telegram.bot import BotContext
from wm_telegram.core import Core, CoreDown
from wm_telegram.newsession import MODELS, NsState, decode_ns, encode_ns, folder_hash

OWNER = 42
DRAFT = "fix the <login> bug & more"
FOLDERS = ["/Users/o/Development/x", "/Users/o/Development/a b", "/Users/o/y"]


def machine(mid, name, online=True, active=3, accounts=(3, 4), folders=FOLDERS, others=0):
    return {"id": mid, "name": name, "online": online, "recent_folders": list(folders),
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
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == ["Keep #3", "#4"]
    tap(ctx, tg, "Keep #3")
    folder_buttons = buttons(card(tg)["reply_markup"])
    assert [b["text"] for b in folder_buttons] == ["x", "a b", "y", "Other folder"]
    for path in FOLDERS:
        assert path in card(tg)["text"]
    other = folder_buttons[-1]["url"]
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
    assert buttons(final["reply_markup"]) == [
        {"text": "Open", "url": "https://panel.example/sessions/9"}]


def test_single_online_machine_skips_the_step(ctx, tg, world):
    world.machines = [machine(1, "Studio", online=False), machine(2, "MacBook")]
    newsession.handle_draft(ctx, draft_message())
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == ["Keep #3", "#4"]
    assert ":m2:" in buttons(card(tg)["reply_markup"])[0]["callback_data"]


def test_no_machine_online(ctx, tg, world):
    world.machines = [machine(1, "Studio", online=False)]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == "No machine is online - nothing started"
    assert card(tg)["reply_markup"] is None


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
    assert encode_ns(NsState(2, 3, 4, "o", "1a2b3c"), "go") == "ns:m2:a3:p4.1a2b3c:o:go"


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
                "ns:m2:a3:m2:", "ns:m2:o:a3:", "ns:m0:", "ns:m99999999999:", "ns:a3:"]:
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
