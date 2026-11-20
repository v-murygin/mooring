import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # put telegram/ on sys.path

import pytest
from fake_core import FakeCore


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
    queues it for the next `n` sends.
    """

    def __init__(self):
        self.calls = []
        self.updates = []
        self._next_id = 100
        self._failures = []

    @property
    def fail_with(self):
        return self._failures[0] if self._failures else None

    @fail_with.setter
    def fail_with(self, exc):
        self._failures = [] if exc is None else [exc]

    def fail_next(self, exc, times):
        self._failures = [exc] * times

    def sent(self):
        """The kwargs of every send_message call, in order."""
        return [kw for name, kw in self.calls if name == "send_message"]

    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML",
                     silent=False, reply_to=None, force_reply=False, link_preview=True):
        self.calls.append(("send_message", {
            "chat_id": chat_id, "text": text, "reply_markup": reply_markup,
            "parse_mode": parse_mode, "silent": silent, "reply_to": reply_to,
            "force_reply": force_reply, "link_preview": link_preview}))
        if self._failures:
            raise self._failures.pop(0)
        message_id = self._next_id
        self._next_id += 1
        return {"message_id": message_id}

    def edit_message(self, chat_id, message_id, text, reply_markup=None):
        self.calls.append(("edit_message", {
            "chat_id": chat_id, "message_id": message_id, "text": text,
            "reply_markup": reply_markup}))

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
