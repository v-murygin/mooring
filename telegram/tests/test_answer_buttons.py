"""Answer buttons: compare-and-set presses, the keyboard off before the decision goes, the "Other..." path
and the reopen of an answer the panel could not deliver."""

import copy
import re
import types
import urllib.error

import pytest
from fake_core import FakeCore
from fake_panel import FakePanel

from wm_telegram import answer_buttons, bot, newsession
from wm_telegram.answer_buttons import PROMPT_NOT_RECORDED, parse_answer
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.delivery import MESSAGE_LIMIT
from wm_telegram.panel_input import PanelInput

OWNER = 42
TOKEN = "telegram-token-for-tests"
SID = 7
CARD = 900
NOT_OPEN = "This question is no longer open"
CARD_TEXT = "cs-7 needs permission\nBash: ls -la"
# 2026-11-30 10:42 UTC: the press time every answered line shows
PRESSED = 1796035320


@pytest.fixture(autouse=True)
def _frozen_clock(monkeypatch):
    monkeypatch.setattr(answer_buttons, "time", types.SimpleNamespace(time=lambda: PRESSED))


def answered(label: str) -> str:
    return (f'\u2714\ufe0f {label} · '
            f'<tg-time unix="{PRESSED}" format="t">10:42 UTC</tg-time>')

BUTTON_LABELS = {"allow": "Allow", "allow_always": "Always allow", "deny": "Deny"}
PERMISSION = {
    "marker": {"id": 3, "kind": "permission", "request_id": "req-1", "tool_name": "Bash",
               "options": ["allow", "allow_always", "deny"], "multi": False},
    "buttons": [{"decision": "allow"}, {"decision": "allow_always"}, {"decision": "deny"}],
}
PLAN = {
    "marker": {"id": 3, "kind": "permission", "request_id": "req-3", "tool_name": "ExitPlanMode",
               "options": ["allow", "deny"], "multi": False},
    "buttons": [{"decision": "allow"}, {"decision": "deny"}],
}
QUESTION = {
    "marker": {"id": 3, "kind": "question", "request_id": "req-2", "tool_name": "AskUserQuestion",
               "options": [], "multi": False},
    "buttons": [],
    "questions": [{"text": "Colour?", "options": ["Red", "Blue"], "multi": False}],
}
MULTI = {
    "marker": QUESTION["marker"], "buttons": [],
    "questions": [{"text": "Colour?", "options": ["Red", "Blue"], "multi": True}],
}

_ANSWERS = re.compile(r"/api/sessions/(\d+)/answers$")
_REOPEN = re.compile(r"/api/sessions/(\d+)/answers/(\d+)/reopen$")
_SESSION = re.compile(r"/api/sessions/(\d+)$")
_MESSAGE = re.compile(r"/api/telegram/messages/(-?\d+)/(\d+)$")


class AnswerCore(FakeCore):
    """core's answer routes over one session dict: one open marker, consumed once (the WHERE
    of `answers.consume`), put back by reopen only while nothing moved since."""

    def __init__(self):
        super().__init__()
        self.router = self.route
        self.prompts = {}
        self.frozen = None      # a GET snapshot: both presses of a double tap read it
        self.reason = None
        self.refusals = {}      # "answers" / "prompts" -> (status, body) that route answers
        self.load(PERMISSION)

    def load(self, dialog, state="needs_input", generation=2):
        self.dialog = dialog
        self.session = {"id": SID, "origin": "platform", "state": state,
                        "generation": generation, "machine_name": "Mac Studio",
                        "markers": [dict(dialog["marker"])] if state == "needs_input" else []}
        self.consumed = None

    def offer(self):
        if self.reason is not None:
            return {"buttons": [], "reason": self.reason}
        if self.session["state"] != "needs_input" or len(self.session["markers"]) != 1:
            return {"buttons": [], "reason": None}
        offer = {"buttons": self.dialog["buttons"], "reason": None}
        if self.dialog.get("questions"):
            offer["questions"] = self.dialog["questions"]
        return offer

    def snapshot(self):
        return {"session": copy.deepcopy(self.session), "events": [], "answer": self.offer()}

    def answer_posts(self):
        return [body for method, path, body in self.calls
                if method == "POST" and _ANSWERS.search(path)]

    def reopen_posts(self):
        return [(path, body) for method, path, body in self.calls
                if method == "POST" and _REOPEN.search(path)]

    def route(self, method, path, body):
        if method == "GET" and _SESSION.search(path):
            return 200, self.frozen or self.snapshot()
        if method == "GET" and (m := _MESSAGE.search(path)):
            prompt = self.prompts.get((int(m.group(1)), int(m.group(2))))
            if prompt is None:
                return 404, {"detail": "not found"}
            return 200, {"session_id": prompt["session_id"], "origin": "platform",
                         "state": self.session["state"], "needs_input_kind": "question",
                         "open_markers": len(self.session["markers"]),
                         "other_prompt": {"marker_id": prompt["marker_id"]}}
        if method == "POST" and path == "/api/telegram/prompts":
            if "prompts" in self.refusals:
                return self.refusals["prompts"]
            # message ids are per chat: core keys a prompt by both
            self.prompts[(body["chat_id"], body["telegram_message_id"])] = body
            return 201, {}
        if method == "POST" and (m := _REOPEN.search(path)):
            return 200, {"reopened": self._reopen(int(m.group(2)), body["generation"])}
        if method == "POST" and _ANSWERS.search(path):
            return self.refusals.get("answers") or self._consume(body)
        return None

    def _consume(self, body):
        s = self.session
        if (s["state"] != "needs_input" or s["generation"] != body["generation"]
                or [m["id"] for m in s["markers"]] != [body["marker_id"]]):
            return 409, {"detail": NOT_OPEN}
        marker = s["markers"][0]
        if "decision" in body:
            if body["decision"] not in marker["options"]:
                return 400, {"detail": "That decision is not offered"}
            answer = {"request_id": marker["request_id"], "decision": body["decision"]}
        else:
            questions = self.dialog["questions"]
            given = {q["text"]: ", ".join(q["options"][i] for i in a["picks"])
                     + (a["other"] or "")
                     for q, a in zip(questions, body["answers"], strict=True)}
            answer = {"request_id": marker["request_id"], "answers": given}
        self.consumed = (marker, body["generation"])
        s["markers"], s["state"] = [], "running"
        return 200, answer

    def _reopen(self, marker_id, generation):
        if (self.consumed is None or self.consumed[0]["id"] != marker_id
                or self.consumed[1] != generation or self.session["markers"]):
            return False
        self.session["markers"], self.session["state"] = [self.consumed[0]], "needs_input"
        self.consumed = None
        return True


@pytest.fixture
def core():
    fake = AnswerCore().start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def panel():
    fake = FakePanel().start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def ctx(core, panel, tg):
    return BotContext(core=Core(core.url, TOKEN, timeout=2), tg=tg, chat_id=OWNER,
                      panel=PanelInput(panel.url, TOKEN, timeout=2),
                      panel_url="https://panel.example")


@pytest.fixture
def timeline(panel, tg):
    """The Telegram calls made before each panel call, so order is asserted across fakes."""
    seen = []

    def record(method, path, body):
        seen.append(list(tg.calls))

    panel.router = record
    return seen


def keyboard(dialog, marker_id=3):
    if dialog.get("questions"):
        found = [(str(n), label) for n, label in enumerate(dialog["questions"][0]["options"])]
    else:
        found = [(b["decision"], BUTTON_LABELS[b["decision"]]) for b in dialog["buttons"]]
    rows = [[{"text": label, "callback_data": f"ans:{SID}:{marker_id}:{token}"}]
            for token, label in found]
    return {"inline_keyboard": rows + [[{"text": "Open", "url": f"https://panel.example/s/{SID}"}]]}


def press(ctx, dialog, choice, marker_id=3, cb_id="cb1"):
    bot.handle_update(ctx, {"update_id": 1, "callback_query": {
        "id": cb_id, "data": f"ans:{SID}:{marker_id}:{choice}", "from": {"id": OWNER},
        "message": {"message_id": CARD, "chat": {"id": OWNER}, "text": CARD_TEXT,
                    "reply_markup": keyboard(dialog, marker_id)}}})


def reply(ctx, text, message_id=11, prompt_id=100):
    bot.handle_update(ctx, {"update_id": 2, "message": {
        "message_id": message_id, "chat": {"id": OWNER}, "from": {"id": OWNER}, "text": text,
        "reply_to_message": {"message_id": prompt_id, "chat": {"id": OWNER}}}})


def calls(tg, name):
    return [kw for n, kw in tg.calls if n == name]


def card_texts(tg):
    return [kw["text"] for kw in calls(tg, "edit_message")]


def final_markup(tg):
    return calls(tg, "edit_reply_markup")[-1]["reply_markup"]


def panel_bodies(panel):
    return [body for _, _, body in panel.calls]


def test_allow_posts_decision_and_decides(ctx, core, panel, tg, timeline):
    for button in PERMISSION["buttons"]:
        core.load(PERMISSION)
        tg.calls.clear()
        panel.calls.clear()
        timeline.clear()
        press(ctx, PERMISSION, button["decision"])
        assert panel.calls == [("POST", f"/internal/sessions/{SID}/decide",
                                {"request_id": "req-1", "decision": button["decision"]})]
        # the keyboard is off before the decision goes, and the card is edited only after it
        before = timeline[0]
        assert before[-1] == ("edit_reply_markup", {"chat_id": OWNER, "message_id": CARD,
                                                    "reply_markup": None})
        # the callback is answered before the panel call, which can block for seconds
        assert ("answer_callback", {"callback_id": "cb1", "text": None}) in before
        assert not any(name == "edit_message" for name, _ in before)
        assert card_texts(tg) == [f"{CARD_TEXT}\n\n{answered(BUTTON_LABELS[button['decision']])}"]
        assert [kw["reply_markup"] for kw in calls(tg, "edit_reply_markup")] == [None]
        assert [kw["callback_id"] for kw in calls(tg, "answer_callback")] == ["cb1"]
        assert core.reopen_posts() == []
        assert core.answer_posts()[-1] == {"marker_id": 3, "generation": 2,
                                           "decision": button["decision"]}
        assert panel.headers[0]["Authorization"] == f"Bearer {TOKEN}"


def test_plan_approval_labels(ctx, core, panel, tg):
    """ExitPlanMode is answered with Approve plan and Keep planning: the answered line says
    them, whatever the notice's own buttons said."""
    for decision, label in (("allow", "Approve plan"), ("deny", "Keep planning")):
        core.load(PLAN)
        tg.calls.clear()
        press(ctx, PLAN, decision)  # the message still carries core's "Allow" / "Deny"
        assert card_texts(tg) == [f"{CARD_TEXT}\n\n{answered(label)}"]
        assert core.answer_posts()[-1]["decision"] == decision
    core.load(PERMISSION)  # another tool keeps the pressed button's own label
    tg.calls.clear()
    press(ctx, PERMISSION, "allow")
    assert card_texts(tg) == [f"{CARD_TEXT}\n\n{answered('Allow')}"]


def test_a_single_question_option_is_one_tap(ctx, core, panel, tg):
    core.load(QUESTION)
    press(ctx, QUESTION, "1")
    assert core.answer_posts() == [{"marker_id": 3, "generation": 2,
                                    "answers": [{"picks": [1], "other": None}]}]
    assert panel.calls == [("POST", f"/internal/sessions/{SID}/decide",
                            {"request_id": "req-2", "answers": {"Colour?": "Blue"}})]
    assert card_texts(tg) == [f"{CARD_TEXT}\n\n{answered('Blue')}"]


@pytest.mark.parametrize("dialog, choice", [
    (MULTI, "0"), (QUESTION, "2"), (QUESTION, "other"), (PERMISSION, "0"),
    (PERMISSION, "everything"),
])
def test_a_choice_the_open_dialog_does_not_offer_is_no_longer_open(ctx, core, panel, tg,
                                                                   dialog, choice):
    core.load(dialog)
    press(ctx, dialog, choice)
    assert calls(tg, "answer_callback") == [{"callback_id": "cb1", "text": NOT_OPEN}]
    assert core.answer_posts() == [] and panel.calls == [] and core.session["markers"]


def test_a_core_refusal_of_a_decision_is_said_and_the_keyboard_stays(ctx, core, panel, tg):
    core.refusals["answers"] = (400, {"detail": "That decision is not offered"})
    press(ctx, PERMISSION, "allow")
    assert calls(tg, "answer_callback") == [{"callback_id": "cb1",
                                             "text": "Not sent: That decision is not offered"}]
    assert calls(tg, "edit_reply_markup") == [] and panel.calls == []
    assert core.reopen_posts() == []


def test_a_reason_on_the_offer_is_said_and_nothing_is_consumed(ctx, core, panel, tg):
    core.reason = "Answer in the panel"
    press(ctx, PERMISSION, "allow")
    assert calls(tg, "answer_callback") == [{"callback_id": "cb1",
                                             "text": "Answer in the panel"}]
    assert final_markup(tg) is None
    assert core.answer_posts() == [] and panel.calls == [] and core.session["markers"]


@pytest.mark.parametrize("case", ["marker_gone", "moved_on", "ended"])
def test_a_stale_press_answers_no_longer_open(ctx, core, panel, tg, case):
    if case == "marker_gone":  # a newer dialog in the same generation
        core.session["markers"] = [{**PERMISSION["marker"], "id": 4}]
    elif case == "moved_on":
        core.load(PERMISSION, state="running")
    else:
        core.load(PERMISSION, state="ended")
    press(ctx, PERMISSION, "allow")
    assert calls(tg, "answer_callback") == [{"callback_id": "cb1", "text": NOT_OPEN}]
    assert final_markup(tg) is None
    assert panel.calls == [] and card_texts(tg) == []
    if case == "marker_gone":
        assert core.session["markers"][0]["id"] == 4  # the newer dialog is untouched


def test_stale_reopens(ctx, core, panel, tg):
    """The agent no longer holds the request: the marker is put back, and the owner is told."""
    panel.script = [(409, {"reason": "stale"})]
    press(ctx, PERMISSION, "allow")
    assert card_texts(tg) == [f"{CARD_TEXT}\n\nNot sent: that request is no longer open"]
    assert core.reopen_posts() == [(f"/api/sessions/{SID}/answers/3/reopen",
                                    {"generation": 2})]
    assert core.session["state"] == "needs_input"
    assert [kw["reply_markup"] for kw in calls(tg, "edit_reply_markup")] == [None]


def test_a_busy_agent_reopens_and_keeps_the_buttons(ctx, core, panel, tg):
    panel.script = [(409, {"reason": "busy"})]
    press(ctx, PERMISSION, "allow")
    assert card_texts(tg) == [f"{CARD_TEXT}\n\nNot sent: cs-{SID} is busy"]
    assert len(core.reopen_posts()) == 1
    assert [kw["reply_markup"] for kw in calls(tg, "edit_reply_markup")] == [
        None, keyboard(PERMISSION)]


def test_a_rejected_answer_reopens_says_so_and_is_sent_once(ctx, core, panel, tg):
    panel.script = [(400, {"reason": "bad_decision"})]
    press(ctx, PERMISSION, "allow")
    note = f"Not sent: cs-{SID} did not accept that"
    assert card_texts(tg) == [f"{CARD_TEXT}\n\n{note}"]
    assert "offline" not in card_texts(tg)[0]
    assert len(panel.calls) == 1                      # no retry of its own
    assert len(core.reopen_posts()) == 1
    assert [kw["reply_markup"] for kw in calls(tg, "edit_reply_markup")] == [
        None, keyboard(PERMISSION)]


def test_an_external_session_is_not_answered_from_the_bot(ctx, core, panel, tg):
    panel.script = [(404, {"reason": "not_platform"})]
    press(ctx, PERMISSION, "allow")
    assert card_texts(tg) == [
        f"{CARD_TEXT}\n\nNot sent: this session was started outside the platform - read-only"]
    assert len(core.reopen_posts()) == 1
    assert [kw["reply_markup"] for kw in calls(tg, "edit_reply_markup")] == [None]


def test_a_press_the_panel_could_not_look_up_in_core_says_core_and_keeps_the_buttons(
        ctx, core, panel, tg):
    panel.script = [(502, {"reason": "core_unreachable"})]
    press(ctx, PERMISSION, "allow")
    assert card_texts(tg) == [f"{CARD_TEXT}\n\nNot sent: Mooring's server is unreachable"]
    assert len(core.reopen_posts()) == 1
    assert final_markup(tg) == keyboard(PERMISSION)


def test_a_press_while_the_mac_is_offline_reopens_the_question(ctx, core, panel, tg):
    panel.script = [(503, {"reason": "offline"})]
    press(ctx, PERMISSION, "allow_always")
    assert card_texts(tg) == [f"{CARD_TEXT}\n\nNot sent: Mac Studio is offline"]
    assert len(core.reopen_posts()) == 1
    after = ctx.core.call("GET", f"/api/sessions/{SID}")
    assert after["session"]["state"] == "needs_input"
    assert [m["id"] for m in after["session"]["markers"]] == [3]
    assert after["answer"]["buttons"] == PERMISSION["buttons"]
    assert final_markup(tg) == keyboard(PERMISSION)

    panel.script = [(200, {"sent": True})]  # the owner presses again once the Mac is back
    press(ctx, PERMISSION, "allow_always", cb_id="cb2")
    assert card_texts(tg)[-1] == f"{CARD_TEXT}\n\n{answered('Always allow')}"


def test_a_double_tap_decides_once(ctx, core, panel, tg):
    core.frozen = core.snapshot()  # both presses read the session before either consumes
    press(ctx, PERMISSION, "allow", cb_id="cb1")
    press(ctx, PERMISSION, "allow", cb_id="cb2")
    assert len(core.answer_posts()) == 2
    assert len(panel.calls) == 1
    assert calls(tg, "answer_callback")[-1] == {"callback_id": "cb2", "text": NOT_OPEN}
    assert card_texts(tg) == [f"{CARD_TEXT}\n\n{answered('Allow')}"]


def test_two_open_markers_answer_in_the_panel(ctx, core, panel, tg):
    core.session["markers"].append({**PERMISSION["marker"], "id": 4})
    core.reason = "Answer in the panel"
    press(ctx, PERMISSION, "allow")
    assert calls(tg, "answer_callback") == [{"callback_id": "cb1",
                                             "text": "Answer in the panel"}]
    assert final_markup(tg) is None
    assert core.answer_posts() == [] and panel.calls == []


def test_a_press_on_a_rich_session_card_edits_the_card_again_rich_with_the_result(
        ctx, core, panel, tg):
    tg.rich_messages = True
    bot.handle_update(ctx, {"update_id": 1, "callback_query": {
        "id": "cb1", "data": f"ans:{SID}:3:allow", "from": {"id": OWNER},
        "message": {"message_id": CARD, "chat": {"id": OWNER}, "rich_message": {"blocks": []},
                    "reply_markup": keyboard(PERMISSION)}}})
    assert panel_bodies(panel) == [{"request_id": "req-1", "decision": "allow"}]
    assert card_texts(tg) == []
    edit = calls(tg, "edit_rich_message")
    assert len(edit) == 1 and edit[0]["message_id"] == CARD
    assert edit[0]["html"].startswith(f"<p><b>cs-{SID} ")
    assert edit[0]["html"].endswith(f"<p>{answered('Allow')}</p>")
    assert edit[0]["reply_markup"] is None


def test_other_on_a_permission_denies_and_sends_the_reply_as_the_next_prompt(
        ctx, core, panel, tg):
    press(ctx, PERMISSION, "other")
    prompt = tg.sent()[-1]
    assert prompt["text"] == "Type your answer"
    assert prompt["force_reply"] is True and prompt["reply_to"] == CARD
    prompt_id = 100  # FakeTelegram's first message id
    assert core.prompts == {(OWNER, prompt_id): {
        "chat_id": OWNER, "telegram_message_id": prompt_id, "session_id": SID, "marker_id": 3}}
    assert core.answer_posts() == [] and core.session["markers"] and panel.calls == []
    assert calls(tg, "answer_callback")[-1]["callback_id"] == "cb1"

    reply(ctx, "Use rg instead")
    assert core.answer_posts() == [{"marker_id": 3, "generation": 2, "decision": "deny"}]
    assert panel.calls == [
        ("POST", f"/internal/sessions/{SID}/decide",
         {"request_id": "req-1", "decision": "deny"}),
        ("POST", f"/internal/sessions/{SID}/prompt", {"text": "Use rg instead"})]
    assert tg.sent()[-1]["text"] == f"Sent to cs-{SID}"
    assert tg.sent()[-1]["reply_to"] == 11


def test_a_reply_to_other_is_not_a_draft(ctx, core, panel, tg, monkeypatch):
    drafts = []
    monkeypatch.setattr(newsession, "handle_draft", lambda ctx, message: drafts.append(message))
    press(ctx, PERMISSION, "other")
    reply(ctx, "something of my own", message_id=12)
    assert drafts == []
    assert [body.get("text") for body in panel_bodies(panel)] == [None, "something of my own"]


def test_a_failed_denial_reopens_and_sends_no_prompt(ctx, core, panel, tg):
    press(ctx, PERMISSION, "other")
    panel.script = [(503, {"reason": "offline"})]
    reply(ctx, "mine", message_id=13)
    assert panel_bodies(panel) == [{"request_id": "req-1", "decision": "deny"}]
    assert len(core.reopen_posts()) == 1 and core.session["markers"]
    assert tg.sent()[-1]["text"] == "Mac Studio is offline - not sent"


def test_a_prompt_after_the_denial_names_the_agent_that_stopped(ctx, core, panel, tg):
    core.session["agent"] = "codex"
    press(ctx, PERMISSION, "other")
    panel.script = [(200, {"sent": True}), (409, {"reason": "stale"})]
    reply(ctx, "mine", message_id=17)
    assert tg.sent()[-1]["text"] == (
        f"Denied. cs-{SID} did not get that - Codex stopped - not sent")


def test_a_busy_prompt_after_the_denial_says_the_denial_landed(ctx, core, panel, tg):
    press(ctx, PERMISSION, "other")
    panel.script = [(200, {"sent": True}), (409, {"reason": "busy"})]
    reply(ctx, "mine", message_id=17)
    assert panel_bodies(panel) == [
        {"request_id": "req-1", "decision": "deny"}, {"text": "mine"}]
    assert tg.sent()[-1]["text"] == f"Denied. cs-{SID} is busy - not sent"
    assert core.reopen_posts() == []


def test_a_reply_to_a_consumed_other_prompt_is_no_longer_open(ctx, core, panel, tg):
    press(ctx, PERMISSION, "other")
    press(ctx, PERMISSION, "allow", cb_id="cb2")  # answered by a button meanwhile
    panel.calls.clear()
    reply(ctx, "late", message_id=14)
    assert panel.calls == []
    assert tg.sent()[-1]["text"] == NOT_OPEN


def test_a_core_reason_on_the_other_reply_is_said(ctx, core, panel, tg):
    press(ctx, PERMISSION, "other")
    core.refusals["answers"] = (400, {"detail": "That decision is not offered"})
    reply(ctx, "mine", message_id=15)
    assert tg.sent()[-1]["text"] == "Not sent: That decision is not offered"
    assert panel.calls == [] and core.session["markers"]


def test_an_unrecorded_other_prompt_is_never_a_draft(ctx, core, panel, tg, monkeypatch):
    drafts = []
    monkeypatch.setattr(newsession, "handle_draft", lambda ctx, message: drafts.append(message))
    core.refusals["prompts"] = (503, {"ok": False, "db": "down"})
    press(ctx, PERMISSION, "other")
    assert calls(tg, "answer_callback")[-1]["text"] == "Mooring's server is unreachable - not sent"
    assert calls(tg, "edit_message") == [{
        "chat_id": OWNER, "message_id": 100, "text": PROMPT_NOT_RECORDED,
        "reply_markup": None}]
    for text in ("Type your answer", PROMPT_NOT_RECORDED):  # before and after the edit lands
        bot.handle_update(ctx, {"update_id": 2, "message": {
            "message_id": 16, "chat": {"id": OWNER}, "from": {"id": OWNER}, "text": "mine",
            "reply_to_message": {"message_id": 100, "chat": {"id": OWNER}, "text": text}}})
        assert tg.sent()[-1]["text"] == PROMPT_NOT_RECORDED
    assert drafts == [] and panel.calls == []


@pytest.mark.parametrize("data", [
    "ans:", "ans:7", "ans:7:3", "ans:7:3:", "ans:x:3:allow", "ans:7:y:allow",
    "ans:-7:3:allow", "ans:7:3:al low", "ans:7:3:allow:extra", "ans:7:3:<b>",
])
def test_garbage_callback_data_is_answered_and_ignored(ctx, core, panel, tg, data):
    with pytest.raises(ValueError):
        parse_answer(data)
    bot.handle_update(ctx, {"update_id": 1, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": OWNER},
        "message": {"message_id": CARD, "chat": {"id": OWNER}, "text": CARD_TEXT}}})
    assert [name for name, _ in tg.calls] == ["answer_callback"]
    assert core.calls == [] and panel.calls == []


def test_parse_answer_reads_session_marker_and_the_opaque_choice():
    assert parse_answer("ans:7:3:allow") == (7, 3, "allow")
    assert parse_answer("ans:12:40:allow_always") == (12, 40, "allow_always")
    assert parse_answer("ans:1:1:0") == (1, 1, "0")


def test_core_down_on_a_press_is_said_and_nothing_is_sent(ctx, core, panel, tg):
    core.stop()
    press(ctx, PERMISSION, "allow")
    assert calls(tg, "answer_callback") == [{"callback_id": "cb1",
                                             "text": "Mooring's server is unreachable - not sent"}]
    assert panel.calls == [] and calls(tg, "edit_reply_markup") == []


def test_the_card_text_is_escaped_for_html(ctx, core, panel, tg):
    bot.handle_update(ctx, {"update_id": 1, "callback_query": {
        "id": "cb1", "data": f"ans:{SID}:3:allow", "from": {"id": OWNER},
        "message": {"message_id": CARD, "chat": {"id": OWNER}, "text": "cat <a> & b",
                    "reply_markup": keyboard(PERMISSION)}}})
    assert card_texts(tg) == [f"cat &lt;a&gt; &amp; b\n\n{answered('Allow')}"]


@pytest.mark.parametrize("first", ["replies", "answer_buttons", "bot"])
def test_replies_and_answer_buttons_import_in_either_order(first):
    # The two modules import each other; a name imported from a half-loaded one fails.
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    done = subprocess.run([sys.executable, "-c", f"import wm_telegram.{first}"], cwd=root,
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def failing(tg, names, exc):
    """Make each Telegram method in `names` record its call, then raise `exc`."""
    for name in names:
        real = getattr(tg, name)

        def broken(*args, _real=real, **kwargs):
            _real(*args, **kwargs)
            raise exc

        broken.__name__ = name
        setattr(tg, name, broken)


TG_FAILURES = [
    urllib.error.HTTPError("https://api.telegram.org", 429, "Too Many Requests", None, None),
    urllib.error.HTTPError("https://api.telegram.org", 502, "Bad Gateway", None, None),
    urllib.error.URLError(ConnectionResetError(54, "Connection reset by peer")),
    ConnectionResetError(54, "Connection reset by peer"),
]


@pytest.mark.parametrize("exc", TG_FAILURES, ids=["429", "5xx", "urlerror", "reset"])
def test_a_failed_keyboard_removal_still_decides_once(ctx, core, panel, tg, exc):
    failing(tg, ["edit_reply_markup"], exc)
    press(ctx, PERMISSION, "allow")
    assert panel_bodies(panel) == [{"request_id": "req-1", "decision": "allow"}]
    assert card_texts(tg) == [f"{CARD_TEXT}\n\n{answered('Allow')}"]
    assert core.reopen_posts() == [] and core.session["state"] == "running"

    press(ctx, PERMISSION, "allow", cb_id="cb2")  # the keyboard stayed: a second press
    assert len(panel.calls) == 1
    assert calls(tg, "answer_callback")[-1] == {"callback_id": "cb2", "text": NOT_OPEN}


@pytest.mark.parametrize("exc", TG_FAILURES, ids=["429", "5xx", "urlerror", "reset"])
def test_every_telegram_call_failing_after_a_consume_still_decides_or_reopens(
        ctx, core, panel, tg, exc):
    failing(tg, ["answer_callback", "edit_reply_markup", "edit_message"], exc)
    press(ctx, PERMISSION, "allow")
    assert panel_bodies(panel) == [{"request_id": "req-1", "decision": "allow"}]

    core.load(PERMISSION)
    panel.calls.clear()
    panel.script = [(409, {"reason": "busy"})]
    press(ctx, PERMISSION, "deny", cb_id="cb2")
    assert panel_bodies(panel) == [{"request_id": "req-1", "decision": "deny"}]
    assert len(core.reopen_posts()) == 1 and core.session["state"] == "needs_input"
    # the keyboard restore was still tried after the failed edit
    assert [kw["reply_markup"] for kw in calls(tg, "edit_reply_markup")][-1] == keyboard(
        PERMISSION)


def test_a_core_5xx_on_a_press_keeps_the_keyboard_and_sends_nothing(ctx, core, panel, tg):
    core.refusals["answers"] = (503, {"ok": False, "db": "down"})
    press(ctx, PERMISSION, "allow")
    assert calls(tg, "answer_callback") == [{"callback_id": "cb1",
                                             "text": "Mooring's server is unreachable - not sent"}]
    assert calls(tg, "edit_reply_markup") == [] and panel.calls == []
    assert len(core.reopen_posts()) == 1  # the answer is unknown: the marker is put back


def test_a_card_near_the_cap_is_cut_so_the_edit_fits(ctx, core, panel, tg):
    long_text = "x" * 3990 + "&" * 90
    bot.handle_update(ctx, {"update_id": 1, "callback_query": {
        "id": "cb1", "data": f"ans:{SID}:3:allow_always", "from": {"id": OWNER},
        "message": {"message_id": CARD, "chat": {"id": OWNER}, "text": long_text,
                    "reply_markup": keyboard(PERMISSION)}}})
    text = card_texts(tg)[-1]
    assert len(text) <= MESSAGE_LIMIT
    assert text.endswith(f" ... (cut)\n\n{answered('Always allow')}")
    assert text.startswith("x" * 3990 + "&amp;")
    assert text.removesuffix(f" ... (cut)\n\n{answered('Always allow')}").endswith("&amp;")


def test_the_answered_line_is_the_choice_escaped_and_the_press_time():
    assert answer_buttons.answered_line("Yes & <go>") == (
        '✔️ Yes &amp; &lt;go&gt; · '
        f'<tg-time unix="{PRESSED}" format="t">10:42 UTC</tg-time>')
