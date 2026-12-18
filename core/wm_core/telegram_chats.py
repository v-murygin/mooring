"""Telegram chats linked to the bot by a one-time code, and notices to one chat.

The bot asks for a code when an unlinked private chat sends /start; the owner enters it in the
panel. Codes are random, stored only as sha256, single use and short-lived.
"""

import hashlib
import logging
import re
import threading
from collections import deque
from datetime import timedelta

from . import auth, db, deliveries, http, machines, notify, telegram_bot

log = logging.getLogger("wm-core")

CODE_MINUTES = 10
RESEND_SECONDS = 60
CODES_PER_CHAT_HOUR = 3
OPEN_CODES_MAX = 20
FAILED_LINKS_HOUR = 10
RATE_TEXT = "A code was sent a moment ago - use that one, or try again in a few minutes."
INVALID_CODE = "This code is not valid or has expired - send /start again"
TOO_MANY_TRIES = "Too many tries - wait a few minutes"
LINKED_NOTICE = (notify.headline(notify.DONE, "Linked to Mooring", "this chat"),
                 "Notices arrive here. Send /help to see what you can do.")
UNLINKED_NOTICE = (notify.headline(notify.INFO, "Unlinked from Mooring", "this chat"),
                   "Send /start to link it again.")
TEST_NOTICE = (notify.headline(notify.INFO, "Test message", "Mooring"),
               "Notices from Mooring arrive in this chat.")
_HOUR = timedelta(hours=1)
_BIGINT = 2**63

# Failed link attempts across the panel in the last hour. Kept in this process: one core
# serves every request.
_failed_lock = threading.Lock()
_failed: deque = deque()


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def notice_to(conn, chat_id: int, title: str, text: str) -> int:
    """Queue a notice for one chat only, without sound (the link and unlink the owner just
    made); its id. Never commits."""
    notification_id, _ = db.insert_notification(conn, title, text, source="telegram",
                                                 chat_id=chat_id, silent=True)
    return notification_id


def mint_code(conn, chat_id: int, title: str, now) -> dict:
    """A fresh code for an unlinked chat, `{code, expires_at}`. Caps, under one lock: one open
    code per chat (a new one after RESEND_SECONDS replaces it), CODES_PER_CHAT_HOUR per chat,
    OPEN_CODES_MAX open in total."""
    if telegram_bot.active(conn) is None:
        raise http.HttpError(409, "No bot is configured")
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('telegram_link_codes'))")
    conn.execute(
        "DELETE FROM telegram_link_codes WHERE expires_at <= %s AND created_at <= %s",
        (now, now - _HOUR),
    )
    if conn.execute("SELECT 1 FROM telegram_chats WHERE chat_id = %s", (chat_id,)).fetchone():
        raise http.HttpError(409, "This chat is already linked")
    counts = conn.execute(
        "SELECT count(*) FILTER (WHERE chat_id = %(chat)s AND created_at > %(hour)s) AS hourly, "
        "count(*) FILTER (WHERE chat_id = %(chat)s AND expires_at > %(now)s "
        "AND created_at > %(resend)s) AS recent, "
        "count(*) FILTER (WHERE chat_id <> %(chat)s AND expires_at > %(now)s) AS others_open "
        "FROM telegram_link_codes",
        {"chat": chat_id, "now": now, "hour": now - _HOUR,
         "resend": now - timedelta(seconds=RESEND_SECONDS)},
    ).fetchone()
    if (counts["recent"] or counts["hourly"] >= CODES_PER_CHAT_HOUR
            or counts["others_open"] >= OPEN_CODES_MAX):
        raise http.HttpError(429, RATE_TEXT)
    # The replaced code stays, expired, so the hourly cap still counts it.
    conn.execute(
        "UPDATE telegram_link_codes SET expires_at = %(now)s "
        "WHERE chat_id = %(chat)s AND expires_at > %(now)s",
        {"chat": chat_id, "now": now},
    )
    code = machines.mint_pair_code()
    expires_at = now + timedelta(minutes=CODE_MINUTES)
    conn.execute(
        "INSERT INTO telegram_link_codes (code_sha256, chat_id, title, created_at, expires_at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (_sha256(code), chat_id, title, now, expires_at),
    )
    return {"code": f"{code[:4]}-{code[4:]}", "expires_at": expires_at}


def link(conn, raw_code, now) -> dict:
    """Link the chat a valid code was minted for, `{chat_id, title}`, and queue its linked
    notice. 400 for a code that is unknown, used or expired; 429 once FAILED_LINKS_HOUR codes
    failed in the last hour."""
    if not isinstance(raw_code, str):
        raise http.HttpError(400, "code must be a string")
    # The try takes its slot before the lookup and gives it back only when the code is good, so
    # concurrent tries cannot all pass the check before any of them counts.
    with _failed_lock:
        while _failed and _failed[0] <= now - _HOUR:
            _failed.popleft()
        if len(_failed) >= FAILED_LINKS_HOUR:
            raise http.HttpError(429, TOO_MANY_TRIES)
        _failed.append(now)
    code = machines.normalize_code(raw_code)
    row = None
    # the bot read FOR SHARE: a switch to another bot waits for this link, then drops it too
    well_formed = len(code) == machines.PAIR_CODE_LEN and set(code) <= set(machines.PAIR_ALPHABET)
    if well_formed and telegram_bot.active(conn) is not None:
        # A chat that is linked already is locked before its codes, the order unlink and a bot
        # switch take them in.
        conn.execute(
            "SELECT 1 FROM telegram_chats WHERE chat_id = (SELECT chat_id FROM telegram_link_codes "
            "WHERE code_sha256 = %s) FOR UPDATE",
            (_sha256(code),),
        )
        row = conn.execute(
            "DELETE FROM telegram_link_codes WHERE code_sha256 = %s AND expires_at > %s "
            "RETURNING chat_id, title",
            (_sha256(code), now),
        ).fetchone()
    if row is None:
        raise http.HttpError(400, INVALID_CODE)
    with _failed_lock:
        _failed.remove(now)
    chat_id = row["chat_id"]
    conn.execute("DELETE FROM telegram_link_codes WHERE chat_id = %s", (chat_id,))
    conn.execute(
        "INSERT INTO telegram_chats (chat_id, title, linked_at, linked_by) "
        "VALUES (%s, %s, %s, 'panel') ON CONFLICT (chat_id) DO UPDATE SET title = EXCLUDED.title",
        (chat_id, row["title"], now),
    )
    notice_to(conn, chat_id, *LINKED_NOTICE)
    log.info("telegram chat linked: %s by panel", chat_id)
    return {"chat_id": chat_id, "title": row["title"]}


def chats(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT chat_id, title, muted, linked_at FROM telegram_chats ORDER BY linked_at, chat_id"
    ).fetchall()
    return [{**row, "refusing": deliveries.refusing(conn, row["chat_id"])} for row in rows]


def set_muted(conn, chat_id: int, muted: bool) -> dict | None:
    """The chat after the change, or None when it is not linked. A muted chat's undelivered
    notices are dropped."""
    row = conn.execute(
        "UPDATE telegram_chats SET muted = %s WHERE chat_id = %s "
        "RETURNING chat_id, title, muted, linked_at",
        (muted, chat_id),
    ).fetchone()
    if row is None:
        return None
    if muted:
        deliveries.drop_open(conn, chat_id)
    log.info("telegram chat %s: %s", "muted" if muted else "unmuted", chat_id)
    return {**row, "refusing": deliveries.refusing(conn, chat_id)}


def unlink(conn, chat_id: int) -> bool:
    """Drop what the chat still had to get, queue its unlinked notice, then remove it. False
    when it was not linked."""
    if conn.execute(
        "SELECT 1 FROM telegram_chats WHERE chat_id = %s FOR UPDATE", (chat_id,)
    ).fetchone() is None:
        return False
    deliveries.drop_open(conn, chat_id)
    notice_to(conn, chat_id, *UNLINKED_NOTICE)
    conn.execute("DELETE FROM telegram_link_codes WHERE chat_id = %s", (chat_id,))
    conn.execute("DELETE FROM telegram_topics WHERE chat_id = %s", (chat_id,))
    conn.execute("DELETE FROM telegram_chats WHERE chat_id = %s", (chat_id,))
    log.info("telegram chat unlinked: %s by panel", chat_id)
    return True


def send_test(conn) -> int:
    """One test notice to every linked chat that is not muted (one notice, so one web push); how
    many chats."""
    targets = deliveries.targets(conn)
    if targets:
        db.insert_notification(conn, *TEST_NOTICE, source="telegram")
    return len(targets)


def _path_chat(ctx) -> int:
    chat_id = int(ctx.params["chat_id"])
    if not -_BIGINT <= chat_id < _BIGINT:
        raise http.HttpError(404, "not found")
    return chat_id


def _mint_route(ctx):
    http.refuse_nul(ctx.body)
    chat_id = telegram_bot.chat_id_of(ctx.body.get("chat_id"), "chat_id")
    title = telegram_bot.title_of(ctx.body.get("title"), "title")
    return 201, mint_code(ctx.conn, chat_id, title, ctx.now)


def _list_route(ctx):
    return 200, {"chats": chats(ctx.conn)}


def _link_route(ctx):
    auth.require_panel(ctx.principal)
    return 200, link(ctx.conn, ctx.body.get("code"), ctx.now)


def _patch_route(ctx):
    auth.require_panel(ctx.principal)
    chat_id = _path_chat(ctx)
    muted = ctx.body.get("muted")
    if not isinstance(muted, bool):
        raise http.HttpError(400, "muted must be a boolean")
    row = set_muted(ctx.conn, chat_id, muted)
    if row is None:
        raise http.HttpError(404, "This chat is not linked")
    return 200, row


def _delete_route(ctx):
    auth.require_panel(ctx.principal)
    unlink(ctx.conn, _path_chat(ctx))
    return 200, {"ok": True}


def _test_route(ctx):
    auth.require_panel(ctx.principal)
    return 200, {"chats": send_test(ctx.conn)}


_CHAT = r"/api/telegram/chats/(?P<chat_id>-?\d{1,19})"

ROUTES = [
    http.Route("POST", re.compile(r"/api/telegram/link-codes"), "bot", _mint_route),
    http.Route("GET", re.compile(r"/api/telegram/chats"), "read", _list_route),
    http.Route("POST", re.compile(r"/api/telegram/chats/link"), "owner", _link_route),
    http.Route("PATCH", re.compile(_CHAT), "owner", _patch_route),
    http.Route("DELETE", re.compile(_CHAT), "owner", _delete_route),
    http.Route("POST", re.compile(r"/api/telegram/test"), "owner", _test_route),
]
