"""Settings > Telegram routes against a real socket standing in for core and a fake Telegram."""
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_access import AUD, JWKS, ORIGIN, TEAM, ok
from wm_panel import access, config, main, telegram_shim

TOKEN = "123456789:AAH" + "x" * 32
SECRET = TOKEN.split(":", 1)[1]
OTHER = "987654321:BBH" + "y" * 32
VIEW = {"configured": True, "source": "panel", "bot_id": 123456789, "username": "mybot",
        "token_readable": True, "status": None}


class FakeCore:
    """Records (method, path, body) and answers canned replies per (method, path)."""

    def __init__(self):
        self.calls = []
        self.responses = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length else b""
                outer.calls.append((self.command, self.path, json.loads(raw) if raw else None))
                status, obj = outer.responses.get((self.command, self.path), (200, {}))
                payload = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def core(monkeypatch):
    fake = FakeCore()
    fake.responses[("GET", "/api/telegram/bot")] = (200, VIEW)
    fake.responses[("PUT", "/api/telegram/bot")] = (200, VIEW)
    monkeypatch.setattr(config, "CORE_URL", fake.url)
    yield fake
    fake.stop()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(telegram_shim.router)
    return TestClient(app)


def getme(bot_id=123456789, username="mybot"):
    return {"ok": True, "result": {"id": bot_id, "is_bot": True, "first_name": "My bot",
                                   "username": username}}


@pytest.fixture
def telegram(monkeypatch):
    """getMe through httpx's MockTransport; `answer` is a (status, body) pair or an exception."""
    seen = []
    state = {"answer": (200, getme())}

    def handler(request: httpx.Request):
        seen.append(request)
        answer = state["answer"]
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return httpx.Response(status, json=body)

    monkeypatch.setattr(telegram_shim, "_transport", httpx.MockTransport(handler))
    state["seen"] = seen
    return state


def put_bot(client, body):
    return client.put("/_api/telegram/bot", json=body)


# --- forwarding -------------------------------------------------------------------------

def test_routes_forward_only_declared_fields(client, core, telegram):
    r = put_bot(client, {"token": TOKEN, "bot_id": 1, "username": "evil", "source": "env"})
    assert r.status_code == 200 and r.json() == VIEW
    assert core.calls[-1] == ("PUT", "/api/telegram/bot",
                              {"token": TOKEN, "bot_id": 123456789, "username": "mybot"})

    cases = [
        ("get", "/_api/telegram/bot", None, ("GET", "/api/telegram/bot", None)),
        ("delete", "/_api/telegram/bot", None, ("DELETE", "/api/telegram/bot", None)),
        ("post", "/_api/telegram/test", {"chats": [1]}, ("POST", "/api/telegram/test", {})),
        ("get", "/_api/telegram/chats", None, ("GET", "/api/telegram/chats", None)),
        ("post", "/_api/telegram/chats/link", {"code": "BRW6-K5HH", "chat_id": 5},
         ("POST", "/api/telegram/chats/link", {"code": "BRW6-K5HH"})),
        ("patch", "/_api/telegram/chats/-1001", {"muted": True, "title": "x"},
         ("PATCH", "/api/telegram/chats/-1001", {"muted": True})),
        ("delete", "/_api/telegram/chats/42", None, ("DELETE", "/api/telegram/chats/42", None)),
    ]
    for method, path, body, expected in cases:
        core.calls.clear()
        kwargs = {"json": body} if body is not None else {}
        r = client.request(method.upper(), path, **kwargs)
        assert r.status_code == 200, (path, r.text)
        assert core.calls == [expected], path


def test_a_field_of_the_wrong_type_is_refused_before_core(client, core):
    assert client.patch("/_api/telegram/chats/42", json={"muted": 1}).status_code == 400
    assert client.post("/_api/telegram/chats/link", json={"code": 12345678}).status_code == 400
    assert core.calls == []


def test_core_answers_pass_through(client, core):
    core.responses[("POST", "/api/telegram/chats/link")] = (
        429, {"detail": "Too many tries - wait a few minutes"})
    r = client.post("/_api/telegram/chats/link", json={"code": "BRW6K5HH"})
    assert r.status_code == 429 and r.json() == {"detail": "Too many tries - wait a few minutes"}
    core.responses[("POST", "/api/telegram/test")] = (200, {"chats": 2})
    assert client.post("/_api/telegram/test").json() == {"chats": 2}


# --- the token --------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    None, 123456789, "", "1234:" + "a" * 32, "123456789:" + "a" * 29, "123456789:" + "a" * 65,
    "123456789:" + "a" * 31 + "!", "abc:" + "a" * 32, " " + TOKEN, TOKEN + "\n",
    "1234567890123:" + "a" * 32,
])
def test_token_format_check(client, core, telegram, bad):
    body = {} if bad is None else {"token": bad}
    r = put_bot(client, body)
    assert r.status_code == 400 and r.json() == {"detail": "This is not a bot token"}
    assert telegram["seen"] == [] and core.calls == []


def test_a_token_of_the_documented_shapes_is_accepted(client, core, telegram):
    for token in ("12345:" + "a" * 30, "123456789012:" + "A-_9" * 16):
        telegram["answer"] = (200, getme(int(token.split(":")[0])))
        assert put_bot(client, {"token": token}).status_code == 200


def test_getme_ok_refused_timeout(client, core, telegram):
    r = put_bot(client, {"token": TOKEN})
    assert r.status_code == 200
    sent = telegram["seen"][-1]
    assert sent.method == "GET" and str(sent.url) == f"https://api.telegram.org/bot{TOKEN}/getMe"
    assert sent.extensions["timeout"] == httpx.Timeout(5.0).as_dict()

    refusals = [
        (401, {"ok": False, "error_code": 401, "description": "Unauthorized"}),
        (404, {"ok": False, "error_code": 404, "description": "Not Found"}),
        (200, {"ok": False}),
        (200, getme(bot_id=555)),                        # the answer is another bot
        (200, {"ok": True, "result": {"id": 123456789, "is_bot": False, "username": "me"}}),
        (200, {"ok": True, "result": {"id": 123456789, "is_bot": True}}),
    ]
    for answer in refusals:
        core.calls.clear()
        telegram["answer"] = answer
        r = put_bot(client, {"token": TOKEN})
        assert r.status_code == 400, answer
        assert r.json() == {"detail": "Telegram does not accept this token"}
        assert core.calls == []

    silences = [httpx.ReadTimeout("timed out"), httpx.ConnectError("refused"),
                (502, {"ok": False}), (429, {"ok": False, "error_code": 429}), (200, [])]
    for answer in silences:
        core.calls.clear()
        telegram["answer"] = answer
        r = put_bot(client, {"token": TOKEN})
        assert r.status_code == 504, answer
        assert r.json() == {"detail": "Telegram did not answer - try again"}
        assert core.calls == []


def test_a_different_bot_is_named_and_saved_only_once_the_switch_is_asked(client, core, telegram):
    telegram["answer"] = (200, getme(bot_id=987654321, username="newbot"))
    r = put_bot(client, {"token": OTHER})
    assert r.status_code == 200 and r.json() == {"switch_to": "newbot"}
    assert [c[0] for c in core.calls] == ["GET"]

    core.calls.clear()
    r = put_bot(client, {"token": OTHER, "switch": True})
    assert r.status_code == 200 and r.json() == VIEW
    assert core.calls == [("PUT", "/api/telegram/bot",
                           {"token": OTHER, "bot_id": 987654321, "username": "newbot"})]


def test_the_same_bot_or_no_saved_bot_saves_without_asking(client, core, telegram):
    assert put_bot(client, {"token": TOKEN}).json() == VIEW              # same bot id
    for view in ({"configured": False, "source": None, "bot_id": None},
                 {"configured": False, "source": "env", "bot_id": None, "username": "envbot"}):
        core.responses[("GET", "/api/telegram/bot")] = (200, view)
        telegram["answer"] = (200, getme(bot_id=987654321, username="newbot"))
        core.calls.clear()
        assert put_bot(client, {"token": OTHER}).json() == VIEW
        assert core.calls[-1][0] == "PUT"


def test_the_switch_check_answers_like_every_route_when_core_refuses_the_panel(
        client, core, telegram, caplog):
    core.responses[("GET", "/api/telegram/bot")] = (401, {"detail": "bad token"})
    with caplog.at_level(logging.ERROR, logger="wm-panel"):
        r = put_bot(client, {"token": TOKEN})
    assert r.status_code == 503 and r.json() == {"detail": "panel misconfigured"}
    assert [rec.getMessage() for rec in caplog.records] == ["upstream rejected the panel token"]
    assert [c[0] for c in core.calls] == ["GET"]


class FakeTelegram:
    """A plain-HTTP getMe on a local socket, so the real transport and httpcore run."""

    def __init__(self, status=200, body=None):
        outer = self
        self.paths = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.paths.append(self.path)
                payload = json.dumps(body if body is not None else getme()).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()


def test_token_never_in_an_answer_or_a_log_record(client, core, monkeypatch, caplog):
    for name in ("", "httpx", "httpcore", "wm-panel", "uvicorn", "fastapi"):
        caplog.set_level(logging.DEBUG, logger=name)
    answers = []
    for status, body in [(200, None), (401, {"ok": False, "error_code": 401})]:
        fake = FakeTelegram(status, body)
        monkeypatch.setattr(telegram_shim, "TELEGRAM_API", fake.url)
        try:
            answers.append(put_bot(client, {"token": TOKEN}))
            answers.append(put_bot(client, {"token": TOKEN + "!"}))
        finally:
            fake.stop()
        assert fake.paths and fake.paths[0] == f"/bot{TOKEN}/getMe"
    # Telegram down: nothing listens there.
    monkeypatch.setattr(telegram_shim, "TELEGRAM_API", "http://127.0.0.1:1")
    answers.append(put_bot(client, {"token": TOKEN}))
    core.responses[("PUT", "/api/telegram/bot")] = (400, {"detail": "token is not a bot token"})
    monkeypatch.setattr(telegram_shim, "_transport", httpx.MockTransport(
        lambda request: httpx.Response(200, json=getme())))
    answers.append(put_bot(client, {"token": TOKEN}))

    assert [a.status_code for a in answers] == [200, 400, 400, 400, 504, 400]
    assert caplog.records, "the loggers were not captured"
    for answer in answers:
        assert SECRET not in answer.text
    for record in caplog.records:
        text = record.getMessage() + (record.exc_text or "")
        assert SECRET not in text, record.name


def test_chat_id_digits_with_optional_minus_else_404(client, core):
    for good in ("42", "-1001234567890", "0"):
        core.calls.clear()
        assert client.patch(f"/_api/telegram/chats/{good}", json={"muted": False}).status_code == 200
        assert client.delete(f"/_api/telegram/chats/{good}").status_code == 200
        assert [c[1] for c in core.calls] == [f"/api/telegram/chats/{good}"] * 2
    core.calls.clear()
    for bad in ("abc", "1.5", "--1", "-", "1-2", "+1", "%201", "1e3", "١", "1" * 20, "link"):
        assert client.patch(f"/_api/telegram/chats/{bad}", json={"muted": True}).status_code == 404
        assert client.delete(f"/_api/telegram/chats/{bad}").status_code == 404
    assert core.calls == []


def test_routes_sit_behind_access(monkeypatch, web_dir, core):
    app = main.create_app(web_dir)
    monkeypatch.setattr(access, "_verifier", access._verifier)
    access.configure(TEAM, AUD, fetch_jwks=lambda: JWKS)
    browser = TestClient(app)
    routes = [("GET", "/_api/telegram/bot"), ("PUT", "/_api/telegram/bot"),
              ("DELETE", "/_api/telegram/bot"), ("POST", "/_api/telegram/test"),
              ("GET", "/_api/telegram/chats"), ("POST", "/_api/telegram/chats/link"),
              ("PATCH", "/_api/telegram/chats/42"), ("DELETE", "/_api/telegram/chats/42")]
    for method, path in routes:
        r = browser.request(method, path, json={} if method != "GET" else None)
        assert r.status_code == 403 and r.json() == {"detail": "access_required"}, path
        if method != "GET":
            r = browser.request(method, path, json={}, headers=ok())
            assert r.json() == {"detail": "bad_origin"}, path
    assert core.calls == []
    # Mounted: with Access passed, the routes answer from core.
    assert browser.get("/_api/telegram/bot", headers=ok()).json() == VIEW
    r = browser.delete("/_api/telegram/chats/42", headers=ok() | {"Origin": ORIGIN})
    assert r.status_code == 200 and core.calls[-1][:2] == ("DELETE", "/api/telegram/chats/42")
