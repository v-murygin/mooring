"""The notification outbox: Telegram leases a delivery (one notice to one chat), sends it,
then acknowledges, releases or refuses it. Web push leases the notice itself, and only the
panel may: its claim carries every subscription's keys."""

import re
from datetime import timedelta

from . import auth, http, notify, redact, telegram_bot, telegram_topics, tgsettings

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
    """Lease the oldest delivery that is neither delivered nor refused and is unleased or
    leased more than LEASE_SECONDS ago, and answer it as its notice's fields with the
    delivery's own: `chat_id`, the lease and delivery stamps and `telegram_message_id`.
    `delivered` is the caller's to send after a send succeeds; `release` gives the lease back
    after one fails.

    Threads (one action's steps, one message) are per chat. A step is offered only when no
    older step of its thread is still out in that chat, and then the thread's NEWEST
    undelivered step in that chat is leased in its place and the older ones there are marked
    delivered and suppressed: a backlog becomes one message showing the latest state. When one
    of those older steps was a `first`, a leased `progress` or `final_ok` comes back as a
    `first`, so the bot starts the message over (a `final_fail` already does). The
    answer's `thread_message_id` is the Telegram message the thread's delivered steps ended on
    in that chat, or None.

    The Telegram settings apply here: a delivery of a kind set `off` is marked delivered and
    suppressed and the next one is taken; a notice the settings make silent comes back with
    `silent` true, its stored flag unchanged. A row that is sent or silent carries `topic`:
    None, or for a notice of an open session the chat's bound topic id (or None) and its name;
    and `document`: a report's full summary when its quote was cut (`_document`), else None."""
    settings = tgsettings.load(conn)
    for _ in range(SUPPRESS_LIMIT):
        due = conn.execute(
            "SELECT d.notification_id, d.chat_id, n.thread_key FROM notification_deliveries d "
            "JOIN notifications n ON n.id = d.notification_id "
            "WHERE d.delivered_at IS NULL AND d.refused_at IS NULL "
            "AND (d.claimed_at IS NULL OR d.claimed_at < %s) "
            "AND (n.thread_key IS NULL OR NOT EXISTS (SELECT 1 FROM notification_deliveries od "
            "JOIN notifications o ON o.id = od.notification_id "
            "WHERE o.thread_key = n.thread_key AND od.chat_id = d.chat_id AND o.id < n.id "
            "AND od.delivered_at IS NULL AND od.refused_at IS NULL)) "
            "ORDER BY d.notification_id, d.chat_id LIMIT 1 FOR UPDATE OF d SKIP LOCKED",
            (now - timedelta(seconds=LEASE_SECONDS),),
        ).fetchone()
        if due is None:
            return None
        chat_id = due["chat_id"]
        restart = False
        if due["thread_key"] is None:
            nid = due["notification_id"]
        else:
            nid, restart = _newest_step(conn, due["thread_key"], chat_id, now)
        conn.execute(
            "UPDATE notification_deliveries SET claimed_at = %s "
            "WHERE notification_id = %s AND chat_id = %s",
            (now, nid, chat_id),
        )
        row = _row(conn, nid, chat_id)
        row["thread_message_id"] = _thread_message_id(conn, row["thread_key"], chat_id)
        if restart and row["thread_step"] in ("progress", "final_ok"):
            row["thread_step"] = "first"
        decision = tgsettings.effective(row, settings, now)
        if decision in ("send", "silent"):
            extra = {"silent": True} if decision == "silent" else {}
            return {**row, **extra, "topic": telegram_topics.for_claim(conn, row),
                    "document": _document(conn, row)}
        _suppress(conn, [nid], chat_id, now)
    return None


def _document(conn, row: dict) -> str | None:
    """The full summary behind a `report` notice whose quote was cut: the session's stored
    report (redacted when stored), when it is longer than notify.REPORT_EXCERPT_CHARS and the
    notice's quote was cut from it, so a later generation's report never follows an older
    notice. None for any other row."""
    if row.get("kind") != "report" or row.get("session_id") is None:
        return None
    found = conn.execute(
        "SELECT report FROM sessions WHERE id = %s", (row["session_id"],)
    ).fetchone()
    report = found["report"] if found else None
    if not report or len(report.strip()) <= notify.REPORT_EXCERPT_CHARS:
        return None
    if row.get("quote") != redact.text(notify.quote_of(report)):
        return None
    return report


def _suppress(conn, ids: list[int], chat_id: int, now) -> None:
    conn.execute(
        "UPDATE notification_deliveries SET delivered_at = %(now)s, suppressed_at = %(now)s "
        "WHERE notification_id = ANY(%(ids)s) AND chat_id = %(chat)s",
        {"now": now, "ids": ids, "chat": chat_id},
    )


def _newest_step(conn, thread_key: str, chat_id: int, now) -> tuple[int, bool]:
    """The notice id of the thread's newest undelivered step in the chat, and whether an older
    undelivered step there was a `first` (the thread starts its message over, so the newest is
    leased as a `first`); the older ones are marked delivered and suppressed. Locks in id order,
    the order every claim takes."""
    found = conn.execute(
        "SELECT d.notification_id, n.thread_step FROM notification_deliveries d "
        "JOIN notifications n ON n.id = d.notification_id "
        "WHERE n.thread_key = %s AND d.chat_id = %s "
        "AND d.delivered_at IS NULL AND d.refused_at IS NULL "
        "ORDER BY d.notification_id FOR UPDATE OF d",
        (thread_key, chat_id),
    ).fetchall()
    ids = [r["notification_id"] for r in found]
    _suppress(conn, ids[:-1], chat_id, now)
    return ids[-1], any(r["thread_step"] == "first" for r in found[:-1])


def _thread_message_id(conn, thread_key: str | None, chat_id: int) -> int | None:
    if thread_key is None:
        return None
    row = conn.execute(
        "SELECT d.telegram_message_id FROM notification_deliveries d "
        "JOIN notifications n ON n.id = d.notification_id "
        "WHERE n.thread_key = %s AND d.chat_id = %s "
        "AND d.delivered_at IS NOT NULL AND d.telegram_message_id IS NOT NULL "
        "ORDER BY d.notification_id DESC LIMIT 1",
        (thread_key, chat_id),
    ).fetchone()
    return None if row is None else row["telegram_message_id"]


def mark_delivered(conn, notification_id: int, chat_id: int, telegram_message_id: int | None,
                   now) -> bool:
    """Idempotent: a second ack changes nothing. A delivery dropped while its send was out (a
    mute, an unlink) still records the message it ended on. False only when the delivery does
    not exist."""
    conn.execute(
        "UPDATE notification_deliveries SET delivered_at = COALESCE(delivered_at, %s), "
        "telegram_message_id = %s WHERE notification_id = %s AND chat_id = %s "
        "AND (delivered_at IS NULL OR (suppressed_at IS NOT NULL AND telegram_message_id IS NULL))",
        (now, telegram_message_id, notification_id, chat_id),
    )
    return _exists(conn, notification_id, chat_id)


def release(conn, notification_id: int, chat_id: int) -> bool:
    """Clear the lease of an undelivered delivery, never of a delivered one."""
    conn.execute(
        "UPDATE notification_deliveries SET claimed_at = NULL "
        "WHERE notification_id = %s AND chat_id = %s AND delivered_at IS NULL",
        (notification_id, chat_id),
    )
    return _exists(conn, notification_id, chat_id)


def refuse(conn, notification_id: int, chat_id: int, now) -> bool:
    """Mark a delivery Telegram refuses for good, so no claim offers it again. Idempotent, and a
    delivered one is never changed. False only when the delivery does not exist."""
    conn.execute(
        "UPDATE notification_deliveries SET refused_at = %s "
        "WHERE notification_id = %s AND chat_id = %s "
        "AND delivered_at IS NULL AND refused_at IS NULL",
        (now, notification_id, chat_id),
    )
    return _exists(conn, notification_id, chat_id)


def push_claim(conn, now) -> dict:
    """Lease the oldest row the push sender has not finished and answer it with every
    subscription. The push lane is independent of Telegram's: it reads and writes only
    `push_claimed_at` and `push_done_at`. A row that will never be pushed (older than
    PUSH_MAX_AGE_SECONDS, suppressed, a thread's `progress` step, a notice to one Telegram chat,
    not `send` by the Telegram settings now, or no subscription exists) is marked done and the
    next one is taken, at most SUPPRESS_LIMIT times per call."""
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
            and row["chat_id"] is None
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
    return _notice_exists(conn, notification_id)


def _notice_exists(conn, notification_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM notifications WHERE id = %s", (notification_id,)
    ).fetchone() is not None


def _exists(conn, notification_id: int, chat_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM notification_deliveries WHERE notification_id = %s AND chat_id = %s",
        (notification_id, chat_id),
    ).fetchone() is not None


def _row(conn, notification_id: int, chat_id: int) -> dict:
    """The notice with its delivery to the chat laid over it."""
    notice = conn.execute(
        "SELECT * FROM notifications WHERE id = %s", (notification_id,)
    ).fetchone()
    delivery = conn.execute(
        "SELECT chat_id, telegram_message_id, claimed_at, delivered_at, suppressed_at, "
        "refused_at FROM notification_deliveries WHERE notification_id = %s AND chat_id = %s",
        (notification_id, chat_id),
    ).fetchone()
    return {**notice, **delivery}


def _claim_route(ctx):
    return 200, {"notification": claim(ctx.conn, ctx.now)}


def _key(ctx) -> tuple[int, int]:
    nid = http.path_id(ctx.params["id"])
    return nid, telegram_bot.chat_id_of(ctx.body.get("chat_id"), "chat_id")


def _delivered_route(ctx):
    nid, chat_id = _key(ctx)
    message_id = ctx.body.get("telegram_message_id")
    if message_id is not None and (isinstance(message_id, bool) or not isinstance(message_id, int)):
        raise http.HttpError(400, "telegram_message_id must be an integer or null")
    if not mark_delivered(ctx.conn, nid, chat_id, message_id, ctx.now):
        raise http.HttpError(404, "not found")
    return 200, {"notification": _row(ctx.conn, nid, chat_id)}


def _release_route(ctx):
    nid, chat_id = _key(ctx)
    if not release(ctx.conn, nid, chat_id):
        raise http.HttpError(404, "not found")
    return 200, {"notification": _row(ctx.conn, nid, chat_id)}


def _refused_route(ctx):
    nid, chat_id = _key(ctx)
    if not refuse(ctx.conn, nid, chat_id, ctx.now):
        raise http.HttpError(404, "not found")
    return 200, {"notification": _row(ctx.conn, nid, chat_id)}


def _id_list(body: dict, name: str) -> list[int]:
    value = body.get(name, [])
    if not isinstance(value, list) or not all(
        isinstance(v, int) and not isinstance(v, bool) and 0 < v < 2**31 for v in value
    ):
        raise http.HttpError(400, f"{name} must be a list of subscription ids")
    return value


def _push_claim_route(ctx):
    auth.require_panel(ctx.principal)
    return 200, push_claim(ctx.conn, ctx.now)


def _pushed_route(ctx):
    auth.require_panel(ctx.principal)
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
