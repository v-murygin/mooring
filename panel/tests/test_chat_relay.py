"""Chat frames and the history request through the relay, against a fake core.

One entered TestClient per test, so every socket shares one event loop (see
`test_ws.py`). A frame that must NOT arrive is proved by the frame that does: a
socket reads in order, so the next frame it receives is the next one it was sent.
"""
import contextlib
import json
import logging
import threading

import pytest
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient
from test_access import AUD, JWKS, TEAM, token
from test_ws import FakeCore, agent_socket, open_streams, session_socket, wait_for

from wm_panel import access, config, main, relay, shim, ws

SID = "0b6e1f5e-5d1c-4f55-9d1e-3f9a8c7b2a10"
SID2 = "6f1d2c3b-4a59-4e8f-9b7a-1c2d3e4f5a6b"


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
def client(monkeypatch):
    monkeypatch.setattr(access, "verify_websocket", lambda websocket: True)
    app = FastAPI()
    app.include_router(ws.router)
    app.include_router(shim.router)
    with TestClient(app) as entered:
        yield entered


@pytest.fixture
def full_client(monkeypatch, web_dir):
    app = main.create_app(web_dir)
    monkeypatch.setattr(access, "_verifier", access._verifier)
    access.configure(TEAM, AUD, fetch_jwks=lambda: JWKS)
    with TestClient(app) as entered:
        yield entered


def row(core, session_id, machine_id=1, origin="platform", cwd="/work/project",
        agent_session_id=SID, agent="claude", account=None):
    core.reply("GET", f"/api/sessions/{session_id}", 200, {
        "session": {"id": int(session_id), "machine_id": machine_id, "origin": origin,
                    "cwd": cwd, "agent_session_id": agent_session_id, "state": "running",
                    "agent": agent, "account": account},
        "events": [], "answer": None,
    })


def connect_agent(stack, client, core, machine_id):
    """Each agent has its own token, and core resolves it to its own machine every time, so the
    check made once the socket is registered keeps it."""
    token = f"machine-token-{machine_id}"
    core.machines[token] = machine_id
    agent = stack.enter_context(agent_socket(client, token=token))
    wait_for(lambda: relay.registry.has_agent(machine_id))
    return agent


def _viewer_ids():
    return {v.viewer_id for watching in relay.registry.viewers.values() for v in watching}


def open_viewer(stack, client, session_id, chat=True):
    before = _viewer_ids()
    sock = stack.enter_context(session_socket(client, session_id))
    open_streams(sock, chat=chat)
    [viewer_id] = _viewer_ids() - before
    return sock, viewer_id


def chat(session, viewer, n):
    return json.dumps({"t": "chat", "session": session, "viewer": viewer,
                       "items": [{"op": "started", "id": f"u{n}", "kind": "user",
                                  "text": f"line {n}"}], "since": {f"main:{SID}": n + 1}})


def next_frame(sock):
    return json.loads(sock.receive_text())


UNKNOWN = {"t": "error", "reason": "unknown_frame"}


def sync_reply(sock):
    """A frame the relay refuses answers at once, so its reply marks how far the relay has read."""
    sock.send_text(json.dumps({"t": "ping"}))
    return next_frame(sock)


def test_a_chat_frame_reaches_only_its_viewer(core, client):
    row(core, "7")
    row(core, "8")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        a, va = open_viewer(stack, client, "7")
        b, vb = open_viewer(stack, client, "7")
        c, vc = open_viewer(stack, client, "8")
        to_a = chat("7", va, 1)
        agent.send_text(to_a)
        agent.send_text(chat("7", vb, 2))
        agent.send_text(chat("8", vc, 3))
        assert a.receive_text() == to_a                 # verbatim
        assert next_frame(b)["items"][0]["id"] == "u2"
        assert next_frame(c)["items"][0]["id"] == "u3"
        agent.send_text(chat("8", va, 4))               # A's id, the wrong session
        agent.send_text(chat("7", va, 5))
        assert next_frame(a)["items"][0]["id"] == "u5"


def test_item_frame_reaches_its_one_viewer_verbatim(core, client):
    # Every field of the chat item format passes as the agent sent it: the relay reads only
    # `t`, `session` and `viewer`.
    row(core, "7")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        v, vid = open_viewer(stack, client, "7")
        other, _ = open_viewer(stack, client, "7")
        frame = json.dumps({"t": "chat", "session": "7", "viewer": vid, "items": [
            {"op": "started", "id": "toolu_1", "kind": "tool", "name": "Bash",
             "tool_kind": "command", "title": "ls", "input": {"command": "ls"},
             "detail": {"command": "ls"}, "status": "running", "parent": None,
             "started_at": "2026-12-05T10:00:00+00:00"},
            {"op": "completed", "id": "toolu_1", "request_id": "r1"},
            {"op": "delta", "id": "msg_1/0", "text": "é\U0001f600"},
            {"op": "completed", "id": "toolu_1", "status": "done", "request_id": None,
             "output": {"text": "a.txt", "truncated": False, "is_error": False}}],
            "facts": {"title": None, "model": "opus", "context_tokens": 1200},
            "since": {f"main:{SID}": 4096}, "replay_done": True}, separators=(",", ":"))
        agent.send_text(frame)
        assert v.receive_text() == frame
        assert sync_reply(other) == UNKNOWN                     # the other tab got nothing


def test_the_replay_done_frame_reaches_its_viewer_byte_for_byte(core, client):
    # The agent ends a replay with a frame that carries `replay_done`; the browser reads
    # it as "loaded", so the relay must pass it on as it came.
    row(core, "7")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        v, vid = open_viewer(stack, client, "7")
        done = json.dumps({"t": "chat", "session": "7", "viewer": vid, "items": [],
                           "replay_done": True}, separators=(",", ":"))
        agent.send_text(chat("7", vid, 1))
        agent.send_text(done)
        assert next_frame(v)["items"][0]["id"] == "u1"
        assert v.receive_text() == done


def test_a_chat_frame_never_crosses_machines(core, client):
    row(core, "7", machine_id=1)
    with contextlib.ExitStack() as stack:
        one = connect_agent(stack, client, core, 1)
        two = connect_agent(stack, client, core, 2)
        v, vid = open_viewer(stack, client, "7")
        two.send_text(chat("7", vid, 1))
        one.send_text(chat("7", vid, 2))
        assert next_frame(v)["items"][0]["id"] == "u2"


def test_relay_asks_chat_viewers_to_reattach_when_the_agent_connects(core, client):
    row(core, "7", machine_id=1)
    row(core, "8", machine_id=1)
    row(core, "9", machine_id=2)
    with contextlib.ExitStack() as stack:
        chat_viewer, _ = open_viewer(stack, client, "7")
        no_chat_viewer, _ = open_viewer(stack, client, "8", chat=False)
        other_machine, _ = open_viewer(stack, client, "9")
        connect_agent(stack, client, core, 1)
        assert next_frame(chat_viewer) == {"t": "agent", "online": True}
        assert next_frame(chat_viewer) == {"t": "chat-reattach"}
        assert next_frame(no_chat_viewer) == {"t": "agent", "online": True}
        assert sync_reply(no_chat_viewer) == UNKNOWN            # no reattach for it
        assert sync_reply(other_machine) == UNKNOWN             # nothing from machine 1


def test_chat_resume_becomes_a_chat_attach_with_the_session_fields(core, client):
    row(core, "7")
    row(core, "8")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        v, vid = open_viewer(stack, client, "7")
        for bad in ([1], {"main:x": -1}, {"main:x": True}, {"main:x": 2**53},
                    {"k" * 129: 1}, "since"):
            v.send_text(json.dumps({"t": "chat-resume", "since": bad}))
            assert next_frame(v) == {"t": "chat-error", "reason": "bad_since"}
        v.send_text(json.dumps({"t": "chat-resume"}))                  # no since at all
        assert next_frame(v) == {"t": "chat-error", "reason": "bad_since"}
        v.send_text(json.dumps({"t": "chat-resume", "since": {"main:x": 10}}))
        assert next_frame(agent) == {
            "t": "chat-attach", "session": "7", "viewer": vid, "since": {"main:x": 10},
            "cwd": "/work/project", "agent_session_id": SID, "agent": "claude", "account": None}
        v.send_text(json.dumps({"t": "chat-resume", "since": None}))
        assert next_frame(agent)["since"] is None
        assert sync_reply(v) == UNKNOWN                                # the socket stays open

        # A viewer that asked for no chat stream attaches nothing.
        n, _ = open_viewer(stack, client, "8", chat=False)
        n.send_text(json.dumps({"t": "chat-resume", "since": None}))
        assert sync_reply(n) == UNKNOWN
        v.send_text(json.dumps({"t": "chat-resume", "since": None}))
        assert next_frame(agent)["session"] == "7"                     # nothing came before it


def test_a_since_with_a_key_per_subagent_file_reaches_the_agent(core, client):
    row(core, "7")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        v, _ = open_viewer(stack, client, "7")
        since = {f"main:{SID}": 123_456} | {
            f"subagent:a{i:016x}": 2**40 + i for i in range(200)}
        v.send_text(json.dumps({"t": "chat-resume", "since": since}))
        assert sync_reply(v) == UNKNOWN                             # no chat-error before it
        assert next_frame(agent)["since"] == since
        at_cap = {f"subagent:{'a' * 100}{i:06d}": 2**53 - 1
                  for i in range(relay.MAX_SINCE_KEYS)}
        v.send_text(json.dumps({"t": "chat-resume", "since": at_cap}))
        assert sync_reply(v) == UNKNOWN
        frame = agent.receive_text()
        assert json.loads(frame)["since"] == at_cap
        assert len(frame.encode()) < 1024 * 1024        # the agent client's max_size

        # Past a bound the browser is told, and nothing is attached.
        over = {f"subagent:{i}": 1 for i in range(relay.MAX_SINCE_KEYS + 1)}
        # each key within the count and length bounds, the whole past the JSON bound
        escaped = {"\u00e9" * 124 + f"{i:04d}": 1 for i in range(1500)}
        for bad in (over, escaped):
            v.send_text(json.dumps({"t": "chat-resume", "since": bad}))
            assert next_frame(v) == {"t": "chat-error", "reason": "bad_since"}
        v.send_text(json.dumps({"t": "chat-resume", "since": None}))
        assert next_frame(agent)["since"] is None         # the next frame: nothing between


def test_chat_attach_carries_the_sessions_agent_and_account(core, client):
    row(core, "7", agent="codex", account=2)
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        v, vid = open_viewer(stack, client, "7")
        v.send_text(json.dumps({"t": "chat-resume", "since": {"turns": 3}}))
        assert next_frame(agent) == {
            "t": "chat-attach", "session": "7", "viewer": vid, "since": {"turns": 3},
            "cwd": "/work/project", "agent_session_id": SID, "agent": "codex", "account": 2}


def test_chat_resume_reads_the_latest_agent_session_id(core, client):
    row(core, "7")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        v, _ = open_viewer(stack, client, "7")
        row(core, "7", agent_session_id=SID2)                         # a /clear since the open
        v.send_text(json.dumps({"t": "chat-resume", "since": None}))
        assert next_frame(agent)["agent_session_id"] == SID2
        reads = [c for c in core.calls if c[1] == "/api/sessions/7"]
        assert len(reads) == 2
        assert core.headers[core.calls.index(reads[1])]["authorization"] == (
            f"Bearer {config.PANEL_TOKEN}")


def test_a_failed_session_read_closes_the_viewer(core, client):
    row(core, "7")
    with contextlib.ExitStack() as stack:
        connect_agent(stack, client, core, 1)
        v, _ = open_viewer(stack, client, "7")
        core.reply("GET", "/api/sessions/7", 500, {"detail": "boom"})
        v.send_text(json.dumps({"t": "chat-resume", "since": None}))
        with pytest.raises(WebSocketDisconnect) as closed:
            v.receive_text()
        assert closed.value.code == 1013


def test_a_viewer_leaving_sends_chat_detach(core, client):
    row(core, "7")
    row(core, "8")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        with session_socket(client, "8") as t:
            open_streams(t, chat=False)
        with session_socket(client, "7") as v:
            open_streams(v, chat=True)
            [vid] = _viewer_ids()
        assert next_frame(agent) == {"t": "chat-detach", "session": "7", "viewer": vid}


def test_a_failed_chat_send_closes_the_viewer_so_it_reconnects(core, client):
    row(core, "7")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        v, vid = open_viewer(stack, client, "7")
        [server_side] = relay.registry.viewers["7"]

        async def broken(text):
            raise RuntimeError("peer gone")

        server_side.ws.send_text = broken
        agent.send_text(chat("7", vid, 1))
        with pytest.raises(WebSocketDisconnect) as closed:
            v.receive_text()
        assert closed.value.code == 1013
        assert next_frame(agent) == {"t": "chat-detach", "session": "7", "viewer": vid}


def _history_from(client, path, headers=None):
    answer = {}

    def get():
        answer["response"] = client.get(path, headers=headers or {})

    thread = threading.Thread(target=get)
    thread.start()
    return thread, answer


def test_history_list_round_trip(core, full_client, monkeypatch):
    assertion = {"Cf-Access-Jwt-Assertion": token()}
    assert full_client.get("/_api/machines/1/history").status_code == 403   # Access applies
    r = full_client.get("/_api/machines/1/history", headers=assertion)
    assert r.status_code == 503 and r.json() == {"detail": "machine offline"}

    items = [{"agent": "codex", "agent_session_id": SID, "cwd": "/a", "title": "one",
              "last_at": "2026-11-20T09:30:00+00:00", "account": 2, "extra": "x"}] * 60
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, full_client, core, 1)
        thread, answer = _history_from(full_client, "/_api/machines/1/history", assertion)
        asked = next_frame(agent)
        assert set(asked) == {"t", "viewer"} and asked["t"] == "history-list"
        assert len(asked["viewer"]) == 32
        agent.send_text(json.dumps({"t": "history", "viewer": "someone-else", "items": []}))
        agent.send_text(json.dumps({"t": "history", "viewer": asked["viewer"], "items": items}))
        thread.join(5)
        r = answer["response"]
        assert r.status_code == 200
        assert r.json() == {"items": [{"agent": "codex", "agent_session_id": SID, "cwd": "/a",
                                       "title": "one", "last_at": "2026-11-20T09:30:00+00:00",
                                       "account": 2}] * 50}

        monkeypatch.setattr(relay, "HISTORY_TIMEOUT_SECONDS", 0.2)
        r = full_client.get("/_api/machines/1/history", headers=assertion)
        assert r.status_code == 504 and r.json() == {"detail": "machine unreachable"}
        assert next_frame(agent)["t"] == "history-list"


def test_relay_logs_no_chat_content(core, client, caplog):
    caplog.set_level(logging.DEBUG)
    sentinel = "SENTINEL-CHAT-c41e"
    row(core, "7")
    with contextlib.ExitStack() as stack:
        agent = connect_agent(stack, client, core, 1)
        v, vid = open_viewer(stack, client, "7")
        frame = json.dumps({"t": "chat", "session": "7", "viewer": vid, "items": [
            {"op": "started", "id": "u0", "kind": "message", "text": sentinel}]})
        agent.send_text(frame)
        assert v.receive_text() == frame
        thread, answer = _history_from(client, "/_api/machines/1/history")
        asked = next_frame(agent)
        agent.send_text(json.dumps({"t": "history", "viewer": asked["viewer"], "items": [
            {"agent_session_id": SID, "cwd": sentinel, "title": sentinel, "last_at": None}]}))
        thread.join(5)
        assert sentinel in answer["response"].text
    assert sentinel not in caplog.text


def test_history_items_keep_account_only_when_an_integer():
    bare = {"cwd": None, "title": None, "last_at": None}
    items = [
        {"agent": "claude", "agent_session_id": SID, "cwd": "/a", "title": "t", "last_at": None},
        {"agent": "codex", "agent_session_id": SID, "account": 0},
        {"agent": "codex", "agent_session_id": SID, "account": True},
        {"agent": "codex", "agent_session_id": SID, "account": "2"},
        "junk",
    ]
    assert relay._history_items(items) == [
        {"agent": "claude", "agent_session_id": SID, "cwd": "/a", "title": "t", "last_at": None},
        {"agent": "codex", "agent_session_id": SID, **bare, "account": 0},
        {"agent": "codex", "agent_session_id": SID, **bare},
        {"agent": "codex", "agent_session_id": SID, **bare},
    ]
