import hashlib
import json
import secrets
import socket
from collections.abc import Callable

from wm_core import api, http

PANEL_TOKEN = "panel-test-token"
TELEGRAM_TOKEN = "telegram-test-token"
# 32 bytes of base64url (unpadded), for WM_SECRET_KEY.
SECRET_KEY = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
BOT_ID = 123456789
BOT_TOKEN = f"{BOT_ID}:AAHtestTokenValue_0123456789-abcdefgh"


def free_port() -> int:
    """A TCP port the OS just handed out, so parallel runs never share one."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def make_machine(conn, name: str, *, has_watchdog: bool = False) -> tuple[int, str]:
    token = secrets.token_urlsafe(32)
    row = conn.execute(
        "INSERT INTO machines (name, state, token_sha256, has_watchdog) "
        "VALUES (%s, 'active', %s, %s) RETURNING id",
        (name, hashlib.sha256(token.encode()).hexdigest(), has_watchdog),
    ).fetchone()
    conn.commit()
    return row["id"], token


def call(
    conn, method: str, path: str, token: str | None, body: dict | None = None
) -> tuple[int, dict]:
    authorization = f"Bearer {token}" if token is not None else None
    raw = json.dumps(body).encode() if body is not None else b""
    return http.dispatch(conn, api.ROUTES, method, path, authorization, raw)


def _digest(conn, machine_id: int) -> str:
    rows = []
    rows += [
        r["j"]
        for r in conn.execute(
            "SELECT row_to_json(m)::text AS j FROM machines m WHERE id = %s", (machine_id,)
        ).fetchall()
    ]
    tables = conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND column_name IN ('machine_id', 'session_id') "
        "ORDER BY table_name, column_name"
    ).fetchall()
    for t in tables:
        name = t["table_name"]
        if t["column_name"] == "machine_id":
            where, params = "machine_id = %s", (machine_id,)
        else:
            where = "session_id IN (SELECT id FROM sessions WHERE machine_id = %s)"
            params = (machine_id,)
        found = conn.execute(
            f'SELECT row_to_json(t)::text AS j FROM "{name}" t WHERE {where}', params
        ).fetchall()
        rows += [f"{name}:{r['j']}" for r in found]
    conn.rollback()
    return hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()


def assert_other_machine_refused(
    conn,
    method: str,
    path_for: Callable[[int], str],
    body: dict | Callable[[int], dict] | None = None,
    *,
    b_has_watchdog: bool = False,
) -> int:
    """Machine B calls a route addressing machine A; A's rows must not change, no 5xx.

    `path_for(a_id)` and `body(a_id)` run before A's rows are read, so they may create
    the A-owned rows the request names (A's session, command or watchdog command);
    what they write is committed and counted in the baseline. `b_has_watchdog` gives B
    the `watchdog` scope, so a watchdog route reaches its handler instead of the
    router's 403. Callers assert the returned status.
    """
    a_id, _ = make_machine(conn, "machine-a")
    _, b_token = make_machine(conn, "machine-b", has_watchdog=b_has_watchdog)
    path = path_for(a_id)
    payload = body(a_id) if callable(body) else body
    conn.commit()
    before = _digest(conn, a_id)
    status, _ = call(conn, method, path, b_token, payload)
    assert status < 500, f"machine B got {status} on machine A's route"
    assert _digest(conn, a_id) == before, "machine A's rows changed"
    return status


def save_bot(conn, token: str = BOT_TOKEN, username: str = "mybot") -> tuple[int, dict]:
    """PUT the bot as the panel does after its getMe check."""
    bot_id = int(token.split(":")[0])
    return call(conn, "PUT", "/api/telegram/bot", PANEL_TOKEN,
                {"token": token, "bot_id": bot_id, "username": username})
