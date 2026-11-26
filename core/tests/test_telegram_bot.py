import base64
import hashlib
import json
import logging

import pytest
from helpers import (
    BOT_ID,
    BOT_TOKEN,
    PANEL_TOKEN,
    SECRET_KEY,
    TELEGRAM_TOKEN,
    call,
    make_machine,
    save_bot,
)

from wm_core import http, telegram_bot, telegram_chats

OTHER_BOT_ID = 987654321
OTHER_TOKEN = f"{OTHER_BOT_ID}:BBHotherTokenValue_9876543210-zyxwvut"
SAME_BOT_NEW_TOKEN = f"{BOT_ID}:CCHrevokedAndNewValue_1122334455-qrstu"
ENV_CHAT = 5550001
VIEW_KEYS = {"configured", "source", "bot_id", "username", "token_readable", "status"}


@pytest.fixture(autouse=True)
def secret_key(monkeypatch):
    monkeypatch.setenv("WM_SECRET_KEY", SECRET_KEY)
    monkeypatch.setattr(telegram_bot, "_env_status", None)
    monkeypatch.setattr(telegram_chats, "_failed", telegram_chats.deque())


def config(conn) -> dict:
    status, body = call(conn, "GET", "/api/telegram/config", TELEGRAM_TOKEN)
    assert status == 200
    return body


def link_chat(conn, chat_id: int, title: str = "Owner (@owner)") -> None:
    status, minted = call(conn, "POST", "/api/telegram/link-codes", TELEGRAM_TOKEN,
                          {"chat_id": chat_id, "title": title})
    assert status == 201
    assert call(conn, "POST", "/api/telegram/chats/link", PANEL_TOKEN,
                {"code": minted["code"]})[0] == 200


def import_env(conn, token=BOT_TOKEN, chat_id=ENV_CHAT, title="Owner (@owner)"):
    return call(conn, "POST", "/api/telegram/import", TELEGRAM_TOKEN,
                {"token": token, "chat_id": chat_id, "chat_title": title})


def test_save_then_config_bumps_version(conn):
    assert config(conn) == {"version": 0, "configured": False, "ever_configured": False,
                            "bot_id": None, "chats": []}
    status, body = save_bot(conn)
    assert status == 200
    assert body == {"configured": True, "source": "panel", "bot_id": BOT_ID,
                    "username": "mybot", "token_readable": True, "status": None}
    assert config(conn) == {"version": 1, "configured": True, "ever_configured": True,
                            "bot_id": BOT_ID, "chats": []}
    save_bot(conn)
    assert config(conn)["version"] == 2
    assert call(conn, "GET", "/api/telegram/bot/token", TELEGRAM_TOKEN) == (
        200, {"version": 2, "token": BOT_TOKEN})
    row = conn.execute("SELECT * FROM telegram_bot").fetchone()
    assert BOT_TOKEN.encode() not in bytes(row["token_enc"])
    assert row["token_sha256"] == hashlib.sha256(BOT_TOKEN.encode()).hexdigest()


@pytest.mark.parametrize("body, detail", [
    ({"token": "nope", "bot_id": BOT_ID, "username": "mybot"}, "token is not a bot token"),
    ({"token": BOT_TOKEN, "bot_id": OTHER_BOT_ID, "username": "mybot"},
     "bot_id must be the id the token starts with"),
    ({"token": BOT_TOKEN, "bot_id": BOT_ID, "username": "my bot"},
     "username must be a Telegram username"),
])
def test_save_validates_each_field(conn, body, detail):
    assert call(conn, "PUT", "/api/telegram/bot", PANEL_TOKEN, body) == (400, {"detail": detail})
    assert config(conn)["ever_configured"] is False


def test_replace_same_bot_keeps_chats(conn):
    save_bot(conn)
    link_chat(conn, 1001)
    status, body = save_bot(conn, SAME_BOT_NEW_TOKEN)
    assert status == 200 and body["bot_id"] == BOT_ID
    after = config(conn)
    assert after["version"] == 2
    assert after["chats"] == [{"chat_id": 1001, "muted": False}]
    assert call(conn, "GET", "/api/telegram/bot/token", TELEGRAM_TOKEN)[1]["token"] == (
        SAME_BOT_NEW_TOKEN)


def test_replace_other_bot_drops_chats_and_codes(conn):
    save_bot(conn)
    link_chat(conn, 1001)
    _, minted = call(conn, "POST", "/api/telegram/link-codes", TELEGRAM_TOKEN,
                     {"chat_id": 1002, "title": "Other"})
    status, body = save_bot(conn, OTHER_TOKEN, "newbot")
    assert status == 200
    assert (body["bot_id"], body["username"]) == (OTHER_BOT_ID, "newbot")
    assert config(conn) == {"version": 2, "configured": True, "ever_configured": True,
                            "bot_id": OTHER_BOT_ID, "chats": []}
    assert conn.execute("SELECT count(*) AS n FROM telegram_link_codes").fetchone()["n"] == 0
    assert call(conn, "POST", "/api/telegram/chats/link", PANEL_TOKEN,
                {"code": minted["code"]})[0] == 400


def test_remove_then_env_never_used_again(conn):
    assert call(conn, "DELETE", "/api/telegram/bot", PANEL_TOKEN)[0] == 200
    assert config(conn)["ever_configured"] is False
    save_bot(conn)
    link_chat(conn, 1001)
    status, body = call(conn, "DELETE", "/api/telegram/bot", PANEL_TOKEN)
    assert status == 200
    assert body == {"configured": False, "source": None, "bot_id": None, "username": None,
                    "token_readable": False, "status": None}
    assert config(conn) == {"version": 2, "configured": False, "ever_configured": True,
                            "bot_id": None, "chats": []}
    row = conn.execute("SELECT * FROM telegram_bot").fetchone()
    assert (row["state"], row["token_enc"], row["token_sha256"]) == ("removed", None, None)
    assert call(conn, "GET", "/api/telegram/bot/token", TELEGRAM_TOKEN)[0] == 404
    assert import_env(conn)[0] == 409
    assert call(conn, "DELETE", "/api/telegram/bot", PANEL_TOKEN)[0] == 200
    assert config(conn)["version"] == 2


def _bind_topic(conn, chat_id: int, topic: int) -> None:
    found = conn.execute("SELECT id FROM machines LIMIT 1").fetchone()
    mid = found["id"] if found else make_machine(conn, "m-topic")[0]
    sid = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by, last_activity_at) "
        "VALUES (%s, 'platform', '/w', 'running', 'test', now()) RETURNING id", (mid,),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO telegram_topics (chat_id, session_id, message_thread_id) VALUES (%s, %s, %s)",
        (chat_id, sid, topic),
    )
    conn.commit()


def test_replacing_the_bot_or_removing_it_drops_every_topic(conn):
    def topics():
        n = conn.execute("SELECT count(*) AS n FROM telegram_topics").fetchone()["n"]
        conn.rollback()
        return n

    save_bot(conn)
    link_chat(conn, 1001)
    _bind_topic(conn, 1001, 77)
    assert topics() == 1
    assert save_bot(conn, OTHER_TOKEN, "newbot")[0] == 200
    assert topics() == 0
    link_chat(conn, 1001)
    _bind_topic(conn, 1001, 78)
    assert topics() == 1
    assert call(conn, "DELETE", "/api/telegram/bot", PANEL_TOKEN)[0] == 200
    assert topics() == 0


def test_token_route_needs_the_bot_scope(conn):
    save_bot(conn)
    _, machine_token = make_machine(conn, "m1", has_watchdog=True)
    removed_id, removed_token = make_machine(conn, "m2")
    conn.execute("UPDATE machines SET state = 'removed' WHERE id = %s", (removed_id,))
    conn.commit()
    route = "/api/telegram/bot/token"
    assert call(conn, "GET", route, PANEL_TOKEN) == (403, {"detail": "bot scope required"})
    assert call(conn, "GET", route, machine_token)[0] == 403
    assert call(conn, "GET", route, removed_token)[0] == 401
    assert call(conn, "GET", route, None)[0] == 401
    assert call(conn, "GET", route, TELEGRAM_TOKEN)[0] == 200
    for method, path in (("GET", "/api/telegram/config"), ("POST", "/api/telegram/import"),
                         ("POST", "/api/telegram/status"), ("POST", "/api/telegram/link-codes")):
        assert call(conn, method, path, PANEL_TOKEN, {})[0] == 403, path
        assert call(conn, method, path, machine_token, {})[0] == 403, path


def test_token_never_in_another_answer_or_log(conn, caplog):
    caplog.set_level(logging.DEBUG)
    answers = []

    def run(method, path, token, body=None):
        answer = call(conn, method, path, token, body)
        answers.append((method, path, answer))
        return answer

    run("PUT", "/api/telegram/bot", PANEL_TOKEN,
        {"token": BOT_TOKEN + "x" * 40, "bot_id": BOT_ID, "username": "mybot"})
    run("PUT", "/api/telegram/bot", PANEL_TOKEN,
        {"token": BOT_TOKEN, "bot_id": OTHER_BOT_ID, "username": "mybot"})
    run("PUT", "/api/telegram/bot", PANEL_TOKEN,
        {"token": BOT_TOKEN, "bot_id": BOT_ID, "username": "mybot"})
    run("PUT", "/api/telegram/bot", TELEGRAM_TOKEN,
        {"token": BOT_TOKEN, "bot_id": BOT_ID, "username": "mybot"})
    run("GET", "/api/telegram/bot", PANEL_TOKEN)
    run("GET", "/api/telegram/bot", TELEGRAM_TOKEN)
    run("GET", "/api/telegram/config", TELEGRAM_TOKEN)
    token_answer = call(conn, "GET", "/api/telegram/bot/token", TELEGRAM_TOKEN)
    assert token_answer[1]["token"] == BOT_TOKEN
    run("POST", "/api/telegram/status", TELEGRAM_TOKEN,
        {"ok": False, "username": None, "error": f"Unauthorized for bot{BOT_TOKEN}/getMe"})
    run("GET", "/api/telegram/bot", PANEL_TOKEN)
    run("POST", "/api/telegram/import", TELEGRAM_TOKEN,
        {"token": BOT_TOKEN, "chat_id": ENV_CHAT, "chat_title": "Owner"})
    _, minted = run("POST", "/api/telegram/link-codes", TELEGRAM_TOKEN,
                    {"chat_id": 1001, "title": "Owner"})
    run("POST", "/api/telegram/chats/link", PANEL_TOKEN, {"code": minted["code"]})
    run("GET", "/api/telegram/chats", PANEL_TOKEN)
    run("PATCH", "/api/telegram/chats/1001", PANEL_TOKEN, {"muted": True})
    run("DELETE", "/api/telegram/chats/1001", PANEL_TOKEN)
    run("PUT", "/api/telegram/bot", PANEL_TOKEN,
        {"token": OTHER_TOKEN, "bot_id": OTHER_BOT_ID, "username": "newbot"})
    run("DELETE", "/api/telegram/bot", PANEL_TOKEN)
    run("GET", "/api/health", None)

    secret_part = BOT_TOKEN.split(":")[1]
    for method, path, answer in answers:
        text = json.dumps(http.to_json(answer))
        assert secret_part not in text, (method, path)
        assert OTHER_TOKEN.split(":")[1] not in text, (method, path)
    assert all(set(a[2][1]) == VIEW_KEYS for a in answers
               if a[1] == "/api/telegram/bot" and a[2][0] == 200)
    assert secret_part not in caplog.text
    assert OTHER_TOKEN.split(":")[1] not in caplog.text
    stored = conn.execute("SELECT row_to_json(n)::text AS j FROM notifications n").fetchall()
    assert all(secret_part not in r["j"] for r in stored)


def test_wrong_or_missing_key_is_not_readable(conn, monkeypatch):
    save_bot(conn)
    link_chat(conn, 1001)
    for value in (base64.urlsafe_b64encode(bytes(32)).decode(), None):
        if value is None:
            monkeypatch.delenv("WM_SECRET_KEY")
        else:
            monkeypatch.setenv("WM_SECRET_KEY", value)
        status, body = call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)
        assert status == 200
        assert (body["configured"], body["token_readable"]) == (True, False)
        seen = config(conn)
        assert (seen["configured"], seen["ever_configured"], seen["bot_id"]) == (
            False, True, None)
        assert seen["chats"] == [{"chat_id": 1001, "muted": False}]
        assert call(conn, "GET", "/api/telegram/bot/token", TELEGRAM_TOKEN)[0] == 404
    status, body = save_bot(conn, SAME_BOT_NEW_TOKEN)
    assert status == 503 and SAME_BOT_NEW_TOKEN not in body["detail"]
    monkeypatch.setenv("WM_SECRET_KEY", SECRET_KEY)
    assert call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]["token_readable"] is True
    assert call(conn, "GET", "/api/telegram/bot/token", TELEGRAM_TOKEN)[1]["token"] == BOT_TOKEN


def test_import_needs_the_key(conn, monkeypatch):
    monkeypatch.delenv("WM_SECRET_KEY")
    status, body = import_env(conn)
    assert status == 503 and BOT_TOKEN not in json.dumps(body)
    assert config(conn)["ever_configured"] is False


def test_import_once_then_409_and_idempotent_for_the_same_values(conn):
    assert import_env(conn) == (201, {"bot_id": BOT_ID, "chat_id": ENV_CHAT})
    assert config(conn) == {"version": 1, "configured": True, "ever_configured": True,
                            "bot_id": BOT_ID, "chats": [{"chat_id": ENV_CHAT, "muted": False}]}
    view = call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]
    assert (view["source"], view["username"]) == ("env_import", None)
    chat = conn.execute("SELECT title, linked_by FROM telegram_chats").fetchone()
    assert chat == {"title": "Owner (@owner)", "linked_by": "env_import"}
    assert import_env(conn) == (200, {"bot_id": BOT_ID, "chat_id": ENV_CHAT})
    assert import_env(conn, chat_id=ENV_CHAT + 1)[0] == 409
    assert import_env(conn, token=SAME_BOT_NEW_TOKEN)[0] == 409
    save_bot(conn)
    assert import_env(conn)[0] == 409
    assert config(conn)["version"] == 2


@pytest.mark.parametrize("body, detail", [
    ({"token": "nope", "chat_id": ENV_CHAT, "chat_title": "x"}, "token is not a bot token"),
    ({"token": BOT_TOKEN, "chat_id": "5", "chat_title": "x"}, "chat_id must be a chat id"),
    ({"token": BOT_TOKEN, "chat_id": True, "chat_title": "x"}, "chat_id must be a chat id"),
    ({"token": BOT_TOKEN, "chat_id": 2**63, "chat_title": "x"}, "chat_id must be a chat id"),
    ({"token": BOT_TOKEN, "chat_id": ENV_CHAT, "chat_title": " "},
     "chat_title must be a non-empty string"),
])
def test_import_validates_each_field(conn, body, detail):
    assert call(conn, "POST", "/api/telegram/import", TELEGRAM_TOKEN, body) == (
        400, {"detail": detail})


def test_status_report_stored_with_time(conn):
    save_bot(conn)
    assert call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]["status"] is None
    status, body = call(conn, "POST", "/api/telegram/status", TELEGRAM_TOKEN,
                        {"ok": True, "username": "mybot", "error": None, "version": 1})
    assert status == 200
    stored = call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]["status"]
    assert stored == body["status"]
    assert {k: stored[k] for k in ("ok", "username", "error")} == {
        "ok": True, "username": "mybot", "error": None}
    at = conn.execute("SELECT (status->>'at')::timestamptz AS at, now() AS db_now "
                      "FROM telegram_bot").fetchone()
    assert abs((at["db_now"] - at["at"]).total_seconds()) < 60
    call(conn, "POST", "/api/telegram/status", TELEGRAM_TOKEN,
         {"ok": False, "username": None, "error": "x" * 500})
    assert call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]["status"]["error"] == "x" * 200
    secret_part = BOT_TOKEN.split(":")[1]
    call(conn, "POST", "/api/telegram/status", TELEGRAM_TOKEN,
         {"ok": False, "username": None, "error": f"refused {secret_part} at getMe"})
    assert call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]["status"]["error"] == (
        "refused <token> at getMe")
    assert call(conn, "POST", "/api/telegram/status", TELEGRAM_TOKEN,
                {"ok": True, "username": "mybot", "error": None, "version": 7}) == (
        409, {"detail": "The bot changed since this check"})
    assert call(conn, "POST", "/api/telegram/status", TELEGRAM_TOKEN, {"ok": "yes"}) == (
        400, {"detail": "ok must be a boolean"})
    save_bot(conn, SAME_BOT_NEW_TOKEN)
    assert call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]["status"] is None


def test_status_names_an_imported_bot(conn):
    import_env(conn)
    call(conn, "POST", "/api/telegram/status", TELEGRAM_TOKEN,
         {"ok": True, "username": "envbot", "error": None})
    assert call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]["username"] == "envbot"


def test_an_env_bot_status_shows_until_a_bot_is_saved(conn):
    call(conn, "POST", "/api/telegram/status", TELEGRAM_TOKEN,
         {"ok": True, "username": "envbot", "error": None})
    view = call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]
    assert (view["configured"], view["source"], view["username"]) == (False, "env", "envbot")
    assert view["status"]["ok"] is True
    assert config(conn)["ever_configured"] is False
    save_bot(conn)
    view = call(conn, "GET", "/api/telegram/bot", PANEL_TOKEN)[1]
    assert (view["source"], view["status"]) == ("panel", None)


def test_owner_routes_refuse_the_telegram_front(conn):
    save_bot(conn)
    link_chat(conn, 1001)
    _, minted = call(conn, "POST", "/api/telegram/link-codes", TELEGRAM_TOKEN,
                     {"chat_id": 1002, "title": "Other"})
    _, machine_token = make_machine(conn, "m1")
    before = (config(conn), conn.execute("SELECT count(*) AS n FROM notifications").fetchone())
    conn.commit()
    refused = [
        ("PUT", "/api/telegram/bot",
         {"token": OTHER_TOKEN, "bot_id": OTHER_BOT_ID, "username": "newbot"}),
        ("DELETE", "/api/telegram/bot", None),
        ("POST", "/api/telegram/chats/link", {"code": minted["code"]}),
        ("PATCH", "/api/telegram/chats/1001", {"muted": True}),
        ("DELETE", "/api/telegram/chats/1001", None),
    ]
    for method, path, body in refused:
        assert call(conn, method, path, TELEGRAM_TOKEN, body) == (
            403, {"detail": "Only the panel can do this"}), path
        assert call(conn, method, path, machine_token, body) == (
            403, {"detail": "owner scope required"}), path
    after = (config(conn), conn.execute("SELECT count(*) AS n FROM notifications").fetchone())
    assert after == before
    assert call(conn, "POST", "/api/telegram/chats/link", PANEL_TOKEN,
                {"code": minted["code"]})[0] == 200
