from datetime import UTC, datetime, timedelta

from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call, make_machine

from wm_core import auth, db, outbox, push

# 12:00 in the owner's zone, so a 00:00-23:59 quiet window contains it.
T0 = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
P256DH = "B" * 87
AUTH = "a" * 22
SUBS = "/api/push/subscriptions"


def _body(endpoint="https://push.example.com/abc", **over):
    return {"endpoint": endpoint, "keys": {"p256dh": P256DH, "auth": AUTH}, "label": "iPhone",
            **over}


def _sub(conn, n=1):
    ids = []
    for i in range(n):
        ids.append(push.upsert_subscription(conn, _body(f"https://push.example.com/{i}")))
    conn.commit()
    return ids


def _note(conn, *, age=timedelta(0), **kw):
    nid, _ = db.insert_notification(conn, "T", "x", **kw)
    conn.execute("UPDATE notifications SET created_at = %s WHERE id = %s", (T0 - age, nid))
    conn.commit()
    return nid


def _done(conn, nid):
    row = conn.execute("SELECT push_done_at FROM notifications WHERE id = %s", (nid,)).fetchone()
    return row["push_done_at"] is not None


def test_upsert_by_endpoint(conn):
    status, first = call(conn, "POST", SUBS, PANEL_TOKEN, _body())
    assert status == 201
    new_keys = {"p256dh": "C" * 87, "auth": "b" * 22}
    status, second = call(conn, "POST", SUBS, PANEL_TOKEN, _body(keys=new_keys, label="Mac"))
    assert status == 201 and second["id"] == first["id"]
    rows = conn.execute("SELECT * FROM push_subscriptions").fetchall()
    assert len(rows) == 1
    assert (rows[0]["p256dh"], rows[0]["auth"], rows[0]["label"]) == ("C" * 87, "b" * 22, "Mac")
    _, machine_token = make_machine(conn, "m1")
    assert call(conn, "POST", SUBS, machine_token, _body())[0] == 403


def test_subscription_validation(conn):
    bad = [
        _body("http://push.example.com/abc"),
        _body("https://push.example.com/" + "a" * 1100),
        _body(keys={"p256dh": "B" * 86, "auth": AUTH}),
        _body(keys={"p256dh": P256DH, "auth": "a" * 21}),
        _body(keys={"p256dh": "B" * 86 + "+", "auth": AUTH}),
        _body(label="x\x00y"),
        _body("https://push.example.com/a\x00b"),
        {"endpoint": "https://push.example.com/abc"},
    ]
    for body in bad:
        assert call(conn, "POST", SUBS, PANEL_TOKEN, body)[0] == 400, body
    assert conn.execute("SELECT count(*) AS n FROM push_subscriptions").fetchone()["n"] == 0


def test_list_hides_keys(conn):
    call(conn, "POST", SUBS, PANEL_TOKEN, _body())
    status, body = call(conn, "GET", SUBS, PANEL_TOKEN)
    assert status == 200
    (sub,) = body["subscriptions"]
    assert sub["endpoint_host"] == "push.example.com"
    assert set(sub) == {"id", "endpoint_host", "label", "created_at", "last_ok_at", "failures"}
    assert P256DH not in str(body) and "/abc" not in str(body)


def test_delete_subscription_204_then_404(conn):
    _, made = call(conn, "POST", SUBS, PANEL_TOKEN, _body())
    path = f"{SUBS}/{made['id']}"
    assert call(conn, "DELETE", path, PANEL_TOKEN)[0] == 204
    assert call(conn, "DELETE", path, PANEL_TOKEN)[0] == 404


def test_push_claim_returns_row_with_subscriptions(conn):
    ids = _sub(conn, 2)
    nid = _note(conn)
    got = outbox.push_claim(conn, T0)
    assert got["notification"]["id"] == nid
    assert [s["id"] for s in got["subscriptions"]] == ids
    assert set(got["subscriptions"][0]) == {"id", "endpoint", "p256dh", "auth"}
    status, body = call(conn, "POST", "/api/outbox/push/claim", PANEL_TOKEN)
    assert status == 200 and body == {"notification": None}  # leased just now (real clock)


def test_push_claim_ignores_rows_older_than_ten_minutes(conn):
    _sub(conn)
    old = _note(conn, age=timedelta(minutes=11))
    assert outbox.push_claim(conn, T0) == {"notification": None}
    assert _done(conn, old)
    fresh = _note(conn, age=timedelta(minutes=9))
    assert outbox.push_claim(conn, T0)["notification"]["id"] == fresh


def test_push_claim_after_a_deploy_onto_old_rows_answers_the_fresh_one_at_once(conn):
    # months of Telegram rows the push lane never saw: none is pushed, and the first claim
    # does not walk them SUPPRESS_LIMIT at a time while a fresh row waits behind them
    _sub(conn)
    for _ in range(outbox.SUPPRESS_LIMIT + 5):
        db.insert_notification(conn, "T", "x")
    conn.execute("UPDATE notifications SET created_at = %s", (T0 - timedelta(days=30),))
    conn.commit()
    fresh = _note(conn)
    assert outbox.push_claim(conn, T0)["notification"]["id"] == fresh
    left = conn.execute(
        "SELECT count(*) AS n FROM notifications WHERE push_done_at IS NULL AND id <> %s",
        (fresh,)).fetchone()["n"]
    assert left == 0


def test_push_claim_skips_silent_and_off_and_quiet(conn):
    _sub(conn)
    call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN,
         {"kinds": {"report": "off"}})
    silent = _note(conn, silent=True)
    off = _note(conn, kind="report")
    assert outbox.push_claim(conn, T0) == {"notification": None}
    assert _done(conn, silent) and _done(conn, off)
    call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN,
         {"quiet": {"start": "00:00", "end": "23:59"}})
    quiet = _note(conn)
    assert outbox.push_claim(conn, T0) == {"notification": None}
    assert _done(conn, quiet)


def test_push_claim_skips_suppressed(conn):
    _sub(conn)
    nid = _note(conn)
    conn.execute("UPDATE notifications SET suppressed_at = %s WHERE id = %s", (T0, nid))
    conn.commit()
    assert outbox.push_claim(conn, T0) == {"notification": None}
    assert _done(conn, nid)


def test_push_claim_without_subscriptions_marks_done(conn):
    nid = _note(conn)
    assert outbox.push_claim(conn, T0) == {"notification": None}
    assert _done(conn, nid)


def test_push_lease_60s(conn):
    _sub(conn)
    nid = _note(conn)
    assert outbox.push_claim(conn, T0)["notification"]["id"] == nid
    assert outbox.push_claim(conn, T0 + timedelta(seconds=59)) == {"notification": None}
    assert outbox.push_claim(conn, T0 + timedelta(seconds=61))["notification"]["id"] == nid


def test_pushed_deletes_gone_and_counts_failures(conn):
    a, b, c = _sub(conn, 3)
    nid = _note(conn)
    outbox.push_claim(conn, T0)
    conn.execute("UPDATE push_subscriptions SET failures = 5 WHERE id = %s", (a,))
    conn.execute("UPDATE push_subscriptions SET failures = 19 WHERE id = %s", (c,))
    conn.commit()
    status, _ = call(conn, "POST", f"/api/outbox/{nid}/pushed", PANEL_TOKEN,
                     {"ok": [a], "gone": [b], "failed": [c]})
    assert status == 200 and _done(conn, nid)
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM push_subscriptions").fetchall()}
    assert set(rows) == {a}  # b gone, c hit its 20th failure
    assert rows[a]["failures"] == 0 and rows[a]["last_ok_at"] is not None
    d = _sub(conn, 1)[0]
    outbox.mark_pushed(conn, nid, [], [], [d], T0)
    assert conn.execute(
        "SELECT failures FROM push_subscriptions WHERE id = %s", (d,)
    ).fetchone()["failures"] == 1
    assert call(conn, "POST", "/api/outbox/999/pushed", PANEL_TOKEN, {})[0] == 404
    assert call(conn, "POST", f"/api/outbox/{nid}/pushed", PANEL_TOKEN,
                {"ok": ["x"]})[0] == 400


def test_push_claim_does_not_touch_telegram_columns(conn):
    _sub(conn)
    nid = _note(conn)
    before = conn.execute(
        "SELECT claimed_at, delivered_at FROM notifications WHERE id = %s", (nid,)
    ).fetchone()
    outbox.push_claim(conn, T0)
    outbox.mark_pushed(conn, nid, [], [], [], T0)
    conn.commit()
    after = conn.execute(
        "SELECT claimed_at, delivered_at FROM notifications WHERE id = %s", (nid,)
    ).fetchone()
    assert after == before == {"claimed_at": None, "delivered_at": None}


def test_lookup_found_and_not_found(conn):
    _, made = call(conn, "POST", SUBS, PANEL_TOKEN, _body())
    status, got = call(conn, "POST", SUBS + "/lookup", PANEL_TOKEN,
                       {"endpoint": "https://push.example.com/abc"})
    assert status == 200
    assert got == {"subscription": {"id": made["id"], "endpoint": "https://push.example.com/abc",
                                    "p256dh": P256DH, "auth": AUTH}}
    assert call(conn, "POST", SUBS + "/lookup", PANEL_TOKEN,
                {"endpoint": "https://push.example.com/other"})[0] == 404


def test_lookup_refused_to_machine_token_and_bad_endpoint(conn):
    _, machine_token = make_machine(conn, "m1")
    path = SUBS + "/lookup"
    assert call(conn, "POST", path, machine_token, {"endpoint": "https://x.example/a"})[0] == 403
    for endpoint in ("https://x.example/a\x00b", "https://x.example/" + "a" * 1100, 5, None):
        assert call(conn, "POST", path, PANEL_TOKEN, {"endpoint": endpoint})[0] == 400


def test_the_push_claim_answer_carries_the_quote(conn):
    _sub(conn)
    nid, _ = db.insert_notification(conn, "Fix login bug has a question", "", quote="Which one?")
    conn.execute("UPDATE notifications SET created_at = %s WHERE id = %s", (T0, nid))
    conn.commit()
    got = outbox.push_claim(conn, T0)["notification"]
    assert (got["id"], got["text"], got["quote"]) == (nid, "", "Which one?")


def test_push_skips_progress_steps(conn):
    _sub(conn)
    key = "watchdog:command:7"
    first = _note(conn, kind="watchdog", thread_key=key, thread_step="first")
    progress = _note(conn, kind="watchdog", thread_key=key, thread_step="progress")
    done = _note(conn, kind="watchdog", thread_key=key, thread_step="final_ok")
    assert outbox.push_claim(conn, T0)["notification"]["id"] == first
    outbox.mark_pushed(conn, first, [], [], [], T0)
    assert outbox.push_claim(conn, T0)["notification"]["id"] == done
    assert _done(conn, progress)


def test_a_collapsed_telegram_backlog_still_pushes_the_first_step(conn):
    _sub(conn)
    conn.execute("INSERT INTO telegram_chats (chat_id, title, linked_by) VALUES (1001, 't', 'panel')")
    key = "watchdog:command:7"
    first = _note(conn, kind="watchdog", thread_key=key, thread_step="first")
    _note(conn, kind="watchdog", thread_key=key, thread_step="progress")
    done = _note(conn, kind="watchdog", thread_key=key, thread_step="final_ok")
    # Telegram was down: its claim takes the newest step and drops the two before it
    assert outbox.claim(conn, T0)["id"] == done
    conn.commit()
    assert outbox.push_claim(conn, T0)["notification"]["id"] == first
    outbox.mark_pushed(conn, first, [], [], [], T0)
    assert outbox.push_claim(conn, T0)["notification"]["id"] == done


def test_push_skips_a_notice_to_one_chat(conn):
    # "This chat is linked" means nothing in a browser; the owner did it in the panel
    _sub(conn)
    conn.execute("INSERT INTO telegram_chats (chat_id, title, linked_by) VALUES (1001, 't', 'panel')")
    to_chat = _note(conn, chat_id=1001)
    to_all = _note(conn)
    assert outbox.push_claim(conn, T0)["notification"]["id"] == to_all
    assert _done(conn, to_chat)


def test_every_web_push_route_answers_only_the_panel(conn):
    # the subscriptions' keys and the push lane are the panel's; a telegram token holds
    # `owner` and `read` too, and a machine token still gets its scope error
    push_lane = [r for r in outbox.ROUTES if "/push" in r.pattern.pattern]
    routes = push.ROUTES + push_lane
    paths = [(r.method, r.pattern.pattern.replace(r"(?P<id>\d+)", "1"), r.scope) for r in routes]
    assert sorted((m, p) for m, p, _ in paths) == [
        ("DELETE", "/api/push/subscriptions/1"),
        ("GET", "/api/push/subscriptions"),
        ("POST", "/api/outbox/1/pushed"),
        ("POST", "/api/outbox/push/claim"),
        ("POST", "/api/push/subscriptions"),
        ("POST", "/api/push/subscriptions/lookup"),
    ]
    _, machine = make_machine(conn, "m1")
    for method, path, scope in paths:
        assert call(conn, method, path, TELEGRAM_TOKEN, {}) == (
            403, {"detail": auth.PANEL_ONLY}), path
        assert call(conn, method, path, machine, {}) == (
            403, {"detail": f"{scope} scope required"}), path
        assert call(conn, method, path, PANEL_TOKEN, {})[1] != {"detail": auth.PANEL_ONLY}, path
