"""The browser API shim against a real socket standing in for core."""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from wm_panel import config, push, relay, shim

UUID = "0b6e1f5e-5d1c-4f55-9d1e-3f9a8c7b2a10"

_PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_JWKS = {"keys": [jwt.algorithms.RSAAlgorithm.to_jwk(_PRIVATE.public_key(), as_dict=True)
                  | {"kid": "k1", "alg": "RS256"}]}


def _access_token():
    now = int(time.time())
    claims = {"aud": ["aud"], "iss": "https://team.cloudflareaccess.com", "exp": now + 600,
              "iat": now, "email": "owner@example.com"}
    return jwt.encode(claims, _PRIVATE, algorithm="RS256", headers={"kid": "k1"})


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
    body = {"machine_id": 1, "cwd": "/w", "agent": "claude", "model": "m", "effort": "high",
            "permission_mode": "default", "prompt": "p", "title": "t", "account": 2,
            "resume_from": "abc"}
    client.post("/_api/sessions", json={**body, "evil": True})
    _reaches(core, "POST", "/api/sessions", body)


def test_post_sessions_stop_reaches_core_with_the_panel_token(client, core):
    client.post("/_api/sessions/7/stop", json={"evil": 1})
    _reaches(core, "POST", "/api/sessions/7/stop", {})


def test_post_sessions_resume_reaches_core_with_the_panel_token(client, core):
    body = {"agent": "claude", "model": "m", "effort": "low", "permission_mode": "plan",
            "message": "go", "account": 3}
    client.post("/_api/sessions/7/resume", json={**body, "x": 1})
    _reaches(core, "POST", "/api/sessions/7/resume", body)


def test_post_sessions_resume_forwards_an_explicit_null_account_to_unpin(client, core):
    client.post("/_api/sessions/7/resume", json={"account": None, "model": None})
    _reaches(core, "POST", "/api/sessions/7/resume", {"account": None})


def test_post_sessions_resume_without_account_sends_no_account(client, core):
    client.post("/_api/sessions/7/resume", json={"message": "go"})
    _reaches(core, "POST", "/api/sessions/7/resume", {"message": "go"})


def test_handoff_is_proxied_without_body(client, core):
    core.responses[("POST", "/api/sessions/7/handoff")] = (200, {"pending": True})
    r = client.post("/_api/sessions/7/handoff", json={"evil": 1})
    assert r.status_code == 200
    assert r.json() == {"pending": True}
    _reaches(core, "POST", "/api/sessions/7/handoff", {})


def test_handoff_passes_core_refusals_through(client, core):
    core.responses[("POST", "/api/sessions/7/handoff")] = (
        409, {"detail": "The session is still starting"})
    r = client.post("/_api/sessions/7/handoff")
    assert r.status_code == 409
    assert r.json() == {"detail": "The session is still starting"}


def test_post_sessions_answers_reaches_core_with_the_panel_token(client, core):
    body = {"marker_id": 3, "decision": "allow", "generation": 1}
    client.post("/_api/sessions/7/answers", json={**body, "choice": "yes", "x": 1})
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


class _AgentSocket:
    def __init__(self):
        self.closed = None

    async def close(self, code=1000):
        self.closed = code


@pytest.mark.parametrize("status, closed", [(200, relay.REMOVED_CLOSE), (404, None),
                                            (502, None)])
def test_removing_a_machine_closes_its_agent_socket_only_once_core_removed_it(
        client, core, monkeypatch, status, closed):
    monkeypatch.setattr(relay, "registry", relay.Registry())
    removed, other = _AgentSocket(), _AgentSocket()
    relay.registry.attach_agent(4, removed)
    relay.registry.attach_agent(5, other)
    core.responses[("DELETE", "/api/machines/4")] = (status, {})
    assert client.delete("/_api/machines/4").status_code == status
    assert removed.closed == closed
    assert relay.registry.has_agent(4) is (closed is None)
    assert other.closed is None and relay.registry.has_agent(5)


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
        {"id": 1, "name": "studio", "online": True, "asleep": True, "last_seen_at": "t", "roots": ["/x"]}]})
    r = client.get("/_api/health")
    assert r.json() == {"core": {"ok": True}, "machines": [
        {"machine_id": 1, "name": "studio", "online": True, "asleep": True, "last_seen_at": "t"}]}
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
                    json={"marker_id": 1, "decision": "allow", "generation": 0})
    assert r.status_code == 409 and r.json() == {"detail": "not open"}
    assert client.get("/_api/machines/4/folders?path=/x").status_code == 504


def test_a_folder_list_core_holds_past_the_usual_timeout_still_answers_504(client, core):
    # core waits for the machine before its 504: longer than every other call's read timeout
    route = ("GET", "/api/machines/4/folders")
    core.responses[route] = (504, {"detail": "machine unreachable"})
    core.delays[route] = 6
    r = client.get("/_api/machines/4/folders?path=/x")
    assert (r.status_code, r.json()) == (504, {"detail": "machine unreachable"})


def test_answers_forward_a_whole_answer(client, core):
    body = {"marker_id": 3, "generation": 1,
            "answers": [{"picks": [1], "other": None}, {"picks": [], "other": "blue"}]}
    client.post("/_api/sessions/7/answers", json={**body, "text": "x"})
    assert _only(core)[2] == body
    core.calls.clear()
    for bad in ({"decision": 1}, {"answers": {"picks": [1]}}):
        r = client.post("/_api/sessions/7/answers", json={"marker_id": 3, "generation": 1, **bad})
        assert r.status_code == 400
    assert core.calls == []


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


# --- archive and worktree -----------------------------------------------------------

def test_archive_reaches_core(client, core):
    client.post("/_api/sessions/7/archive", json={"evil": 1})
    _reaches(core, "POST", "/api/sessions/7/archive", {})


def test_unarchive_reaches_core(client, core):
    client.post("/_api/sessions/7/unarchive")
    _reaches(core, "POST", "/api/sessions/7/unarchive", {})


def test_rename_forwards_only_the_title_and_an_explicit_null(client, core):
    client.post("/_api/sessions/7/title", json={"title": "Login bug", "evil": 1})
    _reaches(core, "POST", "/api/sessions/7/title", {"title": "Login bug"})
    core.calls.clear()
    client.post("/_api/sessions/7/title", json={"title": None})
    _reaches(core, "POST", "/api/sessions/7/title", {"title": None})
    core.calls.clear()
    assert client.post("/_api/sessions/7/title", json={"title": 5}).status_code == 400
    assert core.calls == []


def test_archive_ended_reaches_core_with_only_machine_id(client, core):
    core.responses[("POST", "/api/sessions/archive-ended")] = (200, {"archived": 3})
    r = client.post("/_api/sessions/archive-ended", json={"machine_id": 2, "evil": 1})
    assert r.json() == {"archived": 3}
    _reaches(core, "POST", "/api/sessions/archive-ended", {"machine_id": 2})
    core.calls.clear()
    client.post("/_api/sessions/archive-ended")
    _reaches(core, "POST", "/api/sessions/archive-ended", {})


def test_worktree_remove_reaches_core(client, core):
    core.responses[("POST", "/api/sessions/7/worktree/remove")] = (409, {"detail": "running"})
    r = client.post("/_api/sessions/7/worktree/remove", json={"path": "/etc"})
    assert (r.status_code, r.json()) == (409, {"detail": "running"})
    _reaches(core, "POST", "/api/sessions/7/worktree/remove", {})


def test_view_archived_passes_through(client, core):
    client.get("/_api/sessions?view=archived&machine_id=2")
    _reaches(core, "GET", "/api/sessions?view=archived&machine_id=2")


def test_new_session_forwards_the_agent(client, core):
    body = {"machine_id": 1, "cwd": "/w", "agent": "codex", "model": "m", "effort": "high",
            "permission_mode": "default"}
    client.post("/_api/sessions", json=body)
    _reaches(core, "POST", "/api/sessions", body)
    core.calls.clear()
    assert client.post("/_api/sessions", json={"agent": 1}).status_code == 400
    assert core.calls == []


def test_new_session_forwards_fork_from_and_worktree(client, core):
    body = {"machine_id": 1, "fork_from": 12, "worktree": True, "model": "m", "effort": "high",
            "permission_mode": "plan"}
    client.post("/_api/sessions", json=body)
    _reaches(core, "POST", "/api/sessions", body)
    core.calls.clear()
    assert client.post("/_api/sessions", json={"worktree": "yes"}).status_code == 400
    assert core.calls == []


def test_new_session_forwards_fork_at(client, core):
    body = {"machine_id": 1, "fork_from": 12, "fork_at": "1b4e28ba-2fa1-41d2-883f-0016d3cca427",
            "model": "m", "effort": "high", "permission_mode": "plan"}
    client.post("/_api/sessions", json=body)
    _reaches(core, "POST", "/api/sessions", body)
    core.calls.clear()
    assert client.post("/_api/sessions", json={"fork_at": 5}).status_code == 400
    assert core.calls == []


def test_new_session_forwards_carry_from(client, core):
    # core checks the object's keys and shapes
    body = {"machine_id": 1, "cwd": "/w", "agent": "claude", "model": "m", "effort": "high",
            "permission_mode": "plan", "carry_from": {"agent": "hermes", "conversation": "abc"}}
    client.post("/_api/sessions", json=body)
    _reaches(core, "POST", "/api/sessions", body)
    core.calls.clear()
    assert client.post("/_api/sessions", json={"carry_from": "hermes"}).status_code == 400
    assert core.calls == []


# --- push subscriptions -------------------------------------------------------------

P256DH = "B" + "a" * 86
AUTH_KEY = "c" * 22


def test_push_subscriptions_list_reaches_core(client, core):
    core.responses[("GET", "/api/push/subscriptions")] = (200, {"subscriptions": []})
    assert client.get("/_api/push/subscriptions").json() == {"subscriptions": []}
    _reaches(core, "GET", "/api/push/subscriptions")


def test_push_subscription_add_reaches_core_with_named_fields(client, core):
    core.responses[("POST", "/api/push/subscriptions")] = (201, {"id": 4})
    r = client.post("/_api/push/subscriptions", json={
        "endpoint": "https://push.example/x", "label": "iPhone", "evil": 1,
        "keys": {"p256dh": P256DH, "auth": AUTH_KEY, "extra": "x"}})
    assert (r.status_code, r.json()) == (201, {"id": 4})
    _reaches(core, "POST", "/api/push/subscriptions", {
        "endpoint": "https://push.example/x", "label": "iPhone",
        "keys": {"p256dh": P256DH, "auth": AUTH_KEY}})
    core.calls.clear()
    assert client.post("/_api/push/subscriptions", json={"keys": "x"}).status_code == 400
    assert client.post("/_api/push/subscriptions",
                       json={"keys": {"p256dh": 1}}).status_code == 400
    assert core.calls == []


def test_push_subscription_delete_reaches_core(client, core):
    core.responses[("DELETE", "/api/push/subscriptions/4")] = (204, {})
    r = client.delete("/_api/push/subscriptions/4")
    assert r.status_code == 204 and r.content == b""
    _reaches(core, "DELETE", "/api/push/subscriptions/4")


def test_push_config_null_without_keys(client, core, monkeypatch):
    from test_webpush import AS_PRIVATE, AS_PUBLIC
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", "")
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", "")
    assert client.get("/_api/push/config").json() == {"public_key": None}
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", AS_PUBLIC)
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", AS_PRIVATE)
    assert client.get("/_api/push/config").json() == {"public_key": AS_PUBLIC}
    assert core.calls == []


def test_push_test_sends_only_to_a_stored_endpoint(client, core, monkeypatch):
    from test_webpush import AS_PRIVATE, AS_PUBLIC, AUTH, UA_PUBLIC
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", AS_PUBLIC)
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", AS_PRIVATE)
    posts = []

    async def fake_post(url, headers, body):
        posts.append(url)
        return 201

    monkeypatch.setattr(push, "http_post", fake_post)
    stored = "https://push.example/stored"
    lookup = ("POST", "/api/push/subscriptions/lookup")

    core.responses[lookup] = (404, {"detail": "not found"})
    r = client.post("/_api/push/test", json={"endpoint": "https://evil.example/x"})
    assert r.status_code == 404 and posts == []
    _reaches(core, "POST", "/api/push/subscriptions/lookup",
             {"endpoint": "https://evil.example/x"})

    core.calls.clear()
    core.responses[lookup] = (200, {"subscription": {
        "id": 4, "endpoint": stored, "p256dh": UA_PUBLIC, "auth": AUTH}})
    r = client.post("/_api/push/test", json={"endpoint": stored})
    assert (r.status_code, r.json()) == (200, {"result": "ok"})
    assert posts == [stored]

    # core answering for another endpoint than the one asked about sends nothing.
    posts.clear()
    r = client.post("/_api/push/test", json={"endpoint": "https://push.example/other"})
    assert r.status_code == 404 and posts == []

    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", "")
    core.calls.clear()
    assert client.post("/_api/push/test", json={"endpoint": stored}).status_code == 503
    assert core.calls == [] and posts == []


# --- agent queries (2.1) ------------------------------------------------------------

SESSION = {"id": 7, "machine_id": 3, "cwd": "/Users/me/w/repo", "origin": "platform",
           "state": "idle"}


@pytest.fixture
def queries(monkeypatch):
    """`relay.request_query` replaced: records each call, answers `answer` or raises it."""
    calls = []
    outcome = {"answer": {"items": []}}

    async def fake(machine_id, session_id, cwd, op, args, timeout=relay.QUERY_TIMEOUT_SECONDS):
        calls.append((machine_id, session_id, cwd, op, args))
        if isinstance(outcome["answer"], Exception):
            raise outcome["answer"]
        return outcome["answer"]

    monkeypatch.setattr(relay, "request_query", fake)
    return calls, outcome


def test_query_routes_read_session_cwd_from_core(client, core, queries):
    calls, outcome = queries
    core.responses[("GET", "/api/sessions/7")] = (200, {"session": SESSION})
    outcome["answer"] = {"files": [["a.py", False]]}
    r = client.get("/_api/sessions/7/files", params={"q": "a", "cwd": "/etc"})
    assert (r.status_code, r.json()) == (200, {"files": [["a.py", False]]})
    client.get("/_api/sessions/7/commands?cwd=/etc")
    client.get("/_api/sessions/7/changes")
    client.get("/_api/sessions/7/diff", params={"path": "src/a.py"})
    assert calls == [
        (3, "7", "/Users/me/w/repo", "files", {"q": "a"}),
        (3, "7", "/Users/me/w/repo", "commands", {}),
        (3, "7", "/Users/me/w/repo", "changes", {}),
        (3, "7", "/Users/me/w/repo", "diff", {"path": "src/a.py"}),
    ]
    assert [c[:2] for c in core.calls] == [("GET", "/api/sessions/7")] * 4

    # Bounds on what the browser names; an unknown session never reaches the relay.
    calls.clear()
    assert client.get("/_api/sessions/7/files", params={"q": "x" * 201}).status_code == 400
    assert client.get("/_api/sessions/7/diff").status_code == 400
    core.responses[("GET", "/api/sessions/8")] = (404, {"detail": "not found"})
    r = client.get("/_api/sessions/8/changes")
    assert (r.status_code, r.json()) == (404, {"detail": "not found"})
    assert calls == []


def test_query_route_errors_503_504_409(client, core, queries):
    _, outcome = queries
    core.responses[("GET", "/api/sessions/7")] = (200, {"session": SESSION})
    for raised, status, detail in (
            (relay.QueryUnavailable("offline"), 503, "machine offline"),
            (relay.QueryUnavailable("timeout"), 504, "machine did not answer"),
            (relay.QueryRefused("not_a_repo"), 409, "not_a_repo")):
        outcome["answer"] = raised
        r = client.get("/_api/sessions/7/changes")
        assert (r.status_code, r.json()) == (status, {"detail": detail})


def test_query_route_core_down_is_502(client, queries, monkeypatch):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    monkeypatch.setattr(config, "CORE_URL", f"http://127.0.0.1:{port}")
    r = client.get("/_api/sessions/7/changes")
    assert (r.status_code, r.json()) == (502, {"detail": "core unreachable"})
    assert queries[0] == []


# --- attachments --------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def uploads(monkeypatch):
    calls = []
    outcome = {"answer": "/state/attachments/cs-7/0a1b2c3d-shot.png"}

    async def fake(machine_id, session_id, name, mime, data,
                   timeout=relay.UPLOAD_TIMEOUT_SECONDS):
        calls.append((machine_id, session_id, name, mime, len(data)))
        if isinstance(outcome["answer"], Exception):
            raise outcome["answer"]
        return outcome["answer"]

    monkeypatch.setattr(relay, "upload", fake)
    return calls, outcome


def _attach(client, data, ctype="image/png", name="shot.png", session=7, **headers):
    hdrs = {"Content-Type": ctype, **headers}
    if name is not None:
        hdrs["X-WM-Filename"] = name
    return client.post(f"/_api/sessions/{session}/attachments", content=data, headers=hdrs)


def test_attachment_201_returns_path(client, core, uploads):
    calls, _ = uploads
    core.responses[("GET", "/api/sessions/7")] = (200, {"session": SESSION})
    r = _attach(client, PNG, name="screen%20shot%20%C3%A9.png")
    assert r.status_code == 201
    assert r.json() == {"path": "/state/attachments/cs-7/0a1b2c3d-shot.png",
                        "name": "screen shot é.png", "size": len(PNG)}
    assert calls == [(3, "7", "screen shot é.png", "image/png", len(PNG))]

    # A text file the browser gave no type is typed by its extension, then must be UTF-8.
    calls.clear()
    assert _attach(client, "café log\n".encode(), ctype="application/octet-stream",
                   name="run.log").status_code == 201
    assert calls[0][3] == "text/plain"
    for kind, data in (("image/jpeg", b"\xff\xd8\xff\xe0rest"), ("image/gif", b"GIF89a..."),
                       ("image/webp", b"RIFF\x00\x00\x00\x00WEBPVP8 "),
                       ("application/pdf", b"%PDF-1.7\n"),
                       ("application/json; charset=utf-8", b'{"a": 1}')):
        assert _attach(client, data, ctype=kind, name="f").status_code == 201, kind


def test_attachment_413_over_20mb(client, core, uploads):
    calls, _ = uploads
    core.responses[("GET", "/api/sessions/7")] = (200, {"session": SESSION})
    big = PNG + b"\x00" * (20 * 1024 * 1024)
    assert _attach(client, big).status_code == 413

    def chunked():
        yield PNG
        for _ in range(21):
            yield b"\x00" * (1024 * 1024)

    r = _attach(client, chunked())
    assert (r.status_code, r.json()) == (413, {"detail": "file too large"})
    assert calls == [] and core.calls == []
    # Exactly the limit is taken.
    assert _attach(client, PNG + b"\x00" * (20 * 1024 * 1024 - len(PNG))).status_code == 201


def test_attachment_415_bad_type_and_magic_mismatch(client, core, uploads):
    calls, _ = uploads
    core.responses[("GET", "/api/sessions/7")] = (200, {"session": SESSION})
    for ctype, name, data in (
            ("application/zip", "a.zip", b"PK\x03\x04"),         # not on the list
            ("application/octet-stream", "a.exe", b"MZ"),        # no type, no known extension
            ("image/heic", "a.heic", b"\x00\x00\x00\x18ftypheic"),
            ("image/png", "a.png", b"\xff\xd8\xff\xe0"),         # a JPEG called PNG
            ("image/webp", "a.webp", b"RIFF\x00\x00\x00\x00WAVE"),
            ("application/pdf", "a.pdf", b"<html>"),
            ("text/plain", "a.txt", b"\xff\xfe\x00bad"),         # not UTF-8
            ("text/plain", "a.txt", b"bin\x00ary")):
        r = _attach(client, data, ctype=ctype, name=name)
        assert (r.status_code, r.json()) == (415, {"detail": "unsupported file type"}), name
    # No name, or one that does not decode, is a 400.
    assert _attach(client, PNG, name=None).status_code == 400
    assert _attach(client, PNG, name="%FF.png").status_code == 400
    assert _attach(client, PNG, name="a%0Ab.png").status_code == 400
    assert calls == [] and core.calls == []


def test_attachment_409_for_external_or_ended(client, core, uploads):
    calls, outcome = uploads
    for row in ({**SESSION, "origin": "external"}, {**SESSION, "origin": "local"},
                {**SESSION, "state": "ended"}):
        core.responses[("GET", "/api/sessions/7")] = (200, {"session": row})
        r = _attach(client, PNG)
        assert (r.status_code, r.json()) == (409, {"detail": "this session cannot take attachments"})
    assert calls == []

    core.responses[("GET", "/api/sessions/7")] = (200, {"session": SESSION})
    for raised, status, detail in (
            (relay.QueryRefused("quota"), 409, "quota"),
            (relay.QueryUnavailable("offline"), 503, "machine offline"),
            (relay.QueryUnavailable("timeout"), 504, "machine did not answer")):
        outcome["answer"] = raised
        r = _attach(client, PNG)
        assert (r.status_code, r.json()) == (status, {"detail": detail})


# --- schedules ----------------------------------------------------------------------

def test_schedules_list_and_get_reach_core(client, core):
    client.get("/_api/schedules")
    _reaches(core, "GET", "/api/schedules")
    core.calls.clear()
    client.get("/_api/schedules/5")
    _reaches(core, "GET", "/api/schedules/5")


def test_schedule_create_forwards_named_fields_and_passes_201_through(client, core):
    core.responses[("POST", "/api/schedules")] = (201, {"schedule": {"id": 5}})
    body = {"name": "n", "machine_id": 2, "cwd": "/r", "prompt": "p", "agent": "codex",
            "recurrence": {"kind": "daily"},
            "worktree": True, "catch_up_minutes": 60, "enabled": False, "from_session": 9,
            "account": 1}
    r = client.post("/_api/schedules", json={**body, "evil": 1})
    assert r.status_code == 201 and r.json() == {"schedule": {"id": 5}}
    _reaches(core, "POST", "/api/schedules", body)


def test_schedule_patch_forwards_named_fields(client, core):
    client.patch("/_api/schedules/5", json={"enabled": False, "tz": "UTC", "from_session": 1, "evil": 1})
    _reaches(core, "PATCH", "/api/schedules/5", {"enabled": False, "tz": "UTC"})


def test_schedule_patch_forwards_the_agent(client, core):
    client.patch("/_api/schedules/5", json={"agent": "codex", "model": "m"})
    _reaches(core, "PATCH", "/api/schedules/5", {"agent": "codex", "model": "m"})


def test_schedule_delete_passes_204_through(client, core):
    core.responses[("DELETE", "/api/schedules/5")] = (204, None)
    r = client.delete("/_api/schedules/5")
    assert r.status_code == 204 and r.content == b""
    _reaches(core, "DELETE", "/api/schedules/5")


def test_schedule_run_reaches_core_with_no_body_fields(client, core):
    core.responses[("POST", "/api/schedules/5/run")] = (201, {"run_id": 1, "session_id": 2})
    r = client.post("/_api/schedules/5/run", json={"evil": 1})
    assert r.status_code == 201 and r.json() == {"run_id": 1, "session_id": 2}
    _reaches(core, "POST", "/api/schedules/5/run", {})


def test_schedule_preview_is_not_read_as_an_id(client, core):
    core.responses[("POST", "/api/schedules/preview")] = (200, {"describe": "d", "upcoming": []})
    r = client.post("/_api/schedules/preview", json={"recurrence": {"kind": "daily"}, "tz": "UTC", "x": 1})
    assert r.json() == {"describe": "d", "upcoming": []}
    _reaches(core, "POST", "/api/schedules/preview", {"recurrence": {"kind": "daily"}, "tz": "UTC"})


def test_schedule_core_errors_pass_through(client, core):
    core.responses[("POST", "/api/schedules/preview")] = (400, {"detail": "bad time"})
    r = client.post("/_api/schedules/preview", json={"recurrence": {}, "tz": "UTC"})
    assert r.status_code == 400 and r.json() == {"detail": "bad time"}


def test_schedule_wrong_types_are_400_and_reach_nothing(client, core):
    for method, path, bad in (
        ("post", "/_api/schedules", {"name": 3}),
        ("post", "/_api/schedules", {"enabled": 1}),
        ("post", "/_api/schedules", {"recurrence": "daily"}),
        ("patch", "/_api/schedules/5", {"catch_up_minutes": True}),
        ("post", "/_api/schedules/preview", {"tz": 1}),
    ):
        r = getattr(client, method)(path, json=bad)
        assert r.status_code == 400, (path, bad)
    assert client.post("/_api/schedules", content=b"[1]").status_code == 400
    assert core.calls == []


def test_schedule_patch_forwards_explicit_null_for_title_and_account_only(client, core):
    client.patch("/_api/schedules/5", json={"account": None})
    _reaches(core, "PATCH", "/api/schedules/5", {"account": None})
    core.calls.clear()
    client.patch("/_api/schedules/5", json={"account": 2})
    _reaches(core, "PATCH", "/api/schedules/5", {"account": 2})
    core.calls.clear()
    client.patch("/_api/schedules/5", json={"title": None, "tz": None, "enabled": True})
    _reaches(core, "PATCH", "/api/schedules/5", {"title": None, "enabled": True})
    core.calls.clear()
    client.patch("/_api/schedules/5", json={"enabled": True})
    _reaches(core, "PATCH", "/api/schedules/5", {"enabled": True})
    core.calls.clear()
    assert client.patch("/_api/schedules/5", content=b"[1]").status_code == 400
    assert core.calls == []


def test_join_routes_forward_only_declared_fields(client, core):
    client.get("/_api/join-requests")
    _reaches(core, "GET", "/api/join-requests")
    core.calls.clear()
    client.post(f"/_api/join-requests/{UUID}/approve", json={"name": "MacBook", "evil": 1})
    _reaches(core, "POST", f"/api/join-requests/{UUID}/approve", {"name": "MacBook"})
    core.calls.clear()
    r = client.post(f"/_api/join-requests/{UUID}/approve", json={"name": 3})
    assert r.status_code == 400 and r.json() == {"detail": "name must be a str"}
    assert core.calls == []


def test_join_route_refuses_a_non_uuid_id(client, core):
    for path in ("/_api/join-requests/7/approve", "/_api/join-requests/not-a-uuid/deny"):
        assert client.post(path, json={"name": "x"}).status_code == 404
    assert core.calls == []


def test_join_routes_sit_behind_access(core, monkeypatch, web_dir):
    from wm_panel import access, main
    app = main.create_app(web_dir)
    monkeypatch.setattr(access, "_verifier", access._verifier)
    access.configure("team.cloudflareaccess.com", "aud", fetch_jwks=lambda: _JWKS)
    anonymous = TestClient(app)
    calls = [("GET", "/_api/join-requests", None),
             ("POST", f"/_api/join-requests/{UUID}/approve", {"name": "x"}),
             ("POST", f"/_api/join-requests/{UUID}/deny", None)]
    for method, path, body in calls:
        r = anonymous.request(method, path, json=body)
        assert r.status_code == 403 and r.json() == {"detail": "access_required"}
    assert core.calls == []
    # With a valid assertion and the panel's origin the same calls reach core: the routes are
    # mounted in the real app, and what refused them above was Access.
    headers = {"Cf-Access-Jwt-Assertion": _access_token(), "Origin": "https://agents.murygin.app"}
    for method, path, body in calls:
        assert anonymous.request(method, path, json=body, headers=headers).status_code == 200
    assert [c[1] for c in core.calls] == [
        "/api/join-requests", f"/api/join-requests/{UUID}/approve",
        f"/api/join-requests/{UUID}/deny"]


def test_deny_sends_no_body(client, core):
    client.post(f"/_api/join-requests/{UUID}/deny", json={"name": "x", "evil": 1})
    _reaches(core, "POST", f"/api/join-requests/{UUID}/deny", None)
