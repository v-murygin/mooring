"""The relay driven through a test-only app: the daemon channel in, viewer terminals out.

Every socket is driven through one TestClient entered as a context manager, so
all of them share a single event loop - the shape the deployed panel runs in
(uvicorn, one worker). Authentication is not what these tests check, so the
test app mounts the two sockets without it.
"""
import base64
import json
import time

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient

from wm_panel import relay

SESSION = "cs-1"


def _test_app() -> FastAPI:
    app = FastAPI()

    @app.websocket("/ws/agent")
    async def ws_agent(websocket: WebSocket):
        await relay.serve_agent(websocket)

    @app.websocket("/ws/terminal/{name}")
    async def ws_terminal(websocket: WebSocket, name: str):
        await relay.serve_viewer(name, websocket)

    return app


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    """A registry per test. It is per-connection state either way, but a leaked
    writer claim would make one test's outcome depend on another's ordering."""
    monkeypatch.setattr(relay, "registry", relay.Registry())


@pytest.fixture
def panel():
    with TestClient(_test_app()) as entered:
        yield entered


def terminal(client, name=SESSION):
    return client.websocket_connect(f"/ws/terminal/{name}")


def agent_channel(client):
    return client.websocket_connect("/ws/agent")


def claim(ws):
    """Claim the keyboard and return the verdict.

    Reads the FIRST frame the panel sends back, which is what makes it a
    synchronisation point: anything the panel had answered to an earlier frame
    on this socket would arrive before it and fail the assertion below.
    """
    ws.send_text(json.dumps({"t": "claim"}))
    reply = json.loads(ws.receive_text())
    assert reply["t"] == "claim"
    return reply["writer"]


def from_agent(agent, kind):
    """The next frame on the daemon's socket that a viewer's arrival did not
    produce, asserted to be of this kind.

    A bare `receive_text` stopped being the sync point when attaching a viewer
    began speaking down this socket too (`serve_viewer`'s `attach`). Only that
    one frame is skipped, and the KIND is still asserted rather than searched
    for: several tests here prove a frame was NOT forwarded by showing that the
    next one is the one they sent afterwards, and a helper that scanned past
    anything unexpected would pass those tests by ignoring the failure.
    """
    while True:
        frame = json.loads(agent.receive_text())
        if frame["t"] != "attach":
            assert frame["t"] == kind, frame
            return frame


def wait_for(predicate, timeout=2.0):
    """Attachment happens in the app's loop after the handshake returns."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for the relay to settle")


# --- fan-out and attach ------------------------------------------------------

def test_a_frame_from_the_daemon_reaches_every_viewer(panel):
    with agent_channel(panel) as agent, terminal(panel) as a, terminal(panel) as b:
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 2)
        agent.send_text(json.dumps({"t": "out", "session": SESSION, "b64": "aGk="}))
        assert json.loads(a.receive_text())["b64"] == "aGk="
        assert json.loads(b.receive_text())["b64"] == "aGk="


def test_a_frame_for_another_session_reaches_nobody(panel):
    with agent_channel(panel) as agent, terminal(panel) as a:
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 1)
        agent.send_text(json.dumps({"t": "out", "session": "cs-99", "b64": "bm9wZQ=="}))
        agent.send_text(json.dumps({"t": "out", "session": SESSION, "b64": "aGk="}))
        # Ordered on the daemon's own socket: if the first frame had been
        # relayed to this viewer it would be the one arriving here.
        assert json.loads(a.receive_text())["b64"] == "aGk="


def test_the_panel_relays_the_daemons_bytes_verbatim(panel):
    raw = json.dumps({"t": "out", "session": SESSION, "b64": "G1syShtbSw==", "seq": 7})
    with agent_channel(panel) as agent, terminal(panel) as a:
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 1)
        agent.send_text(raw)
        assert a.receive_text() == raw


# --- the attach, and the replay it asks for ----------------------------------
#
# Only this side knows a viewer has arrived. The daemon streams a session's new
# bytes and cannot tell whether anybody is reading them, so a terminal opened
# onto a session that is mid-build and printing nothing stays a black rectangle -
# which is what a dead session looks like too. These four are the frame that closes
# that, and the addressing that keeps its answer off everyone else's screen.

def test_a_viewer_that_attaches_is_announced_to_the_daemon(panel):
    with agent_channel(panel) as agent, terminal(panel):
        frame = json.loads(agent.receive_text())
    assert frame["t"] == "attach"
    assert frame["session"] == SESSION
    assert isinstance(frame["viewer"], str) and frame["viewer"]


def test_two_viewers_are_two_different_addresses(panel):
    """The id is per CONNECTION, like the writer claim: both tabs of a
    two-device owner carry the same cookie and only the socket tells them
    apart."""
    with agent_channel(panel) as agent, terminal(panel), terminal(panel):
        first = json.loads(agent.receive_text())
        second = json.loads(agent.receive_text())
    assert first["viewer"] != second["viewer"]


def test_an_addressed_frame_reaches_that_viewer_and_nobody_else(panel):
    """The replay of a session's tail. Broadcast, it would repaint the terminal
    of whoever was already watching, at the moment a second device opened the
    same run."""
    with agent_channel(panel) as agent, terminal(panel) as a, terminal(panel) as b:
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 2)
        vid = json.loads(agent.receive_text())["viewer"]
        agent.send_text(json.dumps({"t": "out", "session": SESSION,
                                    "viewer": vid, "b64": "dGFpbA=="}))
        agent.send_text(json.dumps({"t": "out", "session": SESSION, "b64": "aGk="}))
        # `a` is whichever socket opened first, and so is `vid`. The one that
        # was NOT addressed sees only the broadcast, and it sees it first -
        # ordered on the daemon's own socket, so an addressed frame that had
        # leaked would be the one arriving here.
        assert json.loads(b.receive_text())["b64"] == "aGk="
        assert [json.loads(a.receive_text())["b64"] for _ in range(2)] \
            == ["dGFpbA==", "aGk="]


def test_a_frame_addressed_to_a_viewer_that_left_reaches_nobody(panel):
    """The ordinary case rather than an error: a tab that closed while the
    replay was in flight is exactly the tab whose scrollback stopped mattering."""
    with agent_channel(panel) as agent, terminal(panel) as a:
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 1)
        agent.send_text(json.dumps({"t": "out", "session": SESSION,
                                    "viewer": "not-a-live-connection",
                                    "b64": "bm9wZQ=="}))
        agent.send_text(json.dumps({"t": "out", "session": SESSION, "b64": "aGk="}))
        assert json.loads(a.receive_text())["b64"] == "aGk="


def test_the_daemons_own_frame_is_the_one_this_panel_addresses(panel):
    """The reply to an `attach` reaches only the viewer it names, the live
    stream reaches both.

    Frames are built here as the daemon's wire format writes them: `out` with a
    `b64` payload, plus the `viewer` id when it answers one `attach`.
    """
    def encode_out(session, data, viewer=None):
        frame = {"t": "out", "session": session, "b64": base64.b64encode(data).decode()}
        if viewer is not None:
            frame["viewer"] = viewer
        return json.dumps(frame)

    with agent_channel(panel) as agent, terminal(panel) as a, terminal(panel) as b:
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 2)
        vid = json.loads(agent.receive_text())["viewer"]
        agent.send_text(encode_out(SESSION, b"the tail", vid))
        agent.send_text(encode_out(SESSION, b"live"))
        assert base64.b64decode(json.loads(b.receive_text())["b64"]) == b"live"
        assert [base64.b64decode(json.loads(a.receive_text())["b64"])
                for _ in range(2)] == [b"the tail", b"live"]


def test_attaching_with_no_daemon_connected_still_opens_the_terminal(panel):
    """The window is allowed to be absent. `send_to_agent` answers False and
    `serve_viewer` drops it: a Mac that is offline must not cost the browser its
    socket."""
    with terminal(panel) as a:
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 1)
        assert claim(a) is True


def test_a_malformed_frame_from_the_daemon_does_not_break_the_window(panel):
    with agent_channel(panel) as agent, terminal(panel) as a:
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 1)
        agent.send_text("{not json")
        agent.send_text(json.dumps({"t": "out", "b64": "aGk="}))          # no session
        agent.send_bytes(b"\x00\x01")                                      # not text
        agent.send_text(json.dumps({"t": "out", "session": SESSION, "b64": "aGk="}))
        assert json.loads(a.receive_text())["b64"] == "aGk="


# --- one keyboard ------------------------------------------------------------

def test_only_one_viewer_holds_the_keyboard(panel):
    with terminal(panel) as a, terminal(panel) as b:
        assert claim(a) is True
        assert claim(b) is False


def test_the_writer_types_and_the_daemon_is_told_which_session(panel):
    with agent_channel(panel) as agent, terminal(panel) as a:
        wait_for(relay.registry.has_agent)
        assert claim(a) is True
        # The frame names a session this socket was not opened on. The panel
        # rebuilds the frame from the URL, so the lie goes nowhere.
        a.send_text(json.dumps({"t": "keys", "text": "ls\r", "session": "cs-99"}))
        assert from_agent(agent, "keys") == {
            "t": "keys", "session": SESSION, "text": "ls\r"
        }


def test_a_viewer_without_the_keyboard_cannot_send_keys(panel):
    with agent_channel(panel) as agent, terminal(panel) as a, terminal(panel) as b:
        wait_for(relay.registry.has_agent)
        assert claim(a) is True
        b.send_text(json.dumps({"t": "keys", "text": "rm -rf /"}))
        # Dropped SILENTLY: this claim reply is the first frame b gets back, so
        # no error frame was sent - an error reply would be a probe oracle.
        assert claim(b) is False
        a.send_text(json.dumps({"t": "keys", "text": "ls\r"}))
        # And the first frame the daemon sees is the writer's, not b's.
        assert from_agent(agent, "keys")["text"] == "ls\r"


def test_a_resize_needs_the_claim_and_a_believable_geometry(panel):
    with agent_channel(panel) as agent, terminal(panel) as a, terminal(panel) as b:
        wait_for(relay.registry.has_agent)
        assert claim(a) is True
        b.send_text(json.dumps({"t": "resize", "cols": 80, "rows": 24}))   # not the writer
        assert claim(b) is False
        a.send_text(json.dumps({"t": "resize", "cols": 99999, "rows": 24}))  # not a pane
        a.send_text(json.dumps({"t": "resize", "cols": True, "rows": 24}))   # bool is an int
        a.send_text(json.dumps({"t": "resize", "cols": 120, "rows": 40}))
        assert from_agent(agent, "resize") == {
            "t": "resize", "session": SESSION, "cols": 120, "rows": 40
        }


def test_an_oversized_keys_frame_is_dropped_before_it_reaches_the_daemon(panel):
    """The daemon's own client takes the `websockets` default max_size of 1 MiB
    (the daemon's connect call), and uvicorn accepts 16 MiB inbound - so an
    authenticated viewer could hand the panel one message big enough to close
    the daemon channel and keep every terminal on this panel dark, in a loop.
    Bounded at the door, like the resize geometry beside it.
    """
    with agent_channel(panel) as agent, terminal(panel) as a:
        wait_for(relay.registry.has_agent)
        assert claim(a) is True
        a.send_text(json.dumps({"t": "keys", "text": "x" * (relay.MAX_KEYS_CHARS + 1)}))
        a.send_text(json.dumps({"t": "keys", "text": "ls\r"}))
        # The sync point: if the oversized frame had been relayed it would be
        # the first `keys` on the daemon's own ordered socket.
        assert from_agent(agent, "keys")["text"] == "ls\r"


def test_a_paste_sized_keys_frame_still_goes_through(panel):
    """The ceiling has to clear a bracketed paste - what a person pastes into a
    shell is a command, and a bound that refused one would be a terminal that
    silently swallows what the owner typed."""
    with agent_channel(panel) as agent, terminal(panel) as a:
        wait_for(relay.registry.has_agent)
        assert claim(a) is True
        paste = "x" * relay.MAX_KEYS_CHARS
        a.send_text(json.dumps({"t": "keys", "text": paste}))
        assert from_agent(agent, "keys")["text"] == paste


def test_an_unknown_frame_from_a_viewer_is_ignored_and_the_socket_lives(panel):
    with terminal(panel) as a:
        a.send_text("{not json")
        a.send_text(json.dumps({"t": "exec", "session": 1}))   # not a frame a viewer may send
        a.send_bytes(b"\x00")
        assert claim(a) is True


def test_the_displaced_writer_is_told_its_keyboard_was_taken(panel, monkeypatch):
    """The tab that lost the keyboard is still showing "you have the keyboard"
    with stdin enabled, and every key it sends from now on is dropped. A
    terminal that lies about being live is the failure this whole component is
    built to rule out, so the displacement is SAID - on the same `claim` frame
    the viewer already knows, with `taken` to tell it apart from a release it
    asked for."""
    monkeypatch.setattr(relay, "WRITER_IDLE_SECONDS", 0)
    with terminal(panel) as a, terminal(panel) as b:
        assert claim(a) is True
        assert claim(b) is True                     # the idle lapse
        assert json.loads(a.receive_text()) == {
            "t": "claim", "writer": False, "taken": True
        }


def test_a_refused_claim_displaces_nobody(panel):
    """The holder is still typing, so there is nothing to tell it. The sync
    point is b's own reply: a frame to a - which shares this loop - would have
    to be sent before it."""
    with terminal(panel) as a, terminal(panel) as b:
        assert claim(a) is True
        assert claim(b) is False
        assert claim(a) is True                     # and no `taken` in between


def test_reclaiming_your_own_keyboard_does_not_displace_you(panel):
    with terminal(panel) as a:
        assert claim(a) is True
        assert claim(a) is True
        # If the re-claim had displaced this same connection, this reply would
        # be the `taken` frame instead of the claim's own answer.
        assert claim(a) is True


def test_a_deliberate_handover_does_not_wait_out_the_idle_clock(panel):
    with terminal(panel) as a, terminal(panel) as b:
        assert claim(a) is True
        a.send_text(json.dumps({"t": "release"}))
        assert json.loads(a.receive_text())["writer"] is False
        assert claim(b) is True


def test_a_viewer_can_only_release_its_own_claim(panel):
    with terminal(panel) as a, terminal(panel) as b:
        assert claim(a) is True
        b.send_text(json.dumps({"t": "release"}))
        assert json.loads(b.receive_text())["writer"] is False
        assert claim(b) is False       # a still holds it


def test_the_claim_is_released_when_the_tab_goes_away(panel):
    with terminal(panel) as a, terminal(panel) as b:
        assert claim(a) is True
        a.close()
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 1)
        assert claim(b) is True


def test_nothing_is_left_behind_when_the_last_viewer_leaves(panel):
    """The panel keeps no state of its own: this table is per-connection."""
    with terminal(panel):
        wait_for(lambda: relay.registry.viewer_count(SESSION) == 1)
    wait_for(lambda: relay.registry.viewer_count(SESSION) == 0)


# --- the daemon is a window, not a lifeline ----------------------------------

def test_typing_with_no_daemon_connected_drops_the_keys_and_keeps_the_socket(panel):
    with terminal(panel) as a:
        assert claim(a) is True
        a.send_text(json.dumps({"t": "keys", "text": "ls\r"}))
        # Not queued for a daemon that may connect in ten minutes, and not an
        # error either: the socket is still here and still holds the keyboard.
        assert claim(a) is True


def test_an_idle_claim_is_taken_over_after_sixty_seconds():
    registry = relay.Registry()
    a, b = relay.Viewer(SESSION, None, "v1"), relay.Viewer(SESSION, None, "v2")
    assert registry.claim_writer(SESSION, a, now=1000.0) == (True, None)
    assert registry.claim_writer(
        SESSION, b, now=1000.0 + relay.WRITER_IDLE_SECONDS - 1) == (False, None)
    # The second half of the tuple is the connection this took the keyboard
    # FROM - the one the caller has to tell, because nothing else will.
    assert registry.claim_writer(
        SESSION, b, now=1000.0 + relay.WRITER_IDLE_SECONDS) == (True, a)
    assert registry.may_write(SESSION, a) is False


def test_typing_keeps_the_claim_alive():
    registry = relay.Registry()
    a, b = relay.Viewer(SESSION, None, "v1"), relay.Viewer(SESSION, None, "v2")
    assert registry.claim_writer(SESSION, a, now=1000.0) == (True, None)
    assert registry.may_write(SESSION, a, now=1050.0) is True
    assert registry.claim_writer(SESSION, b, now=1100.0) == (False, None)


def test_an_uncontested_claim_does_not_lapse_on_the_holder():
    # The lapse is only observable when someone else asks for the keyboard, so
    # it is evaluated there. A holder nobody is contending with must not lose
    # the first keystroke after every pause.
    registry = relay.Registry()
    a = relay.Viewer(SESSION, None, "v1")
    assert registry.claim_writer(SESSION, a, now=1000.0) == (True, None)
    assert registry.may_write(SESSION, a, now=9000.0) is True


def test_a_holder_re_claiming_displaces_nobody():
    """The same connection asking twice is not a handover, and reporting itself
    as displaced would make its own tab announce that it lost the keyboard it
    just kept."""
    registry = relay.Registry()
    a = relay.Viewer(SESSION, None, "v1")
    assert registry.claim_writer(SESSION, a, now=1000.0) == (True, None)
    assert registry.claim_writer(SESSION, a, now=9000.0) == (True, None)


def test_the_newest_daemon_connection_is_the_live_one():
    # A daemon that lost its network leaves a half-open socket behind; when the
    # real one reconnects its socket wins, and the stale one's cleanup must not
    # unregister the connection that replaced it.
    registry = relay.Registry()
    stale, live = object(), object()
    registry.attach_agent(stale)
    registry.attach_agent(live)
    registry.detach_agent(stale)
    assert registry.has_agent() is True


# --- the relay's own health, which nothing else on this panel can answer -----
