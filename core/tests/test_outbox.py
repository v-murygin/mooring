from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call, make_machine
from test_archive import archive
from test_sessions import add_session, item, machine, post_events
from test_telegram_topics import session

from wm_core import db, notify, outbox, scheduler
from wm_core.redact import MARK

CHAT = 1001


@pytest.fixture(autouse=True)
def chat(conn):
    """One linked chat, so every notice gets a delivery to claim."""
    _link(conn, CHAT)


def _link(conn, chat_id, *, muted=False):
    conn.execute(
        "INSERT INTO telegram_chats (chat_id, title, muted, linked_by) VALUES (%s, 't', %s, 'panel')",
        (chat_id, muted),
    )
    conn.commit()


def _queue(conn):
    nid, _ = db.insert_notification(conn, "T", "x", session_id=None)
    conn.commit()
    return nid


def _at(chat_id=CHAT, **body):
    return {"chat_id": chat_id, **body}


def test_claim_then_delivered_stores_the_telegram_message_id(conn):
    nid = _queue(conn)
    status, body = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    assert status == 200 and body["notification"]["id"] == nid
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}
    status, body = call(
        conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN,
        {"chat_id": CHAT, "telegram_message_id": 4242},
    )
    assert status == 200 and body["notification"]["telegram_message_id"] == 4242
    assert body["notification"]["delivered_at"] is not None
    stamp = body["notification"]["delivered_at"]
    status, body = call(
        conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN,
        {"chat_id": CHAT, "telegram_message_id": 1},
    )
    assert status == 200
    assert body["notification"]["telegram_message_id"] == 4242
    assert body["notification"]["delivered_at"] == stamp
    assert call(conn, "POST", "/api/outbox/999/delivered", TELEGRAM_TOKEN,
                {"chat_id": CHAT})[0] == 404
    bad = call(
        conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN,
        {"chat_id": CHAT, "telegram_message_id": "x"},
    )
    assert bad[0] == 400


def test_release_returns_the_row_to_the_queue(conn):
    nid = _queue(conn)
    call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    status, body = call(conn, "POST", f"/api/outbox/{nid}/release", TELEGRAM_TOKEN, _at())
    assert status == 200 and body["notification"]["claimed_at"] is None
    status, body = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    assert body["notification"]["id"] == nid
    call(conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN, _at())
    status, body = call(conn, "POST", f"/api/outbox/{nid}/release", TELEGRAM_TOKEN, _at())
    assert status == 200
    assert body["notification"]["delivered_at"] is not None
    assert body["notification"]["claimed_at"] is not None
    assert call(conn, "POST", "/api/outbox/999/release", TELEGRAM_TOKEN, _at())[0] == 404


def test_claim_needs_read_scope(conn):
    assert call(conn, "POST", "/api/outbox/claim", None)[0] == 401
    _, token = make_machine(conn, "m1")
    status, body = call(conn, "POST", "/api/outbox/claim", token)
    assert (status, body) == (403, {"detail": "read scope required"})


def _age_claim(conn, nid, seconds):
    conn.execute(
        "UPDATE notification_deliveries SET claimed_at = now() - make_interval(secs => %s) "
        "WHERE notification_id = %s",
        (seconds, nid),
    )
    conn.commit()


def test_a_claim_older_than_the_lease_is_claimed_again(conn):
    nid = _queue(conn)
    call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    _age_claim(conn, nid, outbox.LEASE_SECONDS + 5)
    status, body = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    assert status == 200 and body["notification"]["id"] == nid
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}


def test_a_claim_inside_the_lease_is_not_claimed_again(conn):
    nid = _queue(conn)
    call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    _age_claim(conn, nid, outbox.LEASE_SECONDS - 30)
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}


def test_a_refused_row_is_never_claimed_again(conn):
    nid = _queue(conn)
    call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    status, body = call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN, _at())
    assert status == 200 and body["notification"]["refused_at"] is not None
    stamp = body["notification"]["refused_at"]
    status, body = call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN, _at())
    assert status == 200 and body["notification"]["refused_at"] == stamp
    _age_claim(conn, nid, outbox.LEASE_SECONDS + 5)
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}
    call(conn, "POST", f"/api/outbox/{nid}/release", TELEGRAM_TOKEN, _at())
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}
    assert call(conn, "POST", "/api/outbox/999/refused", TELEGRAM_TOKEN, _at())[0] == 404


def test_health_counts_a_refused_row_as_no_backlog(conn):
    refused = _queue(conn)
    call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    call(conn, "POST", f"/api/outbox/{refused}/refused", TELEGRAM_TOKEN, _at())
    conn.execute("UPDATE notifications SET created_at = now() - interval '9 days' WHERE id = %s",
                 (refused,))
    conn.commit()
    body = call(conn, "GET", "/api/health", None)[1]
    assert (body["outbox_undelivered"], body["outbox_oldest_age_seconds"]) == (0, None)
    _queue(conn)
    body = call(conn, "GET", "/api/health", None)[1]
    assert body["outbox_undelivered"] == 1 and body["outbox_oldest_age_seconds"] < 60


def test_refused_on_a_delivered_row_changes_nothing(conn):
    nid = _queue(conn)
    call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    _, body = call(conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN, _at())
    before = body["notification"]
    status, body = call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN, _at())
    assert status == 200 and body["notification"] == before
    assert before["refused_at"] is None


def test_refused_needs_read_scope(conn):
    nid = _queue(conn)
    assert call(conn, "POST", f"/api/outbox/{nid}/refused", None)[0] == 401
    _, token = make_machine(conn, "m1")
    assert call(conn, "POST", f"/api/outbox/{nid}/refused", token)[0] == 403


def test_an_id_no_row_can_have_is_404_on_every_route(conn):
    for action in ("delivered", "release", "refused"):
        for nid in (2**31, 10**30):
            status, body = call(conn, "POST", f"/api/outbox/{nid}/{action}", TELEGRAM_TOKEN, {})
            assert (status, body) == (404, {"detail": "not found"}), (action, nid)


def _queue_kind(conn, kind, *, silent=False):
    nid, _ = db.insert_notification(conn, "T", "x", kind=kind, silent=silent)
    conn.commit()
    return nid


def _set(conn, body):
    status, answer = call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN, body)
    assert status == 200, answer


def _stored(conn, nid, chat_id=CHAT):
    """The notice's own flags with its delivery to the chat."""
    row = conn.execute(
        "SELECT n.kind, n.silent, d.* FROM notifications n JOIN notification_deliveries d "
        "ON d.notification_id = n.id WHERE n.id = %s AND d.chat_id = %s",
        (nid, chat_id),
    ).fetchone()
    conn.rollback()
    return row


def _claim(conn):
    status, body = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    assert status == 200
    return body["notification"]


def test_a_kind_set_off_is_suppressed_and_the_next_row_is_claimed(conn):
    _set(conn, {"kinds": {"report": "off", "machine_back": "off"}})
    report = _queue_kind(conn, "report")
    back = _queue_kind(conn, "machine_back")
    failed = _queue_kind(conn, "failed")
    claimed = _claim(conn)
    assert (claimed["id"], claimed["kind"], claimed["silent"]) == (failed, "failed", False)
    assert claimed["suppressed_at"] is None and claimed["delivered_at"] is None
    for nid in (report, back):
        row = _stored(conn, nid)
        assert row["delivered_at"] is not None and row["suppressed_at"] == row["delivered_at"]
        assert row["telegram_message_id"] is None and row["refused_at"] is None
    assert _claim(conn) is None


def test_a_suppressed_row_counts_as_delivered_in_health(conn):
    _set(conn, {"kinds": {"report": "off"}})
    _queue_kind(conn, "report")
    assert call(conn, "GET", "/api/health", None)[1]["outbox_undelivered"] == 1
    assert _claim(conn) is None
    body = call(conn, "GET", "/api/health", None)[1]
    assert (body["outbox_undelivered"], body["outbox_oldest_age_seconds"]) == (0, None)


def test_a_silent_kind_is_claimed_silent_and_stored_unchanged(conn):
    _set(conn, {"kinds": {"report": "silent", "needs_input": "silent"}})
    report = _queue_kind(conn, "report")
    asking = _queue_kind(conn, "needs_input")
    loud = _queue_kind(conn, "failed")
    for nid in (report, asking):
        claimed = _claim(conn)
        assert (claimed["id"], claimed["silent"]) == (nid, True)
        assert _stored(conn, nid)["silent"] is False
    claimed = _claim(conn)
    assert (claimed["id"], claimed["silent"]) == (loud, False)


def _quiet_from_now(conn, hours_ago, hours_ahead):
    """A quiet window around this minute on the owner's clock (claim reads the real clock)."""
    local = datetime.now(UTC).astimezone(scheduler.OWNER_TZ)
    start = (local - timedelta(hours=hours_ago)).strftime("%H:%M")
    end = (local + timedelta(hours=hours_ahead)).strftime("%H:%M")
    _set(conn, {"quiet": {"start": start, "end": end}})


def test_quiet_hours_make_every_claimed_row_silent(conn):
    _quiet_from_now(conn, 1, 1)
    nids = [_queue_kind(conn, k) for k in ("needs_input", "failed", "machine_down", "report")]
    nids.append(_queue_kind(conn, None))
    for nid in nids:
        claimed = _claim(conn)
        assert (claimed["id"], claimed["silent"]) == (nid, True)
        assert _stored(conn, nid)["silent"] is False
    # outside the window the same kinds come back as stored
    _quiet_from_now(conn, -1, 2)
    nid = _queue_kind(conn, "failed")
    claimed = _claim(conn)
    assert (claimed["id"], claimed["silent"]) == (nid, False)


def test_a_row_without_a_kind_is_normal(conn):
    _set(conn, {"kinds": {k: "off" for k in ("report", "paused", "machine_back", "restarted",
                                              "command_not_done")}})
    legacy = _queue(conn)
    quiet_legacy = _queue_kind(conn, None, silent=True)
    assert _stored(conn, legacy)["kind"] is None
    claimed = _claim(conn)
    assert (claimed["id"], claimed["kind"], claimed["silent"]) == (legacy, None, False)
    claimed = _claim(conn)
    assert (claimed["id"], claimed["silent"]) == (quiet_legacy, True)


def test_a_claim_suppresses_at_most_the_bound_then_returns_none(conn):
    _set(conn, {"kinds": {"report": "off"}})
    off = [_queue_kind(conn, "report") for _ in range(outbox.SUPPRESS_LIMIT + 1)]
    wanted = _queue_kind(conn, "failed")
    assert outbox.SUPPRESS_LIMIT == 50
    assert _claim(conn) is None
    suppressed = conn.execute(
        "SELECT notification_id FROM notification_deliveries WHERE suppressed_at IS NOT NULL "
        "ORDER BY notification_id"
    ).fetchall()
    conn.rollback()
    assert [r["notification_id"] for r in suppressed] == off[:outbox.SUPPRESS_LIMIT]
    assert _claim(conn)["id"] == wanted
    assert _stored(conn, off[-1])["suppressed_at"] is not None


def test_claim_and_push_claim_answer_carry_the_quote(conn):
    nid, _ = db.insert_notification(conn, "Fix login bug has a question", "", quote="Which one?")
    plain, _ = db.insert_notification(conn, "T", "x")
    conn.commit()
    status, body = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    assert (status, body["notification"]["id"], body["notification"]["quote"]) == (
        200, nid, "Which one?")
    call(conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN, _at())
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1]["notification"]["quote"] is None
    assert plain


def _step(conn, step, *, key="watchdog:command:7", kind="watchdog"):
    nid, _ = db.insert_notification(
        conn, step, "x", kind=kind, thread_key=key, thread_step=step
    )
    conn.commit()
    return nid


def _deliver(conn, nid, message_id, chat_id=CHAT):
    status, _ = call(conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN,
                     _at(chat_id, telegram_message_id=message_id))
    assert status == 200


def test_claim_takes_the_newest_row_of_a_thread_and_suppresses_older(conn):
    before = _queue(conn)
    first = _step(conn, "first")
    other = _step(conn, "first", key="watchdog:command:8")
    progress = _step(conn, "progress")
    done = _step(conn, "final_ok")
    after = _queue(conn)
    assert _claim(conn)["id"] == before
    _deliver(conn, before, 1)
    claimed = _claim(conn)
    # the backlog held the thread's first step: the newest is leased as a first
    assert (claimed["id"], claimed["thread_step"]) == (done, "first")
    for nid in (first, progress):
        row = _stored(conn, nid)
        assert row["delivered_at"] is not None and row["suppressed_at"] == row["delivered_at"]
        assert row["telegram_message_id"] is None
    assert _stored(conn, done)["suppressed_at"] is None
    assert _claim(conn)["id"] == other
    assert _claim(conn)["id"] == after
    assert _claim(conn) is None


def test_a_thread_waits_while_its_row_is_out(conn):
    first = _step(conn, "first")
    assert _claim(conn)["id"] == first
    progress = _step(conn, "progress")
    # the first message is still being sent: its message id is what the next step edits
    assert _claim(conn) is None
    assert _stored(conn, first)["suppressed_at"] is None
    _deliver(conn, first, 4242)
    claimed = _claim(conn)
    assert (claimed["id"], claimed["thread_message_id"]) == (progress, 4242)


def test_claim_answers_the_thread_message_id(conn):
    first = _step(conn, "first")
    claimed = _claim(conn)
    assert (claimed["id"], claimed["thread_message_id"]) == (first, None)
    _deliver(conn, first, 4242)
    progress = _step(conn, "progress")
    claimed = _claim(conn)
    assert (claimed["id"], claimed["thread_message_id"]) == (progress, 4242)
    _deliver(conn, progress, 4242)
    _step(conn, "progress")
    failed = _step(conn, "final_fail")
    claimed = _claim(conn)
    # the suppressed progress row carries no message id and does not hide the delivered one
    assert (claimed["id"], claimed["thread_message_id"]) == (failed, 4242)
    _deliver(conn, failed, 5000)
    assert _stored(conn, failed)["telegram_message_id"] == 5000
    _step(conn, "first", key="watchdog:command:8")
    assert _claim(conn)["thread_message_id"] is None


def test_rows_without_a_thread_unchanged(conn):
    one, two = _queue(conn), _queue(conn)
    claimed = _claim(conn)
    assert claimed["id"] == one
    assert (claimed["thread_key"], claimed["thread_step"], claimed["thread_message_id"]) == (
        None, None, None)
    assert _claim(conn)["id"] == two
    assert _stored(conn, one)["suppressed_at"] is None
    assert _claim(conn) is None


def test_off_kind_suppresses_the_whole_thread(conn):
    _set(conn, {"kinds": {"watchdog": "off"}})
    steps = [_step(conn, "first"), _step(conn, "progress")]
    loud = _queue_kind(conn, "failed")
    assert _claim(conn)["id"] == loud
    steps.append(_step(conn, "final_ok"))
    assert _claim(conn) is None
    for nid in steps:
        row = _stored(conn, nid)
        assert row["delivered_at"] is not None and row["suppressed_at"] == row["delivered_at"]


def test_silent_kind_makes_first_and_fail_silent(conn):
    _set(conn, {"kinds": {"watchdog": "silent"}})
    first = _step(conn, "first")
    claimed = _claim(conn)
    assert (claimed["id"], claimed["silent"]) == (first, True)
    _deliver(conn, first, 4242)
    failed = _step(conn, "final_fail")
    claimed = _claim(conn)
    assert (claimed["id"], claimed["silent"], claimed["thread_message_id"]) == (
        failed, True, 4242)
    assert _stored(conn, failed)["silent"] is False


def test_a_thread_step_outside_the_four_is_refused_by_the_database(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        db.insert_notification(conn, "T", "x", thread_key="k", thread_step="middle")
    conn.rollback()


OTHER = 1002


def _claims(conn):
    """Every delivery a claim offers now, as (notice id, chat id)."""
    claimed = []
    while (row := _claim(conn)) is not None:
        claimed.append((row["id"], row["chat_id"]))
    return claimed


def test_claim_release_refused_per_delivery(conn):
    _link(conn, OTHER)
    nid = _queue(conn)
    first, second = _claim(conn), _claim(conn)
    assert [(r["id"], r["chat_id"]) for r in (first, second)] == [(nid, CHAT), (nid, OTHER)]
    assert _claim(conn) is None
    status, body = call(conn, "POST", f"/api/outbox/{nid}/release", TELEGRAM_TOKEN, _at())
    assert (status, body["notification"]["chat_id"]) == (200, CHAT)
    assert body["notification"]["claimed_at"] is None
    status, body = call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN, _at(OTHER))
    assert status == 200 and body["notification"]["refused_at"] is not None
    assert _stored(conn, nid)["refused_at"] is None
    assert _claims(conn) == [(nid, CHAT)]
    _deliver(conn, nid, 77)
    assert (_stored(conn, nid)["telegram_message_id"], _stored(conn, nid, OTHER)[
        "telegram_message_id"]) == (77, None)
    assert _claim(conn) is None
    for action in ("delivered", "release", "refused"):
        path = f"/api/outbox/{nid}/{action}"
        assert call(conn, "POST", path, TELEGRAM_TOKEN, _at(4444))[0] == 404, action
        assert call(conn, "POST", path, TELEGRAM_TOKEN, {}) == (
            400, {"detail": "chat_id must be a chat id"}), action
    # the notice's own columns of the rows written before deliveries are left alone
    row = conn.execute("SELECT claimed_at, delivered_at, telegram_message_id FROM notifications "
                       "WHERE id = %s", (nid,)).fetchone()
    conn.rollback()
    assert row == {"claimed_at": None, "delivered_at": None, "telegram_message_id": None}


def test_one_blocked_chat_does_not_stop_the_others(conn):
    _link(conn, OTHER)
    one, two = _queue(conn), _queue(conn)
    for nid in (one, two):
        blocked, fine = _claim(conn), _claim(conn)
        assert (blocked["id"], blocked["chat_id"], fine["chat_id"]) == (nid, CHAT, OTHER)
        call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN, _at(CHAT))
        _deliver(conn, nid, nid, OTHER)
    three = _queue(conn)
    assert _claims(conn) == [(three, CHAT), (three, OTHER)]


def _refusing(conn):
    status, body = call(conn, "GET", "/api/telegram/chats", TELEGRAM_TOKEN)
    assert status == 200
    return {c["chat_id"]: c["refusing"] for c in body["chats"]}


def test_five_chat_wide_refusals_mark_the_chat_refusing(conn):
    _link(conn, OTHER)

    def send_one(refuse_in_chat):
        nid = _queue(conn)
        for chat_id in (CHAT, OTHER):
            if chat_id == refuse_in_chat:
                call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN, _at(chat_id))
            else:
                _deliver(conn, nid, nid, chat_id)

    for _ in range(4):
        send_one(CHAT)
    assert _refusing(conn) == {CHAT: False, OTHER: False}
    send_one(CHAT)
    assert _refusing(conn) == {CHAT: True, OTHER: False}
    # a drop (mute, quiet suppression) is not an answer from Telegram either way
    _set(conn, {"kinds": {"report": "off"}})
    _queue_kind(conn, "report")
    assert _claim(conn) is None
    assert _refusing(conn) == {CHAT: True, OTHER: False}
    status, row = call(conn, "PATCH", f"/api/telegram/chats/{CHAT}", PANEL_TOKEN,
                       {"muted": True})
    assert (status, row["refusing"]) == (200, True)
    call(conn, "PATCH", f"/api/telegram/chats/{CHAT}", PANEL_TOKEN, {"muted": False})
    send_one(None)
    assert _refusing(conn) == {CHAT: False, OTHER: False}
    # nothing is unlinked on its own
    assert set(_refusing(conn)) == {CHAT, OTHER}


def test_threads_are_per_chat(conn):
    _link(conn, OTHER)
    first = _step(conn, "first")
    assert _claims(conn) == [(first, CHAT), (first, OTHER)]
    _deliver(conn, first, 10)
    progress = _step(conn, "progress")
    done = _step(conn, "final_ok")
    # the first chat's backlog becomes its newest step; the other chat's first is still out
    claimed = _claim(conn)
    assert (claimed["id"], claimed["chat_id"], claimed["thread_message_id"]) == (done, CHAT, 10)
    assert _stored(conn, progress)["suppressed_at"] is not None
    assert _stored(conn, progress, OTHER)["suppressed_at"] is None
    assert _claim(conn) is None
    _deliver(conn, done, 11)
    _deliver(conn, first, 20, OTHER)
    claimed = _claim(conn)
    assert (claimed["id"], claimed["chat_id"], claimed["thread_message_id"]) == (done, OTHER, 20)
    assert _stored(conn, progress, OTHER)["suppressed_at"] is not None
    _deliver(conn, done, 21, OTHER)
    assert (_stored(conn, done)["telegram_message_id"],
            _stored(conn, done, OTHER)["telegram_message_id"]) == (11, 21)
    assert _claim(conn) is None


def test_health_counts_undelivered_deliveries(conn):
    _link(conn, OTHER)
    nid = _queue(conn)
    assert call(conn, "GET", "/api/health", None)[1]["outbox_undelivered"] == 2
    _claim(conn)
    _deliver(conn, nid, 1)
    assert call(conn, "GET", "/api/health", None)[1]["outbox_undelivered"] == 1
    _claim(conn)
    call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN, _at(OTHER))
    body = call(conn, "GET", "/api/health", None)[1]
    assert (body["outbox_undelivered"], body["outbox_oldest_age_seconds"]) == (0, None)
    # a notice no chat gets is no backlog
    conn.execute("DELETE FROM telegram_chats")
    conn.commit()
    _queue(conn)
    assert call(conn, "GET", "/api/health", None)[1]["outbox_undelivered"] == 0


def _asking_session(conn):
    mid = conn.execute(
        "INSERT INTO machines (name, state) VALUES ('m', 'active') RETURNING id"
    ).fetchone()["id"]
    sids = [conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
        "VALUES (%s, 'platform', '/x', 'needs_input', 't') RETURNING id",
        (mid,),
    ).fetchone()["id"] for _ in range(2)]
    conn.commit()
    return sids


def test_prompts_and_replies_key_on_chat_and_message(conn):
    _link(conn, OTHER)
    one, two = _asking_session(conn)
    for chat_id, sid, marker in ((CHAT, one, 1), (OTHER, two, 2)):
        body = {"chat_id": chat_id, "telegram_message_id": 501, "session_id": sid,
                "marker_id": marker}
        assert call(conn, "POST", "/api/telegram/prompts", TELEGRAM_TOKEN, body)[0] == 201
    for chat_id, sid, marker in ((CHAT, one, 1), (OTHER, two, 2)):
        status, target = call(conn, "GET", f"/api/telegram/messages/{chat_id}/501",
                              TELEGRAM_TOKEN)
        assert (status, target["session_id"], target["other_prompt"]) == (
            200, sid, {"marker_id": marker})
    nid, _ = db.insert_notification(conn, "T", "x", session_id=two)
    conn.commit()
    _claim(conn)
    _deliver(conn, nid, 600)
    status, target = call(conn, "GET", f"/api/telegram/messages/{CHAT}/600", TELEGRAM_TOKEN)
    assert (status, target["session_id"], target["other_prompt"]) == (200, two, None)
    assert call(conn, "GET", f"/api/telegram/messages/{OTHER}/600", TELEGRAM_TOKEN)[0] == 404
    # the notice's own message id column, of rows written before deliveries, is not read
    conn.execute("UPDATE notifications SET telegram_message_id = 700 WHERE id = %s", (nid,))
    conn.commit()
    assert call(conn, "GET", f"/api/telegram/messages/{CHAT}/700", TELEGRAM_TOKEN)[0] == 404
    assert call(conn, "GET", f"/api/telegram/messages/{2**63}/600", TELEGRAM_TOKEN)[0] == 404
    no_chat = {"telegram_message_id": 502, "session_id": one, "marker_id": 1}
    assert call(conn, "POST", "/api/telegram/prompts", TELEGRAM_TOKEN, no_chat) == (
        400, {"detail": "chat_id must be a chat id"})


def test_test_notice_counts_its_chats(conn, monkeypatch):
    _link(conn, OTHER)
    _link(conn, 1003, muted=True)
    status, body = call(conn, "POST", "/api/telegram/test", PANEL_TOKEN)
    assert (status, body) == (200, {"chats": 2})
    rows = conn.execute("SELECT chat_id, title, text FROM notifications ORDER BY id").fetchall()
    conn.rollback()
    assert [tuple(r.values()) for r in rows] == [
        (None, "ℹ️ Test message · Mooring", "Notices from Mooring arrive in this chat.")]
    assert [c for _, c in _claims(conn)] == [CHAT, OTHER]
    assert call(conn, "POST", "/api/telegram/test", TELEGRAM_TOKEN) == (
        403, {"detail": "Only the panel can do this"})
    conn.execute("DELETE FROM telegram_chats")
    conn.commit()
    assert call(conn, "POST", "/api/telegram/test", PANEL_TOKEN) == (200, {"chats": 0})


OTHER = 1002


def _bind(conn, sid, topic, chat_id=CHAT):
    conn.execute(
        "INSERT INTO telegram_topics (chat_id, session_id, message_thread_id) VALUES (%s, %s, %s)",
        (chat_id, sid, topic),
    )
    conn.commit()


def _notice(conn, sid, kind):
    nid, _ = db.insert_notification(conn, "T", "x", session_id=sid, kind=kind)
    conn.commit()
    return nid


def test_claim_answers_a_null_topic_for_machine_and_chat_notices(conn):
    sid = session(conn)
    _notice(conn, None, "machine_down")
    assert _claim(conn)["topic"] is None
    _notice(conn, None, None)
    assert _claim(conn)["topic"] is None
    _notice(conn, None, "command_not_done")
    assert _claim(conn)["topic"] is None
    _notice(conn, sid, "machine_down")
    assert _claim(conn)["topic"] is None


def test_claim_answers_the_topic_of_a_session_notice(conn):
    sid = session(conn, title="Fix login")
    _notice(conn, sid, "needs_input")
    assert _claim(conn)["topic"] == {"message_thread_id": None, "name": "Fix login"}
    _bind(conn, sid, 77)
    _notice(conn, sid, "needs_input")
    assert _claim(conn)["topic"] == {"message_thread_id": 77, "name": "Fix login"}


def test_claim_topic_is_per_chat(conn):
    _link(conn, OTHER)
    sid = session(conn)
    _bind(conn, sid, 77)
    _notice(conn, sid, "needs_input")
    rows = {}
    for _ in range(2):
        row = _claim(conn)
        rows[row["chat_id"]] = row["topic"]["message_thread_id"]
    assert rows == {CHAT: 77, OTHER: None}


def test_a_silent_claim_carries_the_topic_too(conn):
    sid = session(conn)
    _set(conn, {"kinds": {"paused": "silent"}})
    _notice(conn, sid, "paused")
    row = _claim(conn)
    assert row["silent"] is True
    assert row["topic"] == {"message_thread_id": None, "name": f"Session {sid}"}


def test_an_archived_sessions_notice_goes_to_the_main_chat(conn):
    sid = session(conn, state="ended")
    _notice(conn, sid, "command_not_done")
    assert archive(conn, sid)[0] == 200
    assert _claim(conn)["topic"] is None


# --- a report's full summary ---

GH_TOKEN = "ghp" + "_" + "A0" * 18
LONG_REPORT = "# Done\n" + "One line of the summary.\n" * 40  # over the 600-character quote


def _report_notice(conn, sid, report, quote=None):
    """A session that stored `report`, and its report notice with the quote cut from it."""
    conn.execute("UPDATE sessions SET report = %s WHERE id = %s", (report, sid))
    nid, _ = db.insert_notification(
        conn, "Done", "", session_id=sid, kind="report",
        quote=notify.quote_of(report) if quote is None else quote)
    conn.commit()
    return nid


def test_a_report_whose_quote_was_cut_carries_its_full_summary(conn):
    sid = session(conn)
    nid = _report_notice(conn, sid, LONG_REPORT)
    row = _claim(conn)
    assert (row["id"], row["document"]) == (nid, LONG_REPORT)
    assert row["quote"].endswith("...") and len(row["quote"]) < len(LONG_REPORT)


def test_a_report_that_fits_its_quote_carries_no_document(conn):
    sid = session(conn)
    _report_notice(conn, sid, "x" * notify.REPORT_EXCERPT_CHARS)
    assert _claim(conn)["document"] is None


def test_other_notices_carry_no_document(conn):
    sid = session(conn)
    conn.execute("UPDATE sessions SET report = %s WHERE id = %s", (LONG_REPORT, sid))
    conn.commit()
    _notice(conn, sid, "needs_input")
    assert _claim(conn)["document"] is None
    _queue(conn)
    assert _claim(conn)["document"] is None


def test_a_later_report_never_follows_an_older_notice(conn):
    sid = session(conn)
    _report_notice(conn, sid, LONG_REPORT)
    conn.execute("UPDATE sessions SET report = %s WHERE id = %s", ("Newer " + LONG_REPORT, sid))
    conn.commit()
    assert _claim(conn)["document"] is None


def test_a_silent_report_carries_its_document_too(conn):
    _set(conn, {"kinds": {"report": "silent"}})
    sid = session(conn)
    _report_notice(conn, sid, LONG_REPORT)
    row = _claim(conn)
    assert row["silent"] is True and row["document"] == LONG_REPORT


def test_a_reported_summary_reaches_the_claim_whole_with_its_secrets_hidden(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    summary = f"Pushed with {GH_TOKEN}.\n" + LONG_REPORT
    assert post_events(conn, token, item(sid, "wm.report", status="done",
                                         summary=summary))[0] == 200
    row = _claim(conn)
    while row["kind"] != "report":  # a start leaves notices of its own
        call(conn, "POST", f"/api/outbox/{row['id']}/delivered", TELEGRAM_TOKEN, _at())
        row = _claim(conn)
    assert row["document"] == f"Pushed with {MARK}.\n" + LONG_REPORT
    assert GH_TOKEN not in str(row)
