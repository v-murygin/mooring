"""History: the machine picker, the list, the item card and Continue."""

import pytest
import worlds
from fake_panel import FakePanel

from wm_telegram import bot, history, nav
from wm_telegram.bot import BotContext
from wm_telegram.core import Core, CoreDown
from wm_telegram.panel_input import PanelInput

OWNER = 42
TOKEN = "telegram-bearer"
CARD = 9  # the message id every press is on


def item(n, title=None, cwd="default", last_at=None):
    return {"claude_session_id": f"{n:08d}-1111-4000-8000-000000000000",
            "cwd": f"/Users/me/dev/proj{n}" if cwd == "default" else cwd,
            "title": title if title is not None else f"conversation {n}",
            "last_at": last_at or worlds.iso_ago(3600 * n)}


def h(it):
    return nav.history_hash(it["claude_session_id"])


@pytest.fixture
def panel():
    fake = FakePanel().start()
    fake.items = {1: [item(1, "fix flaky tests"), item(2, "refactor auth")]}
    fake.status = {}

    def router(method, path, body):
        mid = int(path.split("/")[3])
        if mid in fake.status:
            return fake.status[mid]
        return 200, {"items": fake.items.get(mid, [])}

    fake.router = router
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def world(fake_core):
    fake_core.machines = [worlds.machine(1, "Mac Studio"),
                          worlds.machine(2, "MacBook Air", online=False)]
    fake_core.sessions = []
    fake_core.posts = []
    fake_core.post_answer = (201, {"session_id": 57, "command_id": "c1"})

    def extra(method, path, body):
        if (method, path) == ("POST", "/api/sessions"):
            fake_core.posts.append(body)
            return fake_core.post_answer
        return None

    worlds.serve(fake_core, fake_core.machines, fake_core.sessions, extra=extra)
    return fake_core


@pytest.fixture
def ctx(world, panel, tg):
    return BotContext(core=Core(world.url, "tok"), tg=tg, chat_id=OWNER,
                      panel=PanelInput(panel.url, TOKEN, timeout=2),
                      panel_url="https://panel.example")


@pytest.fixture(autouse=True)
def fresh_continued():
    history._continued.clear()


def press(ctx, data, cb_id="cb"):
    bot.handle_update(ctx, {"update_id": 1, "callback_query": {
        "id": cb_id, "data": data, "from": {"id": OWNER},
        "message": {"message_id": CARD, "chat": {"id": OWNER}}}})


def command(ctx, text):
    bot.handle_update(ctx, {"update_id": 1, "message": {
        "message_id": 5, "chat": {"id": OWNER}, "from": {"id": OWNER}, "text": text}})


def screen(tg):
    """The kwargs of the latest write (send or edit)."""
    return [kw for name, kw in tg.calls if name in ("send_message", "edit_message")][-1]


def rows(markup):
    return [[(b["text"], b.get("callback_data") or b.get("url")) for b in row]
            for row in (markup or {}).get("inline_keyboard", [])]


def answers(tg):
    return [kw["text"] for name, kw in tg.calls if name == "answer_callback"]


def history_calls(panel):
    return [path for _, path, _ in panel.calls]


BOTTOM = [("Machines", "ml"), ("Refresh", "hm:1:0"), ("Home", "h")]


def test_one_online_machine_skips_the_picker(ctx, tg, panel):
    command(ctx, "/history")
    sends = [kw for name, kw in tg.calls if name == "send_message"]
    assert [s["text"] for s in sends] == ["Loading history from Mac Studio..."]
    assert sends[0]["reply_markup"] is None
    shown = screen(tg)
    assert shown["text"].startswith("<b>History</b> · Mac Studio · 1-2 of 2")
    assert rows(shown["reply_markup"]) == [
        [("fix flaky tests", f"hi:1:{h(panel.items[1][0])}:0")],
        [("refactor auth", f"hi:1:{h(panel.items[1][1])}:0")], BOTTOM]
    assert history_calls(panel) == ["/internal/machines/1/history"]
    # the same from Home's [History] button
    press(ctx, "hm:0:0")
    assert screen(tg)["text"] == shown["text"]
    assert history_calls(panel)[-1] == "/internal/machines/1/history"


def test_the_picker_marks_offline_machines(ctx, tg, panel, world):
    world.machines.append(worlds.machine(3, "Mini"))
    command(ctx, "/history")
    assert screen(tg)["text"] == "<b>History</b> · pick a machine"
    assert rows(screen(tg)["reply_markup"]) == [
        [("Mac Studio", "hm:1:0")], [("MacBook Air · offline", "hm:2:0")], [("Mini", "hm:3:0")],
        [("Home", "h")]]
    press(ctx, "hm:0:0")
    assert rows(screen(tg)["reply_markup"])[1] == [("MacBook Air · offline", "hm:2:0")]
    assert answers(tg) == [None]
    assert panel.calls == []  # picking a machine asks no Mac


def test_the_list_loads_first_then_pages_of_eight(ctx, tg, panel):
    panel.items[1] = [item(n) for n in range(1, 18)]
    panel.items[1][0]["title"] = "<b>hostile</b> & co"
    press(ctx, "hm:1:0")
    # answered first, then the loading line with no keyboard, then the list
    assert [name for name, _ in tg.calls] == ["answer_callback", "edit_message", "edit_message"]
    assert tg.calls[1][1]["text"] == "Loading history from Mac Studio..."
    assert tg.calls[1][1]["reply_markup"] is None
    page = screen(tg)
    assert page["message_id"] == CARD
    lines = page["text"].split("\n")
    assert lines[0] == "<b>History</b> · Mac Studio · 1-8 of 17"
    assert lines[2] == "&lt;b&gt;hostile&lt;/b&gt; &amp; co"
    assert lines[3] == "proj1 · " + worlds.tg_time(panel.items[1][0]["last_at"], "r", "1h ago")
    keyboard = rows(page["reply_markup"])
    assert len(keyboard) == 10
    assert keyboard[0] == [("<b>hostile</b> & co", f"hi:1:{h(panel.items[1][0])}:0")]
    assert keyboard[8] == [("·", "nop"), ("1/3", "nop"), ("Next >", "hm:1:1")]
    assert keyboard[9] == BOTTOM
    press(ctx, "hm:1:1")
    assert screen(tg)["text"].startswith("<b>History</b> · Mac Studio · 9-16 of 17")
    assert rows(screen(tg)["reply_markup"])[0][0][1] == f"hi:1:{h(panel.items[1][8])}:1"
    # a page past the end (the list shrank) is the last page
    press(ctx, "hm:1:9")
    assert screen(tg)["text"].startswith("<b>History</b> · Mac Studio · 17-17 of 17")
    assert rows(screen(tg)["reply_markup"])[-2] == [
        ("< Prev", "hm:1:1"), ("3/3", "nop"), ("·", "nop")]
    assert answers(tg) == [None, None, None]


def test_an_empty_history_says_so(ctx, tg, panel):
    panel.items[1] = []
    press(ctx, "hm:1:0")
    assert screen(tg)["text"] == "<b>History</b> · Mac Studio\n\nNo conversations yet"
    assert rows(screen(tg)["reply_markup"]) == [BOTTOM]


def test_an_item_running_as_a_session_offers_details(ctx, tg, panel, world):
    first = panel.items[1][0]
    world.sessions.append(worlds.session(42, 1, claude_session_id=first["claude_session_id"]))
    press(ctx, "hm:1:0")
    assert "proj1 · 1h ago · running as cs-42" in worlds.untag(screen(tg)["text"])
    press(ctx, f"hi:1:{h(first)}:0")
    card = screen(tg)
    assert card["text"].split("\n") == [
        "<b>fix flaky tests</b>", "Mac Studio · <code>/Users/me/dev/proj1</code>",
        "Last active " + worlds.tg_time(first["last_at"], "r", "1h ago"), "Running as cs-42"]
    assert rows(card["reply_markup"]) == [[("Details", "s:42:h")],
                                          [("Back", "hm:1:0"), ("Home", "h")]]


def test_an_item_of_an_ended_session_offers_resume(ctx, tg, panel, world):
    first = panel.items[1][0]
    world.sessions.append(worlds.session(43, 1, state="ended",
                                         claude_session_id=first["claude_session_id"]))
    press(ctx, f"hi:1:{h(first)}:3")
    card = screen(tg)
    assert card["text"].split("\n")[-1] == "Ended as cs-43 - Resume brings it back there."
    assert rows(card["reply_markup"]) == [[("Resume cs-43", "rn:43:h")],
                                          [("Back", "hm:1:3"), ("Home", "h")]]
    assert card["reply_markup"]["inline_keyboard"][0][0]["style"] == "primary"


def test_an_item_without_a_folder_cannot_continue(ctx, tg, panel):
    panel.items[1] = [item(1, "no cwd", cwd=None)]
    press(ctx, "hm:1:0")
    assert "no cwd\nno folder · 1h ago" in worlds.untag(screen(tg)["text"])
    press(ctx, f"hi:1:{h(panel.items[1][0])}:0")
    card = screen(tg)
    assert worlds.untag(card["text"]).split("\n")[1:] == [
        "Mac Studio · no folder", "Last active 1h ago",
        "No folder recorded - cannot continue from here"]
    assert rows(card["reply_markup"]) == [[("Back", "hm:1:0"), ("Home", "h")]]


def test_continue_starts_with_resume_from_once(ctx, tg, panel, world):
    first = panel.items[1][0]
    press(ctx, f"hi:1:{h(first)}:0")
    card = screen(tg)
    assert card["text"].split("\n")[-1] == (
        "Continue starts it as a new platform session: Opus · high · auto, account #2.")
    url = ("https://panel.example/new?machine=1&cwd=%2FUsers%2Fme%2Fdev%2Fproj1"
           f"&resume_from={first['claude_session_id']}")
    assert rows(card["reply_markup"]) == [
        [("Continue", f"hg:1:{h(first)}")], [("More options in the panel", url)],
        [("Back", "hm:1:0"), ("Home", "h")]]
    assert world.posts == []
    before = len(tg.calls)
    press(ctx, f"hg:1:{h(first)}", cb_id="first")
    press(ctx, f"hg:1:{h(first)}", cb_id="second")
    assert world.posts == [{"machine_id": 1, "cwd": "/Users/me/dev/proj1", "model": "opus",
                            "effort": "high", "permission_mode": "auto", "prompt": None,
                            "title": None, "resume_from": first["claude_session_id"]}]
    calls = tg.calls[before:]
    assert calls[0] == ("answer_callback", {"callback_id": "first", "text": None})
    assert calls[1][1]["text"] == "Starting..." and calls[1][1]["reply_markup"] is None
    started = calls[2][1]
    assert started["text"] == "Started cs-57 on Mac Studio - continuing fix flaky tests"
    assert rows(started["reply_markup"]) == [
        [("Type", "tp:57"), ("Details", "s:57:h"), ("Open", "https://panel.example/sessions/57")]]
    assert calls[3:] == [("answer_callback", {"callback_id": "second", "text": "Already sent"})]


def test_continue_re_checks_and_does_not_start_a_running_conversation(ctx, tg, panel, world):
    first = panel.items[1][0]
    world.sessions.append(worlds.session(42, 1, claude_session_id=first["claude_session_id"]))
    press(ctx, f"hg:1:{h(first)}")
    assert world.posts == []
    assert screen(tg)["text"].endswith("Running as cs-42")


def test_continue_when_the_item_vanished_says_so(ctx, tg, panel, world):
    gone, kept = panel.items[1]
    panel.items[1] = [kept]
    press(ctx, f"hg:1:{h(gone)}")
    assert world.posts == []
    text = screen(tg)["text"]
    assert text.startswith(f"{history.VANISHED}\n\n<b>History</b> · Mac Studio · 1-1 of 1")
    assert rows(screen(tg)["reply_markup"])[0] == [("refactor auth", f"hi:1:{h(kept)}:0")]
    # nothing was posted, so the same message can still continue another conversation
    press(ctx, f"hg:1:{h(kept)}")
    assert [p["resume_from"] for p in world.posts] == [kept["claude_session_id"]]


@pytest.mark.parametrize("answer, text", [
    ((503, {"reason": "offline"}), "Mac Studio is offline - no history"),
    ((504, {"reason": "timeout"}), "Mac Studio did not answer in 10 s"),
    ((401, {"reason": "unauthorized"}), "Tether's panel is unreachable"),
])
def test_offline_timeout_and_unreachable_are_said(ctx, tg, panel, world, answer, text):
    panel.status[1] = answer
    first = panel.items[1][0]
    press(ctx, "hm:1:2")
    assert screen(tg)["text"] == text
    assert rows(screen(tg)["reply_markup"]) == [[("Retry", "hm:1:2"), ("Home", "h")]]
    press(ctx, f"hi:1:{h(first)}:0")
    assert screen(tg)["text"] == text
    press(ctx, f"hg:1:{h(first)}")
    assert screen(tg)["text"] == text
    assert rows(screen(tg)["reply_markup"]) == [[("Retry", f"hi:1:{h(first)}:0"),
                                                 ("Home", "h")]]
    assert world.posts == []
    # nothing was posted: once the Mac answers again, the same card's Continue works
    panel.status.clear()
    press(ctx, f"hg:1:{h(first)}")
    assert len(world.posts) == 1


def test_a_stopped_panel_is_unreachable(ctx, tg, panel):
    panel.stop()
    press(ctx, "hm:1:0")
    assert screen(tg)["text"] == "Tether's panel is unreachable"


def test_core_down_on_the_continue_post_says_it_may_have_started(ctx, tg, panel, world,
                                                               monkeypatch):
    first = panel.items[1][0]
    real = ctx.core.call

    def call(method, path, body=None):
        if (method, path) == ("POST", "/api/sessions"):
            real(method, path, body)  # it lands, and the answer is lost
            raise CoreDown("POST /api/sessions: timed out")
        return real(method, path, body)

    monkeypatch.setattr(ctx.core, "call", call)
    press(ctx, f"hg:1:{h(first)}")
    assert len(world.posts) == 1
    assert screen(tg)["text"] == "May not have started - check /sessions"
    assert rows(screen(tg)["reply_markup"]) == [[("Home", "h")]]
    press(ctx, f"hg:1:{h(first)}", cb_id="again")
    assert len(world.posts) == 1 and answers(tg)[-1] == "Already sent"


def test_a_refused_continue_says_why_and_can_be_tried_again(ctx, tg, panel, world):
    first = panel.items[1][0]
    world.post_answer = (400, {"detail": "resume_from must be a <UUID>"})
    press(ctx, f"hg:1:{h(first)}")
    assert screen(tg)["text"] == "Not started: resume_from must be a &lt;UUID&gt;"
    assert rows(screen(tg)["reply_markup"]) == [[("Back", f"hi:1:{h(first)}:0"),
                                                 ("Home", "h")]]
    world.post_answer = (201, {"session_id": 58, "command_id": "c2"})
    press(ctx, f"hg:1:{h(first)}")
    assert screen(tg)["text"].startswith("Started cs-58")


def test_core_down_on_a_read_offers_retry(ctx, tg, panel, world):
    world.stop()
    press(ctx, "hm:1:0")
    assert screen(tg)["text"] == "Tether's server is unreachable"
    assert rows(screen(tg)["reply_markup"]) == [[("Retry", "hm:1:0"), ("Home", "h")]]
    assert answers(tg) == [None]
    command(ctx, "/history")
    assert rows(screen(tg)["reply_markup"]) == [[("Retry", "hm:0:0"), ("Home", "h")]]
    assert panel.calls == []


def test_an_unknown_machine_says_so(ctx, tg, panel):
    press(ctx, "hm:7:0")
    assert screen(tg)["text"] == "That machine is not paired"
    assert panel.calls == []
