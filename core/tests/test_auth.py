import pytest
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call, make_machine

from wm_core import api, auth


def test_front_tokens_get_owner_and_read(conn):
    p = auth.resolve(conn, f"Bearer {PANEL_TOKEN}")
    assert p == auth.Principal("panel", frozenset({"owner", "read"}), None)
    assert auth.resolve(conn, f"Bearer {TELEGRAM_TOKEN}").actor == "telegram"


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
    from wm_core import http

    status, body = http.dispatch(
        conn, api.ROUTES, "POST", "/api/outbox/1/delivered", f"Bearer {PANEL_TOKEN}", raw
    )
    assert (status, body) == (400, {"detail": "invalid JSON"})
