"""The Sessions list and the Session card: filters, machines, pages, the card by state, and
the Stop / Resume / Type / Resume-with-message presses."""

import io
import json
import urllib.error
import urllib.parse
from pathlib import Path

import pytest
import worlds
from fake_core import Topics
from fake_panel import FakePanel

from wm_telegram import bot, sessions_view, ui
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.panel_input import PanelInput

OWNER = 42
STUDIO = worlds.machine(1, "Mac Studio", active=2)
AIR = worlds.machine(2, "MacBook Air", online=False, active=1)


@pytest.fixture
def ctx(fake_core, tg):
    return BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url="https://panel.example")


def press(data, message_id=9, cb_id="cb1"):
    return {"callback_query": {"id": cb_id, "data": data, "from": {"id": OWNER},
                               "message": {"message_id": message_id, "chat": {"id": OWNER}}}}


def command(text, message_id=5):
    return {"message": {"message_id": message_id, "chat": {"id": OWNER}, "from": {"id": OWNER},
                        "text": text}}


def names(tg):
    return [name for name, _ in tg.calls]


def answers(tg):
    return [kw["text"] for name, kw in tg.calls if name == "answer_callback"]


def edits(tg):
    return [kw for name, kw in tg.calls if name == "edit_message"]


def data_rows(markup):
    return [[cell.get("callback_data", cell.get("url")) for cell in row]
            for row in markup["inline_keyboard"]]


def posts(fake_core):
    return [(path, body) for method, path, body in fake_core.calls if method == "POST"]


def filter_row(selected="a", m=0):
    labels = {"n": "Input", "r": "Running", "i": "Idle", "a": "Active", "e": "Ended"}
    return [{"text": ("• " if code == selected else "") + label,
             "callback_data": f"sl:{code}:{m}:0"} for code, label in labels.items()]


HOME_ROW = [{"text": "Home", "callback_data": "h"}]


# --- the list ----------------------------------------------------------------------------------


def test_inbox_lists_needs_input_with_kind_words(ctx, tg, fake_core):
    kinds = ["permission", "question", "elicitation", "notify", "ask", "startup", "quota"]
    words = ["permission", "question", "MCP input", "waiting", "ask", "startup", "usage limit"]
    sessions = [worlds.session(42, 1, state="needs_input", kind="permission",
                               title="fix flaky tests", last_activity_at=worlds.iso_ago(250)),
                worlds.session(51, 1, state="needs_input", kind="question",
                               title="refactor auth", last_activity_at=worlds.iso_ago(720)),
                worlds.session(60, 1, state="running")]
    worlds.serve(fake_core, [STUDIO], sessions)
    bot.handle_update(ctx, command("/inbox"))
    assert [p for m, p, _ in fake_core.calls] == [
        "/api/machines", "/api/sessions?view=active&state=needs_input"]
    assert names(tg) == ["send_message"]
    sent = tg.sent()[0]
    assert worlds.untag(sent["text"]) == ("<b>Needs input</b> · all machines · 1-2 of 2\n\n"
                                          "cs-42 fix flaky tests\npermission · Mac Studio · 4m ago\n"
                                          "cs-51 refactor auth\nquestion · Mac Studio · 12m ago")
    assert sent["text"].split("\n")[3] == "permission · Mac Studio · " + worlds.tg_time(
        sessions[0]["last_activity_at"], "r", "4m ago")
    assert sent["reply_markup"] == {"inline_keyboard": [
        filter_row("n"),
        [{"text": "cs-42 fix flaky tests", "callback_data": "s:42:ln.0.0"}],
        [{"text": "cs-51 refactor auth", "callback_data": "s:51:ln.0.0"}],
        HOME_ROW]}
    # every kind has its word
    sessions[:] = [worlds.session(100 + i, 1, state="needs_input", kind=kind,
                                  last_activity_at=worlds.iso_ago(60 * (i + 1)))
                   for i, kind in enumerate(kinds)]
    bot.handle_update(ctx, press("sl:n:0:0"))
    lines = edits(tg)[0]["text"].split("\n")[2:]
    assert [line.split(" · ")[0] for line in lines[1::2]] == words
    assert answers(tg) == [None]


def test_active_orders_input_running_idle_offline(ctx, tg, fake_core):
    sessions = [worlds.session(1, 1, state="idle", last_activity_at=worlds.iso_ago(10)),
                worlds.session(2, 2, state="running", last_activity_at=worlds.iso_ago(20)),
                worlds.session(3, 1, state="running", last_activity_at=worlds.iso_ago(30)),
                worlds.session(4, 1, state="starting", last_activity_at=worlds.iso_ago(40)),
                worlds.session(5, 1, state="needs_input", last_activity_at=worlds.iso_ago(50)),
                worlds.session(6, 1, state="ended")]
    worlds.serve(fake_core, [STUDIO, AIR], sessions)
    bot.handle_update(ctx, command("/sessions"))
    sent = tg.sent()[0]
    assert [row[0]["callback_data"] for row in sent["reply_markup"]["inline_keyboard"][2:-1]] == [
        "s:5:la.0.0", "s:3:la.0.0", "s:4:la.0.0", "s:1:la.0.0", "s:2:la.0.0"]
    assert worlds.untag(sent["text"]).split("\n")[2:] == [
        "cs-5 proj5", "permission · Mac Studio · 50s ago",
        "cs-3 proj3", "running · Mac Studio · 30s ago",
        "cs-4 proj4", "starting · Mac Studio · 40s ago",
        "cs-1 proj1", "idle · Mac Studio · 10s ago",
        "cs-2 proj2", "state unknown · MacBook Air · 20s ago"]
    # ended rows: their end reason and the age of ended_at
    bot.handle_update(ctx, press("sl:e:0:0"))
    assert edits(tg)[0]["text"].split("\n")[2:] == [
        "cs-6 proj6", "exited · Mac Studio · " + worlds.tg_time(sessions[5]["ended_at"], "r",
                                                                "10m ago")]


def test_running_filter_includes_starting(ctx, tg, fake_core):
    sessions = [worlds.session(1, 1, state="running"), worlds.session(2, 1, state="starting"),
                worlds.session(3, 1, state="idle"), worlds.session(4, 2, state="running")]
    worlds.serve(fake_core, [STUDIO, AIR], sessions)
    bot.handle_update(ctx, press("sl:r:0:0"))
    assert fake_core.calls[-1][1] == "/api/sessions?view=active"
    edit = edits(tg)[0]
    assert edit["text"].startswith("<b>Running</b> · all machines · 1-2 of 2")
    rows = data_rows(edit["reply_markup"])
    assert rows[2:-1] == [["s:2:lr.0.0"], ["s:1:lr.0.0"]]  # the offline one is not running
    assert answers(tg) == [None]


def test_machine_row_only_with_two_machines(ctx, tg, fake_core):
    sessions = [worlds.session(1, 1, state="idle"), worlds.session(2, 2, state="idle")]
    worlds.serve(fake_core, [STUDIO], sessions[:1])
    bot.handle_update(ctx, press("sl:a:0:0"))
    assert data_rows(edits(tg)[0]["reply_markup"]) == [
        [c["callback_data"] for c in filter_row()], ["s:1:la.0.0"], ["h"]]
    tg.calls.clear()
    worlds.serve(fake_core, [STUDIO, AIR], sessions)
    bot.handle_update(ctx, press("sl:a:0:0"))
    assert edits(tg)[0]["reply_markup"]["inline_keyboard"][1] == [
        {"text": "• All", "callback_data": "sl:a:0:0"},
        {"text": "Mac Studio", "callback_data": "sl:a:1:0"},
        {"text": "MacBook Air", "callback_data": "sl:a:2:0"}]
    tg.calls.clear()
    bot.handle_update(ctx, press("sl:a:2:0"))
    assert fake_core.calls[-1][1] == "/api/sessions?view=active&machine_id=2"
    edit = edits(tg)[0]
    assert edit["text"].startswith("<b>Active</b> · MacBook Air · 1-1 of 1")
    keyboard = edit["reply_markup"]["inline_keyboard"]
    assert keyboard[0] == filter_row("a", m=2)  # the filter row keeps the machine
    assert keyboard[1] == [{"text": "All", "callback_data": "sl:a:0:0"},
                           {"text": "Mac Studio", "callback_data": "sl:a:1:0"},
                           {"text": "• MacBook Air", "callback_data": "sl:a:2:0"}]
    assert data_rows(edit["reply_markup"])[2:] == [["s:2:la.2.0"], ["h"]]


def test_pages_of_eight_and_a_page_past_the_end_is_clamped(ctx, tg, fake_core):
    sessions = [worlds.session(i, 1, last_activity_at=worlds.iso_ago(i)) for i in range(1, 18)]
    worlds.serve(fake_core, [STUDIO], sessions)
    bot.handle_update(ctx, press("sl:a:0:0"))
    first = edits(tg)[-1]
    assert first["text"].startswith("<b>Active</b> · all machines · 1-8 of 17\n")
    rows = data_rows(first["reply_markup"])
    assert rows[1:9] == [[f"s:{i}:la.0.0"] for i in range(1, 9)]
    assert first["reply_markup"]["inline_keyboard"][9] == [
        {"text": "·", "callback_data": "nop"}, {"text": "1/3", "callback_data": "nop"},
        {"text": "Next >", "callback_data": "sl:a:0:1"}]
    bot.handle_update(ctx, press("sl:a:0:2"))
    last = edits(tg)[-1]
    assert last["text"].startswith("<b>Active</b> · all machines · 17-17 of 17\n")
    assert last["reply_markup"]["inline_keyboard"][2] == [
        {"text": "< Prev", "callback_data": "sl:a:0:1"}, {"text": "3/3", "callback_data": "nop"},
        {"text": "·", "callback_data": "nop"}]
    # the list shrank since the button was drawn: page 9 is the last page
    bot.handle_update(ctx, press("sl:a:0:9"))
    assert edits(tg)[-1] == {**last, "message_id": 9}
    del sessions[8:]
    bot.handle_update(ctx, press("sl:a:0:1"))
    shrunk = edits(tg)[-1]
    assert shrunk["text"].startswith("<b>Active</b> · all machines · 1-8 of 8\n")
    assert len(shrunk["reply_markup"]["inline_keyboard"]) == 10  # no pager on one page
    assert answers(tg) == [None] * 4


@pytest.mark.parametrize("f, title, empty", [
    ("n", "Needs input", "No sessions need input."), ("r", "Running", "No running sessions."),
    ("i", "Idle", "No idle sessions."), ("a", "Active", "No active sessions."),
    ("e", "Ended", "No ended sessions.")
])
def test_empty_filters_say_so(ctx, tg, fake_core, f, title, empty):
    worlds.serve(fake_core, [STUDIO], [])
    bot.handle_update(ctx, press(f"sl:{f}:0:0"))
    assert tg.calls == [
        ("edit_message", {"chat_id": OWNER, "message_id": 9,
                          "text": f"<b>{title}</b> · all machines\n\n{empty}",
                          "reply_markup": {"inline_keyboard": [
                              filter_row(f),
                              *([[{"text": "Archived", "callback_data": "sl:x:0:0"}]]
                                if f == "e" else []),
                              HOME_ROW]}}),
        ("answer_callback", {"callback_id": "cb1", "text": None}),
    ]


def test_list_core_down_and_refused_offer_retry(ctx, tg, fake_core):
    fake_core.router = lambda method, path, body: (500, {"detail": "boom"})
    bot.handle_update(ctx, press("sl:i:0:3"))
    assert edits(tg)[0]["text"] == "Not done: boom"
    assert data_rows(edits(tg)[0]["reply_markup"]) == [["sl:i:0:3", "h"]]
    fake_core.stop()
    bot.handle_update(ctx, press("sl:i:0:3"))
    assert edits(tg)[1]["text"] == "Mooring's server is unreachable"
    assert data_rows(edits(tg)[1]["reply_markup"]) == [["sl:i:0:3", "h"]]
    assert answers(tg) == [None, None]


# --- the card ----------------------------------------------------------------------------------

NOTE = "The agent did not start - stop this session and start it again."
COLOUR = {"text": "Colour?", "options": ["Red", "Blue"], "multi": False}
EXTERNAL = {"origin": "external", "model": None, "effort": None, "permission_mode": None}
PLATFORM_ROWS = [["https://panel.example/sessions/42", "s:42:h", "ts:42:h"], ["h", "m:1", "h"]]
TYPE_STOP = [["tp:42", "sx:42:h"]]

# state, kind, extra row fields, machine, details kwargs, line 2, extra lines, row one
CASES = {
    "running": ("running", None, {}, STUDIO, {}, "Running", [], TYPE_STOP),
    "starting": ("starting", None, {}, STUDIO, {}, "Starting", [], TYPE_STOP),
    "idle": ("idle", None, {}, STUDIO, {}, "Idle - at the prompt", [], TYPE_STOP),
    "permission": ("needs_input", "permission", {}, STUDIO,
                   {"buttons": ["allow", "deny"]},
                   "Needs input - permission request", [],
                   [["ans:42:1:allow"], ["ans:42:1:deny"], ["ans:42:1:other"]]),
    "question": ("needs_input", "question", {}, STUDIO, {"questions": [COLOUR]},
                 "Needs input - question", [],
                 [["ans:42:1:0"], ["ans:42:1:1"], ["aq:42:1:go"]]),
    "multi question": ("needs_input", "question", {}, STUDIO,
                       {"questions": [{**COLOUR, "multi": True}]},
                       "Needs input - question", [], [["aq:42:1:go"]]),
    "two questions": ("needs_input", "question", {}, STUDIO,
                      {"questions": [COLOUR, COLOUR]}, "Needs input - question", [],
                      [["aq:42:1:go"]]),
    "elicitation": ("needs_input", "elicitation", {}, STUDIO, {"reason": "Answer in the panel"},
                    "Needs input - MCP input", ["Answer in the panel"], []),
    "notify": ("needs_input", "notify", {}, STUDIO, {}, "Needs input - waiting",
               ["Answer in the panel"], []),
    "ask": ("needs_input", "ask", {}, STUDIO, {}, "Needs input - ask", [],
            [["tp:42", "sx:42:h"]]),
    "startup": ("needs_input", "startup", {}, STUDIO, {}, "Needs input - waiting at startup",
                [NOTE], [["sx:42:h"]]),
    "quota": ("needs_input", "quota", {"last_error": "usage_limit"}, STUDIO, {},
              "Needs input - usage limit", ["Last error: usage limit"],
              [["tp:42", "sx:42:h"]]),
    "ended": ("ended", None, {}, STUDIO, {}, "Ended - exited 10m ago", [],
              [["rn:42:h", "rp:42", "sa:42:h"]]),
    "crashed": ("ended", None, {"end_reason": "crashed", "exit_status": 1}, STUDIO, {},
                "Ended - crashed (exit 1) 10m ago", [], [["rn:42:h", "rp:42", "sa:42:h"]]),
    "external running": ("running", None, EXTERNAL, STUDIO, {"reason": "Answer in the terminal"},
                         "Running", ["Started outside the platform - read-only"], []),
    "external needs input": ("needs_input", "permission", EXTERNAL, STUDIO,
                             {"reason": "Answer in the terminal"},
                             "Needs input - permission request",
                             ["Started outside the platform - read-only"], []),
    # Continue in panel is offered: no "read-only"
    "external ended": ("ended", None, EXTERNAL, STUDIO, {}, "Ended - exited 10m ago",
                       ["Started outside the platform"],
                       [["rn:42:h", "rp:42", "sa:42:h"]]),
    "offline": ("running", None, {}, AIR, {},
                "MacBook Air is offline - state unknown", [], TYPE_STOP),
}


def _card_world(fake_core, case):
    state, kind, extra, mach, details, *_ = CASES[case]
    row = worlds.session(42, mach["id"], state=state, kind=kind, title="fix flaky tests",
                         **extra)
    worlds.serve(fake_core, [STUDIO, AIR], [row], details={42: worlds.detail(row, **details)})
    return row


@pytest.mark.parametrize("case", list(CASES))
def test_card_text_by_state(ctx, tg, fake_core, case):
    _, _, extra, mach, _, line2, more, _ = CASES[case]
    row = _card_world(fake_core, case)
    bot.handle_update(ctx, press("s:42:h"))
    where = [mach["name"]]
    if extra.get("origin") != "external":
        where += ["opus", "high", "auto"]
    assert (f"\nActive {worlds.tg_time(row['last_activity_at'], 'r', '4m ago')} · started "
            f"{worlds.tg_time(row['created_at'], 'r', '2h ago')} · generation 1"
            ) in edits(tg)[0]["text"]
    assert worlds.untag(edits(tg)[0]["text"]) == "\n".join([
        "<b>cs-42 fix flaky tests</b>", line2, " · ".join(where),
        "<code>/Users/me/dev/proj42</code>",
        "Active 4m ago · started 2h ago · generation 1", *more])
    assert answers(tg) == [None]


@pytest.mark.parametrize("case", list(CASES))
def test_card_row_one_by_state(ctx, tg, fake_core, case):
    *_, row_one = CASES[case]
    row = _card_world(fake_core, case)
    bot.handle_update(ctx, press("s:42:h"))
    markup = edits(tg)[0]["reply_markup"]
    schedule = [] if row.get("origin") == "external" else ["ts:42:h"]
    machine_rows = [["https://panel.example/sessions/42", "s:42:h", *schedule],
                    ["h", f"m:{row['machine_id']}", "h"]]
    assert data_rows(markup) == row_one + machine_rows
    assert [c["text"] for c in markup["inline_keyboard"][-2]] == ["Open in panel", "Refresh"] + (
        ["Schedule"] if schedule else [])
    assert [c["text"] for c in markup["inline_keyboard"][-1]] == ["Back", "Machine", "Home"]


def test_card_row_one_labels(ctx, tg, fake_core):
    for case, labels in [("running", ["Type", "Stop"]), ("ask", ["Reply", "Stop"]),
                         ("ended", ["Resume", "Resume with message", "Archive"]),
                         ("external ended", ["Continue in panel", "with message", "Archive"]),
                         ("permission", ["Allow"]), ("question", ["Red"]),
                         ("multi question", ["Answer"]), ("two questions", ["Answer"])]:
        tg.calls.clear()
        _card_world(fake_core, case)
        bot.handle_update(ctx, press("s:42:h"))
        assert [c["text"] for c in edits(tg)[0]["reply_markup"]["inline_keyboard"][0]] == labels


def test_card_shows_the_report_excerpt(ctx, tg, fake_core):
    row = worlds.session(42, 1, state="ended", title="fix flaky tests")
    body = worlds.detail(row)
    body["session"].update(report="r" * 400, report_status="done")
    worlds.serve(fake_core, [STUDIO], [row], details={42: body})
    bot.handle_update(ctx, press("s:42:h"))
    assert edits(tg)[0]["text"].endswith(
        "generation 1\n\n<b>Last report - done</b>\n" + "r" * 300 + "...")


def test_card_answer_buttons_use_the_open_marker(ctx, tg, fake_core):
    marker = {"id": 7, "kind": "permission", "call_key": "c", "agent_id": None,
              "tool_name": "Bash", "options": ["allow", "allow_always", "deny"], "multi": False,
              "notified": True, "text": None}
    row = worlds.session(42, 1, state="needs_input", kind="permission", markers=[marker])
    worlds.serve(fake_core, [STUDIO], [row], details={42: worlds.detail(
        row, buttons=["allow", "allow_always", "deny"])})
    bot.handle_update(ctx, press("s:42:la.0.0"))
    keyboard = edits(tg)[0]["reply_markup"]["inline_keyboard"]
    assert keyboard[:4] == [[{"text": "Allow", "callback_data": "ans:42:7:allow"}],
                            [{"text": "Always allow", "callback_data": "ans:42:7:allow_always"}],
                            [{"text": "Deny", "callback_data": "ans:42:7:deny"}],
                            [{"text": "Other...", "callback_data": "ans:42:7:other"}]]
    # two open markers: core offers no buttons, the card says where to answer
    row["markers"] = [marker, {**marker, "id": 8}]
    worlds.serve(fake_core, [STUDIO], [row], details={42: worlds.detail(
        row, reason="Answer in the panel")})
    bot.handle_update(ctx, press("s:42:la.0.0"))
    second = edits(tg)[1]
    assert second["text"].endswith("\nAnswer in the panel")
    assert not any(c["callback_data"].startswith("ans:")
                   for r in second["reply_markup"]["inline_keyboard"] for c in r
                   if "callback_data" in c)
    # a card's answer button reaches the existing answer handler
    assert bot.CALLBACKS["ans"] is not bot.CALLBACKS["s"]


def test_card_plan_approval_says_approve_plan_and_keep_planning(ctx, tg, fake_core):
    marker = {"id": 7, "kind": "permission", "call_key": "c", "agent_id": None,
              "tool_name": "ExitPlanMode", "options": ["allow", "allow_always", "deny"],
              "multi": False, "notified": True, "text": None}
    row = worlds.session(42, 1, state="needs_input", kind="permission", markers=[marker])
    worlds.serve(fake_core, [STUDIO], [row], details={42: worlds.detail(
        row, buttons=["allow", "allow_always", "deny"])})
    bot.handle_update(ctx, press("s:42:la.0.0"))
    keyboard = edits(tg)[0]["reply_markup"]["inline_keyboard"]
    assert keyboard[:4] == [[{"text": "Approve plan", "callback_data": "ans:42:7:allow"}],
                            [{"text": "Always allow", "callback_data": "ans:42:7:allow_always"}],
                            [{"text": "Keep planning", "callback_data": "ans:42:7:deny"}],
                            [{"text": "Other...", "callback_data": "ans:42:7:other"}]]


def test_card_back_returns_to_the_same_list_page(ctx, tg, fake_core):
    sessions = [worlds.session(i, 1, last_activity_at=worlds.iso_ago(i)) for i in range(1, 11)]
    worlds.serve(fake_core, [STUDIO], sessions)
    bot.handle_update(ctx, press("sl:a:0:1"))
    row_button = edits(tg)[-1]["reply_markup"]["inline_keyboard"][1][0]
    assert row_button == {"text": "cs-9 proj9", "callback_data": "s:9:la.0.1"}
    bot.handle_update(ctx, press(row_button["callback_data"]))
    back = edits(tg)[-1]["reply_markup"]["inline_keyboard"][-1][0]
    assert back == {"text": "Back", "callback_data": "sl:a:0:1"}
    bot.handle_update(ctx, press(back["callback_data"]))
    assert edits(tg)[-1]["text"].startswith("<b>Active</b> · all machines · 9-10 of 10")
    # a card reached from a Machine card goes back to it
    bot.handle_update(ctx, press("s:9:m1"))
    assert edits(tg)[-1]["reply_markup"]["inline_keyboard"][-1][0]["callback_data"] == "m:1"
    assert answers(tg) == [None] * 4


def test_send_card_replies_under_the_notice_and_leaves_it(ctx, tg, fake_core):
    worlds.serve(fake_core, [STUDIO], [worlds.session(42, 1, title="fix flaky tests")])
    bot.handle_update(ctx, press("sc:42", message_id=77))
    assert names(tg) == ["send_message", "answer_callback"]
    sent = tg.sent()[0]
    assert sent["reply_to"] == 77
    assert sent["text"].startswith("<b>cs-42 fix flaky tests</b>\nRunning\n")
    assert data_rows(sent["reply_markup"]) == TYPE_STOP + PLATFORM_ROWS
    assert answers(tg) == [None]
    assert ui._screens == {}  # not a command screen: the next command leaves it
    # a vanished session or a core that is down is a toast, the notice untouched
    bot.handle_update(ctx, press("sc:43", message_id=77, cb_id="cb2"))
    fake_core.stop()
    bot.handle_update(ctx, press("sc:42", message_id=77, cb_id="cb3"))
    assert names(tg)[2:] == ["answer_callback", "answer_callback"]
    assert answers(tg)[1:] == ["cs-43 not found", "Mooring's server is unreachable"]


# --- the Topic button --------------------------------------------------------------------------


@pytest.fixture
def topic_ctx(fake_core, tg):
    return BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                      panel=None, panel_url="https://panel.example", topics=True,
                      bot_username="mooring_test_bot")


@pytest.fixture
def routes(fake_core):
    served = Topics()
    worlds.serve(fake_core, [STUDIO], [worlds.session(42, 1)], extra=served.route)
    return served


def http_error(code, description):
    body = json.dumps({"ok": False, "error_code": code, "description": description}).encode()
    return urllib.error.HTTPError("https://api.telegram.org/bot/x", code, "err", None,
                                  io.BytesIO(body))


def topic_calls(tg, name):
    return [kw for call, kw in tg.calls if call == name]


def test_the_card_shows_topic_only_in_topic_mode(ctx, topic_ctx, tg, fake_core):
    worlds.serve(fake_core, [STUDIO], [worlds.session(42, 1)])
    bot.handle_update(ctx, press("s:42:h"))
    assert data_rows(edits(tg)[-1]["reply_markup"])[-2] == [
        "https://panel.example/sessions/42", "s:42:h", "ts:42:h"]
    bot.handle_update(topic_ctx, press("s:42:h"))
    assert data_rows(edits(tg)[-1]["reply_markup"])[-2] == [
        "https://panel.example/sessions/42", "s:42:h", "ts:42:h", "tt:42"]
    assert edits(tg)[-1]["reply_markup"]["inline_keyboard"][-2][-1]["text"] == "Topic"


def test_an_archived_card_has_no_topic_button(topic_ctx, tg, fake_core):
    worlds.serve(fake_core, [STUDIO], [worlds.session(
        42, 1, state="ended", archived_at=worlds.iso_ago(60))])
    bot.handle_update(topic_ctx, press("s:42:h"))
    rows = data_rows(edits(tg)[-1]["reply_markup"])
    assert all("tt:42" not in row for row in rows)


def test_topic_press_makes_the_topic_and_answers_its_link(topic_ctx, tg, routes):
    routes.names[42] = "Fix login"
    bot.handle_update(topic_ctx, press("tt:42", message_id=77))
    assert topic_calls(tg, "create_forum_topic") == [{"chat_id": OWNER, "name": "Fix login"}]
    assert routes.binds == [(OWNER, 42, 9000)]
    probe, card = tg.sent()
    assert probe["message_thread_id"] == 9000
    assert probe["text"] == "cs-42 - opened from its card"
    assert card["reply_to"] == 77 and card["text"] == "cs-42 topic"
    assert "message_thread_id" not in card
    assert data_rows(card["reply_markup"]) == [["https://t.me/mooring_test_bot/9000"]]
    assert card["reply_markup"]["inline_keyboard"][0][0]["text"] == "Open topic"
    assert answers(tg) == [None]


def test_topic_press_without_a_username_says_where_the_topic_is(topic_ctx, tg, routes):
    topic_ctx.bot_username = None
    bot.handle_update(topic_ctx, press("tt:42", message_id=77))
    card = tg.sent()[-1]
    assert card["text"] == "cs-42 topic is open in the topic list"
    assert card["reply_markup"] is None


def test_topic_press_reuses_a_bound_topic(topic_ctx, tg, routes):
    routes.bound[(OWNER, 42)] = 77
    bot.handle_update(topic_ctx, press("tt:42"))
    assert topic_calls(tg, "create_forum_topic") == []
    assert routes.binds == []
    probe, card = tg.sent()
    assert probe["message_thread_id"] == 77
    assert data_rows(card["reply_markup"]) == [["https://t.me/mooring_test_bot/77"]]


def test_topic_press_recreates_a_deleted_topic(topic_ctx, tg, routes):
    routes.bound[(OWNER, 42)] = 77
    routes.names[42] = "Fix login"
    tg.fail_next(http_error(400, "Bad Request: message thread not found"), 1)
    bot.handle_update(topic_ctx, press("tt:42"))
    assert topic_calls(tg, "create_forum_topic") == [{"chat_id": OWNER, "name": "Fix login"}]
    assert routes.drops == [(OWNER, 42, 77)]
    assert routes.bound == {(OWNER, 42): 9000}
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [77, 9000, None]
    assert data_rows(tg.sent()[-1]["reply_markup"]) == [["https://t.me/mooring_test_bot/9000"]]


def test_topic_press_from_another_topic_sends_the_probe_to_the_raw_client(
        topic_ctx, tg, routes):
    from wm_telegram.tgapi import TopicSender
    topic_ctx.tg = TopicSender(tg, 555)
    bot.handle_update(topic_ctx, press("tt:42"))
    probe, card = tg.sent()
    assert probe["message_thread_id"] == 9000
    assert card["message_thread_id"] == 555  # the card answers in the topic of the press


def test_topic_press_toasts_when_core_is_down(topic_ctx, tg, routes, fake_core):
    fake_core.stop()
    bot.handle_update(topic_ctx, press("tt:42"))
    assert answers(tg) == [ui.CORE_DOWN]
    assert tg.sent() == []


def test_topic_press_toasts_when_telegram_refuses(topic_ctx, tg, routes):
    tg.fail_topic_next(http_error(400, "Bad Request: topics are disabled"), 1)
    bot.handle_update(topic_ctx, press("tt:42"))
    assert answers(tg) == [sessions_view.TOPIC_FAILED]
    assert sessions_view.TOPIC_FAILED == "Telegram did not make the topic - try again"
    assert tg.sent() == [] and routes.binds == []


def test_topic_press_toasts_a_core_refusal(topic_ctx, tg, routes):
    routes.archived.add(42)
    bot.handle_update(topic_ctx, press("tt:42"))
    assert answers(tg) == ["Archived sessions have no topic"]
    assert tg.sent() == []


def test_topic_press_with_topic_mode_off_only_toasts(ctx, tg, routes, fake_core):
    routes.bound[(OWNER, 42)] = 77
    bot.handle_update(ctx, press("tt:42"))
    assert answers(tg) == [sessions_view.TOPICS_OFF]
    assert sessions_view.TOPICS_OFF == (
        "Topics are off - turn on topic mode for this bot in BotFather")
    assert names(tg) == ["answer_callback"]
    assert not any("/api/telegram/topics" in path for _, path, _ in fake_core.calls)


def test_open_card_from_a_deep_link_backs_to_home(ctx, tg, fake_core):
    worlds.serve(fake_core, [STUDIO], [worlds.session(42, 1)])
    bot.handle_update(ctx, command("/start s42"))
    sent = tg.sent()[0]
    assert sent["reply_to"] is None and ui._screens == {OWNER: 100}
    assert data_rows(sent["reply_markup"]) == TYPE_STOP + PLATFORM_ROWS


# --- Stop and Resume ---------------------------------------------------------------------------


def _accepting(fake_core, sessions, refuse=None, machines=None):
    """core's stop only queues a command; its resume refuses a row that is not ended, else
    starts the next generation."""
    def extra(method, path, body):
        if method != "POST":
            return None
        if refuse is not None and path in refuse:
            return 409, {"detail": refuse[path]}
        head, _, verb = path.rpartition("/")
        row = next((r for r in sessions if f"/api/sessions/{r['id']}" == head), None)
        if verb == "resume" and row is not None:
            if row["state"] != "ended":
                return 409, {"detail": "The session is still running"}
            row.update(generation=row["generation"] + 1, state="starting", ended_at=None)
        return 201, {"command_id": 1}
    worlds.serve(fake_core, machines or [STUDIO], sessions, extra=extra)


def test_stop_asks_then_stops_once(ctx, tg, fake_core):
    _accepting(fake_core, [worlds.session(42, 1, title="fix flaky tests")])
    bot.handle_update(ctx, press("sx:42:ln.0.0"))
    assert posts(fake_core) == []
    assert tg.calls == [
        ("edit_message", {"chat_id": OWNER, "message_id": 9,
                          "text": "<b>Stop cs-42 fix flaky tests?</b>\nThe Claude process on "
                                  "Mac Studio ends. Resume brings the conversation back.",
                          "reply_markup": {"inline_keyboard": [[
                              {"text": "Stop", "callback_data": "sxc:42:ln.0.0",
                               "style": "danger"},
                              {"text": "Cancel", "callback_data": "s:42:ln.0.0"}]]}}),
        ("answer_callback", {"callback_id": "cb1", "text": None}),
    ]
    tg.calls.clear()
    bot.handle_update(ctx, press("sxc:42:ln.0.0", cb_id="cb2"))
    assert posts(fake_core) == [("/api/sessions/42/stop", {})]
    assert names(tg) == ["edit_message", "answer_callback"]
    assert edits(tg)[0]["text"].startswith("<b>cs-42 fix flaky tests</b>\nRunning")
    assert edits(tg)[0]["reply_markup"]["inline_keyboard"][-1][0]["callback_data"] == "sl:n:0:0"
    assert answers(tg) == ["Stop sent"]


def test_stop_on_an_ended_session_re_renders_the_card(ctx, tg, fake_core):
    row = worlds.session(42, 1, state="ended")
    _accepting(fake_core, [row])
    bot.handle_update(ctx, press("sx:42:h"))
    assert posts(fake_core) == []
    assert edits(tg)[0]["text"].split("\n")[1] == "Ended - exited " + worlds.tg_time(
        row["ended_at"], "r", "10m ago")
    assert answers(tg) == [None]


def test_a_double_tap_on_stop_confirm_posts_once(ctx, tg, fake_core):
    _accepting(fake_core, [worlds.session(42, 1)])
    bot.handle_update(ctx, press("sxc:42:h"))
    bot.handle_update(ctx, press("sxc:42:h", cb_id="cb2"))
    assert posts(fake_core) == [("/api/sessions/42/stop", {})]
    assert names(tg) == ["edit_message", "answer_callback", "answer_callback"]
    assert answers(tg) == ["Stop sent", "Already sent"]
    # another card message is its own press
    bot.handle_update(ctx, press("sxc:42:h", message_id=10, cb_id="cb3"))
    assert len(posts(fake_core)) == 2


def test_a_stop_asked_again_on_the_same_card_posts_again(ctx, tg, fake_core):
    """core's stop only queues a command, which expires when the Mac never takes it: the
    session stays running, and asking again from the same card reaches core again."""
    _accepting(fake_core, [worlds.session(42, 1)])
    bot.handle_update(ctx, press("sx:42:h"))
    bot.handle_update(ctx, press("sxc:42:h", cb_id="cb2"))
    assert len(posts(fake_core)) == 1
    bot.handle_update(ctx, press("s:42:h", cb_id="cb3"))  # Refresh: the same message
    bot.handle_update(ctx, press("sx:42:h", cb_id="cb4"))
    bot.handle_update(ctx, press("sxc:42:h", cb_id="cb5"))
    assert posts(fake_core) == [("/api/sessions/42/stop", {})] * 2
    assert answers(tg)[-1] == "Stop sent"
    bot.handle_update(ctx, press("sxc:42:h", cb_id="cb6"))  # a double tap of that confirm
    assert len(posts(fake_core)) == 2 and answers(tg)[-1] == "Already sent"


def test_a_refused_stop_is_toasted_and_the_card_re_rendered(ctx, tg, fake_core):
    _accepting(fake_core, [worlds.session(42, 1)],
               refuse={"/api/sessions/42/stop": "The session has already ended"})
    bot.handle_update(ctx, press("sxc:42:h"))
    assert names(tg) == ["edit_message", "answer_callback"]
    assert edits(tg)[0]["text"].startswith("<b>cs-42 proj42</b>\nRunning")
    assert answers(tg) == ["The session has already ended"]
    # core did nothing, so the guard is not spent
    bot.handle_update(ctx, press("sxc:42:h", cb_id="cb2"))
    assert len(posts(fake_core)) == 2


def test_stop_with_core_down_keeps_the_confirm(ctx, tg, fake_core):
    fake_core.stop()
    bot.handle_update(ctx, press("sxc:42:h"))
    assert tg.calls == [("answer_callback", {"callback_id": "cb1",
                                             "text": "Mooring's server is unreachable - not stopped"})]
    bot.handle_update(ctx, press("sx:42:h", cb_id="cb2"))
    assert edits(tg)[0]["text"] == "Mooring's server is unreachable"
    assert data_rows(edits(tg)[0]["reply_markup"]) == [["s:42:h", "h"]]


def test_resume_now_posts_once_and_re_renders(ctx, tg, fake_core):
    """core starts the next generation on a resume, so a double tap reads a session that is
    no longer ended: the card is re-rendered and nothing is posted."""
    row = worlds.session(42, 1, state="ended", title="fix flaky tests")
    _accepting(fake_core, [row])
    bot.handle_update(ctx, press("rn:42:la.0.0"))
    assert posts(fake_core) == [("/api/sessions/42/resume", {})]
    assert names(tg) == ["edit_message", "answer_callback"]
    assert edits(tg)[0]["text"].startswith("<b>cs-42 fix flaky tests</b>\nStarting")
    assert answers(tg) == ["Resume sent"]
    bot.handle_update(ctx, press("rn:42:la.0.0", cb_id="cb2"))
    assert len(posts(fake_core)) == 1 and answers(tg)[-1] == "Already resumed"
    assert edits(tg)[-1]["text"].startswith("<b>cs-42 fix flaky tests</b>\nStarting")
    # the next generation ended too: the same card may resume it
    row.update(state="ended")
    bot.handle_update(ctx, press("rn:42:la.0.0", cb_id="cb3"))
    assert len(posts(fake_core)) == 2 and answers(tg)[-1] == "Resume sent"
    assert row["generation"] == 3


def test_resume_of_a_session_without_a_model_takes_the_machines_default(ctx, tg, fake_core):
    row = worlds.session(42, 1, state="ended", title="fix flaky tests", origin="external",
                         model=None, effort=None, permission_mode=None)
    _accepting(fake_core, [row])
    bot.handle_update(ctx, press("rn:42:la.0.0"))
    bot.handle_update(ctx, press("rn:42:la.0.0", cb_id="cb2"))  # a second press: one post
    assert posts(fake_core) == [("/api/sessions/42/resume", {
        "model": "opus", "effort": "high", "permission_mode": "auto"})]
    assert edits(tg)[0]["text"].startswith("<b>cs-42 fix flaky tests</b>\nStarting")
    assert answers(tg) == ["Resume sent", "Already resumed"]


def test_resume_of_a_session_without_a_model_on_a_machine_with_no_models(ctx, tg, fake_core):
    row = worlds.session(42, 1, state="ended", title="fix flaky tests", origin="external",
                         model=None, effort=None, permission_mode=None)
    silent = worlds.machine(1, "Mac Studio", agents=None)
    _accepting(fake_core, [row], machines=[silent])
    bot.handle_update(ctx, press("rn:42:la.0.0"))
    assert posts(fake_core) == []
    assert answers(tg) == ["Mac Studio has not reported its models - not resumed"]
    bot.handle_update(ctx, press("rn:42:la.0.0", cb_id="cb2"))  # the guard was released
    assert answers(tg)[-1] == "Mac Studio has not reported its models - not resumed"


def test_a_refused_resume_is_toasted_and_the_card_re_rendered(ctx, tg, fake_core):
    refusal = "Its worktree was removed - Duplicate it instead"
    _accepting(fake_core, [worlds.session(42, 1, state="ended")],
               refuse={"/api/sessions/42/resume": refusal})
    bot.handle_update(ctx, press("rn:42:h"))
    assert posts(fake_core) == [("/api/sessions/42/resume", {})]
    assert worlds.untag(edits(tg)[0]["text"]).split("\n")[1] == "Ended - exited 10m ago"
    assert answers(tg) == [refusal]
    # core did nothing, so the guard is not spent
    bot.handle_update(ctx, press("rn:42:h", cb_id="cb2"))
    assert len(posts(fake_core)) == 2


def test_resume_of_a_session_that_is_not_ended_posts_nothing(ctx, tg, fake_core):
    """A stale card's Resume, or one resumed from the panel meanwhile: the card is re-rendered."""
    _accepting(fake_core, [worlds.session(42, 1, state="running")])
    bot.handle_update(ctx, press("rn:42:h"))
    assert posts(fake_core) == []
    assert edits(tg)[0]["text"].split("\n")[1] == "Running"
    assert answers(tg) == ["Already resumed"]


def test_type_and_resume_prompts_are_sent_as_replies_to_the_card(ctx, tg, fake_core):
    bot.handle_update(ctx, press("tp:42", message_id=33))
    bot.handle_update(ctx, press("rp:42", message_id=33, cb_id="cb2"))
    assert fake_core.calls == []
    assert names(tg) == ["send_message", "answer_callback", "send_message", "answer_callback"]
    first, second = tg.sent()
    assert (first["text"], first["reply_to"], first["force_reply"],
            first["force_reply_placeholder"]) == (
        "cs-42 · type a message", 33, True, "Message for cs-42")
    assert (second["text"], second["reply_to"], second["force_reply"],
            second["force_reply_placeholder"]) == (
        "cs-42 · resume with a message", 33, True, "First message after resume")
    assert answers(tg) == [None, None]


def test_a_failed_prompt_send_still_answers_the_press(ctx, tg, fake_core):
    tg.fail_with = OSError("down")
    with pytest.raises(OSError):
        sessions_view.handle(ctx, press("tp:42")["callback_query"],
                             bot.nav.parse("tp:42"))
    assert names(tg) == ["send_message", "answer_callback"]


def test_a_missing_session_says_not_found(ctx, tg, fake_core):
    worlds.serve(fake_core, [STUDIO], [])
    bot.handle_update(ctx, press("s:99:la.0.2"))
    assert tg.calls == [
        ("edit_message", {"chat_id": OWNER, "message_id": 9, "text": "cs-99 not found",
                          "reply_markup": {"inline_keyboard": [[
                              {"text": "Back", "callback_data": "sl:a:0:2"},
                              {"text": "Home", "callback_data": "h"}]]}}),
        ("answer_callback", {"callback_id": "cb1", "text": None}),
    ]
    for data in ("sx:99:la.0.2", "sxc:99:la.0.2", "rn:99:la.0.2"):
        tg.calls.clear()
        bot.handle_update(ctx, press(data))
        assert edits(tg)[0]["text"] == "cs-99 not found" and answers(tg) == [None]
    assert posts(fake_core) == []
    tg.calls.clear()
    bot.handle_update(ctx, command("/start s99"))
    assert tg.sent()[0]["text"] == "cs-99 not found"
    assert data_rows(tg.sent()[0]["reply_markup"]) == [["h", "h"]]


def test_hostile_titles_and_paths_are_escaped(ctx, tg, fake_core):
    hostile = worlds.machine(1, "<i>M&M</i>")
    row = worlds.session(42, 1, state="ended", title="<b>x</b> & y", cwd="/tmp/<script>",
                         end_reason="<crash>", meta={"label": None}, last_error="<e>")
    body = worlds.detail(row)
    body["session"].update(report="<a href='x'>r</a>", report_status="<done>")
    worlds.serve(fake_core, [hostile, AIR], [row], details={42: body})
    bot.handle_update(ctx, press("sl:e:0:0"))
    bot.handle_update(ctx, press("s:42:h"))
    listing, card = edits(tg)[0]["text"], edits(tg)[1]["text"]
    assert "cs-42 &lt;b&gt;x&lt;/b&gt; &amp; y\n&lt;crash&gt; · &lt;i&gt;M&amp;M&lt;/i&gt;" in listing
    assert card.startswith("<b>cs-42 &lt;b&gt;x&lt;/b&gt; &amp; y</b>\nEnded - &lt;crash&gt;")
    assert "&lt;i&gt;M&amp;M&lt;/i&gt; · opus" in card
    assert "<code>/tmp/&lt;script&gt;</code>" in card
    assert "Last error: &lt;e&gt;" in card
    assert "<b>Last report - &lt;done&gt;</b>\n&lt;a href='x'&gt;r&lt;/a&gt;" in card
    for text in (listing, card):
        assert "<script>" not in text and "<i>" not in text and "<crash>" not in text
    # a button label is plain text, never HTML; the machine filter cell is cut to 12
    machine_cell = edits(tg)[0]["reply_markup"]["inline_keyboard"][1][1]
    assert machine_cell == {"text": "<i>M&M</i>", "callback_data": "sl:e:1:0"}


# --- archive -----------------------------------------------------------------------------------


def _archive_world(fake_core, rows, refuse=None):
    """Core's archive rules over `rows`: view=ended and view=all leave archived rows out,
    view=archived lists only them, and archive / unarchive flip `archived_at`."""
    machines = [STUDIO, AIR]

    def extra(method, path, body):
        parsed = urllib.parse.urlsplit(path)
        if method == "POST":
            _head, _, verb = parsed.path.rpartition("/")
            if refuse is not None and parsed.path in refuse:
                return 409, {"detail": refuse[parsed.path]}
            row = next(r for r in rows if parsed.path.startswith(f"/api/sessions/{r['id']}/"))
            row["archived_at"] = worlds.iso_ago(1) if verb == "archive" else None
            return 200, {"session": row}
        if parsed.path == "/api/sessions":
            query = dict(urllib.parse.parse_qsl(parsed.query))
            archived = [r for r in rows if r.get("archived_at")]
            if query.get("view") == "archived":
                return worlds._list({**query, "view": "all"}, machines, archived)
            if query.get("view") in ("ended", "all"):
                return worlds._list(query, machines, [r for r in rows if r not in archived])
        return None
    worlds.serve(fake_core, machines, rows, extra=extra)


def test_ended_card_has_archive_button(ctx, tg, fake_core):
    _archive_world(fake_core, [worlds.session(42, 1, state="ended", title="fix flaky tests")])
    bot.handle_update(ctx, press("s:42:le.0.0"))
    row_one = edits(tg)[0]["reply_markup"]["inline_keyboard"][0]
    assert [(c["text"], c["callback_data"]) for c in row_one] == [
        ("Resume", "rn:42:le.0.0"), ("Resume with message", "rp:42"),
        ("Archive", "sa:42:le.0.0")]


def test_live_card_has_no_archive(ctx, tg, fake_core):
    live = [worlds.session(40, 1, state="running"), worlds.session(41, 1, state="idle"),
            worlds.session(43, 1, state="needs_input", kind="ask")]
    _archive_world(fake_core, live)
    for row in live:
        tg.calls.clear()
        bot.handle_update(ctx, press(f"s:{row['id']}:h"))
        data = [d for r in data_rows(edits(tg)[0]["reply_markup"]) for d in r]
        assert not [d for d in data if d and d[:3] in ("sa:", "su:")]
    assert "Archived" not in edits(tg)[0]["text"]


def test_archive_posts_once_and_rerenders_with_unarchive(ctx, tg, fake_core):
    row = worlds.session(42, 1, state="ended", title="fix flaky tests")
    _archive_world(fake_core, [row])
    bot.handle_update(ctx, press("sa:42:le.0.0"))
    assert posts(fake_core) == [("/api/sessions/42/archive", {})]
    assert names(tg) == ["edit_message", "answer_callback"]
    edit = edits(tg)[0]
    assert worlds.untag(edit["text"]).splitlines()[:3] == ["<b>cs-42 fix flaky tests</b>",
                                             "Ended - exited 10m ago", "Archived"]
    assert [(c["text"], c["callback_data"]) for c in edit["reply_markup"]["inline_keyboard"][0]
            ][-1] == ("Unarchive", "su:42:le.0.0")
    assert answers(tg) == ["Archived"]
    # a double tap on the same message posts nothing more
    bot.handle_update(ctx, press("sa:42:le.0.0", cb_id="cb2"))
    assert len(posts(fake_core)) == 1 and answers(tg)[-1] == "Already sent"


def test_unarchive_rerenders_with_archive(ctx, tg, fake_core):
    row = worlds.session(42, 1, state="ended", title="fix flaky tests",
                         archived_at=worlds.iso_ago(30))
    _archive_world(fake_core, [row])
    bot.handle_update(ctx, press("su:42:lx.0.0"))
    assert posts(fake_core) == [("/api/sessions/42/unarchive", {})]
    edit = edits(tg)[0]
    assert "Archived" not in edit["text"].splitlines()
    assert edit["reply_markup"]["inline_keyboard"][0][-1] == {
        "text": "Archive", "callback_data": "sa:42:lx.0.0"}
    assert answers(tg) == ["Unarchived"]
    # the same card can be archived again after an Unarchive
    bot.handle_update(ctx, press("sa:42:lx.0.0", cb_id="cb2"))
    assert answers(tg)[-1] == "Archived" and len(posts(fake_core)) == 2


def test_archive_refused_shows_core_detail_and_may_be_retried(ctx, tg, fake_core):
    _archive_world(fake_core, [worlds.session(42, 1, state="ended")],
                   refuse={"/api/sessions/42/archive": "A running session cannot be archived"})
    bot.handle_update(ctx, press("sa:42:h"))
    assert answers(tg) == ["A running session cannot be archived"]
    bot.handle_update(ctx, press("sa:42:h", cb_id="cb2"))
    assert len(posts(fake_core)) == 2  # the guard was released: nothing was archived


def test_archived_filter_lists_view_archived(ctx, tg, fake_core):
    rows = [worlds.session(42, 1, state="ended", title="old one", archived_at=worlds.iso_ago(9)),
            worlds.session(43, 1, state="ended", title="still listed")]
    _archive_world(fake_core, rows)
    bot.handle_update(ctx, press("sl:x:0:0"))
    assert [p for m, p, _ in fake_core.calls if p.startswith("/api/sessions")] == [
        "/api/sessions?view=archived"]
    edit = edits(tg)[0]
    assert edit["text"].startswith("<b>Archived</b> · all machines · 1-1 of 1\n\ncs-42 old one\n")
    keyboard = data_rows(edit["reply_markup"])
    assert keyboard[0] == ["sl:n:0:0", "sl:r:0:0", "sl:i:0:0", "sl:a:0:0", "sl:e:0:0"]
    assert ["s:42:lx.0.0"] in keyboard and "sl:x:1:0" in keyboard[1]
    # the machine scope reaches core
    bot.handle_update(ctx, press("sl:x:1:0", cb_id="cb2"))
    assert fake_core.calls[-1][1] == "/api/sessions?view=archived&machine_id=1"


def test_ended_list_footer_has_archived(ctx, tg, fake_core):
    _archive_world(fake_core, [worlds.session(43, 1, state="ended", title="still listed")])
    bot.handle_update(ctx, press("sl:e:1:0"))
    keyboard = edits(tg)[0]["reply_markup"]["inline_keyboard"]
    assert keyboard[-2:] == [[{"text": "Archived", "callback_data": "sl:x:1:0"}], HOME_ROW]
    # only the Ended list carries it
    bot.handle_update(ctx, press("sl:a:0:0", cb_id="cb2"))
    assert "sl:x:0:0" not in [d for r in data_rows(edits(tg)[-1]["reply_markup"]) for d in r]


def test_archived_empty_text(ctx, tg, fake_core):
    _archive_world(fake_core, [worlds.session(43, 1, state="ended")])
    bot.handle_update(ctx, press("sl:x:0:0"))
    assert edits(tg)[0]["text"] == "<b>Archived</b> · all machines\n\nNo archived sessions."
    assert data_rows(edits(tg)[0]["reply_markup"])[-1] == ["h"]


def test_card_back_returns_to_archived_list(ctx, tg, fake_core):
    rows = [worlds.session(42, 1, state="ended", archived_at=worlds.iso_ago(9))]
    _archive_world(fake_core, rows)
    bot.handle_update(ctx, press("sl:x:0:0"))
    card_data = next(d for r in data_rows(edits(tg)[0]["reply_markup"]) for d in r
                     if d.startswith("s:"))
    bot.handle_update(ctx, press(card_data, cb_id="cb2"))
    back = [c for r in edits(tg)[1]["reply_markup"]["inline_keyboard"] for c in r
            if c["text"] == "Back"]
    assert back == [{"text": "Back", "callback_data": "sl:x:0:0"}]


# --- the worktree line -------------------------------------------------------------------------

WORKTREE_LINES = {
    "none": (None, None),
    "live": (worlds.worktree(), "Worktree - wm/cs-42"),
    "kept": (worlds.worktree(kept_at=worlds.iso_ago(60)), "Worktree kept"),
    "kept with changes": (worlds.worktree(kept_at=worlds.iso_ago(60), has_changes=True),
                          "Worktree kept - has changes"),
    "removed": (worlds.worktree(removed_at=worlds.iso_ago(60)), "Worktree removed"),
}


@pytest.mark.parametrize("case", list(WORKTREE_LINES))
def test_card_worktree_line(ctx, tg, fake_core, case):
    tree, line = WORKTREE_LINES[case]
    row = worlds.session(42, 1, state="ended", title="fix flaky tests", worktree=tree)
    worlds.serve(fake_core, [STUDIO], [row], details={42: worlds.detail(row)})
    bot.handle_update(ctx, press("s:42:h"))
    sent = edits(tg)[0]
    assert worlds.untag(sent["text"]) == "\n".join([
        "<b>cs-42 fix flaky tests</b>", "Ended - exited 10m ago",
        "Mac Studio · opus · high · auto",
        "<code>/Users/me/dev/proj42</code>",
        "Active 4m ago · started 2h ago · generation 1", *([line] if line else [])])
    assert data_rows(sent["reply_markup"])[0] == ["rn:42:h", "rp:42", "sa:42:h"]


def test_no_local_origin(ctx, tg, fake_core):
    """`local` is gone: such a row is not a platform one, so its card offers no Schedule."""
    row = worlds.session(42, 1, state="idle", title="fix flaky tests", origin="local")
    worlds.serve(fake_core, [STUDIO], [row], details={42: worlds.detail(row)})
    bot.handle_update(ctx, press("s:42:h"))
    labels = [c["text"] for r in edits(tg)[0]["reply_markup"]["inline_keyboard"] for c in r]
    assert "Schedule" not in labels


# --- Continue in panel and Continue on the Mac -------------------------------------------------

MAC = {"continue_on_mac": True, "gates_commands": True}


@pytest.fixture
def moves(fake_core):
    """core's two moves over `rows`: `moves(rows, ...)` serves them and returns the POST log."""
    def make(rows, refuse=None, machines=None, details=None):
        log = []
        worlds.serve(fake_core, machines or [STUDIO], rows, details=details,
                     extra=worlds.core_moves(rows, refuse=refuse, log=log))
        return log
    return make


def labels(markup):
    return [[cell["text"] for cell in row] for row in markup["inline_keyboard"]]


def external(state="idle", **extra):
    return worlds.session(42, 1, state=state, title="fix flaky tests", **{**EXTERNAL, **extra})


def test_external_idle_continue_asks_then_resumes(ctx, tg, fake_core, moves):
    row = external()
    log = moves([row])
    bot.handle_update(ctx, press("s:42:h"))
    assert labels(edits(tg)[0]["reply_markup"])[0] == ["Continue in panel"]
    assert data_rows(edits(tg)[0]["reply_markup"])[0] == ["cp:42:h"]
    tg.calls.clear()
    bot.handle_update(ctx, press("cp:42:h", cb_id="cb2"))
    assert log == []  # asking posts nothing
    assert edits(tg)[0]["text"] == ("<b>Continue cs-42 fix flaky tests in the panel?</b>\n"
                                    "Stops it in your terminal on Mac Studio, then the "
                                    "conversation goes on here.")
    assert edits(tg)[0]["reply_markup"] == {"inline_keyboard": [[
        {"text": "Continue in panel", "callback_data": "cpc:42:h", "style": "primary"},
        {"text": "Cancel", "callback_data": "s:42:h"}]]}
    assert answers(tg) == [None]
    tg.calls.clear()
    bot.handle_update(ctx, press("cpc:42:h", cb_id="cb3"))
    # no account key: the row's pin (a hand-started row has none) stays; the model is the Mac's
    assert log == [("/api/sessions/42/resume", {
        "model": "opus", "effort": "high", "permission_mode": "auto"})]
    assert edits(tg)[0]["text"].startswith("<b>cs-42 fix flaky tests</b>\nStarting")
    assert answers(tg) == ["Resume sent"]
    # a double tap, or a stale confirm, reads a session that is no longer external
    bot.handle_update(ctx, press("cpc:42:h", cb_id="cb4"))
    assert len(log) == 1 and answers(tg)[-1] == "Already resumed"


@pytest.mark.parametrize("runs_in, where", [
    ("terminal", "your terminal"), ("desktop", "Claude Code Desktop"), ("ide", "your IDE"),
    (None, "your terminal")])
def test_continue_in_panel_confirm_names_the_app_that_runs_it(ctx, tg, fake_core, moves,
                                                              runs_in, where):
    moves([external(runs_in=runs_in)])
    bot.handle_update(ctx, press("cp:42:h"))
    assert f"Stops it in {where} on Mac Studio" in edits(tg)[0]["text"]


def test_external_ended_continues_in_one_press_without_the_ask(ctx, tg, fake_core, moves):
    log = moves([external(state="ended")])
    bot.handle_update(ctx, press("rn:42:h"))
    assert log == [("/api/sessions/42/resume", {
        "model": "opus", "effort": "high", "permission_mode": "auto"})]


DIALOG_OPEN = "A dialog is open in the terminal on Mac Studio - answer it first"


@pytest.mark.parametrize("state, line, why", [
    ("running", "Running", "It is in a turn - continue once it ends"),
    ("needs_input", "Needs input - permission request", DIALOG_OPEN),
    ("idle", "Idle", DIALOG_OPEN)])
def test_external_busy_has_no_continue(ctx, tg, fake_core, moves, state, line, why):
    extra = {"markers": [{"id": 1}]} if state != "running" else {}
    log = moves([external(state=state, **extra)])
    bot.handle_update(ctx, press("s:42:h"))
    assert not any(text.startswith("Continue") for r in labels(edits(tg)[0]["reply_markup"])
                   for text in r)
    assert "Started outside the platform - read-only" in edits(tg)[0]["text"]
    # a stale card's Continue posts nothing and says why
    bot.handle_update(ctx, press("cp:42:h", cb_id="cb2"))
    bot.handle_update(ctx, press("cpc:42:h", cb_id="cb3"))
    assert log == []
    assert answers(tg)[1:] == [why] * 2
    assert edits(tg)[-1]["text"].split("\n")[1].startswith(line)


def test_external_idle_note_is_not_read_only(ctx, tg, fake_core, moves):
    moves([external()])
    bot.handle_update(ctx, press("s:42:h"))
    text = edits(tg)[0]["text"]
    assert "Started outside the platform" in text and "read-only" not in text


def test_a_refused_continue_in_panel_is_toasted_and_may_be_tried_again(ctx, tg, fake_core,
                                                                      moves):
    refusal = "A dialog is open in the terminal on Mac Studio"
    log = moves([external()], refuse={"/api/sessions/42/resume": refusal})
    bot.handle_update(ctx, press("cpc:42:h"))
    assert answers(tg) == [refusal]
    bot.handle_update(ctx, press("cpc:42:h", cb_id="cb2"))
    assert len(log) == 2  # core did nothing: the guard was released


def test_continue_in_panel_with_core_down_keeps_the_ask(ctx, tg, fake_core, moves):
    moves([external()])
    fake_core.stop()
    bot.handle_update(ctx, press("cp:42:h"))
    assert edits(tg)[0]["text"] == "Mooring's server is unreachable"
    # the confirm stays on the screen: nothing was sent
    bot.handle_update(ctx, press("cpc:42:h", cb_id="cb2"))
    assert len(edits(tg)) == 1
    assert answers(tg)[-1] == "Mooring's server is unreachable - not continued"


def test_platform_continue_on_mac_idle(ctx, tg, fake_core, moves):
    row = worlds.session(42, 1, state="idle", title="fix flaky tests", capabilities=MAC)
    log = moves([row])
    bot.handle_update(ctx, press("s:42:h"))
    assert labels(edits(tg)[0]["reply_markup"])[:2] == [["Type", "Stop"],
                                                       ["Continue on the Mac"]]
    assert data_rows(edits(tg)[0]["reply_markup"])[1] == ["mc:42:h"]
    tg.calls.clear()
    bot.handle_update(ctx, press("mc:42:h", cb_id="cb2"))
    assert log == [("/api/sessions/42/handoff", {})]
    assert answers(tg) == ["Continues on Mac Studio now"]
    assert names(tg) == ["edit_message", "answer_callback"]
    bot.handle_update(ctx, press("mc:42:h", cb_id="cb3"))  # a double tap
    assert len(log) == 1 and answers(tg)[-1] == "Already sent"


def test_codex_card_names_agent_and_continue_on_mac(ctx, tg, fake_core, moves):
    row = worlds.session(42, 1, state="idle", title="fix flaky tests", agent="codex",
                         model="gpt-5.5-codex", permission_mode="auto_edit", capabilities=MAC)
    log = moves([row])
    bot.handle_update(ctx, press("s:42:h"))
    shown = edits(tg)[0]
    assert shown["text"].split("\n")[2] == "Mac Studio · Codex · gpt-5.5-codex · high · auto_edit"
    assert labels(shown["reply_markup"])[1] == ["Continue on the Mac"]
    bot.handle_update(ctx, press("mc:42:h", cb_id="cb2"))
    assert log == [("/api/sessions/42/handoff", {})]
    # an agent that cannot reopen a conversation on the Mac gets no such button
    row = worlds.session(42, 1, state="idle", title="fix flaky tests", agent="hermes",
                         capabilities={"continue_on_mac": False, "resume": True})
    moves([row])
    tg.calls.clear()
    bot.handle_update(ctx, press("s:42:h", cb_id="cb3"))
    assert ["Continue on the Mac"] not in labels(edits(tg)[0]["reply_markup"])
    assert "Hermes" in edits(tg)[0]["text"]


def test_card_warns(ctx, tg, fake_core, moves):
    row = worlds.session(42, 1, state="idle", title="fix flaky tests", agent="hermes",
                         permission_mode="full",
                         capabilities={"gates_commands": False, "resume": True})
    moves([row])
    bot.handle_update(ctx, press("s:42:h"))
    assert "Hermes runs shell commands without asking, in every mode" in edits(tg)[0]["text"]
    # a flag left out reads as false
    moves([{**row, "capabilities": {}}])
    tg.calls.clear()
    bot.handle_update(ctx, press("s:42:h", cb_id="cb1"))
    assert "Hermes runs shell commands without asking, in every mode" in edits(tg)[0]["text"]
    # one that gates commands, or whose capabilities are not known yet, is not warned of
    for caps in ({"gates_commands": True}, None):
        moves([{**row, "capabilities": caps}])
        tg.calls.clear()
        bot.handle_update(ctx, press("s:42:h", cb_id="cb2"))
        assert "without asking" not in edits(tg)[0]["text"]


def test_a_claude_card_does_not_name_its_agent(ctx, tg, fake_core, moves):
    moves([worlds.session(42, 1, state="idle", title="fix flaky tests")])
    bot.handle_update(ctx, press("s:42:h"))
    assert "Claude" not in edits(tg)[0]["text"]


@pytest.mark.parametrize("extra", [
    {"capabilities": None}, {"capabilities": {"continue_on_mac": False}}, {"state": "starting"},
    {"state": "ended"}, {"handoff_pending": True}, {"stopping": True}])
def test_continue_on_mac_is_not_offered_without_the_capability_or_after_a_stop(
        ctx, tg, fake_core, moves, extra):
    row = worlds.session(42, 1, title="fix flaky tests", **{
        "state": "idle", "capabilities": MAC, **extra})
    moves([row])
    bot.handle_update(ctx, press("s:42:h"))
    assert not any("Continue on the Mac" in text for r in labels(edits(tg)[0]["reply_markup"])
                   for text in r)


def test_platform_continue_on_mac_in_turn_offers_interrupt(ctx, tg, fake_core, moves):
    row = worlds.session(42, 1, state="running", title="fix flaky tests", capabilities=MAC)
    log = moves([row])
    bot.handle_update(ctx, press("mc:42:ln.0.0"))
    assert log == []  # a turn: asks which way first
    assert edits(tg)[0]["text"] == ("<b>Continue cs-42 fix flaky tests on the Mac?</b>\n"
                                    "A turn is running on Mac Studio. It can end first, or be "
                                    "interrupted now.")
    assert edits(tg)[0]["reply_markup"] == {"inline_keyboard": [
        [{"text": "After this turn", "callback_data": "mca:42:ln.0.0"},
         {"text": "Interrupt now", "callback_data": "mci:42:ln.0.0", "style": "danger"}],
        [{"text": "Cancel", "callback_data": "s:42:ln.0.0"}]]}
    tg.calls.clear()
    bot.handle_update(ctx, press("mca:42:ln.0.0", cb_id="cb2"))
    assert log == [("/api/sessions/42/handoff", {})]
    assert answers(tg) == ["Continues on Mac Studio after this turn"]
    # the card now says it waits, and offers nothing more
    assert "Continues on Mac Studio once this turn ends" in edits(tg)[0]["text"]
    assert not any("Continue on the Mac" in t for r in labels(edits(tg)[0]["reply_markup"])
                   for t in r)


@pytest.fixture
def panel_ctx(fake_core, tg):
    fake = FakePanel().start()
    try:
        yield (BotContext(core=Core(fake_core.url, "t", timeout=2), tg=tg, chat_id=OWNER,
                          panel=PanelInput(fake.url, "tok", timeout=2),
                          panel_url="https://panel.example"), fake)
    finally:
        fake.stop()


def test_interrupt_now_interrupts_before_handoff(panel_ctx, tg, fake_core, moves):
    pctx, panel = panel_ctx
    row = worlds.session(42, 1, state="running", title="fix flaky tests", capabilities=MAC)
    order = []
    log = moves([row])
    inner = fake_core.router
    fake_core.router = lambda method, path, body: (
        order.append("handoff") if path.endswith("/handoff") else None,
        inner(method, path, body))[1]
    panel.router = lambda method, path, body: (order.append("interrupt"), (200, {}))[1]
    bot.handle_update(pctx, press("mci:42:h"))
    assert order == ["interrupt", "handoff"]
    assert panel.calls == [("POST", "/internal/sessions/42/interrupt", None)]
    assert log == [("/api/sessions/42/handoff", {})]
    assert answers(tg) == ["Continues on Mac Studio after this turn"]


@pytest.mark.parametrize("status, reason, toast", [
    (503, "offline", "Mac Studio is offline - not interrupted"),
    (409, "busy", "cs-42 could not be interrupted - not continued"),
    (500, "x", "cs-42 could not be interrupted - not continued"),
    (502, "core_unreachable", "Mooring's server is unreachable - not interrupted")])
def test_a_failed_interrupt_posts_no_handoff(panel_ctx, tg, fake_core, moves, status, reason,
                                             toast):
    pctx, panel = panel_ctx
    row = worlds.session(42, 1, state="running", title="fix flaky tests", capabilities=MAC)
    log = moves([row])
    panel.router = lambda method, path, body: (status, {"reason": reason})
    bot.handle_update(pctx, press("mci:42:h"))
    assert log == []
    assert answers(tg) == [toast]
    bot.handle_update(pctx, press("mci:42:h", cb_id="cb2"))  # nothing was spent: again
    assert len(panel.calls) == 2 and answers(tg)[-1] == toast


def test_interrupt_now_of_a_session_whose_turn_ended_just_hands_off(panel_ctx, tg, fake_core,
                                                                    moves):
    pctx, panel = panel_ctx
    row = worlds.session(42, 1, state="idle", title="fix flaky tests", capabilities=MAC)
    log = moves([row])
    bot.handle_update(pctx, press("mci:42:h"))
    assert panel.calls == []  # nothing to interrupt
    assert log == [("/api/sessions/42/handoff", {})]
    assert answers(tg) == ["Continues on Mac Studio now"]


def test_a_refused_handoff_is_toasted_and_may_be_tried_again(ctx, tg, fake_core, moves):
    refusal = "The session is stopping"
    row = worlds.session(42, 1, state="idle", title="fix flaky tests", capabilities=MAC)
    log = moves([row], refuse={"/api/sessions/42/handoff": refusal})
    bot.handle_update(ctx, press("mc:42:h"))
    assert answers(tg) == [refusal]
    bot.handle_update(ctx, press("mc:42:h", cb_id="cb2"))
    assert len(log) == 2


def test_handed_off_card_note(ctx, tg, fake_core, moves):
    row = worlds.session(42, 1, state="ended", title="fix flaky tests", end_reason="handed_off",
                         capabilities=MAC)
    moves([row])
    bot.handle_update(ctx, press("s:42:h"))
    text = worlds.untag(edits(tg)[0]["text"])
    assert text.split("\n")[1] == "Ended - handed_off 10m ago"
    assert "Continued on Mac Studio: <code>mooring continue 42</code>" in text.split("\n")
    assert "claude" not in text  # the command holds the session number only
    row["end_reason"] = "exited"  # an ended row that was not handed off has no such note
    bot.handle_update(ctx, press("s:42:h", cb_id="cb2"))
    assert "Continued on" not in edits(tg)[1]["text"]


def test_pending_handoff_card_note(ctx, tg, fake_core, moves):
    row = worlds.session(42, 1, state="running", title="fix flaky tests", capabilities=MAC,
                         handoff_pending=True)
    moves([row])
    bot.handle_update(ctx, press("s:42:h"))
    assert worlds.untag(edits(tg)[0]["text"]).split("\n")[-1] == (
        "Continues on Mac Studio once this turn ends")


def test_no_resume_in_platform_label(ctx, tg, fake_core):
    for case in CASES:
        tg.calls.clear()
        _card_world(fake_core, case)
        bot.handle_update(ctx, press("s:42:h"))
        for row in labels(edits(tg)[0]["reply_markup"]):
            assert not any("platform" in text for text in row), (case, row)
    assert "Resume in platform" not in Path(sessions_view.__file__).read_text()


def test_a_session_is_named_by_the_owner_then_the_agent_then_its_folder():
    row = {"id": 5, "cwd": "/Users/owner/work/app/", "meta": {}}
    assert sessions_view._name(row) == "cs-5 app"
    assert sessions_view._name({**row, "agent_title": "Agent name"}) == "cs-5 Agent name"
    assert sessions_view._name({**row, "agent_title": "Agent name", "title": "Mine"}) == "cs-5 Mine"
    assert sessions_view._name({**row, "title": "Mine", "meta": {"label": "Tag"}}) == "cs-5 Tag"
