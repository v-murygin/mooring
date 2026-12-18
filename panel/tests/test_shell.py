"""The machine shell socket and its relay, against a fake core and a test that plays the agent.

One entered TestClient per test, so every socket shares one event loop (see `test_ws.py`). A
frame that must NOT arrive is proved by the frame that does: a socket reads in order, so the
next frame it receives is the next one it was sent.
"""
import base64
import json
import logging
import re

import pytest
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient
from test_ws import MACHINE_TOKEN, FakeCore, agent_socket, open_streams, session_socket, wait_for

from wm_panel import access, config, relay, shell, ws

TOKEN_2 = "machine-token-two"


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    registry = relay.Registry()
    registry.on_detach(shell.agent_gone)
    monkeypatch.setattr(relay, "registry", registry)
    monkeypatch.setattr(shell, "viewers", {})


@pytest.fixture
def core(monkeypatch):
    fake = FakeCore().start()
    fake.machines = {MACHINE_TOKEN: 1, TOKEN_2: 2}
    fake.reply("POST", "/api/machines/1/shell", 200, {"machine_id": 1, "name": "studio"})
    fake.reply("POST", "/api/machines/2/shell", 200, {"machine_id": 2, "name": "air"})
    monkeypatch.setattr(config, "CORE_URL", fake.url)
    yield fake
    fake.stop()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(access, "verify_websocket", lambda websocket: True)
    app = FastAPI()
    app.include_router(ws.router)
    with TestClient(app) as entered:
        yield entered


def shell_socket(client, machine_id=1):
    return client.websocket_connect(f"/ws/shell/{machine_id}")


def recv(sock) -> dict:
    return json.loads(sock.receive_text())


def send(sock, frame) -> None:
    sock.send_text(frame if isinstance(frame, str) else json.dumps(frame))


def closed_with(sock) -> int:
    with pytest.raises(WebSocketDisconnect) as caught:
        sock.receive_text()
    return caught.value.code


def shell_calls(core) -> list:
    return [c for c in core.calls if c[1].endswith("/shell")]


def open_shell(sock, agent, cols=80, rows=24) -> str:
    """The browser's `open`, the agent's `shell-open` and `shell-opened`, the browser's
    `opened`; the viewer id."""
    send(sock, {"t": "open", "cols": cols, "rows": rows})
    frame = recv(agent)
    assert frame["t"] == "shell-open"
    send(agent, {"t": "shell-opened", "viewer": frame["viewer"]})
    assert recv(sock) == {"t": "opened"}
    return frame["viewer"]


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def test_bad_machine_id_refused(core, client):
    for bad in ("0", "01", "-1", "abc", "12345678901"):
        with pytest.raises(WebSocketDisconnect) as caught, shell_socket(client, bad) as sock:
            sock.receive_text()
        assert caught.value.code == 1008, bad
    assert core.calls == []


def test_unknown_machine_refused(core, client):
    core.reply("POST", "/api/machines/1/shell", 404, {"detail": "not found"},
               (200, {"machine_id": 1, "name": "studio"}))
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with pytest.raises(WebSocketDisconnect) as caught, shell_socket(client) as sock:
            sock.receive_text()
        assert caught.value.code == 1008
        # The next frame the agent gets is the next socket's open: the refused one sent nothing.
        with shell_socket(client) as sock:
            send(sock, {"t": "open", "cols": 80, "rows": 24})
            frame = recv(agent)
            assert frame["t"] == "shell-open"
            assert frame["viewer"] == shell_calls(core)[1][2]["viewer"]


def test_core_down_closes_1011(client, monkeypatch):
    monkeypatch.setattr(config, "CORE_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(relay.registry, "has_agent", lambda machine_id: True)
    with pytest.raises(WebSocketDisconnect) as caught, shell_socket(client) as sock:
        sock.receive_text()
    assert caught.value.code == 1011


def test_offline_agent_closes_offline(core, client, caplog):
    caplog.set_level(logging.INFO, logger="wm-panel.shell")
    with shell_socket(client) as sock:
        assert recv(sock) == {"t": "closed", "reason": "offline"}
        assert closed_with(sock) == 1000
    assert core.calls == []
    assert any(re.fullmatch(r"shell refused machine=1 offline in \d+ ms", r.getMessage())
               for r in caplog.records)


def test_core_refusal_logged_with_its_duration(core, client, caplog):
    caplog.set_level(logging.INFO, logger="wm-panel.shell")
    core.reply("POST", "/api/machines/1/shell", 404, {"detail": "not found"})
    with agent_socket(client):
        wait_for(lambda: relay.registry.has_agent(1))
        with pytest.raises(WebSocketDisconnect), shell_socket(client) as sock:
            sock.receive_text()
    assert any(re.fullmatch(r"shell refused machine=1 core_404 in \d+ ms", r.getMessage())
               for r in caplog.records)


def test_open_forwards_and_opened(core, client):
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as sock:
            [call] = shell_calls(core)
            assert call[:2] == ("POST", "/api/machines/1/shell")
            assert set(call[2]) == {"viewer"}
            viewer = call[2]["viewer"]
            assert re.fullmatch(r"[0-9a-f]{32}", viewer)
            send(sock, {"t": "open", "cols": 120, "rows": 40})
            assert recv(agent) == {"t": "shell-open", "viewer": viewer, "cols": 120, "rows": 40}
            send(agent, {"t": "shell-opened", "viewer": viewer})
            assert recv(sock) == {"t": "opened"}
            send(agent, {"t": "shell-out", "viewer": viewer, "b64": b64("hi"), "x": 1})
            assert recv(sock) == {"t": "out", "b64": b64("hi")}


def test_input_resize_close_forwarded(core, client):
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as sock:
            viewer = open_shell(sock, agent)
            send(sock, {"t": "in", "data": "ls\r", "viewer": "other", "extra": 1})
            assert recv(agent) == {"t": "shell-in", "viewer": viewer, "data": "ls\r"}
            send(sock, {"t": "resize", "cols": 100, "rows": 30, "extra": 1})
            assert recv(agent) == {"t": "shell-resize", "viewer": viewer, "cols": 100,
                                   "rows": 30}
            send(sock, {"t": "close"})
            assert recv(agent) == {"t": "shell-close", "viewer": viewer, "linger": False}
            assert closed_with(sock) == 1000
        assert shell.viewers == {}


def test_socket_end_sends_linger_close(core, client):
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as sock:
            viewer = open_shell(sock, agent)
        assert recv(agent) == {"t": "shell-close", "viewer": viewer, "linger": True}
        wait_for(lambda: shell.viewers == {})


def test_second_viewer_takes_over(core, client):
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as first:
            old = open_shell(first, agent)
            with shell_socket(client) as second:
                send(second, {"t": "open", "cols": 80, "rows": 24})
                assert recv(first) == {"t": "closed", "reason": "taken"}
                assert closed_with(first) == 1000
                frame = recv(agent)
                assert frame["t"] == "shell-open" and frame["viewer"] != old
                new = frame["viewer"]
                # The agent tells the old viewer `taken` too, and sends it a late byte: neither
                # reaches anyone.
                send(agent, {"t": "shell-closed", "viewer": old, "reason": "taken"})
                send(agent, {"t": "shell-out", "viewer": old, "b64": b64("old")})
                send(agent, {"t": "shell-opened", "viewer": new})
                send(agent, {"t": "shell-out", "viewer": new, "b64": b64("new")})
                assert recv(second) == {"t": "opened"}
                assert recv(second) == {"t": "out", "b64": b64("new")}
        # The old socket's end sent no `shell-close` for the shell it lost: the agent's next
        # frames are the new viewer's own linger close.
        assert recv(agent) == {"t": "shell-close", "viewer": new, "linger": True}


def test_out_routed_only_within_its_machine(core, client):
    with agent_socket(client) as one, agent_socket(client, TOKEN_2) as two:
        wait_for(lambda: relay.registry.has_agent(1) and relay.registry.has_agent(2))
        with shell_socket(client) as sock:
            viewer = open_shell(sock, one)
            send(two, {"t": "shell-out", "viewer": viewer, "b64": b64("foreign")})
            send(two, {"t": "shell-closed", "viewer": viewer, "reason": "exited"})
            send(one, {"t": "shell-out", "viewer": viewer, "b64": b64("own")})
            assert recv(sock) == {"t": "out", "b64": b64("own")}

        # A replaced socket speaks for the machine no more: its frames for the new socket's
        # viewer reach nobody.
        first = relay.registry.agents[1]
        with agent_socket(client) as replacement:
            wait_for(lambda: relay.registry.agents.get(1) not in (None, first))
            with shell_socket(client) as sock:
                send(sock, {"t": "open", "cols": 80, "rows": 24})
                viewer = recv(replacement)["viewer"]
                send(one, {"t": "shell-opened", "viewer": viewer})
                send(one, {"t": "shell-out", "viewer": viewer, "b64": b64("stale")})
                send(replacement, {"t": "shell-opened", "viewer": viewer})
                send(replacement, {"t": "shell-out", "viewer": viewer, "b64": b64("live")})
                assert recv(sock) == {"t": "opened"}
                assert recv(sock) == {"t": "out", "b64": b64("live")}


def test_replaced_agent_closes_offline(core, client):
    # An agent that reconnects while the panel still holds its old socket dropped the shell
    # with its old channel: the tab hears `offline` instead of typing into nothing.
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as sock:
            open_shell(sock, agent)
            with agent_socket(client):
                assert recv(sock) == {"t": "closed", "reason": "offline"}
                assert closed_with(sock) == 1000
                assert shell.viewers == {}


def test_agent_gone_closes_offline(core, client):
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        sock = shell_socket(client).__enter__()
        open_shell(sock, agent)
    assert recv(sock) == {"t": "closed", "reason": "offline"}
    assert closed_with(sock) == 1000
    sock.__exit__(None, None, None)
    wait_for(lambda: shell.viewers == {})


def test_disabled_reason_reaches_browser(core, client):
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as sock:
            send(sock, {"t": "open", "cols": 80, "rows": 24})
            viewer = recv(agent)["viewer"]
            send(agent, {"t": "shell-closed", "viewer": viewer, "reason": "disabled"})
            assert recv(sock) == {"t": "closed", "reason": "disabled"}
            assert closed_with(sock) == 1000
        # No `shell-close` follows for a shell the agent ended: the next frame is the next open.
        with shell_socket(client) as sock:
            send(sock, {"t": "open", "cols": 80, "rows": 24})
            assert recv(agent)["t"] == "shell-open"


def test_unknown_reason_reads_failed(core, client):
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as sock:
            viewer = open_shell(sock, agent)
            send(agent, {"t": "shell-closed", "viewer": viewer, "reason": "/Users/x said no"})
            assert recv(sock) == {"t": "closed", "reason": "failed"}
            assert closed_with(sock) == 1000


def test_opened_timeout(core, client, monkeypatch):
    monkeypatch.setattr(shell, "OPEN_TIMEOUT_SECONDS", 0.1)
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as sock:
            send(sock, {"t": "open", "cols": 80, "rows": 24})
            viewer = recv(agent)["viewer"]
            assert recv(sock) == {"t": "closed", "reason": "timeout"}
            assert closed_with(sock) == 1000
        assert recv(agent) == {"t": "shell-close", "viewer": viewer, "linger": True}


def test_bad_frames(core, client, monkeypatch):
    monkeypatch.setattr(shell, "OPEN_FRAME_TIMEOUT_SECONDS", 0.1)
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        firsts = [
            {"t": "in", "data": "x"},
            {"t": "open", "cols": 0, "rows": 24},
            {"t": "open", "cols": 80, "rows": True},
            {"t": "open", "cols": 80, "rows": 1001},
            {"t": "open", "cols": 80, "rows": 24, "viewer": "mine"},
            "{not json",
            None,   # silence
        ]
        for first in firsts:
            with shell_socket(client) as sock:
                if first is not None:
                    send(sock, first)
                assert recv(sock) == {"t": "closed", "reason": "bad_frame"}, first
                assert closed_with(sock) == 1008, first

        with shell_socket(client) as sock:
            viewer = open_shell(sock, agent)
            refused = [
                ({"t": "in", "data": "x" * (shell.IN_MAX_CHARS + 1)}, "too_long"),
                ({"t": "in", "data": 5}, "bad_frame"),
                ({"t": "in"}, "bad_frame"),
                ({"t": "resize", "cols": 0, "rows": 24}, "bad_frame"),
                ({"t": "resize", "cols": True, "rows": 24}, "bad_frame"),
                ({"t": "resize", "cols": 80}, "bad_frame"),
                ({"t": "open", "cols": 80, "rows": 24}, "bad_frame"),
                ({"t": "keys", "text": "ls"}, "bad_frame"),
                ("[1, 2]", "bad_frame"),
                ("{not json", "bad_frame"),
            ]
            for frame, reason in refused:
                send(sock, frame)
                assert recv(sock) == {"t": "error", "reason": reason}, frame
            send(sock, {"t": "in", "data": "x" * shell.IN_MAX_CHARS})
            # Nothing of the above reached the agent: its next frame is this `in`.
            frame = recv(agent)
            assert (frame["t"], frame["viewer"], len(frame["data"])) == (
                "shell-in", viewer, shell.IN_MAX_CHARS)

            # A `close` from a viewer that was taken over kills nothing: the agent's next frame
            # after the new open is the new viewer's `in`, not a `shell-close`.
            with shell_socket(client) as second:
                send(second, {"t": "open", "cols": 80, "rows": 24})
                assert recv(sock) == {"t": "closed", "reason": "taken"}
                new = recv(agent)["viewer"]
                send(sock, {"t": "close"})
                send(agent, {"t": "shell-opened", "viewer": new})
                assert recv(second) == {"t": "opened"}
                send(second, {"t": "in", "data": "after"})
                assert recv(agent) == {"t": "shell-in", "viewer": new, "data": "after"}


def test_shell_frames_never_logged(core, client, caplog):
    caplog.set_level(logging.DEBUG)
    marker = "mooring-marker-7f3a"
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with shell_socket(client) as sock:
            viewer = open_shell(sock, agent)
            send(sock, {"t": "in", "data": f"echo {marker}\r"})
            assert recv(agent)["data"] == f"echo {marker}\r"
            send(agent, {"t": "shell-out", "viewer": viewer, "b64": b64(marker)})
            assert recv(sock) == {"t": "out", "b64": b64(marker)}
            send(sock, {"t": "in", "data": marker * 10_000})
            assert recv(sock) == {"t": "error", "reason": "too_long"}
            send(agent, {"t": "shell-closed", "viewer": viewer, "reason": marker})
            assert recv(sock) == {"t": "closed", "reason": "failed"}
    texts = [record.getMessage() for record in caplog.records]
    assert any(t.startswith("shell open machine=1 ") for t in texts)
    assert any(t.startswith("shell closed machine=1 failed ") for t in texts)
    for text in texts:
        assert marker not in text and b64(marker) not in text and viewer not in text


def test_session_socket_unaffected(core, client):
    core.session("2", machine_id=1)
    with agent_socket(client) as agent:
        wait_for(lambda: relay.registry.has_agent(1))
        with session_socket(client, "2") as session, shell_socket(client) as sock:
            assert open_streams(session) == {"t": "agent", "online": True}
            [session_viewer] = relay.registry.viewers["2"]
            viewer = open_shell(sock, agent)
            send(agent, {"t": "shell-out", "viewer": session_viewer.viewer_id,
                         "b64": b64("x")})
            send(agent, {"t": "shell-out", "viewer": viewer, "b64": b64("y")})
            assert recv(sock) == {"t": "out", "b64": b64("y")}
            send(agent, {"t": "chat", "session": "2", "viewer": session_viewer.viewer_id,
                         "entries": []})
            assert recv(session)["t"] == "chat"
