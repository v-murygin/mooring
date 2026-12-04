import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # put telegram/ on sys.path

import pytest
from fake_core import FakeCore

from wm_telegram import ui


@pytest.fixture(autouse=True)
def fresh_screens():
    """`ui` keeps the last command screen, the double-tap guard and the rich messages per
    process."""
    ui._screens.clear()
    ui._done.clear()
    ui._rich.clear()


@pytest.fixture
def fake_core():
    """A started core double on a real loopback socket."""
    fake = FakeCore().start()
    try:
        yield fake
    finally:
        fake.stop()


class FakeTelegram:
    """A `TelegramApi` recorder: every call appends `(name, kwargs)` to `calls`.

    `send_message` returns a message object with the next id from 100.
    `fail_with` makes the next send raise that exception; `fail_next(exc, n)`
    queues it for the next `n` sends, `edit_fail_next(exc, n)` for the next `n`
    edits. `delete_ok` is what `delete_message` answers.
    `send_message` records `message_thread_id` only when it is given. `create_forum_topic`
    answers the next topic id from 9000 and `delete_forum_topic` answers `delete_topic_ok`;
    `fail_topic_next(exc, n)` makes the next `n` of either raise `exc`.
    `rich_messages` is False, so screens go as plain text; a test of rich screens sets it True.
    `send_rich_message` and `edit_rich_message` record like their plain twins;
    `rich_fail_next(exc, n)` and `rich_edit_fail_next(exc, n)` make the next `n` raise `exc`.
    `send_document` records its arguments, the content decoded; `document_fail_next(exc, n)`
    makes the next `n` raise `exc`.
    """

    def __init__(self):
        self.calls = []
        self.updates = []
        self._next_id = 100
        self._failures = []
        self._edit_failures = []
        self._topic_failures = []
        self._next_topic_id = 9000
        self.delete_ok = True
        self.delete_topic_ok = True
        self.rich_messages = False
        self._rich_failures = []
        self._rich_edit_failures = []
        self._document_failures = []

    def document_fail_next(self, exc, times):
        self._document_failures = [exc] * times

    def send_document(self, chat_id, name, content, mime, caption=None,
                      message_thread_id=None, silent=False):
        self.calls.append(("send_document", {
            "chat_id": chat_id, "name": name, "content": content.decode("utf-8"),
            "mime": mime, "caption": caption, "message_thread_id": message_thread_id,
            "silent": silent}))
        if self._document_failures:
            raise self._document_failures.pop(0)
        message_id = self._next_id
        self._next_id += 1
        return {"message_id": message_id}

    def rich_fail_next(self, exc, times):
        self._rich_failures = [exc] * times

    def rich_edit_fail_next(self, exc, times):
        self._rich_edit_failures = [exc] * times

    def send_rich_message(self, chat_id, html, reply_markup=None, reply_to=None,
                          message_thread_id=None, silent=False):
        call = {"chat_id": chat_id, "html": html, "reply_markup": reply_markup,
                "reply_to": reply_to}
        if silent:
            call["silent"] = True
        if message_thread_id is not None:
            call["message_thread_id"] = message_thread_id
        self.calls.append(("send_rich_message", call))
        if self._rich_failures:
            raise self._rich_failures.pop(0)
        message_id = self._next_id
        self._next_id += 1
        return {"message_id": message_id}

    def edit_rich_message(self, chat_id, message_id, html, reply_markup=None):
        self.calls.append(("edit_rich_message", {
            "chat_id": chat_id, "message_id": message_id, "html": html,
            "reply_markup": reply_markup}))
        if self._rich_edit_failures:
            raise self._rich_edit_failures.pop(0)
        return {"message_id": message_id}

    @property
    def fail_with(self):
        return self._failures[0] if self._failures else None

    @fail_with.setter
    def fail_with(self, exc):
        self._failures = [] if exc is None else [exc]

    def fail_next(self, exc, times):
        self._failures = [exc] * times

    def edit_fail_next(self, exc, times):
        self._edit_failures = [exc] * times

    def fail_topic_next(self, exc, times):
        self._topic_failures = [exc] * times

    def sent(self):
        """The kwargs of every send_message call, in order."""
        return [kw for name, kw in self.calls if name == "send_message"]

    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML",
                     silent=False, reply_to=None, force_reply=False, link_preview=True,
                     force_reply_placeholder=None, message_thread_id=None):
        call = {
            "chat_id": chat_id, "text": text, "reply_markup": reply_markup,
            "parse_mode": parse_mode, "silent": silent, "reply_to": reply_to,
            "force_reply": force_reply, "link_preview": link_preview,
            "force_reply_placeholder": force_reply_placeholder}
        if message_thread_id is not None:
            call["message_thread_id"] = message_thread_id
        self.calls.append(("send_message", call))
        if self._failures:
            raise self._failures.pop(0)
        message_id = self._next_id
        self._next_id += 1
        return {"message_id": message_id}

    def edit_message(self, chat_id, message_id, text, reply_markup=None):
        self.calls.append(("edit_message", {
            "chat_id": chat_id, "message_id": message_id, "text": text,
            "reply_markup": reply_markup}))
        if self._edit_failures:
            raise self._edit_failures.pop(0)
        return {"message_id": message_id}

    def delete_message(self, chat_id, message_id):
        self.calls.append(("delete_message", {"chat_id": chat_id, "message_id": message_id}))
        return self.delete_ok

    def create_forum_topic(self, chat_id, name):
        self.calls.append(("create_forum_topic", {"chat_id": chat_id, "name": name}))
        if self._topic_failures:
            raise self._topic_failures.pop(0)
        topic_id = self._next_topic_id
        self._next_topic_id += 1
        return topic_id

    def delete_forum_topic(self, chat_id, topic_id):
        self.calls.append(("delete_forum_topic", {"chat_id": chat_id, "topic_id": topic_id}))
        if self._topic_failures:
            raise self._topic_failures.pop(0)
        return self.delete_topic_ok

    def set_my_commands(self, commands, chat_id):
        self.calls.append(("set_my_commands", {"commands": commands, "chat_id": chat_id}))

    def edit_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.calls.append(("edit_reply_markup", {
            "chat_id": chat_id, "message_id": message_id, "reply_markup": reply_markup}))

    def answer_callback(self, callback_id, text=None):
        self.calls.append(("answer_callback", {"callback_id": callback_id, "text": text}))

    def get_updates(self, offset, timeout=50):
        self.calls.append(("get_updates", {"offset": offset, "timeout": timeout}))
        batch, self.updates = self.updates, []
        return batch


@pytest.fixture
def tg():
    return FakeTelegram()
