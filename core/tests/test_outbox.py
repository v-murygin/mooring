from helpers import TELEGRAM_TOKEN, call, make_machine

from wm_core import db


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
