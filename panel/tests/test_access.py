import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from wm_panel import access, config, main

TEAM = "team.cloudflareaccess.com"
AUD = "aud-tag-for-tests"
ORIGIN = "https://panel.example.test"


def _key_pair():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, private.public_key()


PRIVATE, PUBLIC = _key_pair()
FOREIGN_PRIVATE, _ = _key_pair()
JWK = jwt.algorithms.RSAAlgorithm.to_jwk(PUBLIC, as_dict=True) | {"kid": "k1", "alg": "RS256"}
JWKS = {"keys": [JWK]}


def token(key=PRIVATE, kid="k1", **overrides):
    now = int(time.time())
    claims = {
        "aud": [AUD],
        "iss": f"https://{TEAM}",
        "exp": now + 600,
        "iat": now,
        "email": "owner@example.com",
    }
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


BAD = {
    "wrong_aud": lambda: token(aud=["other"]),
    "expired": lambda: token(exp=int(time.time()) - 60),
    "foreign_key": lambda: token(key=FOREIGN_PRIVATE),
    "wrong_iss": lambda: token(iss="https://other.cloudflareaccess.com"),
    "garbage": lambda: "not.a.jwt",
}


def ok():
    return {"Cf-Access-Jwt-Assertion": token()}


@pytest.fixture
def client(monkeypatch, web_dir):
    # create_app runs install(), which configures from the (empty) test env;
    # the test verifier is set after it, and monkeypatch puts the module
    # verifier back at teardown.
    app = main.create_app(web_dir)
    monkeypatch.setattr(access, "_verifier", access._verifier)
    access.configure(TEAM, AUD, fetch_jwks=lambda: JWKS)
    return TestClient(app)


def test_a_request_without_an_assertion_is_refused(client):
    r = client.get("/_api/config")
    assert r.status_code == 403 and r.json() == {"detail": "access_required"}


@pytest.mark.parametrize("bad", ["wrong_aud", "expired", "foreign_key", "wrong_iss", "garbage"])
def test_a_wrong_audience_or_expired_or_foreign_key_assertion_is_refused(client, bad):
    r = client.get("/", headers={"Cf-Access-Jwt-Assertion": BAD[bad]()})
    assert r.status_code == 403 and r.json() == {"detail": "access_required"}


def test_a_valid_assertion_reaches_the_route(client):
    assert client.get("/healthz").status_code == 200  # exempt
    r = client.get("/", headers=ok())
    assert r.status_code == 200 and "<html" in r.text
    assert client.get("/assets/a.js", headers=ok()).status_code == 200


def test_the_team_domain_is_normalized(monkeypatch, web_dir):
    app = main.create_app(web_dir)
    monkeypatch.setattr(access, "_verifier", access._verifier)
    access.configure(f"https://{TEAM}/", AUD, fetch_jwks=lambda: JWKS)
    assert TestClient(app).get("/", headers=ok()).status_code == 200


def test_state_changing_requests_need_the_panels_origin(client):
    h = ok()
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        r = client.request(method, "/_api/machines", headers=h, json={})
        assert r.status_code == 403 and r.json() == {"detail": "bad_origin"}
    h["Origin"] = "https://evil.example.test"
    assert client.post("/_api/machines", headers=h, json={}).json() == {"detail": "bad_origin"}
    h["Origin"] = ORIGIN
    assert client.post("/_api/machines", headers=h, json={}).status_code != 403
    # a read needs no Origin
    assert client.get("/", headers=ok()).status_code == 200


def test_an_unknown_kid_refetches_once_then_refuses(monkeypatch):
    fetches = []
    now = [1000.0]
    monkeypatch.setattr(access, "_monotonic", lambda: now[0])

    def fetch():
        fetches.append(now[0])
        return JWKS

    verifier = access.AccessVerifier(TEAM, AUD, fetch_jwks=fetch)
    assert verifier.verify(token())["email"] == "owner@example.com"
    assert len(fetches) == 1  # the first verify loads the keys
    assert verifier.verify(token())["email"] == "owner@example.com"
    assert len(fetches) == 1  # cached

    now[0] += 61
    for _ in range(3):
        with pytest.raises(access.AccessDenied):
            verifier.verify(token(kid="k2"))
    assert len(fetches) == 2  # one refetch for the unknown kid, not one per request

    now[0] += 30
    with pytest.raises(access.AccessDenied):
        verifier.verify(token(kid="k2"))
    assert len(fetches) == 2  # still inside REFETCH_MIN_SECONDS

    now[0] += access.REFETCH_MIN_SECONDS
    with pytest.raises(access.AccessDenied):
        verifier.verify(token(kid="k2"))
    assert len(fetches) == 3


def test_a_rotated_key_is_found_by_the_refetch(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(access, "_monotonic", lambda: now[0])
    rotated = jwt.algorithms.RSAAlgorithm.to_jwk(FOREIGN_PRIVATE.public_key(), as_dict=True)
    answers = [JWKS, {"keys": [JWK, rotated | {"kid": "k2"}]}]
    verifier = access.AccessVerifier(TEAM, AUD, fetch_jwks=lambda: answers.pop(0))
    verifier.verify(token())
    now[0] += access.REFETCH_MIN_SECONDS
    assert verifier.verify(token(key=FOREIGN_PRIVATE, kid="k2"))["aud"] == [AUD]


def test_a_failing_key_fetch_refuses(monkeypatch):
    def down():
        raise OSError("unreachable")

    with pytest.raises(access.AccessDenied):
        access.AccessVerifier(TEAM, AUD, fetch_jwks=down).verify(token())


def _socket_app():
    app = FastAPI()

    @app.websocket("/ws/session/{session_id}")
    async def session_socket(ws: WebSocket, session_id: str):
        if not access.verify_websocket(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        await ws.send_json({"t": "streams"})
        await ws.close()

    return TestClient(app)


def _refused_code(client, headers):
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/ws/session/7", headers=headers) as ws,
    ):
        ws.receive_json()
    return exc.value.code


def test_the_browser_socket_is_refused_without_an_assertion(monkeypatch):
    monkeypatch.setattr(access, "_verifier", None)
    access.configure(TEAM, AUD, fetch_jwks=lambda: JWKS)
    client = _socket_app()
    assert _refused_code(client, {"Origin": ORIGIN}) == 1008
    assert _refused_code(client, ok() | {"Origin": "https://evil.example.test"}) == 1008
    assert _refused_code(client, ok()) == 1008  # no Origin at all
    bad = {"Cf-Access-Jwt-Assertion": BAD["wrong_aud"](), "Origin": ORIGIN}
    assert _refused_code(client, bad) == 1008
    with client.websocket_connect("/ws/session/7", headers=ok() | {"Origin": ORIGIN}) as ws:
        assert ws.receive_json() == {"t": "streams"}


def test_the_browser_socket_is_refused_when_access_is_not_configured(monkeypatch):
    monkeypatch.setattr(access, "_verifier", None)
    access.configure("", AUD)
    assert _refused_code(_socket_app(), ok() | {"Origin": ORIGIN}) == 1008


def test_ws_agent_and_healthz_need_no_assertion(client):
    assert access.EXEMPT_PATHS == frozenset({"/healthz", "/ws/agent"})
    assert client.get("/healthz").status_code == 200
    r = client.get("/ws/agent")
    assert r.status_code in (404, 405)  # routing answers, never the Access layer
    assert client.post("/ws/agent").status_code in (404, 405)
    assert client.get("/healthz/x").status_code == 403  # exact paths only


def test_missing_access_config_fails_closed(client, caplog):
    access.configure("", AUD)
    assert "Cloudflare Access is not configured" in caplog.text
    r = client.get("/", headers=ok())
    assert r.status_code == 403 and r.json() == {"detail": "Access not configured"}
    access.configure(TEAM, "")
    r = client.get("/", headers=ok())
    assert r.status_code == 403 and r.json() == {"detail": "Access not configured"}


def test_install_configures_from_config(monkeypatch, web_dir):
    monkeypatch.setattr(access, "_verifier", access._verifier)
    monkeypatch.setattr(config, "ACCESS_TEAM_DOMAIN", TEAM)
    monkeypatch.setattr(config, "ACCESS_AUD", AUD)
    main.create_app(web_dir)
    assert isinstance(access._verifier, access.AccessVerifier)
