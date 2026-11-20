"""The notification outbox: Telegram leases a row, sends it, then acknowledges or releases."""

import re

from . import http


def claim(conn, now) -> dict | None:
    """Lease the oldest undelivered, unleased row. `delivered_at` is the caller's to set
    after a send succeeds; `release` gives the lease back after one fails."""
    return conn.execute(
        "UPDATE notifications SET claimed_at = %(now)s WHERE id = ("
        "SELECT id FROM notifications WHERE delivered_at IS NULL AND claimed_at IS NULL "
        "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *",
        {"now": now},
    ).fetchone()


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


def _exists(conn, notification_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM notifications WHERE id = %s", (notification_id,)
    ).fetchone() is not None


def _row(conn, notification_id: int) -> dict:
    return conn.execute("SELECT * FROM notifications WHERE id = %s", (notification_id,)).fetchone()


def _claim_route(ctx):
    return 200, {"notification": claim(ctx.conn, ctx.now)}


def _delivered_route(ctx):
    nid = int(ctx.params["id"])
    message_id = ctx.body.get("telegram_message_id")
    if message_id is not None and (isinstance(message_id, bool) or not isinstance(message_id, int)):
        raise http.HttpError(400, "telegram_message_id must be an integer or null")
    if not mark_delivered(ctx.conn, nid, message_id, ctx.now):
        raise http.HttpError(404, "not found")
    return 200, {"notification": _row(ctx.conn, nid)}


def _release_route(ctx):
    nid = int(ctx.params["id"])
    if not release(ctx.conn, nid):
        raise http.HttpError(404, "not found")
    return 200, {"notification": _row(ctx.conn, nid)}


ROUTES = [
    http.Route("POST", re.compile(r"/api/outbox/claim"), "read", _claim_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/delivered"), "read", _delivered_route),
    http.Route("POST", re.compile(r"/api/outbox/(?P<id>\d+)/release"), "read", _release_route),
]
