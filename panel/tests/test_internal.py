"""The internal routes: Telegram's way to prompt, decide and interrupt a session, and its history.

`TestClient(internal_app)` entered as a context manager runs the app on one
loop; the fake agent is registered on the relay directly and answers each acked
frame by scheduling `registry.resolve_ack` on that same loop.
"""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from test_ws import FakeCore

from wm_panel import access, config, internal, main, relay

AUTH = {"Authorization": f"Bearer {config.TELEGRAM_TOKEN}"}


class FakeAgent:
    """The agent's socket as the relay sees it. `mode`: "ok", "never", or an
    `ok: false` reason ("stale", "busy", "not_mapped")."""

    def __init__(self, mode="ok"):
        self.mode = mode
        self.sent = []

    async def send_text(self, text):
        frame = json.loads(text)
        self.sent.append(frame)
        if self.mode == "never" or "ack" not in frame:
            return
        answer = {"t": "ack", "ack": frame["ack"], "ok": self.mode == "ok"}
        if self.mode != "ok":
            answer["reason"] = self.mode
        asyncio.get_running_loop().call_soon(relay.registry.resolve_ack, 1, frame["ack"], answer)


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    monkeypatch.setattr(relay, "registry", relay.Registry())


@pytest.fixture
def core(monkeypatch):
    fake = FakeCore().start()
    monkeypatch.setattr(config, "CORE_URL", fake.url)
    fake.session("7", machine_id=1)
    yield fake
    fake.stop()


@pytest.fixture
def agent():
    fake = FakeAgent()
    relay.registry.attach_agent(1, fake)
    return fake


@pytest.fixture
def client():
    with TestClient(internal.internal_app) as entered:
        yield entered


def post(client, body, headers=AUTH, session_id="7", action="prompt"):
    return client.post(f"/internal/sessions/{session_id}/{action}", json=body, headers=headers)


BODIES = {"prompt": {"text": "hi"}, "decide": {"request_id": "r1", "decision": "allow"},
          "interrupt": None}


def send(client, action, session_id="7", headers=AUTH):
    body = BODIES[action]
    return client.post(f"/internal/sessions/{session_id}/{action}",
                       **({} if body is None else {"json": body}), headers=headers)


@pytest.mark.parametrize("action", ["prompt", "decide", "interrupt"])
def test_the_routes_refuse_anything_but_the_telegram_bearer(core, agent, client, monkeypatch,
                                                            action):
    for headers in ({}, {"Authorization": f"Bearer {config.PANEL_TOKEN}"},
                    {"Authorization": "Bearer x"}, {"Authorization": config.TELEGRAM_TOKEN},
                    {"Authorization": b"Bearer \xc3\xa9"}):
        r = send(client, action, headers=headers)
        assert (r.status_code, r.json()) == (401, {"reason": "unauthorized"}), headers
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", "")
    for headers in ({"Authorization": "Bearer "}, {}):
        r = send(client, action, headers=headers)
        assert (r.status_code, r.json()) == (401, {"reason": "unauthorized"})
    assert core.calls == [] and agent.sent == []


def test_internal_prompt_route(core, agent, client, monkeypatch):
    r = post(client, {"text": "hi"})
    assert (r.status_code, r.json()) == (200, {"sent": True})
    assert core.headers[-1]["authorization"] == f"Bearer {config.PANEL_TOKEN}"
    assert [c[1] for c in core.calls] == ["/api/sessions/7"]
    frame = agent.sent[-1]
    assert (frame["t"], frame["session"], frame["text"]) == ("prompt", "7", "hi")
    assert set(frame) == {"t", "session", "text", "ack"}

    for mode, status, reason in (("stale", 409, "stale"), ("busy", 409, "busy"),
                                 ("not_mapped", 404, "not_platform"),
                                 ("too_long", 400, "too_long"), ("bad_decision", 400, "bad_decision"),
                                 ("bad_frame", 400, "bad_frame"),
                                 ("model_command", 400, "model_command")):
        agent.mode = mode
        r = post(client, {"text": "hi"})
        assert (r.status_code, r.json()) == (status, {"reason": reason}), mode

    agent.mode = "never"
    monkeypatch.setattr(internal, "ACK_TIMEOUT_SECONDS", 0.2)
    r = post(client, {"text": "hi"})
    assert (r.status_code, r.json()) == (503, {"reason": "offline"})


def test_internal_decide_and_interrupt_routes(core, agent, client):
    r = post(client, {"request_id": "r1", "decision": "allow_always"}, action="decide")
    assert (r.status_code, r.json()) == (200, {"sent": True})
    frame = agent.sent[-1]
    assert (frame["t"], frame["session"], frame["request_id"], frame["decision"]) == (
        "decide", "7", "r1", "allow_always")
    assert set(frame) == {"t", "session", "request_id", "decision", "ack"}

    answers = {"Which color?": "Red"}
    r = post(client, {"request_id": "r2", "answers": answers}, action="decide")
    assert r.status_code == 200 and agent.sent[-1]["answers"] == answers
    assert "decision" not in agent.sent[-1]

    r = client.post("/internal/sessions/7/interrupt", headers=AUTH)          # no body
    assert (r.status_code, r.json()) == (200, {"sent": True})
    frame = agent.sent[-1]
    assert (frame["t"], frame["session"]) == ("interrupt", "7")
    assert set(frame) == {"t", "session", "ack"}
    r = client.post("/internal/sessions/7/interrupt", json={"x": 1}, headers=AUTH)
    assert r.status_code == 200                                              # body unread

    for mode, status, reason in (("stale", 409, "stale"), ("busy", 409, "busy"),
                                 ("bad_decision", 400, "bad_decision")):
        agent.mode = mode
        r = post(client, {"request_id": "r1", "decision": "deny"}, action="decide")
        assert (r.status_code, r.json()) == (status, {"reason": reason})
        r = client.post("/internal/sessions/7/interrupt", headers=AUTH)
        assert (r.status_code, r.json()) == (status, {"reason": reason})


def test_the_routes_answer_core_failures(core, agent, client, monkeypatch):
    core.reply("GET", "/api/sessions/7", 500, {"detail": "boom"})
    for action in BODIES:
        r = send(client, action)
        assert (r.status_code, r.json()) == (502, {"reason": "core_unreachable"}), action
    core.reply("GET", "/api/sessions/7", 200, {"session": {"id": 7}})        # no machine
    assert send(client, "prompt").status_code == 502
    monkeypatch.setattr(config, "CORE_URL", "http://127.0.0.1:1")
    r = send(client, "prompt")
    assert (r.status_code, r.json()) == (502, {"reason": "core_unreachable"})
    assert agent.sent == []


def test_the_route_answers_within_its_deadline(core, agent, client, monkeypatch):
    """One deadline from the route's entry: what the core lookup spent is gone from the
    relay's budget, so Telegram's 15 s client always hears the panel's own answer."""
    assert internal.ROUTE_DEADLINE_SECONDS < 15.0
    budgets = []
    real = relay.route_frame

    async def spy(*args, timeout, **kwargs):
        budgets.append(timeout)
        return await real(*args, timeout=timeout, **kwargs)

    monkeypatch.setattr(relay, "route_frame", spy)
    monkeypatch.setattr(internal, "ROUTE_DEADLINE_SECONDS", 5.0)
    assert post(client, {"text": "hi"}).status_code == 200
    assert 4.0 < budgets[-1] <= 5.0
    monkeypatch.setattr(internal, "ROUTE_DEADLINE_SECONDS", 50.0)
    assert post(client, {"text": "hi"}).status_code == 200
    assert budgets[-1] == internal.ACK_TIMEOUT_SECONDS

    # A lookup that spent the whole budget sends nothing.
    sent = len(agent.sent)
    monkeypatch.setattr(internal, "ROUTE_DEADLINE_SECONDS", 0.0)
    r = post(client, {"text": "hi"})
    assert (r.status_code, r.json()) == (503, {"reason": "offline"})
    assert len(agent.sent) == sent


def test_the_routes_answer_offline_with_no_agent(core, client):
    for action in BODIES:
        r = send(client, action)
        assert (r.status_code, r.json()) == (503, {"reason": "offline"}), action


def test_external_session_not_platform(core, agent, client):
    core.session("8", machine_id=1, origin="external")
    core.session("10", machine_id=1, origin="local")
    for session_id in ("8", "10"):
        for action in BODIES:
            r = send(client, action, session_id=session_id)
            assert (r.status_code, r.json()) == (404, {"reason": "not_platform"}), action

    r = send(client, "prompt", session_id="404")                         # core 404
    assert (r.status_code, r.json()) == (404, {"reason": "not_platform"})
    r = send(client, "prompt", session_id="cs-7")                        # never asked
    assert (r.status_code, r.json()) == (404, {"reason": "not_platform"})
    assert "/api/sessions/cs-7" not in [c[1] for c in core.calls]
    assert agent.sent == []

    # A platform session with no tmux pane is still a platform session: the engine is headless.
    core.reply("GET", "/api/sessions/9", 200, {
        "session": {"id": 9, "machine_id": 1, "origin": "platform", "state": "starting"},
        "events": [], "answer": None})
    assert send(client, "prompt", session_id="9").status_code == 200


def test_bodies_are_checked_before_anything_is_asked(core, agent, client):
    too_long = "x" * (relay.MAX_TEXT_BYTES + 1)
    escaped = "\x01" * relay.MAX_TEXT_BYTES
    for body in ({}, {"text": ""}, {"text": 3}, {"text": too_long}, {"text": "a", "other": 1},
                 {"text": escaped}, ["text"], "text"):
        r = post(client, body)
        assert (r.status_code, r.json()) == (400, {"reason": "bad_request"}), body
    for body in ({}, {"request_id": "r"}, {"decision": "allow"},
                 {"request_id": "r", "decision": "allow", "answers": {}},
                 {"request_id": "", "decision": "allow"},
                 {"request_id": "r" * 201, "decision": "allow"},
                 {"request_id": "r", "decision": ""}, {"request_id": "r", "decision": 1},
                 {"request_id": "r", "answers": "x"},
                 {"request_id": "r", "answers": [{"picks": [1], "other": None}]},
                 {"request_id": "r", "decision": "a", "x": 1}, ["r"]):
        r = post(client, body, action="decide")
        assert (r.status_code, r.json()) == (400, {"reason": "bad_request"}), body
    for action in ("prompt", "decide"):
        r = client.post(f"/internal/sessions/7/{action}", content=b"{not json", headers=AUTH)
        assert (r.status_code, r.json()) == (400, {"reason": "bad_request"})
    assert core.calls == [] and agent.sent == []

    assert post(client, {"text": "x" * relay.MAX_TEXT_BYTES}).status_code == 200


def test_an_oversized_body_is_refused_before_it_is_read_whole(core, agent, client, monkeypatch):
    monkeypatch.setattr(internal, "MAX_BODY_BYTES", 1024)
    for action in ("prompt", "decide"):
        # Content-Length over the cap: refused without a read.
        r = client.post(f"/internal/sessions/7/{action}", content=b"x" * 2048, headers=AUTH)
        assert (r.status_code, r.json()) == (400, {"reason": "bad_request"}), action

        # No Content-Length (chunked): the stream is cut at the cap.
        def chunks():
            for _ in range(64):
                yield b"x" * 100

        r = client.post(f"/internal/sessions/7/{action}", content=chunks(), headers=AUTH)
        assert (r.status_code, r.json()) == (400, {"reason": "bad_request"}), action
    assert core.calls == [] and agent.sent == []
    assert post(client, {"text": "x" * 500}).status_code == 200            # under the cap


def test_the_body_read_stops_at_the_cap_and_ignores_a_lying_length():
    class Fake:
        def __init__(self, headers, parts):
            self.headers = headers
            self.parts = parts
            self.pulled = 0

        async def stream(self):
            for part in self.parts:
                self.pulled += 1
                yield part

    async def body():
        over = Fake({"content-length": str(internal.MAX_BODY_BYTES + 1)}, [b"{}"])
        assert await internal._read_body(over) is None and over.pulled == 0
        junk = Fake({"content-length": "abc"}, [b"{}"])
        assert await internal._read_body(junk) is None and junk.pulled == 0
        lying = Fake({"content-length": "2"}, [b"x" * internal.MAX_BODY_BYTES, b"y", b"z"])
        assert await internal._read_body(lying) is None and lying.pulled == 2
        fits = Fake({"content-length": "4"}, [b'{"a"', b":1}"])
        assert await internal._read_body(fits) == b'{"a":1}'

    asyncio.run(body())


def test_the_input_route_is_gone(core, agent, client):
    r = client.post("/internal/sessions/7/input", json={"text": "hi"}, headers=AUTH)
    assert r.status_code in (404, 405)
    assert agent.sent == []


def test_the_internal_app_is_not_mounted_on_the_public_app(monkeypatch, web_dir):
    assert not [r for r in main.app.routes if getattr(r, "path", "").startswith("/internal")]
    monkeypatch.setattr(access, "install", lambda app: None)
    r = TestClient(main.create_app(web_dir)).post("/internal/sessions/7/prompt",
                                                  json={"text": "x"}, headers=AUTH)
    assert r.status_code in (404, 405)


class HistoryAgent:
    """An agent that answers `history-list` with `items`, or never."""

    def __init__(self, items=None):
        self.items = items
        self.sent = []

    async def send_text(self, text):
        frame = json.loads(text)
        self.sent.append(frame)
        if frame.get("t") == "history-list" and self.items is not None:
            asyncio.get_running_loop().call_soon(
                relay.registry.resolve_history, 1, frame["viewer"], self.items)


def get_history(client, machine_id="1", headers=AUTH):
    return client.get(f"/internal/machines/{machine_id}/history", headers=headers)


def test_history_route_refuses_anything_but_the_telegram_bearer(client):
    relay.registry.attach_agent(1, HistoryAgent([]))
    for headers in ({}, {"Authorization": f"Bearer {config.PANEL_TOKEN}"},
                    {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"}):
        r = get_history(client, headers=headers)
        assert (r.status_code, r.json()) == (401, {"reason": "unauthorized"})
    assert get_history(client, "abc").json() == {"reason": "not_found"}
    assert get_history(client, "abc", headers={}).status_code == 401


def test_history_route_passes_the_agents_items_through(client):
    item = {"agent": "claude", "agent_session_id": "c1", "cwd": "/w", "title": "T",
            "last_at": "2026-11-20T10:00:00Z"}
    relay.registry.attach_agent(1, HistoryAgent([item]))
    r = get_history(client)
    assert (r.status_code, r.json()) == (200, {"items": [item]})
    assert get_history(client, "x1").status_code == 404
    assert get_history(client, "-1").status_code == 404


def test_history_route_answers_offline_and_timeout(client, monkeypatch):
    r = get_history(client)
    assert (r.status_code, r.json()) == (503, {"reason": "offline"})
    relay.registry.attach_agent(1, HistoryAgent(None))
    monkeypatch.setattr(relay, "HISTORY_TIMEOUT_SECONDS", 0.05)
    r = get_history(client)
    assert (r.status_code, r.json()) == (504, {"reason": "timeout"})


def test_history_route_is_not_on_the_public_app(monkeypatch, web_dir):
    monkeypatch.setattr(access, "install", lambda app: None)
    r = TestClient(main.create_app(web_dir)).get("/internal/machines/1/history", headers=AUTH)
    assert r.status_code == 404
