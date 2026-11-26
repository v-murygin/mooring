"""The core client's topic calls (R1-R5) against the fake core's in-memory Topics."""
import pytest
from fake_core import Topics

from wm_telegram.core import Core, CoreRefused

ARCHIVED = "Archived sessions have no topic"


@pytest.fixture
def topics(fake_core):
    topics = Topics()
    fake_core.router = topics.route
    return topics


@pytest.fixture
def core(fake_core, topics):
    return Core(fake_core.url, "t")


def test_topic_gets_the_binding_and_name(core, fake_core, topics):
    topics.names[5] = "Fix the build"
    topics.bound[(1001, 5)] = 77
    assert core.topic(1001, 5) == {"session_id": 5, "message_thread_id": 77,
                                   "name": "Fix the build"}
    assert fake_core.calls[-1] == ("GET", "/api/telegram/topics/1001/sessions/5", None)


def test_topic_unbound_answers_null_and_the_default_name(core):
    assert core.topic(1001, 5) == {"session_id": 5, "message_thread_id": None,
                                   "name": "Session 5"}


def test_topic_of_an_archived_session_is_refused_409(core, topics):
    topics.archived.add(5)
    with pytest.raises(CoreRefused) as err:
        core.topic(1001, 5)
    assert err.value.status == 409
    assert err.value.detail == ARCHIVED


def test_negative_chat_ids_work_in_paths(core, fake_core):
    core.topic(-100, 5)
    assert fake_core.calls[-1][1] == "/api/telegram/topics/-100/sessions/5"


def test_bind_topic_puts_the_id_and_returns_the_answer(core, fake_core, topics):
    assert core.bind_topic(1001, 5, 77) == {"session_id": 5, "message_thread_id": 77,
                                            "created": True}
    assert fake_core.calls[-1] == ("PUT", "/api/telegram/topics/1001/sessions/5",
                                   {"message_thread_id": 77})
    assert topics.bound == {(1001, 5): 77}
    assert topics.binds == [(1001, 5, 77)]


def test_bind_topic_keeps_the_first_binding(core, topics):
    topics.bound[(1001, 5)] = 77
    assert core.bind_topic(1001, 5, 88) == {"session_id": 5, "message_thread_id": 77,
                                            "created": False}
    assert topics.bound == {(1001, 5): 77}


def test_bind_topic_of_another_sessions_topic_is_refused_409(core, topics):
    topics.bound[(1001, 6)] = 77
    with pytest.raises(CoreRefused) as err:
        core.bind_topic(1001, 5, 77)
    assert err.value.status == 409
    assert err.value.detail == "That topic belongs to another session"


def test_bind_topic_of_an_archived_session_is_refused_409(core, topics):
    topics.archived.add(5)
    with pytest.raises(CoreRefused) as err:
        core.bind_topic(1001, 5, 77)
    assert (err.value.status, err.value.detail) == (409, ARCHIVED)


def test_bind_answer_replaces_the_route(core, topics):
    topics.bind_answer = (404, {"detail": "chat not linked"})
    with pytest.raises(CoreRefused) as err:
        core.bind_topic(1001, 5, 77)
    assert (err.value.status, err.value.detail) == (404, "chat not linked")


def test_drop_topic_posts_the_id_and_returns_dropped(core, fake_core, topics):
    topics.bound[(1001, 5)] = 77
    assert core.drop_topic(1001, 5, 77) is True
    assert fake_core.calls[-1] == ("POST", "/api/telegram/topics/1001/sessions/5/drop",
                                   {"message_thread_id": 77})
    assert topics.bound == {}
    assert topics.drops == [(1001, 5, 77)]


def test_drop_topic_only_drops_the_stored_id(core, topics):
    topics.bound[(1001, 5)] = 77
    assert core.drop_topic(1001, 5, 88) is False
    assert topics.bound == {(1001, 5): 77}


def test_topic_target_gets_the_reply_target(core, fake_core, topics):
    topics.bound[(1001, 5)] = 77
    assert core.topic_target(1001, 77) == {
        "session_id": 5, "origin": "platform", "state": "running", "needs_input_kind": None,
        "open_markers": 0, "other_prompt": None}
    assert fake_core.calls[-1] == ("GET", "/api/telegram/topics/1001/by-id/77", None)


def test_topic_target_serves_the_configured_target(core, topics):
    topics.bound[(1001, 5)] = 77
    topics.targets[5] = {"session_id": 5, "origin": "adopted", "state": "needs_input",
                         "needs_input_kind": "question", "open_markers": 1}
    target = core.topic_target(1001, 77)
    assert (target["origin"], target["state"], target["other_prompt"]) == (
        "adopted", "needs_input", None)


def test_topic_target_unbound_is_refused_404(core):
    with pytest.raises(CoreRefused) as err:
        core.topic_target(1001, 77)
    assert err.value.status == 404


def test_archived_topics_lists_bindings_of_archived_sessions(core, fake_core, topics):
    topics.bound.update({(1001, 5): 77, (1001, 6): 78, (1002, 5): 79})
    topics.archived.add(5)
    assert core.archived_topics(limit=5) == [
        {"chat_id": 1001, "session_id": 5, "message_thread_id": 77},
        {"chat_id": 1002, "session_id": 5, "message_thread_id": 79}]
    assert fake_core.calls[-1] == ("GET", "/api/telegram/topics/archived?limit=5", None)


def test_archived_topics_defaults_to_ten(core, fake_core):
    assert core.archived_topics() == []
    assert fake_core.calls[-1][1] == "/api/telegram/topics/archived?limit=10"


def test_route_ignores_other_paths(topics):
    assert topics.route("GET", "/api/telegram/config", None) is None
