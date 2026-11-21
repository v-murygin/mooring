"""The relay without sockets: in-memory fakes driven inside one `asyncio.run`.

One event loop per test, the shape the deployed panel runs in (uvicorn, one
worker, both listeners on the same loop): the route's ack futures and the agent
socket's read loop must meet on it.
"""
import asyncio
import inspect
import json
import re
import time

import pytest

from wm_panel import relay


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    """A registry per test: a leaked claim or ack would couple the tests."""
    monkeypatch.setattr(relay, "registry", relay.Registry())
    monkeypatch.setattr(relay, "_route_locks", {})


class FakeWs:
    """A socket: `receive()` reads `inbox`, `send_text` appends to `sent`.

    `on_send(ws, frame)` runs after every send; the fake agents use it to ack.
    """

    def __init__(self, on_send=None):
        self.inbox = asyncio.Queue()
        self.sent = []
        self.on_send = on_send

    async def receive(self):
        return await self.inbox.get()

    async def send_text(self, text):
        self.sent.append(text)
        if self.on_send is not None:
            self.on_send(self, json.loads(text))

    def push(self, frame):
        text = frame if isinstance(frame, str) else json.dumps(frame)
        self.inbox.put_nowait({"type": "websocket.receive", "text": text})

    def hang_up(self):
        self.inbox.put_nowait({"type": "websocket.disconnect", "code": 1000})

    def frames(self, kind=None):
        out = [json.loads(s) for s in self.sent]
        return out if kind is None else [f for f in out if f["t"] == kind]

    def clear(self):
        self.sent.clear()


def acker(delay=0.0, ok=True, reason=None):
    """An agent that answers every acked `keys` frame after `delay` seconds."""
    def on_send(ws, frame):
        if frame["t"] == "keys" and "ack" in frame:
            answer = {"t": "ack", "ack": frame["ack"], "ok": ok}
            if reason is not None:
                answer["reason"] = reason
            asyncio.get_running_loop().call_later(delay, ws.push, answer)
    return on_send


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


async def agent(machine_id, on_send=None):
    ws = FakeWs(on_send)
    asyncio.create_task(relay.serve_agent(ws, machine_id))
    await settle()
    return ws


async def viewer(session_id, machine_id, streams=("terminal",)):
    ws = FakeWs()
    v = relay.registry.attach_viewer(ws, session_id, machine_id, frozenset(streams))
    asyncio.create_task(relay.serve_viewer(ws, v))
    await settle()
    return ws, v


async def claim(ws):
    ws.push({"t": "claim"})
    await settle()
    return ws.frames("claim")[-1]["writer"]


HEX_ID = re.compile(r"^[0-9a-f]{32}$")


# --- machines and streams ----------------------------------------------------

def test_two_machines_never_cross():
    async def body():
        w1, v1 = await viewer("1", 1)
        w2, v2 = await viewer("2", 2)
        a = await agent(1)
        assert {"t": "agent", "online": True} not in w2.frames()   # machine 1 came up, not 2
        b = await agent(2)
        assert a.frames("attach") == [{"t": "attach", "session": "1", "viewer": v1.viewer_id}]
        assert b.frames("attach") == [{"t": "attach", "session": "2", "viewer": v2.viewer_id}]
        w1.clear()
        w2.clear()

        b.push({"t": "out", "session": "1", "b64": "eA=="})
        await settle()
        assert w1.sent == [] and w2.sent == []

        raw = json.dumps({"t": "out", "session": "1", "b64": "eA=="})
        a.push(raw)
        await settle()
        assert w1.sent == [raw] and w2.sent == []

        assert await claim(w2) is True
        w2.push({"t": "keys", "text": "ls\r"})
        await settle()
        assert b.frames("keys") == [{"t": "keys", "session": "2", "text": "ls\r"}]
        assert a.frames("keys") == []

        future = relay.registry.expect_ack(1, "x1")
        b.push({"t": "ack", "ack": "x1", "ok": True})
        await settle()
        assert not future.done()
        a.push({"t": "ack", "ack": "x1", "ok": True})
        await settle()
        assert future.result()["ok"] is True

    asyncio.run(body())


def test_chat_and_terminal_viewers_get_only_their_stream():
    async def body():
        wt, t = await viewer("1", 1, ("terminal",))
        wc, c = await viewer("1", 1, ("chat",))
        a = await agent(1)
        wt.clear()
        wc.clear()

        out = json.dumps({"t": "out", "session": "1", "b64": "eA=="})
        a.push(out)
        a.push({"t": "out", "session": "1", "b64": "eQ==", "viewer": c.viewer_id})
        await settle()
        assert wt.sent == [out] and wc.sent == []

        to_c = json.dumps({"t": "chat", "session": "1", "viewer": c.viewer_id, "entries": []})
        a.push(to_c)
        a.push({"t": "chat", "session": "1", "viewer": t.viewer_id, "entries": []})
        await settle()
        assert wc.sent == [to_c] and wt.sent == [out]

    asyncio.run(body())


def test_keys_without_the_writer_claim_are_dropped():
    async def body():
        wt, _ = await viewer("1", 1, ("terminal",))
        wc, _ = await viewer("1", 1, ("chat",))
        a = await agent(1)

        wt.push({"t": "keys", "text": "rm -rf /"})
        await settle()
        assert a.frames("keys") == []

        assert await claim(wt) is True
        # The frame names another session; the relay rebuilds it from the socket's own.
        wt.push({"t": "keys", "text": "a", "session": "99"})
        await settle()
        assert a.frames("keys") == [{"t": "keys", "session": "1", "text": "a"}]

        wt.push({"t": "release"})
        await settle()
        assert await claim(wc) is False       # no terminal stream, no keyboard
        wc.push({"t": "keys", "text": "b"})
        wc.push({"t": "resize", "cols": 80, "rows": 24})
        await settle()
        assert a.frames("keys") == [{"t": "keys", "session": "1", "text": "a"}]
        assert a.frames("resize") == []

    asyncio.run(body())


# --- the input route ---------------------------------------------------------

def test_input_route_answers_panel_typing_when_a_writer_holds_the_claim():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        assert await claim(w) is True
        assert await relay.route_input("1", 1, text="hi") == "panel_typing"
        assert a.frames("keys") == []

    asyncio.run(body())


def test_input_route_takes_a_lapsed_claim_and_releases_it():
    async def body():
        w, v = await viewer("1", 1)
        await agent(1, acker())
        assert relay.registry.claim_writer(
            "1", v, now=time.monotonic() - relay.WRITER_IDLE_SECONDS - 1) == (True, None)
        assert await relay.route_input("1", 1, text="hi") == "sent"
        await settle()
        # The browser whose claim lapsed is told it lost the keyboard.
        assert w.frames("claim")[-1] == {"t": "claim", "writer": False, "taken": True}
        other = relay.Viewer(None, "1", 1, frozenset({"terminal"}), "probe")
        assert relay.registry.claim_writer("1", other) == (True, None)
        assert all(not x.viewer_id.startswith("route-")
                   for x in relay.registry.viewers.get("1", ()))

    asyncio.run(body())


def test_input_route_says_sent_only_after_the_agent_acks():
    async def body():
        a = await agent(1, acker(delay=0.2))
        task = asyncio.create_task(relay.route_input("1", 1, text="hi"))
        await asyncio.sleep(0.1)
        assert not task.done()
        assert await task == "sent"
        [frame] = a.frames("keys")
        assert HEX_ID.match(frame.pop("ack"))
        assert frame == {"t": "keys", "session": "1", "text": "hi", "enter": True,
                         "guard": "prompt"}

        a.clear()
        assert await relay.route_input("1", 1, keys="1", expect="Yes") == "sent"
        [frame] = a.frames("keys")
        assert HEX_ID.match(frame.pop("ack"))
        assert frame == {"t": "keys", "session": "1", "text": "1", "expect": "Yes"}

        a.clear()
        assert await relay.route_input("1", 1, keys="my answer", enter=True) == "sent"
        [frame] = a.frames("keys")
        assert HEX_ID.match(frame.pop("ack"))
        assert frame == {"t": "keys", "session": "1", "text": "my answer", "enter": True}

    asyncio.run(body())


def test_a_viewer_answer_press_carries_expect_and_gets_its_own_ack():
    async def body():
        w, _ = await viewer("1", 1)
        other, _ = await viewer("1", 1)
        a = await agent(1, acker(ok=False, reason="dialog_changed"))
        assert await claim(w) is True

        w.push({"t": "keys", "text": "1", "expect": "Yes", "ack": "b1"})
        await settle()
        [frame] = a.frames("keys")
        relay_ack = frame.pop("ack")
        assert relay_ack != "b1" and HEX_ID.match(relay_ack)
        assert frame == {"t": "keys", "session": "1", "text": "1", "expect": "Yes"}
        assert w.frames("ack") == [{"t": "ack", "ack": "b1", "ok": False,
                                    "reason": "dialog_changed"}]
        assert other.frames("ack") == []

        # `expect` only with `ack` and never with `enter` or `guard`, and bounded.
        w.push({"t": "keys", "text": "1", "expect": "Yes"})
        w.push({"t": "keys", "text": "1", "expect": "Yes", "enter": True, "ack": "b9"})
        w.push({"t": "keys", "text": "1", "expect": "Yes", "guard": "prompt", "ack": "b9"})
        w.push({"t": "keys", "text": "1", "expect": "Y" * 201, "ack": "b9"})
        w.push({"t": "keys", "text": "1", "expect": "Yes", "ack": "b" * 65})
        await settle()
        assert len(a.frames("keys")) == 1

        a.on_send = None                      # the agent stops answering
        w.push({"t": "keys", "text": "2", "expect": "No", "ack": "b2"})
        await settle()
        assert len(a.frames("keys")) == 2
        a.hang_up()
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "b2", "ok": False,
                                       "reason": "offline"}
        assert other.frames("ack") == []

    asyncio.run(body())


def test_a_viewer_message_is_one_guarded_frame_and_its_refusal_comes_back():
    """The message box: text and Enter in ONE frame the agent refuses while a dialog
    is open, so Enter can never confirm a dialog's highlighted default."""
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker(ok=False, reason="dialog_open"))
        assert await claim(w) is True

        w.push({"t": "keys", "text": "hello", "enter": True, "guard": "prompt", "ack": "m1"})
        await settle()
        [frame] = a.frames("keys")
        assert HEX_ID.match(frame.pop("ack"))
        assert frame == {"t": "keys", "session": "1", "text": "hello", "enter": True,
                         "guard": "prompt"}
        assert w.frames("ack") == [{"t": "ack", "ack": "m1", "ok": False,
                                    "reason": "dialog_open"}]

        a.on_send = acker()
        w.push({"t": "keys", "text": "hello", "enter": True, "guard": "prompt", "ack": "m2"})
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "m2", "ok": True}

        # A guard without an ack would refuse unheard; other values are not taken.
        for bad in ({"guard": "prompt"}, {"guard": "none", "ack": "m3"},
                    {"enter": "yes", "ack": "m3"}, {"enter": False, "ack": "m3"},
                    {"ack": 7}):
            w.push({"t": "keys", "text": "x", **bad})
        await settle()
        assert len(a.frames("keys")) == 2

    asyncio.run(body())


def test_a_viewer_ack_the_agent_never_sends_is_forgotten(monkeypatch):
    monkeypatch.setattr(relay, "VIEWER_ACK_SECONDS", 0.05)

    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1)                     # never acks
        assert await claim(w) is True
        w.push({"t": "keys", "text": "1", "expect": "Yes", "ack": "b1"})
        await settle()
        [frame] = a.frames("keys")
        assert relay.registry._viewer_acks
        await asyncio.sleep(0.1)
        assert relay.registry._viewer_acks == {}
        # A late ack reaches nobody.
        a.push({"t": "ack", "ack": frame["ack"], "ok": True})
        await settle()
        assert w.frames("ack") == []

    asyncio.run(body())


def test_route_calls_on_one_session_run_one_after_the_other():
    async def body():
        a = await agent(1, acker(delay=0.1))
        first = asyncio.create_task(relay.route_input("1", 1, text="one"))
        second = asyncio.create_task(relay.route_input("1", 1, text="two"))
        assert await asyncio.gather(first, second) == ["sent", "sent"]
        assert [f["text"] for f in a.frames("keys")] == ["one", "two"]
        assert relay._route_locks == {}

        # The wait for the earlier call counts against the later call's budget.
        a.clear()
        first = asyncio.create_task(relay.route_input("1", 1, text="one"))
        second = asyncio.create_task(relay.route_input("1", 1, text="two", timeout=0.05))
        assert await asyncio.gather(first, second) == ["sent", "offline"]
        assert [f["text"] for f in a.frames("keys")] == ["one"]
        assert relay._route_locks == {}

    asyncio.run(body())


def test_a_spent_budget_types_nothing():
    async def body():
        a = await agent(1, acker())
        assert await relay.route_input("1", 1, text="hi", timeout=0) == "offline"
        assert a.frames("keys") == []

    asyncio.run(body())


def test_dialog_open_and_dialog_changed_acks_are_their_own_outcomes():
    async def body():
        a = await agent(1, acker(ok=False, reason="dialog_open"))
        assert await relay.route_input("1", 1, text="hi") == "dialog_open"
        a.on_send = acker(ok=False, reason="dialog_changed")
        assert await relay.route_input("1", 1, keys="1", expect="Yes") == "dialog_changed"
        a.on_send = acker(ok=False, reason="something_else")
        assert await relay.route_input("1", 1, text="hi") == "offline"

    asyncio.run(body())


def test_input_route_answers_offline_when_no_ack_in_10s():
    async def body():
        assert inspect.signature(relay.route_input).parameters["timeout"].default == 10.0
        a = await agent(1)
        assert await relay.route_input("1", 1, text="hi", timeout=0.2) == "offline"
        assert len(a.frames("keys")) == 1
        probe = relay.Viewer(None, "1", 1, frozenset({"terminal"}), "probe")
        assert relay.registry.claim_writer("1", probe) == (True, None)   # released
        relay.registry.release_writer(probe)

        # No agent at all: answered at once, nothing waited for.
        started = time.monotonic()
        assert await relay.route_input("2", 2, text="hi") == "offline"
        assert time.monotonic() - started < 0.1

        # The agent goes away while the route waits.
        task = asyncio.create_task(relay.route_input("1", 1, text="hi", timeout=5))
        await settle()
        a.hang_up()
        assert await asyncio.wait_for(task, 1) == "offline"

    asyncio.run(body())


def test_a_not_mapped_ack_is_not_typable():
    async def body():
        await agent(1, acker(ok=False, reason="not_mapped"))
        assert await relay.route_input("1", 1, text="hi") == "not_typable"

    asyncio.run(body())


def test_an_agent_reconnect_re_attaches_terminal_viewers_and_tells_them_online():
    async def body():
        wt, t = await viewer("1", 1, ("terminal",))
        wc, _ = await viewer("1", 1, ("chat",))
        old = await agent(1)
        wt.clear()
        wc.clear()

        new = await agent(1)
        assert new.frames("attach") == [{"t": "attach", "session": "1", "viewer": t.viewer_id}]
        assert wt.frames("agent") == [{"t": "agent", "online": True}]
        assert wc.frames("agent") == [{"t": "agent", "online": True}]

        old.hang_up()
        await settle()
        assert relay.registry.has_agent(1)
        assert wt.frames("agent") == [{"t": "agent", "online": True}]
        assert await claim(wt) is True
        wt.push({"t": "keys", "text": "a"})
        await settle()
        assert new.frames("keys") == [{"t": "keys", "session": "1", "text": "a"}]
        assert old.frames("keys") == []

    asyncio.run(body())


def test_a_stale_agent_socket_ending_leaves_the_live_one_alone():
    """Newest agent per machine wins: the half-open socket it replaced ends later and
    must neither unregister the live one, nor tell viewers the Mac went offline, nor
    answer the live socket's pending acks."""
    async def body():
        w, _ = await viewer("1", 1)
        old = await agent(1)
        new = await agent(1, acker(delay=0.1))
        w.clear()
        route = asyncio.create_task(relay.route_input("1", 1, text="hi"))
        await settle()
        assert len(new.frames("keys")) == 1
        old.hang_up()
        await settle()
        assert relay.registry.agents[1] is new
        assert relay.registry.detach_agent(1, old) is False
        assert await route == "sent"
        assert w.frames("agent") == []

        new.hang_up()
        await settle()
        assert not relay.registry.has_agent(1)
        assert w.frames("agent") == [{"t": "agent", "online": False}]

    asyncio.run(body())


# --- one keyboard (ported) ---------------------------------------------------

def test_only_one_viewer_holds_the_keyboard():
    async def body():
        a, _ = await viewer("1", 1)
        b, _ = await viewer("1", 1)
        assert await claim(a) is True
        assert await claim(b) is False

    asyncio.run(body())


def test_a_viewer_without_the_terminal_stream_never_holds_the_keyboard():
    async def body():
        chat, _ = await viewer("1", 1, ("chat",))
        await agent(1, acker())
        assert await claim(chat) is False
        assert await relay.route_input("1", 1, text="hi") == "sent"

    asyncio.run(body())


def test_the_displaced_writer_is_told_its_keyboard_was_taken(monkeypatch):
    monkeypatch.setattr(relay, "WRITER_IDLE_SECONDS", 0)

    async def body():
        a, _ = await viewer("1", 1)
        b, _ = await viewer("1", 1)
        assert await claim(a) is True
        assert await claim(b) is True                     # the idle lapse
        assert a.frames("claim")[-1] == {"t": "claim", "writer": False, "taken": True}

    asyncio.run(body())


def test_an_idle_claim_is_taken_over_after_sixty_seconds():
    registry = relay.Registry()
    a = relay.Viewer(None, "1", 1, frozenset({"terminal"}), "v1")
    b = relay.Viewer(None, "1", 1, frozenset({"terminal"}), "v2")
    assert registry.claim_writer("1", a, now=1000.0) == (True, None)
    assert registry.claim_writer(
        "1", b, now=1000.0 + relay.WRITER_IDLE_SECONDS - 1) == (False, None)
    assert registry.claim_writer(
        "1", b, now=1000.0 + relay.WRITER_IDLE_SECONDS) == (True, a)
    assert registry.may_write("1", a) is False


def test_an_oversized_keys_frame_is_dropped_before_it_reaches_the_agent():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1)
        assert await claim(w) is True
        w.push({"t": "keys", "text": "x" * (relay.MAX_KEYS_CHARS + 1)})
        w.push({"t": "keys", "text": "x" * relay.MAX_KEYS_CHARS})
        await settle()
        assert [f["text"] for f in a.frames("keys")] == ["x" * relay.MAX_KEYS_CHARS]

    asyncio.run(body())


def test_a_resize_needs_the_claim_and_a_believable_geometry():
    async def body():
        w, _ = await viewer("1", 1)
        b, _ = await viewer("1", 1)
        a = await agent(1)
        assert await claim(w) is True
        b.push({"t": "resize", "cols": 80, "rows": 24})       # not the writer
        w.push({"t": "resize", "cols": 99999, "rows": 24})    # not a pane
        w.push({"t": "resize", "cols": True, "rows": 24})     # bool is an int
        w.push({"t": "resize", "cols": 120, "rows": 40})
        await settle()
        assert a.frames("resize") == [{"t": "resize", "session": "1", "cols": 120, "rows": 40}]

    asyncio.run(body())


def test_a_session_id_is_a_positive_decimal_and_nothing_else():
    for good in ("1", "7", "1234567890"):
        assert relay.is_session_id(good)
    for bad in ("0", "-1", "01", "cs-1", "1\n", "12345678901", "", None, 1):
        assert not relay.is_session_id(bad)
