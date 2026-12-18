"""The new-session short form: draft -> machine -> folder -> model -> confirm, an account only
when the owner pins one."""

import hashlib

import pytest
import worlds
from fake_panel import FakePanel

from wm_telegram import nav, newsession
from wm_telegram.bot import BotContext
from wm_telegram.core import Core, CoreDown
from wm_telegram.newsession import NsState, decode_ns, encode_ns, folder_hash
from wm_telegram.panel_input import PanelInput

OWNER = 42
DRAFT = "fix the <login> bug & more"
FABLE = hashlib.sha256(b"fable").hexdigest()[:4]  # a model token ends with this
FOLDERS = ["/Users/o/Development/x", "/Users/o/Development/a b", "/Users/o/y"]


def machine(mid, name, online=True, active=3, accounts=(3, 4), folders=FOLDERS, others=0,
            asleep=False, agents=...):
    return {"id": mid, "name": name, "online": online, "asleep": asleep,
            "agents": worlds.claude_agents() if agents is ... else agents,
            "recent_folders": list(folders),
            "non_ended_sessions": others,
            "accounts": [worlds.account(n, active=n == active) for n in accounts]}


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
    tap(ctx, tg, "MacBook")  # no account step: the Mac's active account is the default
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
    assert [b["text"] for b in buttons(confirm["reply_markup"])] == [
        "Start", "Cancel", "Pin to account"]
    assert confirm["text"].split("\n") == [
        "Machine: MacBook", "Account: #3 - the Mac's active one, follows a Mac switch",
        "Folder: /Users/o/Development/a b", "Model: Opus", "effort high, mode auto"]
    assert world.posts == []
    tap(ctx, tg, "Start")
    assert world.posts == [{"machine_id": 2, "agent": "claude", "cwd": "/Users/o/Development/a b", "model": "opus",
                            "effort": "high", "permission_mode": "auto", "prompt": DRAFT,
                            "title": None}]
    final = card(tg)
    assert final["text"] == "Started cs-9 on MacBook"
    assert [b["text"] for b in buttons(final["reply_markup"])] == ["Type", "Details", "Open"]


def test_models_from_machine_agents(ctx, tg, world):
    world.machines = [machine(2, "MacBook", agents=[
        {"agent": "codex", "version": "1", "signed_in": False, "default_model": "gpt",
         "modes": worlds.CODEX_MODES,
         "models": [{"value": "gpt", "label": "GPT", "efforts": []}]},
        {"agent": "claude", "version": "2", "signed_in": True, "default_model": "sonnet",
         "modes": worlds.CLAUDE_MODES,
         "models": [{"value": "opus", "label": "Opus <5>", "efforts": ["low", "high"]},
                    {"value": "sonnet", "label": "Sonnet 5", "efforts": ["medium", "high"]},
                    {"value": "tiny", "label": "Tiny", "efforts": []}]}])]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "x")
    assert card(tg)["text"] == "MacBook: which model?"
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Opus <5>", "Sonnet 5 (default)", "Tiny"]
    tap(ctx, tg, "Sonnet 5")
    assert "Model: Sonnet 5" in card(tg)["text"]
    tap(ctx, tg, "Start")
    assert world.posts[0]["model"] == "sonnet" and world.posts[0]["effort"] == "high"


def test_the_effort_is_the_highest_the_model_offers_up_to_high(ctx, tg, world):
    efforts = {"a": ["low", "medium"], "b": [], "c": ["xhigh", "max"], "d": ["low", "high", "max"]}
    world.machines = [machine(2, "MacBook", agents=[
        {"agent": "claude", "version": "2", "signed_in": True, "default_model": "a",
         "modes": worlds.CLAUDE_MODES,
         "models": [{"value": v, "label": v.upper(), "efforts": e} for v, e in efforts.items()]}])]
    seen = {}
    for label in ("A", "B", "C", "D"):
        world.posts.clear()
        newsession._started.clear()
        newsession.handle_draft(ctx, draft_message())
        tap(ctx, tg, "x")
        tap(ctx, tg, label)
        tap(ctx, tg, "Start")
        seen[label] = world.posts[0]["effort"]
    assert seen == {"A": "medium", "B": "high", "C": "xhigh", "D": "high"}


def test_a_machine_that_reported_no_models_says_so(ctx, tg, world):
    world.machines = [machine(2, "MacBook", agents=None)]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == "MacBook has not reported its models yet - try again in a minute"
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == ["Retry", "Cancel"]
    world.machines = [machine(2, "MacBook")]
    tap(ctx, tg, "Retry")
    assert card(tg)["text"].startswith("MacBook: which folder?")
    tap(ctx, tg, "x")
    assert card(tg)["text"] == "MacBook: which model?"


def test_a_changed_model_list_of_the_same_size_asks_again(ctx, tg, world):
    """The button names a place and the model's value: the same place holding another model
    must not start it."""
    world.machines = [machine(2, "MacBook")]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "x")
    tap(ctx, tg, "Haiku")  # the last of four
    world.machines = [machine(2, "MacBook", agents=[
        {"agent": "claude", "version": "2", "signed_in": True, "default_model": "opus",
         "modes": worlds.CLAUDE_MODES,
         "models": [{"value": v, "label": v.title(), "efforts": []}
                    for v in ("opus", "sonnet", "fable", "mythos")]}])]
    tap(ctx, tg, "Start")
    assert world.posts == []
    assert card(tg)["text"].startswith("The models changed - pick the model again")
    tap(ctx, tg, "Mythos")
    tap(ctx, tg, "Start")
    assert world.posts[0]["model"] == "mythos"


def test_the_models_changed_since_the_card_asks_again(ctx, tg, world):
    world.machines = [machine(2, "MacBook")]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "x")
    tap(ctx, tg, "Haiku")  # the last of four
    world.machines = [machine(2, "MacBook", agents=[
        {"agent": "claude", "version": "2", "signed_in": True, "default_model": "opus",
         "modes": worlds.CLAUDE_MODES,
         "models": [{"value": "opus", "label": "Opus", "efforts": []}]}])]
    tap(ctx, tg, "Start")
    assert world.posts == []
    assert card(tg)["text"].startswith("The models changed - pick the model again")
    tap(ctx, tg, "Opus")
    tap(ctx, tg, "Start")  # the card is not stuck
    assert world.posts[0]["model"] == "opus"


def test_body_carries_account(ctx, tg, world):
    world.machines = [machine(2, "MacBook", others=2)]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "x")
    tap(ctx, tg, "Sonnet")
    tap(ctx, tg, "Pin to account")
    assert card(tg)["text"] == (
        "MacBook: pin to which account? A pinned session does not follow a Mac switch.")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "#3 user3 (active)", "#4 user4", "Back"]
    tap(ctx, tg, "#4 ")
    assert card(tg)["text"].split("\n")[1] == (
        "Account: #4 - pinned, a Mac switch does not move it")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Start", "Cancel", "Follow the Mac's account"]
    tap(ctx, tg, "Start")
    assert world.posts == [{"machine_id": 2, "agent": "claude", "cwd": "/Users/o/Development/x", "model": "sonnet",
                            "effort": "high", "permission_mode": "auto", "prompt": DRAFT,
                            "title": None, "account": 4}]


def test_pinning_the_active_account_still_pins_and_unpinning_drops_it(ctx, tg, world):
    world.machines = [machine(2, "MacBook")]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "x")
    tap(ctx, tg, "Opus")
    tap(ctx, tg, "Pin to account")
    tap(ctx, tg, "Back")  # back to the confirm, nothing pinned
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Start", "Cancel", "Pin to account"]
    tap(ctx, tg, "Pin to account")
    tap(ctx, tg, "#3 ")  # pinning the active account is still a pin
    assert card(tg)["text"].split("\n")[1] == "Account: #3 - pinned, a Mac switch does not move it"
    tap(ctx, tg, "Follow the Mac's account")
    assert card(tg)["text"].split("\n")[1].startswith("Account: #3 - the Mac's active one")
    tap(ctx, tg, "Start")
    assert "account" not in world.posts[0]


def test_a_machine_with_one_account_offers_no_pin(ctx, tg, world):
    world.machines = [machine(2, "MacBook", accounts=(3,))]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "x")
    tap(ctx, tg, "Opus")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == ["Start", "Cancel"]


def test_single_online_machine_skips_the_step(ctx, tg, world):
    world.machines = [machine(1, "Studio", online=False), machine(2, "MacBook")]
    newsession.handle_draft(ctx, draft_message())
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])][:3] == ["x", "a b", "y"]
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
        "MacBook is asleep - open its lid, or turn on Remote access in the "
        "Mooring app - nothing started")


def test_a_power_nap_beat_is_not_a_machine_to_start_on(ctx, tg, world):
    world.machines = [machine(2, "MacBook", asleep=True)]      # online, but a dark wake
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"].startswith("MacBook is asleep - ")


def test_callback_data_fits_64_bytes_with_long_model_names(ctx, tg, world):
    long_value = "claude-opus-5-5-20261201-" + "x" * 60
    world.machines = [machine(2, "M" * 40, agents=[
        {"agent": "claude", "version": "2", "signed_in": True, "default_model": long_value,
         "modes": worlds.CLAUDE_MODES,
         "models": [{"value": f"{long_value}{n}", "label": f"A very long model name {n} " * 4,
                     "efforts": ["low", "high"]} for n in range(12)]}])]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "x")
    models = buttons(card(tg)["reply_markup"])
    assert len(models) >= 12
    for button in models:
        assert len(button["callback_data"].encode()) < 64
        assert long_value not in button["callback_data"]
    tap(ctx, tg, "A very long model name 11")
    for button in buttons(card(tg)["reply_markup"]):
        assert len(button["callback_data"].encode()) < 64
    tap(ctx, tg, "Start")
    assert world.posts[0]["model"] == f"{long_value}11"


def test_callback_data_stays_under_64_bytes():
    for model in (None, 0, 11, 99):
        mhash = None if model is None else "9f3a"
        for step in ("", "go", "x", "pin"):
            state = NsState(2147483647, 99, 5, model, folder_hash("/some/where"),
                            model_hash=mhash)
            data = encode_ns(state, step)
            assert len(data.encode()) < 64
            assert decode_ns(data) == (state, step)
            past = NsState(2147483647, 99, None, model, history="0123456789", model_hash=mhash)
            data = encode_ns(past, step)
            assert len(data.encode()) < 64
            assert decode_ns(data) == (past, step)
    for page in (0, 99):
        listing = NsState(2147483647, None, None, None, page=page)
        data = encode_ns(listing, "")
        assert len(data.encode()) < 64
        assert decode_ns(data) == (listing, "")
    assert encode_ns(NsState(2, 3, 4, 0, "1a2b3c", model_hash="ab12"), "go") == (
        "ns:m2:a3:p4.1a2b3c:d0.ab12:go")
    assert encode_ns(NsState(2, 3, 4, 0, "1a2b3c", model_hash="ab12"), "pin") == (
        "ns:m2:a3:p4.1a2b3c:d0.ab12:pin")
    assert encode_ns(NsState(1, None, None, 2, history="0123456789", model_hash="ab12"),
                     "go") == "ns:m1:h0123456789:d2.ab12:go"
    assert encode_ns(NsState(1, 4, None, 2, history="0123456789", model_hash="ab12"), "go") == (
        "ns:m1:a4:h0123456789:d2.ab12:go")
    assert encode_ns(NsState(1, None, None, None, page=3), "") == "ns:m1:l3:"
    assert decode_ns("ns:m1:p0.1a2b3c:d3.ab12:go") == (
        NsState(1, None, 0, 3, "1a2b3c", model_hash="ab12"), "go")


def test_folder_is_re_asked_when_the_recent_list_moved(ctx, tg, world):
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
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
                "ns:m2:a3:m2:", "ns:m0:", "ns:m99999999999:", "ns:a3:", "ns:m2:d100.ab12:", "ns:m2:dx:", "ns:m2:d:", "ns:m2:d1.ab12:d1.ab12:",
                "ns:m2:d0.ab12:a3:", "ns:m2:d0.ab12:p4.1a2b3c:",
                # a model token carries 4 lower-case hex of the value
                "ns:m2:d1:", "ns:m2:d1.:", "ns:m2:d1.abc:", "ns:m2:d1.abcde:", "ns:m2:d1.ABCD:",
                # a past dialog never carries a folder, and its hash is 10 hex
                "ns:m2:p4.1a2b3c:h0123456789:",
                "ns:m2:h0123456789:a3:", "ns:m2:h0123456789:p4.1a2b3c:",
                "ns:m2:hzz:", "ns:m2:h012345678:", "ns:m2:h0123456789a:", "ns:m2:hABCDEF0123:",
                "ns:m2:h0123456789:h0123456789:", "ns:h0123456789:",
                # the list page stands alone after the machine
                "ns:m2:l0:go", "ns:m2:l0:d0.ab12:", "ns:m2:a3:l0:", "ns:m2:l100:", "ns:m2:lx:",
                "ns:m2:l0:h0123456789:", "ns:m2:h0123456789:l0:", "ns:l0:"]:
        with pytest.raises(ValueError):
            decode_ns(bad)
    press(ctx, "ns:garbage")
    assert answers(tg) == ["Expired - send the prompt again"]


def test_a_double_tap_on_start_starts_one_session(ctx, tg, world):
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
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
    tap(ctx, tg, "x")
    tap(ctx, tg, "Opus")
    tap(ctx, tg, "Start")
    assert card(tg)["text"] == "Not started: machine is busy"


def _to_confirm(ctx, tg):
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "MacBook")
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


def test_core_down_before_anything_starts_says_moorings_server(ctx, tg, world):
    confirm = _to_confirm(ctx, tg)
    world.stop()
    press(ctx, confirm["Start"])
    assert card(tg)["text"] == "Not started: Mooring's server is unreachable"
    newsession.handle_draft(ctx, draft_message())
    assert tg.sent()[-1]["text"] == "Mooring's server is unreachable - nothing started"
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


# --- the agent, its modes and its accounts ---

def two_agents(accounts=(3, 4)):
    """A Mac with Claude and Codex, Codex with two accounts (the first is its default)."""
    mac = machine(2, "MacBook", accounts=accounts)
    mac["agents"] = [*worlds.claude_agents(), worlds.codex_agent()]
    mac["accounts"] += [worlds.account(1, active=True, alias="work", agent="codex"),
                        worlds.account(2, alias="spare", agent="codex")]
    return mac


def test_agent_step_when_two_agents(ctx, tg, world):
    world.machines = [two_agents()]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == "MacBook: which agent?"
    claude, codex = buttons(card(tg)["reply_markup"])
    assert (claude["text"], codex["text"]) == ("Claude", "Codex")
    assert claude["callback_data"] == f"ns:m2:g0.{newsession.agent_hash('claude')}:"
    assert codex["callback_data"] == f"ns:m2:g1.{newsession.agent_hash('codex')}:"
    tap(ctx, tg, "Claude")
    assert card(tg)["text"].startswith("MacBook: which folder?")
    tap(ctx, tg, "x")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Opus (default)", "Fable", "Sonnet", "Haiku"]
    tap(ctx, tg, "Opus")
    assert card(tg)["text"].split("\n")[:2] == ["Machine: MacBook", "Agent: Claude"]
    tap(ctx, tg, "Start")
    assert world.posts[0]["agent"] == "claude" and world.posts[0]["permission_mode"] == "auto"


def test_no_agent_step_with_one(ctx, tg, world):
    mac = two_agents()
    mac["agents"][1]["signed_in"] = False  # Codex is reported, but signed out
    world.machines = [mac]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"].startswith("MacBook: which folder?")
    tap(ctx, tg, "x")
    tap(ctx, tg, "Opus")
    assert "Agent:" not in card(tg)["text"]  # the one agent was no choice


def test_an_off_agent_is_not_offered(ctx, tg, world):
    mac = two_agents()
    mac["agents"][1]["enabled"] = False  # Codex is signed in, but the owner turned it off
    world.machines = [mac]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"].startswith("MacBook: which folder?")


def test_an_added_agent_goes_by_its_label(ctx, tg, world):
    mac = two_agents()
    mac["agents"][1] = {**mac["agents"][1], "agent": "goose", "custom": True, "label": "Goose"}
    world.machines = [mac]
    newsession.handle_draft(ctx, draft_message())
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])][:2] == ["Claude", "Goose"]


def test_a_machine_with_no_signed_in_agent_says_so(ctx, tg, world):
    mac = two_agents()
    for entry in mac["agents"]:
        entry["signed_in"] = False
    world.machines = [mac]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == "MacBook: no agent is signed in - sign in on the Mac first"
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == ["Retry", "Cancel"]


def test_old_version_line(ctx, tg, world):
    mac = two_agents()
    old = {**hermes_agent(), "version": "0.20.0", "signed_in": False, "models": [],
           "min_version": "0.23.4", "below_min": True}
    mac["agents"].append(old)
    world.machines = [mac]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == (
        "MacBook: which agent?\nUpdate Hermes on MacBook - it needs 0.23.4 or later")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == ["Claude", "Codex"]
    # a stale signed-in flag does not offer an agent that is too old
    old["signed_in"] = True
    newsession.handle_draft(ctx, draft_message())
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == ["Claude", "Codex"]
    old["signed_in"] = False
    # with no agent signed in, the old one still says to update, not to sign in
    mac["agents"] = [old]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == "Update Hermes on MacBook - it needs 0.23.4 or later"
    mac["agents"] = [{**two_agents()["agents"][1], "signed_in": False}, old]
    newsession.handle_draft(ctx, draft_message())
    assert card(tg)["text"] == ("MacBook: no agent is signed in - sign in on the Mac first\n"
                                "Update Hermes on MacBook - it needs 0.23.4 or later")


def test_a_past_dialog_of_an_old_agent_says_to_update_it(past_ctx, tg, world, panel):
    mac = two_agents()
    mac["agents"][1].update(signed_in=False, min_version="0.200.0", below_min=True)
    world.machines = [mac]
    panel.items = [{**PAST[0], "agent": "codex"}]
    newsession.handle_draft(past_ctx, draft_message())
    tap(past_ctx, tg, "Continue a past dialog")
    tap(past_ctx, tg, "past <1>")
    assert card(tg)["text"] == "Update Codex on MacBook - it needs 0.200.0 or later"


def test_codex_modes_and_accounts(ctx, tg, world):
    world.machines = [two_agents()]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "Codex")
    tap(ctx, tg, "x")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "GPT-5.5 Codex (default)", "GPT-5.5 Mini"]
    tap(ctx, tg, "GPT-5.5 Codex")
    # Codex keeps neither auto nor plan: the owner picks among the modes it keeps
    assert card(tg)["text"] == "MacBook: which mode?"
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Ask", "Auto edit", "Allowed only", "Full access"]
    tap(ctx, tg, "Auto edit")
    confirm = card(tg)
    assert confirm["text"].split("\n") == [
        "Machine: MacBook", "Agent: Codex", "Account: #1 - the agent's default one",
        "Folder: /Users/o/Development/x", "Model: GPT-5.5 Codex", "effort high, mode auto_edit"]
    assert [b["text"] for b in buttons(confirm["reply_markup"])] == [
        "Start", "Cancel", "Pin to account"]
    tap(ctx, tg, "Pin to account")
    # Codex's accounts, not Claude's; no word about a Mac switch, which is cswap's
    assert card(tg)["text"] == "MacBook: pin to which account?"
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "#1 work (active)", "#2 spare", "Back"]
    tap(ctx, tg, "#2 spare")
    assert card(tg)["text"].split("\n")[2] == "Account: #2 - pinned"
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Start", "Cancel", "Use the default account"]
    tap(ctx, tg, "Start")
    assert world.posts == [{"machine_id": 2, "agent": "codex", "cwd": "/Users/o/Development/x",
                            "model": "gpt-5.5-codex", "effort": "high",
                            "permission_mode": "auto_edit", "prompt": DRAFT, "title": None,
                            "account": 2}]
    for _, kw in tg.calls:  # every button of the flow fits Telegram's 64 bytes
        for button in buttons(kw.get("reply_markup")):
            assert len(button.get("callback_data", "").encode()) <= 64


def hermes_agent(gates_commands: bool = False) -> dict:
    """An ACP agent's entry: one model, the modes ask, auto_edit and full."""
    return {"agent": "hermes", "version": "0.23.4", "signed_in": True, "default_model": "m",
            "models": [{"value": "m", "label": "M", "efforts": []}],
            "modes": ["ask", "auto_edit", "full"],
            "capabilities": {"gates_commands": gates_commands, "resume": True}}


def test_telegram_start_warns(ctx, tg, world):
    mac = machine(2, "MacBook")
    mac["agents"] = [*worlds.claude_agents(), hermes_agent()]
    world.machines = [mac]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "Hermes")
    tap(ctx, tg, "x")
    tap(ctx, tg, "M")
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "Ask", "Auto edit", "Full access"]
    tap(ctx, tg, "Full access")
    lines = card(tg)["text"].split("\n")
    assert lines[1] == "Agent: Hermes"
    assert lines[-1] == "Hermes runs shell commands without asking, in every mode"
    # the flag, not the name: the same agent that gates commands is not warned of
    mac["agents"][1] = hermes_agent(gates_commands=True)
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "Hermes")
    tap(ctx, tg, "x")
    tap(ctx, tg, "M")
    tap(ctx, tg, "Ask")
    assert "without asking" not in card(tg)["text"]


def test_a_changed_agent_list_asks_again(ctx, tg, world):
    world.machines = [two_agents()]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "Codex")
    tap(ctx, tg, "x")
    tap(ctx, tg, "GPT-5.5 Codex")
    tap(ctx, tg, "Ask")
    mac = two_agents()
    mac["agents"] = [mac["agents"][0]]  # Codex went away: its place holds nothing
    world.machines = [mac]
    tap(ctx, tg, "Start")
    assert world.posts == []
    assert card(tg)["text"].startswith("The agents changed - pick the agent again")
    tap(ctx, tg, "Claude")
    assert card(tg)["text"] == "MacBook: which model?"  # the folder stays, the model is asked again


def test_a_mode_the_agent_no_longer_keeps_asks_again(ctx, tg, world):
    world.machines = [two_agents()]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "Codex")
    tap(ctx, tg, "x")
    tap(ctx, tg, "GPT-5.5 Codex")
    tap(ctx, tg, "Full access")
    mac = two_agents()
    mac["agents"][1]["modes"] = ["ask", "auto_edit"]
    world.machines = [mac]
    tap(ctx, tg, "Start")
    assert world.posts == []
    assert card(tg)["text"] == "MacBook: which mode?"


def test_callback_data_fits_64_bytes():
    worst = NsState(2147483647, 2147483647, 999, 99, "1a2b3c", model_hash="ab12", agent=99,
                    agent_hash="cd34", mode=5)
    for step in ("", "go", "x", "pin"):
        data = encode_ns(worst, step)
        assert len(data.encode()) <= 64
        assert decode_ns(data) == (worst, step)
    past = NsState(2147483647, 2147483647, None, 99, history="0123456789", model_hash="ab12",
                   mode=5)
    assert len(encode_ns(past, "go").encode()) <= 64
    assert decode_ns(encode_ns(past, "go")) == (past, "go")
    assert encode_ns(NsState(2, None, None, None, agent=1, agent_hash="cd34"), "") == (
        "ns:m2:g1.cd34:")
    assert encode_ns(NsState(2, 3, 4, 0, "1a2b3c", model_hash="ab12", agent=1,
                             agent_hash="cd34", mode=2), "go") == (
        "ns:m2:g1.cd34:a3:p4.1a2b3c:d0.ab12:o2:go")
    for bad in ("ns:m2:g1:", "ns:m2:g1.CD34:", "ns:m2:a3:g1.cd34:", "ns:m2:g1.cd34:g1.cd34:",
                "ns:m2:g1.cd34:h0123456789:", "ns:m2:o1:", "ns:m2:d0.ab12:o6:",
                "ns:m2:d0.ab12:o1:o2:", "ns:m2:g1.cd34:l0:"):
        with pytest.raises(ValueError):
            decode_ns(bad)


# --- continue a past dialog ---

PAST = [{"agent_session_id": f"{n:08d}-2222-4000-8000-000000000000",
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
    first = nav.history_hash(PAST[0]["agent_session_id"])
    assert [(b["text"], b["callback_data"]) for b in buttons(listing["reply_markup"])] == [
        ("past <1>", f"ns:m2:h{first}:"),
        ("past <3>", f"ns:m2:h{nav.history_hash(PAST[2]['agent_session_id'])}:"),
        ("Back", "ns:m2:")]
    tap(ctx, tg, "past <1>")  # the folder is skipped: straight to the model
    assert card(tg)["text"] == "MacBook: which model?"
    tap(ctx, tg, "Fable")
    confirm = card(tg)
    assert confirm["text"].split("\n") == [
        "Machine: MacBook", "Account: #3 - the Mac's active one, follows a Mac switch",
        "Continues: past &lt;1&gt;", "Folder: /Users/o/past1",
        "Model: Fable", "effort high, mode auto", "The draft is sent as the first message."]
    assert [(b["text"], b["callback_data"]) for b in buttons(confirm["reply_markup"])] == [
        ("Start", f"ns:m2:h{first}:d1.{FABLE}:go"), ("Cancel", f"ns:m2:h{first}:d1.{FABLE}:x"),
        ("Pin to account", f"ns:m2:h{first}:d1.{FABLE}:pin")]
    assert world.posts == []
    tap(ctx, tg, "Pin to account")
    tap(ctx, tg, "#4 ")  # a pinned past dialog goes on that account
    assert card(tg)["text"].split("\n")[1] == "Account: #4 - pinned, a Mac switch does not move it"
    tap(ctx, tg, "Start")
    assert world.posts == [{"machine_id": 2, "agent": "claude", "cwd": "/Users/o/past1", "model": "fable",
                            "effort": "high", "permission_mode": "auto", "prompt": DRAFT,
                            "title": None, "account": 4,
                            "resume_from": PAST[0]["agent_session_id"]}]
    assert card(tg)["text"] == "Started cs-9 on MacBook - continuing past &lt;1&gt;"


def test_the_past_dialog_list_pages_by_eight(past_ctx, tg, panel):
    panel.items = [{**PAST[0], "agent_session_id": f"{n:08d}-3333-4000-8000-000000000000",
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
    assert [p["resume_from"] for p in world.posts] == [PAST[2]["agent_session_id"]]


def test_past_dialog_start_refuses_a_conversation_that_runs(past_ctx, tg, world, panel):
    ctx = past_ctx
    _to_past_list(ctx, tg)
    tap(ctx, tg, "past <1>")
    tap(ctx, tg, "Opus")
    inner = world.router

    def router(method, path, body):
        if method == "GET" and path.startswith("/api/sessions?view=active&machine_id=2"):
            return 200, {"sessions": [{"id": 77, "agent_session_id":
                                       PAST[0]["agent_session_id"]}]}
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
    return replace(ctx, topics=True, bot_username="mooring_test_bot", topic_id=topic_id,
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
        {"text": "Open topic", "url": "https://t.me/mooring_test_bot/9000"}]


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


def test_a_past_codex_dialog_starts_as_codex(past_ctx, tg, world, panel):
    world.machines = [two_agents()]
    panel.items = [{**PAST[0], "agent": "codex"}]
    newsession.handle_draft(past_ctx, draft_message())
    tap(past_ctx, tg, "Codex")
    tap(past_ctx, tg, "Continue a past dialog")
    assert card(tg)["text"].split("\n")[1] == "1. past &lt;1&gt; · Codex · past1 · -"
    tap(past_ctx, tg, "past <1>")  # the conversation's own agent: no agent step, Codex's models
    assert [b["text"] for b in buttons(card(tg)["reply_markup"])] == [
        "GPT-5.5 Codex (default)", "GPT-5.5 Mini"]
    tap(past_ctx, tg, "GPT-5.5 Mini")
    tap(past_ctx, tg, "Ask")
    assert card(tg)["text"].split("\n")[:3] == [
        "Machine: MacBook", "Agent: Codex", "Account: #1 - the agent's default one"]
    tap(past_ctx, tg, "Start")
    assert world.posts == [{"machine_id": 2, "agent": "codex", "cwd": "/Users/o/past1",
                            "model": "gpt-5.5-mini", "effort": "high", "permission_mode": "ask",
                            "prompt": DRAFT, "title": None,
                            "resume_from": PAST[0]["agent_session_id"]}]


def _to_codex_past_confirm(ctx, tg, panel, account):
    panel.items = [{**PAST[0], "agent": "codex", "account": account}]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "Codex")
    tap(ctx, tg, "Continue a past dialog")
    tap(ctx, tg, "past <1>")
    tap(ctx, tg, "GPT-5.5 Mini")
    tap(ctx, tg, "Ask")


def test_a_past_codex_dialog_runs_on_its_own_account(past_ctx, tg, world, panel):
    world.machines = [two_agents()]
    _to_codex_past_confirm(past_ctx, tg, panel, account=2)
    confirm = card(tg)
    assert confirm["text"].split("\n")[:3] == [
        "Machine: MacBook", "Agent: Codex", "Account: #2 - the conversation's"]
    assert [b["text"] for b in buttons(confirm["reply_markup"])] == ["Start", "Cancel"]
    tap(past_ctx, tg, "Start")
    assert world.posts == [{"machine_id": 2, "agent": "codex", "cwd": "/Users/o/past1",
                            "model": "gpt-5.5-mini", "effort": "high", "permission_mode": "ask",
                            "prompt": DRAFT, "title": None, "account": 2,
                            "resume_from": PAST[0]["agent_session_id"]}]


def test_a_past_dialog_of_a_signed_out_agent_says_so(past_ctx, tg, world, panel):
    mac = two_agents()
    mac["agents"][1]["signed_in"] = False
    world.machines = [mac]
    panel.items = [{**PAST[0], "agent": "codex"}]
    newsession.handle_draft(past_ctx, draft_message())
    tap(past_ctx, tg, "Continue a past dialog")
    tap(past_ctx, tg, "past <1>")
    assert card(tg)["text"] == "Codex is not signed in on MacBook"
    assert [b["callback_data"] for b in buttons(card(tg)["reply_markup"])] == ["ns:m2:l0:"]


def test_start_of_a_past_dialog_whose_agent_signed_out_says_so(past_ctx, tg, world, panel):
    world.machines = [two_agents()]
    _to_codex_past_confirm(past_ctx, tg, panel, account=None)
    mac = two_agents()
    mac["agents"][1]["signed_in"] = False
    world.machines = [mac]
    tap(past_ctx, tg, "Start")
    assert world.posts == []
    assert card(tg)["text"] == "Not started: Codex is not signed in on MacBook"
    tap(past_ctx, tg, "Back")
    assert card(tg)["text"].startswith("MacBook: continue which past dialog?")


def test_a_changed_agent_list_drops_the_pinned_account(ctx, tg, world):
    world.machines = [two_agents()]
    newsession.handle_draft(ctx, draft_message())
    tap(ctx, tg, "Codex")
    tap(ctx, tg, "x")
    tap(ctx, tg, "GPT-5.5 Codex")
    tap(ctx, tg, "Ask")
    tap(ctx, tg, "Pin to account")
    tap(ctx, tg, "#2 spare")
    mac = two_agents()
    mac["agents"] = [mac["agents"][0]]
    world.machines = [mac]
    tap(ctx, tg, "Start")
    assert card(tg)["text"].startswith("The agents changed")
    assert all(":a2" not in b["callback_data"] for b in buttons(card(tg)["reply_markup"]))
    tap(ctx, tg, "Claude")
    tap(ctx, tg, "Opus")
    tap(ctx, tg, "Start")
    assert "account" not in world.posts[0]
