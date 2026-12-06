"""A whole AskUserQuestion answer, step by step in one message: picks, ticks, Other..., Back,
the review, Submit through core and the panel, and a restart that loses the answer so far."""

import copy
import re
import types

import pytest
from fake_core import FakeCore
from fake_panel import FakePanel

from wm_telegram import answer_buttons, bot, question_form
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.panel_input import PanelInput

OWNER = 42
TOKEN = "telegram-token-for-tests"
SID = 7
MID = 3
CARD = 900
PRESSED = 1796035320
QUESTIONS = [{"text": "Which fruit?", "options": ["Apple", "Banana", "Cherry"], "multi": False},
             {"text": "Which pets?", "options": ["Cat", "Dog", "Fish"], "multi": True}]
DECIDE = {"request_id": "req-9", "answers": {"Which fruit?": "Banana",
                                               "Which pets?": "Cat, Fish"}}

_ANSWERS = re.compile(r"/api/sessions/(\d+)/answers$")
_REOPEN = re.compile(r"/api/sessions/(\d+)/answers/(\d+)/reopen$")
_SESSION = re.compile(r"/api/sessions/(\d+)$")
_MESSAGE = re.compile(r"/api/telegram/messages/(-?\d+)/(\d+)$")


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(answer_buttons, "time", types.SimpleNamespace(time=lambda: PRESSED))
    question_form._drafts.clear()
    question_form._prompts.clear()


class FormCore(FakeCore):
    """One session waiting on a two-question dialog; the whole answer consumed once."""

    def __init__(self):
        super().__init__()
        self.router = self.route
        self.prompts = {}
        self.posts = []
        self.reopened = []
        self.session = {"id": SID, "origin": "platform", "state": "needs_input",
                        "generation": 2, "machine_name": "Mac Studio",
                        "markers": [{"id": MID, "kind": "question", "multi": True}]}

    def route(self, method, path, body):
        if method == "GET" and _SESSION.search(path):
            open_ = self.session["state"] == "needs_input"
            answer = {"buttons": [], "reason": None}
            if open_:
                answer["questions"] = QUESTIONS
            return 200, {"session": copy.deepcopy(self.session), "events": [], "answer": answer}
        if method == "GET" and (m := _MESSAGE.search(path)):
            prompt = self.prompts.get((int(m.group(1)), int(m.group(2))))
            if prompt is None:
                return 404, {"detail": "not found"}
            return 200, {"session_id": SID, "origin": "platform", "state": "needs_input",
                         "needs_input_kind": "question", "open_markers": 1,
                         "other_prompt": {"marker_id": prompt["marker_id"]}}
        if method == "POST" and path == "/api/telegram/prompts":
            self.prompts[(body["chat_id"], body["telegram_message_id"])] = body
            return 201, {}
        if method == "POST" and _REOPEN.search(path):
            self.reopened.append(body)
            self.session["state"] = "needs_input"
            return 200, {"reopened": True}
        if method == "POST" and _ANSWERS.search(path):
            self.posts.append(body)
            if self.session["state"] != "needs_input":
                return 409, {"detail": answer_buttons.NOT_OPEN}
            self.session["state"] = "running"
            return 200, DECIDE
        return None


@pytest.fixture
def core():
    fake = FormCore().start()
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


def press(ctx, op, cb_id="cb1"):
    bot.handle_update(ctx, {"update_id": 1, "callback_query": {
        "id": cb_id, "data": f"aq:{SID}:{MID}:{op}", "from": {"id": OWNER},
        "message": {"message_id": CARD, "chat": {"id": OWNER}, "text": "Has a question"}}})


def reply(ctx, prompt_id, text):
    bot.handle_update(ctx, {"update_id": 2, "message": {
        "message_id": 11, "chat": {"id": OWNER}, "from": {"id": OWNER}, "text": text,
        "reply_to_message": {"message_id": prompt_id, "chat": {"id": OWNER}}}})


def calls(tg, name):
    return [kw for n, kw in tg.calls if n == name]


def screen(tg):
    """The last edit of the form message: its text and its button labels."""
    edit = calls(tg, "edit_message")[-1]
    rows = (edit.get("reply_markup") or {}).get("inline_keyboard") or []
    return edit["text"], [[b["text"] for b in row] for row in rows]


def toasts(tg):
    return [kw.get("text") for kw in calls(tg, "answer_callback")]


def test_answer_walks_every_question_reviews_and_submits(ctx, core, panel, tg):
    press(ctx, "go")
    text, labels = screen(tg)
    assert text.splitlines() == ["<b>Question 1 of 2</b>", "Which fruit?", "<i>Pick one</i>"]
    assert labels == [["Apple"], ["Banana"], ["Cherry"], ["Other..."]]

    press(ctx, "p0.1")
    text, labels = screen(tg)
    assert "Which pets?" in text and "<i>Tick any, then Next</i>" in text
    assert labels == [["☐ Cat"], ["☐ Dog"], ["☐ Fish"], ["‹ Back", "Other..."], ["Review ›"]]

    press(ctx, "n1")
    assert toasts(tg)[-1] == question_form.TICK_ONE
    press(ctx, "t1.0")
    press(ctx, "t1.2")
    press(ctx, "t1.1")
    press(ctx, "t1.1")
    assert screen(tg)[1][:3] == [["☑ Cat"], ["☐ Dog"], ["☑ Fish"]]
    press(ctx, "n1")
    text, labels = screen(tg)
    assert text.splitlines() == ["<b>Check your answers</b>", "1. Which fruit? → Banana",
                                 "2. Which pets? → Cat, Fish"]
    assert labels == [["Submit"], ["‹ Back", "Start over"]]
    assert core.posts == []

    press(ctx, "s")
    assert core.posts == [{"marker_id": MID, "generation": 2, "answers": [
        {"picks": [1], "other": None}, {"picks": [0, 2], "other": None}]}]
    assert panel.calls == [("POST", f"/internal/sessions/{SID}/decide", DECIDE)]
    text, labels = screen(tg)
    assert text.splitlines()[:2] == ["1. Which fruit? → Banana", "2. Which pets? → Cat, Fish"]
    assert text.splitlines()[-1] == answer_buttons.answered_line(question_form.ANSWERED)
    assert labels == []
    assert question_form._drafts == {}


def test_other_text_comes_by_reply_and_shows_on_its_step(ctx, core, panel, tg):
    press(ctx, "go")
    press(ctx, "o0")
    prompt = tg.sent()[-1]
    assert prompt["text"] == answer_buttons.TYPE_YOUR_ANSWER and prompt["reply_to"] == CARD
    prompt_id = 100
    assert core.prompts[(OWNER, prompt_id)]["marker_id"] == MID

    reply(ctx, prompt_id, "two\nlines")
    assert tg.sent()[-1]["text"] == question_form.ONE_LINE
    reply(ctx, prompt_id, "Mango")
    text, _ = screen(tg)
    assert "Which pets?" in text  # a single-select question's text answers it and moves on
    press(ctx, "t1.0")
    press(ctx, "o1")
    reply(ctx, 102, "Hamster")
    text, labels = screen(tg)
    assert "Other: “Hamster”" in text and labels[0] == ["☑ Cat"]
    press(ctx, "n1")
    assert screen(tg)[0].splitlines()[1:] == ["1. Which fruit? → “Mango”",
                                              "2. Which pets? → Cat, “Hamster”"]
    press(ctx, "s")
    assert core.posts[-1]["answers"] == [{"picks": [], "other": "Mango"},
                                         {"picks": [0], "other": "Hamster"}]
    assert [path for _, path, _ in panel.calls] == [f"/internal/sessions/{SID}/decide"]
    assert not [p for _, p, _ in core.calls if p.endswith("/typed")]


def test_back_start_over_and_a_press_from_a_step_already_left(ctx, core, tg):
    press(ctx, "go")
    press(ctx, "p0.0")
    press(ctx, "p0.2")  # the fruit step was left: the pets step is drawn again
    assert toasts(tg)[-1] == question_form.OUT_OF_DATE
    assert "Which pets?" in screen(tg)[0]
    press(ctx, "b1")
    assert "Which fruit?" in screen(tg)[0]
    press(ctx, "p0.2")
    press(ctx, "t1.1")
    press(ctx, "n1")
    press(ctx, "b2")  # from the review back to the last question, ticks kept
    assert screen(tg)[1][1] == ["☑ Dog"]
    press(ctx, "z")
    assert screen(tg)[0].startswith("<b>Question 1 of 2</b>")
    press(ctx, "s")  # Submit is not on this step
    assert toasts(tg)[-1] == question_form.OUT_OF_DATE
    assert core.posts == []


def test_a_restart_starts_again_and_a_lost_prompt_says_so(ctx, core, tg):
    press(ctx, "go")
    press(ctx, "o0")
    question_form._drafts.clear()
    question_form._prompts.clear()
    reply(ctx, 100, "Mango")
    assert tg.sent()[-1]["text"] == question_form.LOST_ANSWER
    assert core.posts == []
    press(ctx, "p0.1")
    assert toasts(tg)[-1] == question_form.STARTED_AGAIN
    assert screen(tg)[0].startswith("<b>Question 1 of 2</b>")


def test_a_dialog_no_longer_open_takes_the_buttons_off(ctx, core, tg):
    core.session["state"] = "running"
    core.session["markers"] = []
    press(ctx, "go")
    assert toasts(tg) == [answer_buttons.NOT_OPEN]
    assert calls(tg, "edit_reply_markup")[-1]["reply_markup"] is None


def test_answered_elsewhere_before_submit_closes_the_form(ctx, core, tg):
    press(ctx, "go")
    press(ctx, "p0.0")
    press(ctx, "t1.0")
    press(ctx, "n1")
    core.session["markers"] = [{"id": MID + 1, "kind": "question"}]  # a newer dialog
    press(ctx, "s")
    assert toasts(tg)[-1] == answer_buttons.NOT_OPEN
    assert core.posts == []


def test_a_send_that_did_not_land_reopens_and_keeps_the_review(ctx, core, panel, tg):
    panel.script = [(503, {"reason": "offline"})]
    press(ctx, "go")
    press(ctx, "p0.0")
    press(ctx, "t1.0")
    press(ctx, "n1")
    press(ctx, "s")
    assert core.reopened == [{"generation": 2}]
    text, labels = screen(tg)
    assert text.startswith("<b>Check your answers</b>") and "Not sent" in text
    assert labels == [["Submit"], ["‹ Back", "Start over"]]
    panel.script = [(200, {"sent": True})]
    press(ctx, "s")
    assert len(core.posts) == 2 and screen(tg)[1] == []


def test_callback_data_stays_under_64_bytes():
    draft = question_form.Draft(2**31 - 1, 2**31 - 1, QUESTIONS)
    for step in range(len(QUESTIONS) + 1):
        draft.step = step
        _, markup = question_form._screen(draft)
        for row in markup["inline_keyboard"]:
            for button in row:
                assert len(button["callback_data"].encode()) < 64
                assert question_form.parse(button["callback_data"])
