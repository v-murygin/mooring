"""The browser API shim against a real socket standing in for core."""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from wm_panel import config, shim

UUID = "0b6e1f5e-5d1c-4f55-9d1e-3f9a8c7b2a10"


class FakeCore:
    """Records (method, path-with-query, body, authorization) and answers canned replies."""

    def __init__(self):
        self.calls = []
        self.responses = {}  # (method, path-without-query) -> (status, obj)
        self.delays = {}  # (method, path-without-query) -> seconds before the answer
        self.default = (200, {})
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                outer.calls.append(
                    (self.command, self.path, body, self.headers.get("Authorization"))
                )
                route = (self.command, self.path.split("?")[0])
                time.sleep(outer.delays.get(route, 0))
                status, obj = outer.responses.get(route, outer.default)
                payload = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = do_PATCH = do_DELETE = _handle

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def core(monkeypatch):
    fake = FakeCore()
    monkeypatch.setattr(config, "CORE_URL", fake.url)
    yield fake
    fake.stop()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(shim.router)
    return TestClient(app)


def _only(core):
    assert len(core.calls) == 1, core.calls
    return core.calls[0]


def _reaches(core, method, path, body=None):
    assert _only(core) == (method, path, body, f"Bearer {config.PANEL_TOKEN}")


def test_get_sessions_reaches_core_with_the_panel_token(client, core):
    r = client.get("/_api/sessions?view=ended&machine_id=2&state=idle&origin=local&evil=1")
    assert r.status_code == 200
    _reaches(core, "GET", "/api/sessions?view=ended&machine_id=2&state=idle&origin=local")


def test_get_sessions_without_a_filter_sends_no_query(client, core):
    client.get("/_api/sessions")
    _reaches(core, "GET", "/api/sessions")


def test_get_session_reaches_core_with_the_panel_token(client, core):
    client.get("/_api/sessions/7")
    _reaches(core, "GET", "/api/sessions/7")


def test_post_sessions_reaches_core_with_the_panel_token(client, core):
    body = {"machine_id": 1, "cwd": "/w", "model": "m", "effort": "high",
            "permission_mode": "default", "prompt": "p", "title": "t", "switch_to": 2,
            "resume_from": "abc"}
    client.post("/_api/sessions", json={**body, "evil": True})
    _reaches(core, "POST", "/api/sessions", body)


def test_post_sessions_stop_reaches_core_with_the_panel_token(client, core):
    client.post("/_api/sessions/7/stop", json={"evil": 1})
    _reaches(core, "POST", "/api/sessions/7/stop", {})


def test_post_sessions_resume_reaches_core_with_the_panel_token(client, core):
    body = {"model": "m", "effort": "low", "permission_mode": "plan", "message": "go",
            "switch_to": 3}
    client.post("/_api/sessions/7/resume", json={**body, "x": 1})
    _reaches(core, "POST", "/api/sessions/7/resume", body)


def test_post_sessions_answers_reaches_core_with_the_panel_token(client, core):
    body = {"marker_id": 3, "choice": "yes", "generation": 1}
    client.post("/_api/sessions/7/answers", json=body)
    _reaches(core, "POST", "/api/sessions/7/answers", body)


def test_post_sessions_reopen_reaches_core_with_the_panel_token(client, core):
    client.post("/_api/sessions/7/answers/3/reopen", json={"generation": 2, "x": 1})
    _reaches(core, "POST", "/api/sessions/7/answers/3/reopen", {"generation": 2})


def test_get_commands_reaches_core_with_the_panel_token(client, core):
    client.get(f"/_api/commands/{UUID}")
    _reaches(core, "GET", f"/api/commands/{UUID}")


def test_get_machines_reaches_core_with_the_panel_token(client, core):
    client.get("/_api/machines")
    _reaches(core, "GET", "/api/machines")


def test_post_machines_reaches_core_with_the_panel_token(client, core):
    client.post("/_api/machines", json={"name": "studio"})
    _reaches(core, "POST", "/api/machines", {"name": "studio"})


def test_patch_machines_reaches_core_with_the_panel_token(client, core):
    client.patch("/_api/machines/4", json={"name": "new"})
    _reaches(core, "PATCH", "/api/machines/4", {"name": "new"})


def test_delete_machines_reaches_core_with_the_panel_token(client, core):
    client.delete("/_api/machines/4")
    _reaches(core, "DELETE", "/api/machines/4")


def test_post_machines_switch_account_reaches_core_with_the_panel_token(client, core):
    client.post("/_api/machines/4/switch-account", json={"account": 3})
    _reaches(core, "POST", "/api/machines/4/switch-account", {"account": 3})


def test_get_machines_folders_reaches_core_with_the_panel_token(client, core):
    client.get("/_api/machines/4/folders", params={"path": "/a b/&c"})
    _reaches(core, "GET", "/api/machines/4/folders?path=%2Fa%20b%2F%26c")


def test_get_machines_watchdog_reaches_core_with_the_panel_token(client, core):
    client.get("/_api/machines/4/watchdog")
    _reaches(core, "GET", "/api/machines/4/watchdog")


def test_post_machines_watchdog_command_reaches_core_with_the_panel_token(client, core):
    client.post("/_api/machines/4/watchdog/update", json={"tag": "v0.2.0", "x": 1})
    _reaches(core, "POST", "/api/machines/4/watchdog/commands",
             {"command": "update", "tag": "v0.2.0"})


def test_post_machines_watchdog_restart_sends_no_tag(client, core):
    client.post("/_api/machines/4/watchdog/restart")
    _reaches(core, "POST", "/api/machines/4/watchdog/commands", {"command": "restart"})


def test_get_health_reaches_core_with_the_panel_token(client, core):
    core.responses[("GET", "/api/health")] = (200, {"ok": True})
    core.responses[("GET", "/api/machines")] = (200, {"machines": [
        {"id": 1, "name": "studio", "online": True, "last_seen_at": "t", "roots": ["/x"]}]})
    r = client.get("/_api/health")
    assert r.json() == {"core": {"ok": True}, "machines": [
        {"machine_id": 1, "name": "studio", "online": True, "last_seen_at": "t"}]}
    assert [c[:2] for c in core.calls] == [("GET", "/api/health"), ("GET", "/api/machines")]
    assert all(c[3] == f"Bearer {config.PANEL_TOKEN}" for c in core.calls)


def test_get_config_answers_the_install_command_and_calls_nothing(client, core, monkeypatch):
    monkeypatch.setattr(config, "AGENT_INSTALL", "curl x | sh")
    assert client.get("/_api/config").json() == {"install_command": "curl x | sh"}
    assert core.calls == []


def test_upstream_down_is_502_with_no_detail_leak(client, monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    monkeypatch.setattr(config, "CORE_URL", f"http://127.0.0.1:{port}")
    r = client.get("/_api/machines")
    assert r.status_code == 502 and r.json() == {"detail": "core unreachable"}


@pytest.mark.parametrize("status", [401, 403])
def test_core_rejecting_the_panel_token_is_503_misconfigured(client, core, status):
    core.default = (status, {"detail": "nope"})
    r = client.get("/_api/machines")
    assert r.status_code == 503 and r.json() == {"detail": "panel misconfigured"}


def test_unknown_body_fields_are_dropped_and_wrong_types_are_400(client, core):
    client.post("/_api/machines", json={"name": "x", "evil": 1})
    assert _only(core)[2] == {"name": "x"}
    core.calls.clear()
    for bad in ({"account": "3"}, {"account": True}):
        r = client.post("/_api/machines/4/switch-account", json=bad)
        assert r.status_code == 400 and r.json() == {"detail": "account must be a int"}
    assert client.post("/_api/machines", content=b"[1]").status_code == 400
    assert core.calls == []


def test_core_status_codes_pass_through(client, core):
    core.responses[("POST", "/api/sessions/7/answers")] = (409, {"detail": "not open"})
    core.responses[("GET", "/api/machines/4/folders")] = (504, {"detail": "machine unreachable"})
    r = client.post("/_api/sessions/7/answers",
                    json={"marker_id": 1, "choice": "yes", "generation": 0})
    assert r.status_code == 409 and r.json() == {"detail": "not open"}
    assert client.get("/_api/machines/4/folders?path=/x").status_code == 504


def test_a_folder_list_core_holds_past_the_usual_timeout_still_answers_504(client, core):
    # core waits for the machine before its 504: longer than every other call's read timeout
    route = ("GET", "/api/machines/4/folders")
    core.responses[route] = (504, {"detail": "machine unreachable"})
    core.delays[route] = 6
    r = client.get("/_api/machines/4/folders?path=/x")
    assert (r.status_code, r.json()) == (504, {"detail": "machine unreachable"})


def test_answers_forward_the_other_text(client, core):
    body = {"marker_id": 3, "choice": "other", "generation": 1, "text": "blue"}
    client.post("/_api/sessions/7/answers", json=body)
    assert _only(core)[2] == body


def test_a_command_status_is_proxied_and_a_bad_id_never_reaches_core(client, core):
    core.responses[("GET", f"/api/commands/{UUID}")] = (200, {"command": {"status": "done"}})
    assert client.get(f"/_api/commands/{UUID}").json() == {"command": {"status": "done"}}
    core.calls.clear()
    for bad in ("1", "%2e%2e%2fmachines", f"{UUID}x"):
        assert client.get(f"/_api/commands/{bad}").status_code == 404
    assert core.calls == []


def test_an_unknown_watchdog_command_is_404_and_reaches_nothing(client, core):
    assert client.post("/_api/machines/4/watchdog/format").status_code == 404
    assert core.calls == []


def test_health_still_answers_when_machines_fails(client, core):
    core.responses[("GET", "/api/health")] = (200, {"ok": True})
    core.responses[("GET", "/api/machines")] = (500, {"detail": "boom"})
    r = client.get("/_api/health")
    assert r.status_code == 200 and r.json() == {"core": {"ok": True}, "machines": None}
