"""One pacer per bot: a 429 seen by the poll loop's handlers holds the delivery loop and the
reverse. Telegram is a fake behind `urllib.request.urlopen`, so the real `TelegramApi` runs and
nothing reaches api.telegram.org; core is the loopback double."""

import io
import json
import urllib.error
import urllib.request

import pytest
from fake_core import Topics

from wm_telegram import delivery, tgapi, ui
from wm_telegram.bot import BotContext
from wm_telegram.core import Core
from wm_telegram.holder import BotHolder

CHAT_ID = 449918
TOKEN = "7000001:" + "A" * 35
OTHER_TOKEN = "7000002:" + "B" * 35


class FakeTelegram:
    """`urlopen` for the Bot API: records each method called and the toast of each press answer,
    and answers `{"message_id": 1}`, or raises the next error queued for that method with
    `fail(method, err)`."""

    def __init__(self):
        self.methods = []
        self.toasts = []
        self._failures = {}

    def fail(self, method, err):
        self._failures.setdefault(method, []).append(err)

    def urlopen(self, req, timeout=None):
        method = req.full_url.rsplit("/", 1)[1]
        self.methods.append(method)
        if method == "answerCallbackQuery":
            self.toasts.append(json.loads(req.data).get("text"))
        queued = self._failures.get(method)
        if queued:
            raise queued.pop(0)
        return io.BytesIO(json.dumps({"ok": True, "result": {"message_id": 1}}).encode())


def too_many(seconds):
    body = {"ok": False, "error_code": 429, "description": "Too Many Requests",
            "parameters": {"retry_after": seconds}}
    return urllib.error.HTTPError("u", 429, "x", None, io.BytesIO(json.dumps(body).encode()))


@pytest.fixture
def telegram(monkeypatch):
    """The fake answers every Bot API URL; any other URL (core's loopback double) goes to the
    real urlopen."""
    fake, real = FakeTelegram(), urllib.request.urlopen

    def urlopen(req, timeout=None):
        if req.full_url.startswith(tgapi.API_BASE):
            return fake.urlopen(req, timeout)
        return real(req, timeout=timeout)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return fake


@pytest.fixture
def now():
    return [1000.0]


@pytest.fixture
def holder(now):
    held = BotHolder(make_client=lambda token: tgapi.TelegramApi(token, clock=lambda: now[0]))
    held.swap(TOKEN, 7000001, 1)
    return held


def press(holder, telegram):
    """One press handled the way the poll loop's handlers do: `ui.show` through the holder's
    bot. Answers the toast the press was answered with."""
    ctx = BotContext(core=None, tg=holder.client(), chat_id=CHAT_ID, panel=None,
                     panel_url="https://panel.example/")
    ui.show(ctx, {"id": "cb", "message": {"message_id": 9, "chat": {"id": CHAT_ID}}}, "screen")
    return telegram.toasts[-1]


def deliver(fake_core, holder, now, rows, passes, advance, fallback=None):
    """Run the delivery loop for `passes` sleeps over `rows`; the sleeps. With `advance` each
    sleep moves the clock on; core's other paths go to `fallback` when one is given."""
    pending = list(rows)

    def router(method, path, body):
        if (method, path) == ("POST", "/api/outbox/claim"):
            return 200, {"notification": pending.pop(0) if pending else None}
        return fallback(method, path, body) if fallback is not None else None

    fake_core.router = router
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if advance:
            now[0] += seconds

    delivery.delivery_loop(Core(fake_core.url, "tok"), holder, lambda: len(sleeps) >= passes,
                           sleep_fn=sleep, log=lambda _m: None, clock=lambda: now[0])
    return sleeps


def row(nid=7):
    return {"id": nid, "chat_id": CHAT_ID, "title": "T", "text": "x", "facts": [], "buttons": [],
            "callbacks": [], "silent": False, "quote": None, "thread_step": None,
            "thread_message_id": None}


def test_a_429_in_the_poll_path_holds_the_next_delivery(telegram, holder, now, fake_core):
    telegram.fail("editMessageText", too_many(7))
    assert press(holder, telegram) == "Telegram is busy - try again in 7s"
    assert telegram.methods == ["editMessageText", "answerCallbackQuery"]

    # the delivery sends nothing while held, gives the row back uncounted and waits the hold
    sleeps = deliver(fake_core, holder, now, [row(7), row(7)], passes=2, advance=True)
    assert sleeps == [7, delivery.SEND_GAP_SECONDS]
    assert ("POST", "/api/outbox/7/release", {"chat_id": CHAT_ID}) in fake_core.calls
    assert not any(p.endswith("/refused") for _, p, _ in fake_core.calls)
    # once the hold ran out the row went, rich
    assert telegram.methods[2:] == ["sendRichMessage"]


def test_a_429_in_the_delivery_holds_the_next_press(telegram, holder, now, fake_core):
    telegram.fail("sendRichMessage", too_many(9))
    assert deliver(fake_core, holder, now, [row(7)], passes=1, advance=False) == [9]
    assert telegram.methods == ["sendRichMessage"]  # a 429 is no refusal: no plain retry

    now[0] += 3
    # the edit never reaches Telegram; the press is still answered, with the time left
    assert press(holder, telegram) == "Telegram is busy - try again in 6s"
    assert telegram.methods[1:] == ["answerCallbackQuery"]

    now[0] += 6
    assert press(holder, telegram) is None
    assert telegram.methods[2:] == ["editMessageText", "answerCallbackQuery"]


def test_a_rate_limited_topic_holds_the_main_chat_send_too(telegram, holder, now, fake_core):
    holder.set_profile(True, "mooring_test_bot")
    telegram.fail("createForumTopic", too_many(17))
    notice = {**row(7), "session_id": 5, "topic": {"message_thread_id": None, "name": "Fix"}}
    sleeps = deliver(fake_core, holder, now, [notice], passes=1, advance=False,
                     fallback=Topics().route)
    # the main-chat send is held as well: the row waits out the hold, uncounted
    assert telegram.methods == ["createForumTopic"]
    assert sleeps == [17]
    assert ("POST", "/api/outbox/7/release", {"chat_id": CHAT_ID}) in fake_core.calls


@pytest.mark.parametrize("call", [
    lambda tg: tg.send_message(CHAT_ID, "x"),
    lambda tg: tg.edit_message(CHAT_ID, 9, "x"),
    lambda tg: tg.edit_reply_markup(CHAT_ID, 9),
    lambda tg: tg.delete_message(CHAT_ID, 9),
    lambda tg: tg.create_forum_topic(CHAT_ID, "n"),
    lambda tg: tg.delete_forum_topic(CHAT_ID, 4),
    lambda tg: tg.set_my_commands([("home", "Home")], CHAT_ID),
    lambda tg: tg.send_rich_message(CHAT_ID, "<p>x</p>"),
    lambda tg: tg.send_document(CHAT_ID, "r.md", b"x", "text/markdown"),
], ids=["send", "edit", "markup", "delete", "topic", "delete-topic", "commands", "rich",
        "document"])
def test_every_call_but_the_press_answer_is_held(telegram, holder, call):
    tg = holder.client()
    telegram.fail("answerCallbackQuery", too_many(4))
    with pytest.raises(urllib.error.HTTPError):
        tg.answer_callback("cb")  # its 429 sets the hold too
    with pytest.raises(urllib.error.HTTPError) as raised:
        call(tg)
    assert raised.value.code == 429 and tgapi.retry_after(raised.value) == 4
    assert "bot" not in raised.value.url  # no token in what a held call raises
    tg.answer_callback("cb")
    assert telegram.methods == ["answerCallbackQuery", "answerCallbackQuery"]


def test_the_hold_expires_and_a_longer_one_stays(now):
    pacer = tgapi.Pacer(clock=lambda: now[0])
    assert pacer.remaining() == 0
    pacer.hold(5)
    now[0] += 0.5
    assert pacer.remaining() == 5  # rounded up
    pacer.hold(1)  # shorter than what is left: the 5 s hold stays
    now[0] += 4
    assert pacer.remaining() == 1
    now[0] += 0.5
    assert pacer.remaining() == 0


def test_another_bot_starts_without_a_hold(telegram, holder):
    telegram.fail("sendMessage", too_many(30))
    with pytest.raises(urllib.error.HTTPError):
        holder.client().send_message(CHAT_ID, "x")
    held = holder.client()
    holder.swap(OTHER_TOKEN, 7000002, 2)
    assert holder.client().send_message(CHAT_ID, "x") == {"message_id": 1}
    assert telegram.methods == ["sendMessage", "sendMessage"]
    assert held.pacer.remaining() == 30


def test_a_429_on_a_document_holds_the_bot(telegram, holder):
    telegram.fail("sendDocument", too_many(5))
    tg = holder.client()
    with pytest.raises(urllib.error.HTTPError):
        tg.send_document(CHAT_ID, "r.md", b"x", "text/markdown")
    assert tg.pacer.remaining() == 5
    with pytest.raises(urllib.error.HTTPError) as raised:
        tg.send_message(CHAT_ID, "x")
    assert tgapi.retry_after(raised.value) == 5
    assert telegram.methods == ["sendDocument"]


def test_a_document_goes_as_one_multipart_upload(monkeypatch, holder):
    sent = []

    def urlopen(req, timeout=None):
        sent.append(req)
        return io.BytesIO(json.dumps({"ok": True, "result": {"message_id": 3}}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    answer = holder.client().send_document(CHAT_ID, "report-5.md", "# Done\nсделано".encode(),
                                           "text/markdown", caption="Fix login",
                                           message_thread_id=77, silent=True)
    assert answer == {"message_id": 3}
    req = sent[0]
    assert req.full_url.endswith("/sendDocument")
    content_type = req.get_header("Content-type")
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("boundary=", 1)[1]
    body = req.data.decode("utf-8")
    assert body.endswith(f"\r\n--{boundary}--\r\n")
    parts = body.split(f"--{boundary}")[1:-1]
    fields = {}
    for part in parts:
        head, _, value = part.strip("\r\n").partition("\r\n\r\n")
        name = head.split('name="', 1)[1].split('"', 1)[0]
        fields[name] = (head, value)
    assert fields["chat_id"][1] == str(CHAT_ID)
    assert fields["message_thread_id"][1] == "77"
    assert fields["caption"][1] == "Fix login"
    assert fields["disable_notification"][1] == "true"
    head, content = fields["document"]
    assert 'filename="report-5.md"' in head and "Content-Type: text/markdown" in head
    assert content == "# Done\nсделано"
