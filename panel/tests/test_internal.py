"""The internal input route: Telegram's one way to type into a session.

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
    `ok: false` reason ("not_mapped", "dialog_open", "dialog_changed")."""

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


def post(client, body, headers=AUTH, session_id="7"):
    return client.post(f"/internal/sessions/{session_id}/input", json=body, headers=headers)


def test_input_route_refuses_anything_but_the_telegram_bearer(core, agent, client, monkeypatch):
    for headers in ({}, {"Authorization": f"Bearer {config.PANEL_TOKEN}"},
                    {"Authorization": "Bearer x"}, {"Authorization": config.TELEGRAM_TOKEN},
                    {"Authorization": b"Bearer \xc3\xa9"}):
        r = post(client, {"text": "hi"}, headers=headers)
        assert (r.status_code, r.json()) == (401, {"reason": "unauthorized"}), headers
    monkeypatch.setattr(config, "TELEGRAM_TOKEN", "")
    for headers in ({"Authorization": "Bearer "}, {}):
        r = post(client, {"text": "hi"}, headers=headers)
        assert (r.status_code, r.json()) == (401, {"reason": "unauthorized"})
    assert core.calls == [] and agent.sent == []


def test_input_route_maps_each_outcome_to_its_status(core, agent, client, monkeypatch):
    r = post(client, {"text": "hi"})
    assert (r.status_code, r.json()) == (200, {"sent": True})
    assert core.headers[-1]["authorization"] == f"Bearer {config.PANEL_TOKEN}"
    assert [c[1] for c in core.calls] == ["/api/sessions/7"]
    frame = agent.sent[-1]
    assert (frame["text"], frame["enter"], frame["guard"]) == ("hi", True, "prompt")

    r = post(client, {"keys": "x", "enter": True})
    assert (r.status_code, r.json()) == (200, {"sent": True})
    assert agent.sent[-1]["enter"] is True and "guard" not in agent.sent[-1]

    r = post(client, {"keys": "1", "expect": "Yes"})
    assert r.status_code == 200 and agent.sent[-1]["expect"] == "Yes"

    for mode, status, reason in (("not_mapped", 404, "not_typable"),
                                 ("dialog_open", 409, "dialog_open"),
                                 ("dialog_changed", 409, "dialog_changed")):
        agent.mode = mode
        r = post(client, {"text": "hi"})
        assert (r.status_code, r.json()) == (status, {"reason": reason})

    agent.mode = "never"
    monkeypatch.setattr(internal, "ACK_TIMEOUT_SECONDS", 0.2)
    r = post(client, {"text": "hi"})
    assert (r.status_code, r.json()) == (503, {"reason": "offline"})

    agent.mode = "ok"
    holder = relay.Viewer(None, "7", 1, frozenset({"terminal"}), "v1")
    assert relay.registry.claim_writer("7", holder) == (True, None)
    r = post(client, {"text": "hi"})
    assert (r.status_code, r.json()) == (409, {"reason": "panel_typing"})
    relay.registry.release_writer(holder)

    sent = len(agent.sent)
    for body in ({"text": "hi", "expect": "Yes"}, {"text": "hi", "enter": True},
                 {"keys": "1", "expect": "Yes", "enter": True}, {"keys": "1", "enter": "yes"},
                 {"keys": "1", "expect": "Y" * 201}, {"keys": "1", "expect": 3}):
        r = post(client, body)
        assert (r.status_code, r.json()) == (400, {"reason": "bad_request"}), body
    assert len(agent.sent) == sent


def test_the_route_answers_within_its_deadline(core, agent, client, monkeypatch):
    """One deadline from the route's entry: what the core lookup spent is gone from the
    relay's budget, so Telegram's 15 s client always hears the panel's own answer."""
    assert internal.ROUTE_DEADLINE_SECONDS < 15.0
    budgets = []
    real = relay.route_input

    async def spy(*args, timeout, **kwargs):
        budgets.append(timeout)
        return await real(*args, timeout=timeout, **kwargs)

    monkeypatch.setattr(relay, "route_input", spy)
    monkeypatch.setattr(internal, "ROUTE_DEADLINE_SECONDS", 5.0)
    assert post(client, {"text": "hi"}).status_code == 200
    assert 4.0 < budgets[-1] <= 5.0
    monkeypatch.setattr(internal, "ROUTE_DEADLINE_SECONDS", 50.0)
    assert post(client, {"text": "hi"}).status_code == 200
    assert budgets[-1] == internal.ACK_TIMEOUT_SECONDS

    # A lookup that spent the whole budget types nothing.
    sent = len(agent.sent)
    monkeypatch.setattr(internal, "ROUTE_DEADLINE_SECONDS", 0.0)
    r = post(client, {"text": "hi"})
    assert (r.status_code, r.json()) == (503, {"reason": "offline"})
    assert len(agent.sent) == sent


def test_input_route_answers_offline_with_no_agent(core, client):
    r = post(client, {"text": "hi"})
    assert (r.status_code, r.json()) == (503, {"reason": "offline"})


def test_external_or_unknown_sessions_are_not_typable(core, agent, client):
    core.session("8", machine_id=1, origin="external")
    r = post(client, {"text": "hi"}, session_id="8")
    assert (r.status_code, r.json()) == (404, {"reason": "not_typable"})

    core.reply("GET", "/api/sessions/9", 200, {
        "session": {"id": 9, "machine_id": 1, "origin": "platform", "tmux_name": None,
                    "state": "starting"}, "events": [], "answer": None})
    r = post(client, {"text": "hi"}, session_id="9")
    assert (r.status_code, r.json()) == (404, {"reason": "not_typable"})

    r = post(client, {"text": "hi"}, session_id="404")                  # core 404
    assert (r.status_code, r.json()) == (404, {"reason": "not_typable"})
    r = post(client, {"text": "hi"}, session_id="cs-7")                 # never asked
    assert (r.status_code, r.json()) == (404, {"reason": "not_typable"})
    assert "/api/sessions/cs-7" not in [c[1] for c in core.calls]
    assert agent.sent == []


def test_text_xor_keys_and_size_limits(core, agent, client):
    for body in ({"text": "a", "keys": "b"}, {}, {"text": "x" * (relay.MAX_KEYS_CHARS + 1)},
                 {"keys": "x" * (relay.MAX_KEYS_CHARS + 1)}, {"text": 3}, {"keys": ["a"]},
                 {"text": ""}, {"text": "a", "other": 1}, ["text"], "text"):
        r = post(client, body)
        assert (r.status_code, r.json()) == (400, {"reason": "bad_request"}), body
    r = client.post("/internal/sessions/7/input", content=b"{not json", headers=AUTH)
    assert (r.status_code, r.json()) == (400, {"reason": "bad_request"})
    assert core.calls == [] and agent.sent == []

    r = post(client, {"text": "x" * relay.MAX_KEYS_CHARS})
    assert r.status_code == 200


def test_the_internal_app_is_not_mounted_on_the_public_app(monkeypatch, web_dir):
    assert not [r for r in main.app.routes if getattr(r, "path", "").startswith("/internal")]
    monkeypatch.setattr(access, "install", lambda app: None)
    r = TestClient(main.create_app(web_dir)).post("/internal/sessions/7/input",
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
    item = {"claude_session_id": "c1", "cwd": "/w", "title": "T", "last_at": "2026-11-20T10:00:00Z"}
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
