"""The Telegram topic of a session per chat: the bind, lookup, drop and archive routes, and the
claim helper the outbox uses."""

import pytest
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call
from test_archive import archive
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    fresh_absences,
    machine,
)

from wm_core import answers, redact, telegram_topics

CHAT = 1001
GH = "ghp" + "_" + "A0" * 18


def link(conn, chat_id: int = CHAT) -> None:
    conn.execute(
        "INSERT INTO telegram_chats (chat_id, title, linked_by) VALUES (%s, 't', 'panel')",
        (chat_id,),
    )
    conn.commit()


def session(conn, state: str = "running", title: str | None = None) -> int:
    found = conn.execute("SELECT id FROM machines LIMIT 1").fetchone()
    mid = found["id"] if found else machine(conn)[0]
    sid = add_session(conn, mid, state=state)
    if title is not None:
        conn.execute("UPDATE sessions SET title = %s WHERE id = %s", (title, sid))
        conn.commit()
    return sid


def route(sid: int, chat: int = CHAT) -> str:
    return f"/api/telegram/topics/{chat}/sessions/{sid}"


def bind(conn, sid: int, topic: int, chat: int = CHAT) -> tuple[int, dict]:
    return call(conn, "PUT", route(sid, chat), TELEGRAM_TOKEN, {"message_thread_id": topic})


def test_name_is_the_first_title_line_or_session_n():
    assert telegram_topics.name_of("Fix login\nmore", 5) == "Fix login"
    assert telegram_topics.name_of(None, 5) == "Session 5"
    assert telegram_topics.name_of("  \n ", 5) == "Session 5"
    name = telegram_topics.name_of("x" * 300, 5)
    assert len(name) == 100 and name.endswith("...")


def test_name_hides_a_secret_in_the_title():
    name = telegram_topics.name_of(f"Deploy {GH}", 5)
    assert redact.MARK in name and GH not in name


def test_lookup_answers_null_until_bound_then_the_id_and_name(conn):
    link(conn)
    sid = session(conn, title="Fix login")
    assert call(conn, "GET", route(sid), TELEGRAM_TOKEN) == (
        200, {"session_id": sid, "message_thread_id": None, "name": "Fix login"})
    assert bind(conn, sid, 77)[0] == 200
    assert call(conn, "GET", route(sid), TELEGRAM_TOKEN) == (
        200, {"session_id": sid, "message_thread_id": 77, "name": "Fix login"})
    other = call(conn, "GET", route(sid, 2002), TELEGRAM_TOKEN)
    assert other[1]["message_thread_id"] is None


def test_lookup_of_an_unknown_session_is_404(conn):
    link(conn)
    assert call(conn, "GET", route(99999), TELEGRAM_TOKEN)[0] == 404
    assert call(conn, "GET", route(2**31), TELEGRAM_TOKEN)[0] == 404


def test_lookup_and_bind_of_an_archived_session_are_409(conn):
    link(conn)
    sid = session(conn, state="ended")
    assert archive(conn, sid)[0] == 200
    expected = (409, {"detail": "Archived sessions have no topic"})
    assert call(conn, "GET", route(sid), TELEGRAM_TOKEN) == expected
    assert bind(conn, sid, 77) == expected


def test_bind_stores_and_a_second_bind_answers_the_first(conn):
    link(conn)
    sid = session(conn)
    assert bind(conn, sid, 77) == (
        200, {"session_id": sid, "message_thread_id": 77, "created": True})
    assert bind(conn, sid, 78) == (
        200, {"session_id": sid, "message_thread_id": 77, "created": False})
    rows = conn.execute("SELECT message_thread_id FROM telegram_topics").fetchall()
    assert [r["message_thread_id"] for r in rows] == [77]


def test_bind_refuses_an_unlinked_chat_and_an_unknown_session(conn):
    link(conn)
    sid = session(conn)
    assert bind(conn, sid, 77, chat=2002) == (404, {"detail": "chat not linked"})
    assert bind(conn, 99999, 77)[0] == 404
    assert bind(conn, 2**31, 77)[0] == 404
    assert call(conn, "PUT", route(sid, 2**63), TELEGRAM_TOKEN, {"message_thread_id": 7})[0] == 404


def test_bind_of_a_topic_id_another_session_holds_is_409(conn):
    link(conn)
    first, second = session(conn), session(conn)
    assert bind(conn, first, 77)[0] == 200
    assert bind(conn, second, 77) == (409, {"detail": "That topic belongs to another session"})
    assert conn.execute("SELECT count(*) AS n FROM telegram_topics").fetchone()["n"] == 1


@pytest.mark.parametrize("value", [True, "7", 0, 2**63, -1, 1.5, None])
def test_bind_body_must_be_a_positive_integer(conn, value):
    link(conn)
    sid = session(conn)
    assert call(conn, "PUT", route(sid), TELEGRAM_TOKEN, {"message_thread_id": value}) == (
        400, {"detail": "message_thread_id must be an integer"})
    assert call(conn, "PUT", route(sid), TELEGRAM_TOKEN, {})[0] == 400


def test_bind_takes_the_largest_topic_id(conn):
    link(conn)
    sid = session(conn)
    assert bind(conn, sid, 2**63 - 1)[1]["message_thread_id"] == 2**63 - 1


def test_drop_deletes_only_the_matching_topic_id(conn):
    link(conn)
    sid = session(conn)
    bind(conn, sid, 77)
    drop = f"{route(sid)}/drop"
    assert call(conn, "POST", drop, TELEGRAM_TOKEN, {"message_thread_id": 78}) == (
        200, {"dropped": False})
    assert conn.execute("SELECT count(*) AS n FROM telegram_topics").fetchone()["n"] == 1
    assert call(conn, "POST", drop, TELEGRAM_TOKEN, {"message_thread_id": 77}) == (
        200, {"dropped": True})
    assert conn.execute("SELECT count(*) AS n FROM telegram_topics").fetchone()["n"] == 0
    assert call(conn, "POST", drop, TELEGRAM_TOKEN, {"message_thread_id": 77}) == (
        200, {"dropped": False})
    assert call(conn, "POST", drop, TELEGRAM_TOKEN, {"message_thread_id": "x"})[0] == 400


def test_by_id_answers_the_reply_target_shape(conn):
    link(conn)
    sid = session(conn)
    bind(conn, sid, 77)
    status, out = call(conn, "GET", f"/api/telegram/topics/{CHAT}/by-id/77", TELEGRAM_TOKEN)
    assert status == 200
    expected = answers.session_target(conn, sid, None)
    assert out == expected
    assert set(out) == {"session_id", "origin", "state", "needs_input_kind", "open_markers",
                        "other_prompt"}
    assert out["session_id"] == sid and out["other_prompt"] is None
    assert call(conn, "GET", f"/api/telegram/topics/{CHAT}/by-id/78", TELEGRAM_TOKEN)[0] == 404
    assert call(conn, "GET", "/api/telegram/topics/2002/by-id/77", TELEGRAM_TOKEN)[0] == 404
    assert call(conn, "GET", f"/api/telegram/topics/{CHAT}/by-id/{2**63}",
                TELEGRAM_TOKEN)[0] == 404


def archived(conn, query: str = "") -> tuple[int, dict]:
    return call(conn, "GET", f"/api/telegram/topics/archived{query}", TELEGRAM_TOKEN)


def test_archived_lists_bindings_of_archived_sessions_only(conn):
    link(conn)
    link(conn, 2002)
    live, gone, bulk = session(conn), session(conn, "ended"), session(conn, "ended")
    for sid, topic in ((live, 5), (gone, 6), (bulk, 7)):
        bind(conn, sid, topic)
    bind(conn, gone, 16, chat=2002)
    assert archived(conn) == (200, {"topics": []})
    assert archive(conn, gone)[0] == 200
    assert call(conn, "POST", "/api/sessions/archive-ended", PANEL_TOKEN, {})[0] == 200
    assert archived(conn) == (200, {"topics": sorted([
        {"chat_id": 2002, "session_id": gone, "message_thread_id": 16},
        {"chat_id": CHAT, "session_id": gone, "message_thread_id": 6},
        {"chat_id": CHAT, "session_id": bulk, "message_thread_id": 7},
    ], key=lambda t: (t["session_id"], t["chat_id"]))})
    assert len(archived(conn, "?limit=2")[1]["topics"]) == 2
    assert len(archived(conn, "?limit=1")[1]["topics"]) == 1
    assert archive(conn, gone, "unarchive")[0] == 200
    assert {t["session_id"] for t in archived(conn)[1]["topics"]} == {bulk}
    assert call(conn, "POST", f"/api/sessions/{bulk}/resume", PANEL_TOKEN, {})[0] == 201
    assert archived(conn) == (200, {"topics": []})


@pytest.mark.parametrize("query", ["?limit=0", "?limit=51", "?limit=x", "?limit=-1"])
def test_archived_limit_must_be_1_to_50(conn, query):
    assert archived(conn, query)[0] == 400


def claim_row(sid, kind: str | None = "needs_input", chat: int = CHAT) -> dict:
    return {"chat_id": chat, "session_id": sid, "kind": kind}


def test_for_claim_routes_session_kinds_only(conn):
    link(conn)
    sid = session(conn, title="Fix login")
    for kind in sorted(telegram_topics.TOPIC_KINDS - telegram_topics.BOUND_ONLY_KINDS):
        assert telegram_topics.for_claim(conn, claim_row(sid, kind)) == {
            "message_thread_id": None, "name": "Fix login"}
    assert telegram_topics.TOPIC_KINDS == {
        "needs_input", "failed", "report", "paused", "schedule", "command_not_done", "live",
        "pr"}
    for kind in ("machine_down", "watchdog", None):
        assert telegram_topics.for_claim(conn, claim_row(sid, kind)) is None
    assert telegram_topics.for_claim(conn, claim_row(None)) is None
    bind(conn, sid, 77)
    assert telegram_topics.for_claim(conn, claim_row(sid))["message_thread_id"] == 77
    assert telegram_topics.for_claim(conn, claim_row(sid, chat=2002))["message_thread_id"] is None
    blank = session(conn)
    assert telegram_topics.for_claim(conn, claim_row(blank))["name"] == f"Session {blank}"


def test_for_claim_of_a_schedule_notice_needs_a_bound_topic(conn):
    link(conn)
    sid = session(conn, title="Nightly")
    assert telegram_topics.BOUND_ONLY_KINDS == {"schedule"}
    assert telegram_topics.for_claim(conn, claim_row(sid, "schedule")) is None
    bind(conn, sid, 77)
    assert telegram_topics.for_claim(conn, claim_row(sid, "schedule")) == {
        "message_thread_id": 77, "name": "Nightly"}
    assert telegram_topics.for_claim(conn, claim_row(sid, "schedule", chat=2002)) is None


def test_for_claim_of_an_archived_session_is_none_until_unarchived(conn):
    link(conn)
    sid = session(conn, state="ended")
    assert archive(conn, sid)[0] == 200
    assert telegram_topics.for_claim(conn, claim_row(sid, "command_not_done")) is None
    assert archive(conn, sid, "unarchive")[0] == 200
    assert telegram_topics.for_claim(conn, claim_row(sid, "command_not_done")) is not None


def test_the_panel_cannot_call_the_topic_routes(conn):
    link(conn)
    sid = session(conn)
    assert call(conn, "GET", route(sid), PANEL_TOKEN)[0] == 403
    assert call(conn, "PUT", route(sid), PANEL_TOKEN, {"message_thread_id": 7})[0] == 403
    assert call(conn, "POST", f"{route(sid)}/drop", PANEL_TOKEN, {"message_thread_id": 7})[0] == 403
    assert call(conn, "GET", f"/api/telegram/topics/{CHAT}/by-id/7", PANEL_TOKEN)[0] == 403
    assert call(conn, "GET", "/api/telegram/topics/archived", PANEL_TOKEN)[0] == 403
