"""The notification outbox: Telegram leases a row, sends it, then acknowledges, releases
or refuses it."""

import re
from datetime import timedelta

from . import http, tgsettings

# A lease older than this is taken back by the next claim: the consumer that held it
# died between claim and ack, release or refusal.
LEASE_SECONDS = 300
# The most rows one claim marks suppressed before it answers None; the next claim goes on.
SUPPRESS_LIMIT = 50
# The push lane: a row older than this is never pushed (no storm after a deploy or an
# outage), a push lease older than this is taken back, and a subscription is dropped at this
# many failures in a row.
PUSH_MAX_AGE_SECONDS = 600
PUSH_LEASE_SECONDS = 60
PUSH_MAX_FAILURES = 20


def claim(conn, now) -> dict | None:
    """Lease the oldest row that is neither delivered nor refused and is unleased or
    leased more than LEASE_SECONDS ago. `delivered_at` is the caller's to set after a
    send succeeds; `release` gives the lease back after one fails.

    A row of a thread (one action's steps, one message) is offered only when no older step
    of it is still out, and then the thread's NEWEST undelivered step is leased in its place
    and the older ones are marked delivered and suppressed: a backlog becomes one message
    showing the latest state. The answer's `thread_message_id` is the Telegram message the
    thread's delivered steps ended on, or None.

    The Telegram settings apply here: a row of a kind set `off` is marked delivered and
    suppressed and the next row is taken; a row the settings make silent comes back with
    `silent` true, its stored flag unchanged."""
    settings = tgsettings.load(conn)
    for _ in range(SUPPRESS_LIMIT):
        due = conn.execute(
            "SELECT id, thread_key FROM notifications n "
            "WHERE delivered_at IS NULL AND refused_at IS NULL "
            "AND (claimed_at IS NULL OR claimed_at < %s) "
            "AND (thread_key IS NULL OR NOT EXISTS (SELECT 1 FROM notifications o "
            "WHERE o.thread_key = n.thread_key AND o.id < n.id "
            "AND o.delivered_at IS NULL AND o.refused_at IS NULL)) "
            "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED",
            (now - timedelta(seconds=LEASE_SECONDS),),
        ).fetchone()
        if due is None:
            return None
        nid = due["id"] if due["thread_key"] is None else _newest_step(conn, due["thread_key"], now)
        row = conn.execute(
            "UPDATE notifications SET claimed_at = %s WHERE id = %s RETURNING *", (now, nid)
        ).fetchone()
        row["thread_message_id"] = _thread_message_id(conn, row["thread_key"])
        decision = tgsettings.effective(row, settings, now)
        if decision == "send":
            return row
        if decision == "silent":
            return {**row, "silent": True}
        conn.execute(
            "UPDATE notifications SET delivered_at = %(now)s, suppressed_at = %(now)s "
            "WHERE id = %(id)s",
            {"now": now, "id": row["id"]},
        )
    return None


def _newest_step(conn, thread_key: str, now) -> int:
    """The id of the thread's newest undelivered step; the older undelivered steps are
    marked delivered and suppressed. Locks in id order, the order every claim takes."""
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM notifications WHERE thread_key = %s "
        "AND delivered_at IS NULL AND refused_at IS NULL ORDER BY id FOR UPDATE",
        (thread_key,),
    ).fetchall()]
    conn.execute(
        "UPDATE notifications SET delivered_at = %(now)s, suppressed_at = %(now)s "
        "WHERE id = ANY(%(ids)s)",
        {"now": now, "ids": ids[:-1]},
    )
    return ids[-1]


def _thread_message_id(conn, thread_key: str | None) -> int | None:
    if thread_key is None:
        return None
    row = conn.execute(
        "SELECT telegram_message_id FROM notifications WHERE thread_key = %s "
        "AND delivered_at IS NOT NULL AND telegram_message_id IS NOT NULL "
        "ORDER BY id DESC LIMIT 1",
        (thread_key,),
    ).fetchone()
    return None if row is None else row["telegram_message_id"]


def mark_delivered(conn, notification_id: int, telegram_message_id: int | None, now) -> bool:
    """Idempotent: a second ack changes nothing. False only when the row does not exist."""
    conn.execute(
        "UPDATE notifications SET delivered_at = %s, telegram_message_id = %s "
        "WHERE id = %s AND delivered_at IS NULL",
        (now, telegram_message_id, notification_id),
    )
    return _exists(conn, notification_id)


def release(conn, notification_id: int) -> bool:
    """Clear the lease of an undelivered row, never of a delivered one."""
    conn.execute(
        "UPDATE notifications SET claimed_at = NULL WHERE id = %s AND delivered_at IS NULL",
        (notification_id,),
    )
    return _exists(conn, notification_id)


def refuse(conn, notification_id: int, now) -> bool:
    """Mark a row Telegram refuses for good, so no claim offers it again. Idempotent,
    and a delivered row is never changed. False only when the row does not exist."""
    conn.execute(
        "UPDATE notifications SET refused_at = %s "
        "WHERE id = %s AND delivered_at IS NULL AND refused_at IS NULL",
        (now, notification_id),
    )
    return _exists(conn, notification_id)


def push_claim(conn, now) -> dict:
    """Lease the oldest row the push sender has not finished and answer it with every
    subscription. The push lane is independent of Telegram's: it reads and writes only
    `push_claimed_at` and `push_done_at`. A row that will never be pushed (older than
    PUSH_MAX_AGE_SECONDS, suppressed, a thread's `progress` step, not `send` by the Telegram
    settings now, or no subscription exists) is marked done and the next one is taken, at most SUPPRESS_LIMIT
    times per call."""
    settings = tgsettings.load(conn)
    subscriptions = conn.execute(
        "SELECT id, endpoint, p256dh, auth FROM push_subscriptions ORDER BY id"
    ).fetchall()
    oldest = now - timedelta(seconds=PUSH_MAX_AGE_SECONDS)
    # Every row too old to push is done in one statement: the first claims after the deploy
    # onto months of rows must not walk them SUPPRESS_LIMIT at a time while fresh ones wait.
    conn.execute(
        "UPDATE notifications SET push_done_at = %s "
        "WHERE push_done_at IS NULL AND created_at <= %s",
        (now, oldest),
    )
    for _ in range(SUPPRESS_LIMIT):
        row = conn.execute(
            "UPDATE notifications SET push_claimed_at = %(now)s WHERE id = ("
            "SELECT id FROM notifications WHERE push_done_at IS NULL "
            "AND (push_claimed_at IS NULL OR push_claimed_at < %(stale)s) "
            "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *",
            {"now": now, "stale": now - timedelta(seconds=PUSH_LEASE_SECONDS)},
        ).fetchone()
        if row is None:
            return {"notification": None}
        if (
            subscriptions
            and row["created_at"] > oldest
            and row["suppressed_at"] is None
            and row["thread_step"] != "progress"
            and tgsettings.effective(row, settings, now) == "send"
        ):
            return {"notification": row, "subscriptions": subscriptions}
        conn.execute(
            "UPDATE notifications SET push_done_at = %s WHERE id = %s", (now, row["id"])
        )
    return {"notification": None}


def mark_pushed(
    conn, notification_id: int, ok: list[int], gone: list[int], failed: list[int], now
) -> bool:
    """Finish a push: `gone` subscriptions are deleted, `ok` ones reset their failure count,
    `failed` ones count a failure and are deleted at PUSH_MAX_FAILURES. Idempotent for the
    row's done stamp. False only when the row does not exist."""
    conn.execute(
        "UPDATE notifications SET push_done_at = %s WHERE id = %s AND push_done_at IS NULL",
        (now, notification_id),
    )
    conn.execute("DELETE FROM push_subscriptions WHERE id = ANY(%s)", (gone,))
    conn.execute(
        "UPDATE push_subscriptions SET last_ok_at = %s, failures = 0 WHERE id = ANY(%s)",
        (now, ok),
    )
    conn.execute(
        "UPDATE push_subscriptions SET failures = failures + 1 WHERE id = ANY(%s)", (failed,)
    )
    conn.execute(
        "DELETE FROM push_subscriptions WHERE id = ANY(%s) AND failures >= %s",
        (failed, PUSH_MAX_FAILURES),
    )
    return _exists(conn, notification_id)


def _exists(conn, notification_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM notifications WHERE id = %s", (notification_id,)
    ).fetchone() is not None


def _row(conn, notification_id: int) -> dict:
    return conn.execute("SELECT * FROM notifications WHERE id = %s", (notification_id,)).fetchone()


def _claim_route(ctx):
    return 200, {"notification": claim(ctx.conn, ctx.now)}


def _delivered_route(ctx):
    nid = http.path_id(ctx.params["id"])
    message_id = ctx.body.get("telegram_message_id")
    if message_id is not None and (isinstance(message_id, bool) or not isinstance(message_id, int)):
        raise http.HttpError(400, "telegram_message_id must be an integer or null")
    if not mark_delivered(ctx.conn, nid, message_id, ctx.now):
        raise http.HttpError(404, "not found")
    return 200, {"notification": _row(ctx.conn, nid)}


def _release_route(ctx):
    nid = http.path_id(ctx.params["id"])
    if not release(ctx.conn, nid):
        raise http.HttpError(404, "not found")
    return 200, {"notification": _row(ctx.conn, nid)}


def _refused_route(ctx):
    nid = http.path_id(ctx.params["id"])
    if not refuse(ctx.conn, nid, ctx.now):
        raise http.HttpError(404, "not found")
    return 200, {"notification": _row(ctx.conn, nid)}


def _id_list(body: dict, name: str) -> list[int]:
    value = body.get(name, [])
    if not isinstance(value, list) or not all(
        isinstance(v, int) and not isinstance(v, bool) and 0 < v < 2**31 for v in value
    ):
        raise http.HttpError(400, f"{name} must be a list of subscription ids")
    return value


def _push_claim_route(ctx):
    return 200, push_claim(ctx.conn, ctx.now)


def _pushed_route(ctx):
    nid = http.path_id(ctx.params["id"])
    ok, gone, failed = (_id_list(ctx.body, n) for n in ("ok", "gone", "failed"))
    if not mark_pushed(ctx.conn, nid, ok, gone, failed, ctx.now):
        raise http.HttpError(404, "not found")
    return 200, {"ok": True}


ROUTES = [
    http.Route("POST", re.compile(r"/api/outbox/push/claim"), "read", _push_claim_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/pushed"), "read", _pushed_route),
    http.Route("POST", re.compile(r"/api/outbox/claim"), "read", _claim_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/delivered"), "read", _delivered_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/release"), "read", _release_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/refused"), "read", _refused_route),
]
