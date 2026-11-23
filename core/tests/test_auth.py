import json
import re
import socket
import threading
import uuid
from http.client import HTTPConnection

import pytest
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call, make_machine

from wm_core import api, auth, http, joins, push, telegram_bot, telegram_chats


def test_front_tokens_get_owner_and_read(conn):
    p = auth.resolve(conn, f"Bearer {PANEL_TOKEN}")
    assert p == auth.Principal("panel", frozenset({"owner", "read"}), None)
    assert auth.resolve(conn, f"Bearer {TELEGRAM_TOKEN}").actor == "telegram"


def test_telegram_front_has_the_bot_scope_and_the_panel_does_not(conn):
    assert auth.resolve(conn, f"Bearer {TELEGRAM_TOKEN}").scopes == frozenset(
        {"owner", "read", "bot"})
    assert "bot" not in auth.resolve(conn, f"Bearer {PANEL_TOKEN}").scopes
    _, token = make_machine(conn, "m1", has_watchdog=True)
    assert "bot" not in auth.resolve(conn, f"Bearer {token}").scopes


def test_an_unknown_bearer_is_401(conn, monkeypatch):
    assert call(conn, "POST", "/api/outbox/claim", "nope") == (401, {"detail": "unauthorized"})
    monkeypatch.setenv("WM_PANEL_TOKEN", "")
    assert auth.resolve(conn, "Bearer ") is None
    assert auth.resolve(conn, "Bearer é中") is None
    assert auth.resolve(conn, None) is None


def test_a_removed_or_pairing_machine_token_resolves_to_nothing(conn):
    mid, token = make_machine(conn, "m1")
    p = auth.resolve(conn, f"Bearer {token}")
    assert p == auth.Principal(f"machine:{mid}", frozenset({"machine"}), mid)
    for state in ("removed", "pairing"):
        conn.execute("UPDATE machines SET state = %s WHERE id = %s", (state, mid))
        conn.commit()
        assert auth.resolve(conn, f"Bearer {token}") is None
    conn.execute("UPDATE machines SET state = 'active', has_watchdog = true WHERE id = %s", (mid,))
    conn.commit()
    assert auth.resolve(conn, f"Bearer {token}").scopes == frozenset({"machine", "watchdog"})


def _example_path(route: http.Route) -> str:
    values = {"id": str(uuid.uuid4()), "chat_id": "-1001"}
    path = re.sub(r"\(\?P<(\w+)>[^()]*\)", lambda m: values[m[1]], route.pattern.pattern)
    assert route.pattern.fullmatch(path), path
    return path


def test_approving_a_mac_and_changing_the_bot_or_its_chats_answer_only_the_panel(conn):
    owner_routes = [r for module in (joins, telegram_bot, telegram_chats)
                    for r in module.ROUTES if r.scope == "owner"]
    paths = [(r.method, _example_path(r)) for r in owner_routes]
    assert sorted((m, re.sub(r"[0-9a-f-]{36}", "<id>", p)) for m, p in paths) == [
        ("DELETE", "/api/telegram/bot"),
        ("DELETE", "/api/telegram/chats/-1001"),
        ("PATCH", "/api/telegram/chats/-1001"),
        ("POST", "/api/join-requests/<id>/approve"),
        ("POST", "/api/join-requests/<id>/deny"),
        ("POST", "/api/telegram/chats/link"),
        ("POST", "/api/telegram/test"),
        ("PUT", "/api/telegram/bot"),
    ]
    _, machine = make_machine(conn, "m1", has_watchdog=True)
    for method, path in paths:
        assert call(conn, method, path, TELEGRAM_TOKEN, {}) == (
            403, {"detail": auth.PANEL_ONLY}), path
        assert call(conn, method, path, machine, {}) == (
            403, {"detail": "owner scope required"}), path
        assert call(conn, method, path, PANEL_TOKEN, {})[1] != {"detail": auth.PANEL_ONLY}, path


def test_every_route_declares_a_known_scope():
    assert all(r.scope in auth.SCOPES for r in api.ROUTES)


def test_an_unmatched_path_is_401_without_and_404_with_a_credential(conn):
    assert call(conn, "GET", "/api/nothing", None) == (401, {"detail": "unauthorized"})
    assert call(conn, "GET", "/api/nothing", PANEL_TOKEN) == (404, {"detail": "not found"})


def test_health_is_public_and_shows_only_counts(conn):
    status, body = call(conn, "GET", "/api/health", None)
    assert status == 200
    assert set(body) == {"ok", "db", "outbox_undelivered", "outbox_oldest_age_seconds"}
    assert body["outbox_oldest_age_seconds"] is None


@pytest.mark.parametrize("raw", [b"[1]", b"5", b"{bad"])
def test_a_non_object_body_is_400_after_auth(conn, raw):
    status, body = http.dispatch(
        conn, api.ROUTES, "POST", "/api/outbox/1/delivered", f"Bearer {PANEL_TOKEN}", raw
    )
    assert (status, body) == (400, {"detail": "invalid JSON"})


# --- the server: answers given before any database is opened ---

@pytest.fixture
def server_port():
    server = http.make_server("127.0.0.1", 0, api.ROUTES)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _answer(client: HTTPConnection) -> tuple[int, dict, str | None]:
    resp = client.getresponse()
    return resp.status, json.loads(resp.read()), resp.getheader("Connection")


def test_a_body_over_the_cap_is_413_and_closes_before_reading_it(server_port):
    client = HTTPConnection("127.0.0.1", server_port, timeout=5)
    client.putrequest("POST", "/api/outbox/claim")
    client.putheader("Content-Length", str(http.MAX_BODY_BYTES + 1))
    client.endheaders()
    assert _answer(client) == (413, {"detail": "body too large"}, "close")


def test_a_chunked_body_is_411_and_closes(server_port):
    # headers only: the server answers on them and closes, so a body still being written
    # would meet a closed socket
    client = HTTPConnection("127.0.0.1", server_port, timeout=5)
    client.putrequest("POST", "/api/outbox/claim")
    client.putheader("Authorization", f"Bearer {PANEL_TOKEN}")
    client.putheader("Transfer-Encoding", "chunked")
    client.endheaders()
    assert _answer(client) == (411, {"detail": "length required"}, "close")


def test_a_database_that_cannot_be_reached_is_503(server_port, monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]
    monkeypatch.setenv("WM_DATABASE_URL", f"postgresql://postgres:test@127.0.0.1:{closed}/postgres")
    client = HTTPConnection("127.0.0.1", server_port, timeout=5)
    client.request("GET", "/api/health")
    assert _answer(client)[:2] == (503, {"ok": False, "db": "down"})


def test_a_204_has_no_body_and_keeps_the_connection_usable(conn, server_port):
    sub_id = push.upsert_subscription(conn, {
        "endpoint": "https://push.example.com/a", "keys": {"p256dh": "B" * 87, "auth": "a" * 22}})
    conn.commit()
    client = HTTPConnection("127.0.0.1", server_port, timeout=5)
    client.request("DELETE", f"/api/push/subscriptions/{sub_id}",
                   headers={"Authorization": f"Bearer {PANEL_TOKEN}"})
    resp = client.getresponse()
    assert (resp.status, resp.read(), resp.getheader("Content-Length")) == (204, b"", None)
    # the same keep-alive connection: a body after the 204 would be read as this answer's start
    client.request("GET", "/api/push/subscriptions",
                   headers={"Authorization": f"Bearer {PANEL_TOKEN}"})
    assert _answer(client)[:2] == (200, {"subscriptions": []})
