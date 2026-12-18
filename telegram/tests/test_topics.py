"""A session's topic: made, bound in core and made again. Telegram is the `tg` recorder; core is
the real client over `fake_core` with `Topics` as its router."""

import io
import urllib.error

import pytest
from fake_core import Topics

from wm_telegram import topics
from wm_telegram.core import Core, CoreDown, CoreRefused

CHAT = 1001
SID = 5


def http_error(code, body=b"{}"):
    return urllib.error.HTTPError("https://api.telegram.org/bot/x", code, "err", None,
                                  io.BytesIO(body))


@pytest.fixture
def routes(fake_core):
    served = Topics()
    fake_core.router = served.route
    return served


@pytest.fixture
def core(fake_core):
    return Core(fake_core.url, "tok")


def names(tg, name):
    return [kw for call, kw in tg.calls if call == name]


def test_ensure_reuses_a_bound_topic_without_calling_telegram(core, tg, routes):
    routes.bound[(CHAT, SID)] = 77
    assert topics.ensure(core, tg, CHAT, SID) == 77
    assert topics.ensure(core, tg, CHAT, SID, {"message_thread_id": 77, "name": "x"}) == 77
    assert names(tg, "create_forum_topic") == []
    assert routes.binds == []


def test_ensure_makes_and_binds_a_topic_named_by_core(core, tg, routes):
    routes.names[SID] = "Fix login"
    assert topics.ensure(core, tg, CHAT, SID) == 9000
    assert names(tg, "create_forum_topic") == [{"chat_id": CHAT, "name": "Fix login"}]
    assert routes.binds == [(CHAT, SID, 9000)]
    assert routes.bound[(CHAT, SID)] == 9000


def test_ensure_loser_deletes_its_duplicate_and_uses_the_winner(core, tg, routes):
    routes.bound[(CHAT, SID)] = 55  # the card's button bound first
    known = {"message_thread_id": None, "name": "Fix login"}
    assert topics.ensure(core, tg, CHAT, SID, known) == 55
    assert names(tg, "delete_forum_topic") == [{"chat_id": CHAT, "topic_id": 9000}]
    assert routes.bound[(CHAT, SID)] == 55


@pytest.mark.parametrize("err", [http_error(400), OSError("down")], ids=["400", "transport"])
def test_ensure_survives_a_failing_duplicate_delete(core, tg, routes, monkeypatch, err):
    routes.bound[(CHAT, SID)] = 55

    def delete(chat_id, topic_id):
        tg.calls.append(("delete_forum_topic", {"chat_id": chat_id, "topic_id": topic_id}))
        raise err

    monkeypatch.setattr(tg, "delete_forum_topic", delete)
    assert topics.ensure(core, tg, CHAT, SID, {"message_thread_id": None, "name": "x"}) == 55
    assert len(names(tg, "delete_forum_topic")) == 1


def test_ensure_lets_a_create_refusal_through(core, tg, routes):
    tg.fail_topic_next(http_error(400), 1)
    with pytest.raises(urllib.error.HTTPError):
        topics.ensure(core, tg, CHAT, SID, {"message_thread_id": None, "name": "x"})
    assert routes.binds == []


def test_ensure_deletes_its_new_topic_when_the_bind_fails_with_core_down(
        core, tg, routes, monkeypatch):
    def bind(chat_id, session_id, topic_id):
        raise CoreDown("down")

    monkeypatch.setattr(core, "bind_topic", bind)
    with pytest.raises(CoreDown):
        topics.ensure(core, tg, CHAT, SID, {"message_thread_id": None, "name": "x"})
    assert names(tg, "delete_forum_topic") == [{"chat_id": CHAT, "topic_id": 9000}]


def test_ensure_deletes_its_new_topic_when_the_bind_is_refused(core, tg, routes):
    routes.bind_answer = (404, {"detail": "chat not linked"})
    with pytest.raises(CoreRefused) as raised:
        topics.ensure(core, tg, CHAT, SID, {"message_thread_id": None, "name": "x"})
    assert raised.value.status == 404
    assert names(tg, "delete_forum_topic") == [{"chat_id": CHAT, "topic_id": 9000}]


def test_recreate_makes_a_topic_then_drops_the_dead_binding_then_binds(
        core, tg, routes, fake_core, monkeypatch):
    routes.bound[(CHAT, SID)] = 77
    order = []

    def router(method, path, body):
        order.append((method, path.rsplit("/", 1)[-1]))
        return routes.route(method, path, body)

    fake_core.router = router
    create = tg.create_forum_topic

    def create_forum_topic(chat_id, name):
        order.append(("create", name))
        return create(chat_id, name)

    monkeypatch.setattr(tg, "create_forum_topic", create_forum_topic)
    assert topics.recreate(core, tg, CHAT, SID, 77, "Fix login") == 9000
    assert order == [("create", "Fix login"), ("POST", "drop"), ("PUT", str(SID))]
    assert routes.drops == [(CHAT, SID, 77)]
    assert routes.bound[(CHAT, SID)] == 9000


def test_recreate_keeps_the_old_binding_when_telegram_refuses(core, tg, routes):
    routes.bound[(CHAT, SID)] = 77
    tg.fail_topic_next(http_error(400), 1)
    with pytest.raises(urllib.error.HTTPError):
        topics.recreate(core, tg, CHAT, SID, 77, "Fix login")
    assert routes.drops == []
    assert routes.bound[(CHAT, SID)] == 77


def test_url_is_the_bot_topic_link_or_none():
    assert topics.url("mooring_test_bot", 77) == "https://t.me/mooring_test_bot/77"
    assert topics.url(None, 77) is None
