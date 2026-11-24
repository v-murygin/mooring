"""The two socket routes, against a fake core on a real loopback socket.

Every socket is driven through ONE entered TestClient, so all share one event loop, as the
deployed panel (uvicorn, one worker) does; otherwise starlette gives each its own portal thread.
"""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient

from wm_panel import access, config, relay, upstream, ws

MACHINE_TOKEN = "machine-token-for-tests"


class FakeCore:
    """A stdlib stand-in for core: a real socket, so upstream's headers, paths and
    timeouts are exercised for real. `calls` and `headers` are what tests assert."""

    def __init__(self):
        self.calls = []            # (method, path, parsed body or None)
        self.headers = []          # lower-cased request headers, one dict per call
        self.responses = {}        # (method, path) -> [(status, obj), ...]; the last repeats
        self.default = (404, {"detail": "not found"})
        self.machines = {}         # machine token -> machine id, for whoami as core answers it
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length else b""
                outer.calls.append((self.command, self.path, json.loads(raw) if raw else None))
                outer.headers.append({k.lower(): v for k, v in self.headers.items()})
                path = self.path.split("?")[0]
                bearer = self.headers.get("Authorization", "").removeprefix("Bearer ")
                queued = outer.responses.get((self.command, path))
                if path == "/api/machine/whoami" and bearer in outer.machines:
                    status, obj = 200, {"machine_id": outer.machines[bearer], "name": "m"}
                elif queued:
                    status, obj = queued.pop(0) if len(queued) > 1 else queued[0]
                else:
                    status, obj = outer.default
                payload = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = _handle
            do_POST = _handle

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def start(self):
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()

    def reply(self, method, path, status, obj, *then):
        """Answer `(status, obj)`, then each `(status, obj)` of `then` in turn; the last one
        repeats."""
        self.responses[(method, path)] = [(status, obj), *then]

    def session(self, session_id, machine_id=1, origin="platform"):
        self.reply("GET", f"/api/sessions/{session_id}", 200, {
            "session": {"id": int(session_id), "machine_id": machine_id, "origin": origin,
                        "tmux_name": f"cs-{session_id}", "state": "running"},
            "events": [], "answer": None,
        })


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    monkeypatch.setattr(relay, "registry", relay.Registry())


@pytest.fixture
def core(monkeypatch):
    fake = FakeCore().start()
    monkeypatch.setattr(config, "CORE_URL", fake.url)
    yield fake
    fake.stop()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(ws.router)
    with TestClient(app) as entered:
        yield entered


@pytest.fixture
def allowed(monkeypatch):
    monkeypatch.setattr(access, "verify_websocket", lambda websocket: True)


def agent_socket(client, token=MACHINE_TOKEN):
    headers = {} if token is None else {"X-WM-Machine-Token": token}
    return client.websocket_connect("/ws/agent", headers=headers)


def session_socket(client, session_id):
    return client.websocket_connect(f"/ws/session/{session_id}")


def open_streams(sock, terminal=True, chat=False):
    sock.send_text(json.dumps({"t": "streams", "terminal": terminal, "chat": chat}))
    return json.loads(sock.receive_text())


def claim(sock):
    sock.send_text(json.dumps({"t": "claim"}))
    reply = json.loads(sock.receive_text())
    assert reply["t"] == "claim"
    return reply["writer"]


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for the relay to settle")


def refused_with(code, connect, send=None):
    with pytest.raises(WebSocketDisconnect) as caught, connect() as sock:
        if send is not None:
            sock.send_text(send)
        sock.receive_text()
    return caught.value.code == code


# --- the agent socket --------------------------------------------------------

def test_agent_socket_resolves_its_machine_through_whoami(core, client, allowed):
    core.reply("GET", "/api/machine/whoami", 200, {"machine_id": 7, "name": "studio"})
    core.session("3", machine_id=7)
    core.session("4", machine_id=1)
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(7))
        assert core.calls[0][:2] == ("GET", "/api/machine/whoami")
        assert core.headers[0]["authorization"] == f"Bearer {MACHINE_TOKEN}"
        assert not relay.registry.has_agent(1)

        with session_socket(client, "3") as three, session_socket(client, "4") as four:
            assert open_streams(three) == {"t": "agent", "online": True}
            assert open_streams(four) == {"t": "agent", "online": False}
            attach = json.loads(agent.receive_text())
            assert attach["t"] == "attach" and attach["session"] == "3"

            agent.send_text(json.dumps({"t": "out", "session": "4", "b64": "bm8="}))
            agent.send_text(json.dumps({"t": "out", "session": "3", "b64": "aGk="}))
            # Session 3's first output frame is the one addressed to it: session 4
            # belongs to machine 1, and nothing from machine 7 reached it.
            assert json.loads(three.receive_text())["b64"] == "aGk="
            assert claim(four) is True       # four's next frame is its own claim reply


def test_agent_socket_refuses_an_empty_or_rejected_token(core, client):
    assert refused_with(1008, lambda: agent_socket(client, token=None))
    assert refused_with(1008, lambda: agent_socket(client, token=""))
    assert core.calls == []

    core.reply("GET", "/api/machine/whoami", 401, {"detail": "unauthorized"})
    assert refused_with(1008, lambda: agent_socket(client))
    core.reply("GET", "/api/machine/whoami", 200, {"machine_id": "7", "name": "studio"})
    assert refused_with(1008, lambda: agent_socket(client))
    core.reply("GET", "/api/machine/whoami", 500, {"detail": "boom"})
    assert refused_with(1008, lambda: agent_socket(client))
    assert not relay.registry.agents


WHOAMI_7 = (200, {"machine_id": 7, "name": "studio"})


def _whoamis(core) -> int:
    return sum(1 for call in core.calls if call[1] == "/api/machine/whoami")


@pytest.mark.parametrize("second", [(401, {"detail": "unauthorized"}),
                                    (200, {"machine_id": 8, "name": "air"})])
def test_a_socket_whose_machine_was_removed_during_the_handshake_is_closed(core, client, second):
    # core says 7 at the handshake; the removal runs before the attach and finds no socket, so
    # the check made once the socket is registered gets the revoked token's 401 (or the token
    # now names another machine)
    core.reply("GET", "/api/machine/whoami", *WHOAMI_7, second)
    with agent_socket(client) as agent:
        wait_for(lambda: _whoamis(core) == 2 and not relay.registry.agents)
        with pytest.raises(WebSocketDisconnect) as caught:
            agent.receive_text()
    assert caught.value.code == relay.REMOVED_CLOSE


@pytest.mark.parametrize("second", [WHOAMI_7, (500, {"detail": "boom"}),
                                    (503, {"detail": "starting"})])
def test_a_socket_stays_when_the_second_check_agrees_or_core_fails(core, client, second):
    core.reply("GET", "/api/machine/whoami", *WHOAMI_7, second)
    with agent_socket(client):
        wait_for(lambda: relay.registry.has_agent(7) and _whoamis(core) == 2)
        time.sleep(0.05)
        assert relay.registry.has_agent(7)


def test_a_socket_stays_when_core_is_down_for_the_second_check(client, monkeypatch):
    # UpstreamDown cannot be timed between two calls of a real core
    calls: list[str] = []

    def call(*args, **kwargs):
        calls.append("whoami")
        if len(calls) == 1:
            return WHOAMI_7
        raise upstream.UpstreamDown("down")

    monkeypatch.setattr(upstream, "call", call)
    with agent_socket(client):
        wait_for(lambda: relay.registry.has_agent(7) and len(calls) == 2)
        time.sleep(0.05)
        assert relay.registry.has_agent(7)


def test_agent_socket_answers_1011_when_core_is_down(client, monkeypatch):
    monkeypatch.setattr(config, "CORE_URL", "http://127.0.0.1:1")
    assert refused_with(1011, lambda: agent_socket(client))


# --- the session socket ------------------------------------------------------

def test_session_socket_needs_access(core, client, monkeypatch):
    monkeypatch.setattr(access, "verify_websocket", lambda websocket: False)
    core.session("1")
    assert refused_with(1008, lambda: session_socket(client, "1"))
    assert core.calls == []


def test_session_socket_verifies_access_off_the_event_loop(core, client, monkeypatch):
    """A key refetch inside the verification is a blocking HTTP call of up to 5 s;
    on the loop it would freeze the relay, every agent socket and the input route."""
    on_loop = []

    def verify(websocket):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return False

    monkeypatch.setattr(access, "verify_websocket", verify)
    core.session("1")
    assert refused_with(1008, lambda: session_socket(client, "1"))
    assert on_loop == [False]


def test_session_socket_refuses_an_unknown_session_or_a_bad_id(core, client, allowed):
    for bad in ("0", "-1", "cs-1", "01", "1%0A"):
        assert refused_with(1008, lambda bad=bad: session_socket(client, bad)), bad
    assert core.calls == []
    assert refused_with(1008, lambda: session_socket(client, "5"))     # core 404
    assert [c[1] for c in core.calls] == ["/api/sessions/5"]
    assert core.headers[0]["authorization"] == f"Bearer {config.PANEL_TOKEN}"


def test_session_socket_answers_1011_when_core_is_down(client, allowed, monkeypatch):
    monkeypatch.setattr(config, "CORE_URL", "http://127.0.0.1:1")
    assert refused_with(1011, lambda: session_socket(client, "1"))


def test_external_sessions_get_no_terminal_stream(core, client, allowed):
    core.reply("GET", "/api/machine/whoami", 200, {"machine_id": 1, "name": "studio"})
    core.session("1", origin="external")
    core.session("2", origin="platform")
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with session_socket(client, "1") as external:
            assert open_streams(external, terminal=True, chat=True) == {
                "t": "agent", "online": True}
            # No terminal stream, no keyboard.
            assert claim(external) is False
            external.send_text(json.dumps({"t": "keys", "text": "ls\r"}))
            external.send_text(json.dumps({"t": "resize", "cols": 80, "rows": 24}))
            assert claim(external) is False         # the frames above were handled
            [v] = relay.registry.viewers["1"]
            assert v.streams == frozenset({"chat"})
            with session_socket(client, "2") as platform:
                open_streams(platform)
                # The agent's FIRST frame is session 2's attach: no attach, keys or
                # resize for the external session came before it.
                assert json.loads(agent.receive_text()) == {
                    "t": "attach", "session": "2",
                    "viewer": next(iter(relay.registry.viewers["2"])).viewer_id}


def test_the_first_frame_must_name_the_streams(core, client, allowed, monkeypatch):
    core.session("1")

    def connect():
        return session_socket(client, "1")

    assert refused_with(1008, connect, json.dumps({"t": "keys", "text": "ls\r"}))
    assert refused_with(1008, connect, json.dumps({"t": "streams", "terminal": 1, "chat": False}))
    assert refused_with(1008, connect, "{not json")

    monkeypatch.setattr(ws, "STREAMS_TIMEOUT_SECONDS", 0.1)
    assert refused_with(1008, connect)
    assert not relay.registry.viewers
