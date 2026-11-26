"""The topic calls of tgapi: send into a topic, create and delete one, and the sender that
falls back to the main chat when its topic is gone."""

import io
import json
import urllib.error

import pytest
from conftest import FakeTelegram

from wm_telegram import tgapi


@pytest.fixture
def api(monkeypatch):
    api = tgapi.TelegramApi("bot-token")
    posts = []
    answers = []

    def post(method, payload):
        posts.append((method, payload))
        return answers.pop(0) if answers else {"message_id": 1}

    monkeypatch.setattr(api, "_post", post)
    api.posts = posts
    api.answers = answers
    return api


def telegram_error(code, description):
    body = {"ok": False, "error_code": code, "description": description}
    return urllib.error.HTTPError("u", code, "x", None, io.BytesIO(json.dumps(body).encode()))


def test_send_message_into_a_topic_adds_message_thread_id(api):
    api.send_message(1, "x", message_thread_id=7)
    assert api.posts == [("sendMessage", {
        "chat_id": 1, "text": "x", "parse_mode": "HTML", "message_thread_id": 7})]


def test_send_message_without_a_topic_adds_nothing(api):
    api.send_message(1, "x")
    assert "message_thread_id" not in api.posts[0][1]


def test_create_forum_topic_answers_the_topic_id(api):
    api.answers.append({"message_thread_id": 42, "name": "n"})
    assert api.create_forum_topic(1, "n") == 42
    assert api.posts == [("createForumTopic", {"chat_id": 1, "name": "n"})]


def test_create_forum_topic_without_an_id_is_garbled(api):
    api.answers.append({})
    with pytest.raises(ValueError):
        api.create_forum_topic(1, "n")


def test_delete_forum_topic_is_false_on_400_and_raises_otherwise(api, monkeypatch):
    assert api.delete_forum_topic(1, 42) is True
    assert api.posts == [("deleteForumTopic", {"chat_id": 1, "message_thread_id": 42})]

    def refuse(code):
        def post(method, payload):
            raise telegram_error(code, "refused")
        monkeypatch.setattr(api, "_post", post)

    refuse(400)
    assert api.delete_forum_topic(1, 42) is False
    refuse(403)
    with pytest.raises(urllib.error.HTTPError):
        api.delete_forum_topic(1, 42)


def test_topic_gone_matches_thread_and_topic_errors():
    assert tgapi.topic_gone(telegram_error(400, "Bad Request: message thread not found"))
    assert tgapi.topic_gone(telegram_error(400, "Bad Request: TOPIC_DELETED"))
    assert not tgapi.topic_gone(telegram_error(400, "Bad Request: chat not found"))
    assert not tgapi.topic_gone(telegram_error(403, "Forbidden: message thread not found"))
    assert not tgapi.topic_gone(OSError())


def test_topic_sender_sends_into_its_topic_and_forwards_the_rest():
    fake = FakeTelegram()
    sender = tgapi.TopicSender(fake, 7)
    sender.send_message(1, "x", reply_to=5)
    sender.edit_message(1, 9, "y")
    assert fake.sent()[0]["message_thread_id"] == 7
    assert fake.sent()[0]["reply_to"] == 5
    assert fake.calls[1] == ("edit_message", {
        "chat_id": 1, "message_id": 9, "text": "y", "reply_markup": None})
    assert tgapi.unwrap(sender) is fake
    assert tgapi.unwrap(fake) is fake
    assert sender.inner is fake


def test_topic_sender_falls_back_to_the_main_chat_when_the_topic_is_gone():
    fake = FakeTelegram()
    fake.fail_next(telegram_error(400, "Bad Request: message thread not found"), 1)
    sender = tgapi.TopicSender(fake, 7)
    assert sender.send_message(1, "x") == {"message_id": 100}
    first, second = fake.sent()
    assert first["message_thread_id"] == 7
    assert "message_thread_id" not in second


def test_topic_sender_lets_any_other_error_through():
    fake = FakeTelegram()
    fake.fail_next(telegram_error(400, "Bad Request: chat not found"), 1)
    with pytest.raises(urllib.error.HTTPError):
        tgapi.TopicSender(fake, 7).send_message(1, "x")
    assert len(fake.sent()) == 1
