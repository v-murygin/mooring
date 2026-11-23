"""The owner's own Telegram bot, set up in the panel: its token (kept encrypted), the view the
telegram service follows, and the status the service reports.

The token leaves core only through `GET /api/telegram/bot/token`, to the telegram front. Routes
that change the bot or its chats answer only the panel, which sits behind Cloudflare Access.
"""

import hashlib
import logging
import re

from psycopg.types.json import Jsonb

from . import deliveries, http, secrets

log = logging.getLogger("wm-core")

TOKEN_FORMAT = re.compile(r"(\d{5,12}):[A-Za-z0-9_-]{30,64}")
_TOKEN_INSIDE = re.compile(r"\d{5,12}:[A-Za-z0-9_-]{30,64}")
USERNAME = re.compile(r"[A-Za-z0-9_]{1,64}")
TITLE_MAX = 256
ERROR_MAX = 200
_BIGINT = 2**63
NO_KEY = "This server cannot keep a bot token: WM_SECRET_KEY is not set"

# A status the service reported while no bot was configured here: it runs on its env pair. Kept
# in this process (one core serves every request) and shown until a bot is saved or imported.
_env_status: dict | None = None


def require_panel(ctx) -> None:
    """403 unless the caller is the panel: the telegram front holds `owner` too, but must never
    change the bot or link a chat with its own token."""
    if ctx.principal.actor != "panel":
        raise http.HttpError(403, "Only the panel changes the Telegram bot and its chats")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _row(conn, *, lock: bool = False) -> dict | None:
    sql = "SELECT * FROM telegram_bot WHERE id = 1" + (" FOR UPDATE" if lock else "")
    return conn.execute(sql).fetchone()


def active(conn) -> dict | None:
    """The bot row while a bot is configured, else None. Read FOR SHARE, so a switch to another
    bot (which locks the row FOR UPDATE) waits for this transaction and then drops what it
    wrote."""
    row = conn.execute("SELECT * FROM telegram_bot WHERE id = 1 FOR SHARE").fetchone()
    return row if row is not None and row["state"] == "active" else None


def _readable_token(row: dict | None) -> str | None:
    if row is None or row["state"] != "active":
        return None
    return secrets.decrypt(row["token_enc"])


def token_of(body: dict) -> tuple[str, int]:
    """The body's `token` and the bot id it starts with; 400 for anything else, never echoing
    the value."""
    token = body.get("token")
    found = TOKEN_FORMAT.fullmatch(token) if isinstance(token, str) else None
    if found is None:
        raise http.HttpError(400, "token is not a bot token")
    return token, int(found.group(1))


def chat_id_of(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not -_BIGINT <= value < _BIGINT:
        raise http.HttpError(400, f"{name} must be a chat id")
    return value


def title_of(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise http.HttpError(400, f"{name} must be a non-empty string")
    if len(value.strip()) > TITLE_MAX:
        raise http.HttpError(400, f"{name} must be at most {TITLE_MAX} characters")
    return value.strip()


def _require_key() -> None:
    if secrets.key() is None:
        raise http.HttpError(503, NO_KEY)


def _drop_chats(conn) -> None:
    """Every chat unlinked and what it still had to get dropped. The chats are locked in id
    order first, the order a notice being queued reads them in."""
    conn.execute("SELECT chat_id FROM telegram_chats ORDER BY chat_id FOR UPDATE")
    deliveries.drop_open(conn, None)
    conn.execute("DELETE FROM telegram_link_codes")
    conn.execute("DELETE FROM telegram_chats")


def view(conn) -> dict:
    """What the panel shows: never the token."""
    row = _row(conn)
    if row is None:
        env = _env_status
        return {
            "configured": False, "source": "env" if env else None, "bot_id": None,
            "username": env["username"] if env else None, "token_readable": False,
            "status": env,
        }
    if row["state"] != "active":
        return {"configured": False, "source": None, "bot_id": None, "username": None,
                "token_readable": False, "status": None}
    return {
        "configured": True, "source": row["source"], "bot_id": row["bot_id"],
        "username": row["username"], "token_readable": _readable_token(row) is not None,
        "status": row["status"],
    }


def config(conn) -> dict:
    """What the telegram service follows. `configured` is true only while the saved token can be
    read here; `ever_configured` stays true after a removal, so the env pair is never used
    again."""
    row = _row(conn)
    configured = _readable_token(row) is not None
    chats = conn.execute("SELECT chat_id, muted FROM telegram_chats ORDER BY chat_id").fetchall()
    return {
        "version": row["version"] if row else 0,
        "configured": configured,
        "ever_configured": row is not None,
        "bot_id": row["bot_id"] if configured else None,
        "chats": [dict(chat) for chat in chats],
    }


def save(conn, body: dict, now) -> dict:
    """The panel's token, checked with getMe by the panel. A token of another bot unlinks every
    chat and drops every code in the same transaction."""
    http.refuse_nul(body)
    token, token_bot_id = token_of(body)
    bot_id = body.get("bot_id")
    if isinstance(bot_id, bool) or bot_id != token_bot_id:
        raise http.HttpError(400, "bot_id must be the id the token starts with")
    username = body.get("username")
    if not isinstance(username, str) or not USERNAME.fullmatch(username):
        raise http.HttpError(400, "username must be a Telegram username")
    _require_key()
    old = _row(conn, lock=True)
    if old is None:
        # the first bot, set up here: no import will ever give old prompts a chat
        deliveries.settle_prompts(conn, None)
    elif old["bot_id"] != bot_id:
        _drop_chats(conn)
    conn.execute(
        "INSERT INTO telegram_bot (id, state, source, bot_id, username, token_enc, token_sha256, "
        "version, status, updated_at) "
        "VALUES (1, 'active', 'panel', %(bot_id)s, %(username)s, %(enc)s, %(sha)s, 1, NULL, %(now)s) "
        "ON CONFLICT (id) DO UPDATE SET state = 'active', source = 'panel', "
        "bot_id = EXCLUDED.bot_id, username = EXCLUDED.username, token_enc = EXCLUDED.token_enc, "
        "token_sha256 = EXCLUDED.token_sha256, version = telegram_bot.version + 1, status = NULL, "
        "updated_at = EXCLUDED.updated_at",
        {"bot_id": bot_id, "username": username, "enc": secrets.encrypt(token),
         "sha": _sha256(token), "now": now},
    )
    log.info("telegram bot saved (bot_id %s, source panel)", bot_id)
    return view(conn)


def remove(conn, now) -> dict:
    """State `removed`, the token gone, every chat and code deleted. The row stays, so the
    service never falls back to its env pair."""
    row = _row(conn, lock=True)
    if row is not None and row["state"] == "active":
        _drop_chats(conn)
        conn.execute(
            "UPDATE telegram_bot SET state = 'removed', bot_id = NULL, username = NULL, "
            "token_enc = NULL, token_sha256 = NULL, status = NULL, version = version + 1, "
            "updated_at = %s WHERE id = 1",
            (now,),
        )
        log.info("telegram bot removed")
    return view(conn)


def import_env(conn, body: dict, now) -> tuple[int, dict]:
    """The service's env pair, once: the token kept here and its chat linked, with what it still
    had to get. A repeat with the same token and chat is 200; anything else once a row exists
    is 409."""
    http.refuse_nul(body)
    token, bot_id = token_of(body)
    chat_id = chat_id_of(body.get("chat_id"), "chat_id")
    title = title_of(body.get("chat_title"), "chat_title")
    _require_key()
    answer = {"bot_id": bot_id, "chat_id": chat_id}
    created = conn.execute(
        "INSERT INTO telegram_bot (id, state, source, bot_id, token_enc, token_sha256, updated_at) "
        "VALUES (1, 'active', 'env_import', %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING "
        "RETURNING id",
        (bot_id, secrets.encrypt(token), _sha256(token), now),
    ).fetchone()
    if created is None:
        row = _row(conn)
        linked = conn.execute(
            "SELECT 1 FROM telegram_chats WHERE chat_id = %s AND linked_by = 'env_import'",
            (chat_id,),
        ).fetchone()
        same = (row["state"] == "active" and row["source"] == "env_import"
                and row["token_sha256"] == _sha256(token))
        if same and linked:
            return 200, answer
        raise http.HttpError(409, "A bot is already configured")
    conn.execute(
        "INSERT INTO telegram_chats (chat_id, title, linked_at, linked_by) "
        "VALUES (%s, %s, %s, 'env_import') ON CONFLICT (chat_id) DO NOTHING",
        (chat_id, title, now),
    )
    deliveries.backfill(conn, chat_id)
    log.info("telegram bot saved (bot_id %s, source env_import)", bot_id)
    log.info("telegram chat linked: %s by env_import", chat_id)
    return 201, answer


def report_status(conn, body: dict, now) -> dict:
    """The service's last getMe result, stored with the time. An optional `version` that is no
    longer the bot's is 409, so a check of a replaced token never reads as the new one's."""
    global _env_status
    http.refuse_nul(body)
    ok = body.get("ok")
    if not isinstance(ok, bool):
        raise http.HttpError(400, "ok must be a boolean")
    username = body.get("username")
    if username is not None and (not isinstance(username, str)
                                 or not USERNAME.fullmatch(username)):
        raise http.HttpError(400, "username must be null or a Telegram username")
    error = body.get("error")
    if error is not None and not isinstance(error, str):
        raise http.HttpError(400, "error must be null or a string")
    version = body.get("version")
    if version is not None and (isinstance(version, bool) or not isinstance(version, int)):
        raise http.HttpError(400, "version must be null or an integer")
    row = _row(conn, lock=True)
    if error is not None:
        error = _TOKEN_INSIDE.sub("<token>", error)
        token = _readable_token(row)
        if token is not None:
            error = error.replace(token.split(":", 1)[1], "<token>")
        error = error.strip()[:ERROR_MAX]
    status = {"ok": ok, "username": username, "error": error, "at": now.isoformat()}
    if row is None:
        _env_status = status
        return status
    if row["state"] != "active":
        raise http.HttpError(404, "No bot is configured")
    if version is not None and version != row["version"]:
        raise http.HttpError(409, "The bot changed since this check")
    conn.execute(
        "UPDATE telegram_bot SET status = %s, username = COALESCE(username, %s) WHERE id = 1",
        (Jsonb(status), username if ok else None),
    )
    return status


def _config_route(ctx):
    return 200, config(ctx.conn)


def _token_route(ctx):
    row = _row(ctx.conn)
    token = _readable_token(row)
    if token is None:
        raise http.HttpError(404, "No readable bot token")
    return 200, {"version": row["version"], "token": token}


def _import_route(ctx):
    return import_env(ctx.conn, ctx.body, ctx.now)


def _status_route(ctx):
    return 200, {"status": report_status(ctx.conn, ctx.body, ctx.now)}


def _get_route(ctx):
    return 200, view(ctx.conn)


def _put_route(ctx):
    require_panel(ctx)
    return 200, save(ctx.conn, ctx.body, ctx.now)


def _delete_route(ctx):
    require_panel(ctx)
    return 200, remove(ctx.conn, ctx.now)


ROUTES = [
    http.Route("GET", re.compile(r"/api/telegram/config"), "bot", _config_route),
    http.Route("GET", re.compile(r"/api/telegram/bot/token"), "bot", _token_route),
    http.Route("POST", re.compile(r"/api/telegram/import"), "bot", _import_route),
    http.Route("POST", re.compile(r"/api/telegram/status"), "bot", _status_route),
    http.Route("GET", re.compile(r"/api/telegram/bot"), "read", _get_route),
    http.Route("PUT", re.compile(r"/api/telegram/bot"), "owner", _put_route),
    http.Route("DELETE", re.compile(r"/api/telegram/bot"), "owner", _delete_route),
]
