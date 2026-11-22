from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from helpers import TELEGRAM_TOKEN, call, make_machine

from wm_core import db, outbox, scheduler


def _queue(conn):
    nid, _ = db.insert_notification(conn, "T", "x", session_id=None)
    conn.commit()
    return nid


def test_claim_then_delivered_stores_the_telegram_message_id(conn):
    nid = _queue(conn)
    status, body = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    assert status == 200 and body["notification"]["id"] == nid
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}
    status, body = call(
        conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN,
        {"telegram_message_id": 4242},
    )
    assert status == 200 and body["notification"]["telegram_message_id"] == 4242
    assert body["notification"]["delivered_at"] is not None
    stamp = body["notification"]["delivered_at"]
    status, body = call(
        conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN,
        {"telegram_message_id": 1},
    )
    assert status == 200
    assert body["notification"]["telegram_message_id"] == 4242
    assert body["notification"]["delivered_at"] == stamp
    assert call(conn, "POST", "/api/outbox/999/delivered", TELEGRAM_TOKEN, {})[0] == 404
    bad = call(
        conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN,
        {"telegram_message_id": "x"},
    )
    assert bad[0] == 400


def test_release_returns_the_row_to_the_queue(conn):
    nid = _queue(conn)
    call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    status, body = call(conn, "POST", f"/api/outbox/{nid}/release", TELEGRAM_TOKEN)
    assert status == 200 and body["notification"]["claimed_at"] is None
    status, body = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    assert body["notification"]["id"] == nid
    call(conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN, {})
    status, body = call(conn, "POST", f"/api/outbox/{nid}/release", TELEGRAM_TOKEN)
    assert status == 200
    assert body["notification"]["delivered_at"] is not None
    assert body["notification"]["claimed_at"] is not None
    assert call(conn, "POST", "/api/outbox/999/release", TELEGRAM_TOKEN)[0] == 404


def test_claim_needs_read_scope(conn):
    assert call(conn, "POST", "/api/outbox/claim", None)[0] == 401
    _, token = make_machine(conn, "m1")
    status, body = call(conn, "POST", "/api/outbox/claim", token)
    assert (status, body) == (403, {"detail": "read scope required"})


def _age_claim(conn, nid, seconds):
    conn.execute(
        "UPDATE notifications SET claimed_at = now() - make_interval(secs => %s) WHERE id = %s",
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
    status, body = call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN)
    assert status == 200 and body["notification"]["refused_at"] is not None
    stamp = body["notification"]["refused_at"]
    status, body = call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN)
    assert status == 200 and body["notification"]["refused_at"] == stamp
    _age_claim(conn, nid, outbox.LEASE_SECONDS + 5)
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}
    call(conn, "POST", f"/api/outbox/{nid}/release", TELEGRAM_TOKEN)
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1] == {"notification": None}
    assert call(conn, "POST", "/api/outbox/999/refused", TELEGRAM_TOKEN)[0] == 404


def test_health_counts_a_refused_row_as_no_backlog(conn):
    refused = _queue(conn)
    call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    call(conn, "POST", f"/api/outbox/{refused}/refused", TELEGRAM_TOKEN)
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
    _, body = call(conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN, {})
    before = body["notification"]
    status, body = call(conn, "POST", f"/api/outbox/{nid}/refused", TELEGRAM_TOKEN)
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


def _stored(conn, nid):
    row = conn.execute("SELECT * FROM notifications WHERE id = %s", (nid,)).fetchone()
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
        "SELECT id FROM notifications WHERE suppressed_at IS NOT NULL ORDER BY id"
    ).fetchall()
    conn.rollback()
    assert [r["id"] for r in suppressed] == off[:outbox.SUPPRESS_LIMIT]
    assert _claim(conn)["id"] == wanted
    assert _stored(conn, off[-1])["suppressed_at"] is not None


def test_claim_and_push_claim_answer_carry_the_quote(conn):
    nid, _ = db.insert_notification(conn, "Fix login bug has a question", "", quote="Which one?")
    plain, _ = db.insert_notification(conn, "T", "x")
    conn.commit()
    status, body = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)
    assert (status, body["notification"]["id"], body["notification"]["quote"]) == (
        200, nid, "Which one?")
    call(conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN, {})
    assert call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1]["notification"]["quote"] is None
    assert plain


def _step(conn, step, *, key="watchdog:command:7", kind="watchdog"):
    nid, _ = db.insert_notification(
        conn, step, "x", kind=kind, thread_key=key, thread_step=step
    )
    conn.commit()
    return nid


def _deliver(conn, nid, message_id):
    status, _ = call(conn, "POST", f"/api/outbox/{nid}/delivered", TELEGRAM_TOKEN,
                     {"telegram_message_id": message_id})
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
    assert (claimed["id"], claimed["thread_step"]) == (done, "final_ok")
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
