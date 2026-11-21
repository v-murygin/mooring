from helpers import TELEGRAM_TOKEN, call, make_machine

from wm_core import db, outbox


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
