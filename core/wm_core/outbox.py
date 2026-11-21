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


def claim(conn, now) -> dict | None:
    """Lease the oldest row that is neither delivered nor refused and is unleased or
    leased more than LEASE_SECONDS ago. `delivered_at` is the caller's to set after a
    send succeeds; `release` gives the lease back after one fails.

    The Telegram settings apply here: a row of a kind set `off` is marked delivered and
    suppressed and the next row is taken; a row the settings make silent comes back with
    `silent` true, its stored flag unchanged."""
    settings = tgsettings.load(conn)
    for _ in range(SUPPRESS_LIMIT):
        row = conn.execute(
            "UPDATE notifications SET claimed_at = %(now)s WHERE id = ("
            "SELECT id FROM notifications WHERE delivered_at IS NULL AND refused_at IS NULL "
            "AND (claimed_at IS NULL OR claimed_at < %(stale)s) "
            "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *",
            {"now": now, "stale": now - timedelta(seconds=LEASE_SECONDS)},
        ).fetchone()
        if row is None:
            return None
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


ROUTES = [
    http.Route("POST", re.compile(r"/api/outbox/claim"), "read", _claim_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/delivered"), "read", _delivered_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/release"), "read", _release_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/refused"), "read", _refused_route),
]
