"""The relay without sockets: in-memory fakes driven inside one `asyncio.run`.

One event loop per test, the shape the deployed panel runs in (uvicorn, one
worker, both listeners on the same loop): the route's ack futures and the agent
socket's read loop must meet on it.
"""
import asyncio
import base64
import inspect
import json
import re
import time

import pytest

from wm_panel import relay


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    """A registry per test: a leaked ack would couple the tests."""
    monkeypatch.setattr(relay, "registry", relay.Registry())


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

    async def close(self, code=1000):
        self.closed = code
        self.hang_up()

    def frames(self, kind=None):
        out = [json.loads(s) for s in self.sent]
        return out if kind is None else [f for f in out if f["t"] == kind]

    def clear(self):
        self.sent.clear()


ACTIONS = ("prompt", "decide", "interrupt", "mode", "model")


def acker(delay=0.0, ok=True, reason=None, **extra):
    """An agent that answers every acked `prompt`, `decide`, `interrupt`, `mode` and `model`
    frame after `delay` seconds; `extra` adds fields to the ack (`queued`, `steered`, `next_turn`)."""
    def on_send(ws, frame):
        if frame["t"] in ACTIONS and "ack" in frame:
            answer = {"t": "ack", "ack": frame["ack"], "ok": ok, **extra}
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


async def viewer(session_id, machine_id, streams=("chat",)):
    ws = FakeWs()
    v = relay.registry.attach_viewer(ws, session_id, machine_id, frozenset(streams))
    asyncio.create_task(relay.serve_viewer(ws, v))
    await settle()
    return ws, v


HEX_ID = re.compile(r"^[0-9a-f]{32}$")


# --- machines and streams ----------------------------------------------------

def test_two_machines_never_cross():
    async def body():
        w1, v1 = await viewer("1", 1)
        w2, _ = await viewer("2", 2)
        a = await agent(1)
        assert {"t": "agent", "online": True} not in w2.frames()   # machine 1 came up, not 2
        b = await agent(2)
        w1.clear()
        w2.clear()

        chat = {"t": "chat", "session": "1", "viewer": v1.viewer_id, "items": []}
        b.push(chat)
        await settle()
        assert w1.sent == [] and w2.sent == []
        a.push(chat)
        await settle()
        assert w1.frames("chat") == [chat] and w2.sent == []

        w2.push({"t": "prompt", "text": "hi", "ack": "p1"})
        await settle()
        assert [f["text"] for f in b.frames("prompt")] == ["hi"] and a.frames("prompt") == []

        future = relay.registry.expect_ack(1, "x1")
        b.push({"t": "ack", "ack": "x1", "ok": True})
        await settle()
        assert not future.done()
        a.push({"t": "ack", "ack": "x1", "ok": True})
        await settle()
        assert future.result()["ok"] is True

    asyncio.run(body())


def test_a_chat_frame_reaches_only_the_viewer_it_names():
    async def body():
        w1, v1 = await viewer("1", 1)
        w2, _ = await viewer("1", 1)
        a = await agent(1)
        w1.clear()
        w2.clear()

        to_1 = json.dumps({"t": "chat", "session": "1", "viewer": v1.viewer_id, "items": []})
        a.push(to_1)
        await settle()
        assert w1.sent == [to_1] and w2.sent == []

        # The terminal stream is gone: an `out` frame reaches nobody.
        a.push({"t": "out", "session": "1", "b64": "eA=="})
        a.push({"t": "out", "session": "1", "viewer": v1.viewer_id, "b64": "eA=="})
        await settle()
        assert w1.sent == [to_1] and w2.sent == []

    asyncio.run(body())


# --- prompt, decide and interrupt -------------------------------------------

def test_prompt_frame_reaches_agent_without_claim():
    async def body():
        w, _ = await viewer("1", 1)
        other, _ = await viewer("1", 1)
        a = await agent(1, acker())

        w.push({"t": "prompt", "text": "hello", "ack": "p1", "session": "99", "x": 1})
        await settle()
        [frame] = a.frames("prompt")
        relay_ack = frame.pop("ack")
        assert HEX_ID.match(relay_ack) and relay_ack != "p1"
        assert frame == {"t": "prompt", "session": "1", "text": "hello"}
        assert w.frames("ack") == [{"t": "ack", "ack": "p1", "ok": True}]
        assert other.frames("ack") == []
        assert relay.registry._viewer_acks == {}

        # A second viewer prompts too: there is no keyboard to hold.
        other.push({"t": "prompt", "text": "again", "ack": "p2"})
        await settle()
        assert [f["text"] for f in a.frames("prompt")] == ["hello", "again"]

    asyncio.run(body())


def test_a_prompt_refusal_comes_back_with_the_agents_reason():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker(ok=False, reason="busy"))
        w.push({"t": "prompt", "text": "hello", "ack": "p1"})
        await settle()
        assert w.frames("ack") == [{"t": "ack", "ack": "p1", "ok": False, "reason": "busy"}]

        a.on_send = None                      # the agent stops answering, then goes away
        w.push({"t": "prompt", "text": "again", "ack": "p2"})
        await settle()
        a.hang_up()
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "p2", "ok": False,
                                       "reason": "offline"}

    asyncio.run(body())


def test_a_prompt_with_no_agent_is_answered_offline():
    async def body():
        w, _ = await viewer("1", 1)
        w.push({"t": "prompt", "text": "hello", "ack": "p1"})
        await settle()
        assert w.frames("ack") == [{"t": "ack", "ack": "p1", "ok": False,
                                    "reason": "offline"}]
        assert relay.registry._viewer_acks == {}

    asyncio.run(body())


def test_a_prompt_that_is_not_taken_never_reaches_the_agent():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        for bad in ({"text": "x", "ack": "b" * 65}, {"text": "x", "ack": 7}, {"text": "x"}):
            w.push({"t": "prompt", **bad})
        await settle()
        # No usable ack: dropped, nothing to answer.
        assert a.frames("prompt") == [] and w.frames("ack") == []

        for bad in ("", 3, ["a"], None, "x" * (relay.MAX_TEXT_BYTES + 1),
                    "\u00e9" * relay.MAX_TEXT_BYTES):
            w.push({"t": "prompt", "text": bad, "ack": "p9"})
        await settle()
        assert a.frames("prompt") == []
        reasons = [f["reason"] for f in w.frames("ack")]
        assert reasons == ["bad_request"] * 4 + ["too_long"] * 2
        assert all(f["ok"] is False for f in w.frames("ack"))

        # A text at the limit goes through, as one frame under the agent client's max_size.
        w.clear()
        w.push({"t": "prompt", "text": "x" * relay.MAX_TEXT_BYTES, "ack": "p10"})
        await settle()
        [frame] = a.frames("prompt")
        assert len(json.dumps(frame)) < 1024 * 1024
        assert w.frames("ack") == [{"t": "ack", "ack": "p10", "ok": True}]

    asyncio.run(body())


def test_a_text_that_escapes_past_the_frame_limit_is_too_long():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        # 256 KiB of control characters is 1.5 MiB once JSON has escaped it.
        w.push({"t": "prompt", "text": "\x01" * relay.MAX_TEXT_BYTES, "ack": "p1"})
        await settle()
        assert a.frames("prompt") == []
        assert w.frames("ack") == [{"t": "ack", "ack": "p1", "ok": False, "reason": "too_long"}]

    asyncio.run(body())


def test_decide_frame_forwarded():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())

        w.push({"t": "decide", "request_id": "req-1", "decision": "allow", "ack": "d1",
                "session": "99", "x": 1})
        answers = {"Which color?": "Red", "Which sizes?": "S, M", "Why?": "blue"}
        w.push({"t": "decide", "request_id": "req-2", "answers": answers, "ack": "d2"})
        await settle()
        first, second = a.frames("decide")
        assert HEX_ID.match(first.pop("ack")) and HEX_ID.match(second.pop("ack"))
        assert first == {"t": "decide", "session": "1", "request_id": "req-1",
                         "decision": "allow"}
        assert second == {"t": "decide", "session": "1", "request_id": "req-2",
                          "answers": answers}
        assert [f["ack"] for f in w.frames("ack")] == ["d1", "d2"]

        a.on_send = acker(ok=False, reason="stale")
        w.push({"t": "decide", "request_id": "req-3", "decision": "deny", "ack": "d3"})
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "d3", "ok": False, "reason": "stale"}

    asyncio.run(body())


def test_a_decide_that_is_not_taken_never_reaches_the_agent():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        for bad in ({"request_id": "r", "ack": "d"},                                # neither
                    {"request_id": "r", "decision": "allow", "answers": {}, "ack": "d"},  # both
                    {"request_id": "", "decision": "allow", "ack": "d"},
                    {"request_id": 3, "decision": "allow", "ack": "d"},
                    {"request_id": "r" * 201, "decision": "allow", "ack": "d"},
                    {"request_id": "r", "decision": "", "ack": "d"},
                    {"request_id": "r", "decision": "x" * 65, "ack": "d"},
                    {"request_id": "r", "decision": 1, "ack": "d"},
                    {"request_id": "r", "answers": "yes", "ack": "d"},
                    {"request_id": "r", "answers": {}, "ack": "d"},
                    {"request_id": "r", "answers": [{"picks": [1], "other": None}], "ack": "d"},
                    {"request_id": "r", "answers": {"Which?": 1}, "ack": "d"},
                    {"request_id": "r", "answers": {"Why?": "x" * 70_000}, "ack": "d"}):
            w.push({"t": "decide", **bad})
        await settle()
        assert a.frames("decide") == []
        assert [f["reason"] for f in w.frames("ack")] == ["bad_decision"] * 13

    asyncio.run(body())


def test_interrupt_frame_forwarded():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        w.push({"t": "interrupt", "ack": "i1", "session": "99", "text": "x"})
        await settle()
        [frame] = a.frames("interrupt")
        assert HEX_ID.match(frame.pop("ack"))
        assert frame == {"t": "interrupt", "session": "1"}
        assert w.frames("ack") == [{"t": "ack", "ack": "i1", "ok": True}]

    asyncio.run(body())


def test_mode_frame_forwarded():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        names = ("ask", "auto_edit", "plan", "auto", "allowed_only", "full")
        for name in names:
            w.push({"t": "mode", "mode": name, "ack": "m-" + name, "session": "99", "x": 1})
        await settle()
        frames = a.frames("mode")
        assert all(HEX_ID.match(f.pop("ack")) for f in frames)
        assert frames == [{"t": "mode", "session": "1", "mode": name} for name in names]
        assert [f["ack"] for f in w.frames("ack")] == ["m-" + name for name in names]
        assert all(f["ok"] is True for f in w.frames("ack"))
        assert relay.registry._viewer_acks == {}

    asyncio.run(body())


def test_model_frame_forwarded():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        w.push({"t": "model", "model": "opus[1m]", "ack": "m1", "session": "99", "x": 1})
        w.push({"t": "model", "model": "claude-opus-4.5_x", "ack": "m2"})
        await settle()
        first, second = a.frames("model")
        assert HEX_ID.match(first.pop("ack")) and HEX_ID.match(second.pop("ack"))
        assert first == {"t": "model", "session": "1", "model": "opus[1m]"}
        assert second == {"t": "model", "session": "1", "model": "claude-opus-4.5_x"}
        assert w.frames("ack") == [{"t": "ack", "ack": "m1", "ok": True},
                                   {"t": "ack", "ack": "m2", "ok": True}]

    asyncio.run(body())


def test_model_frame_carries_effort():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        w.push({"t": "model", "model": "gpt-5.5-codex", "effort": "low", "ack": "m1"})
        await settle()
        (frame,) = a.frames("model")
        frame.pop("ack")
        assert frame == {"t": "model", "session": "1", "model": "gpt-5.5-codex", "effort": "low"}

        # an effort of any other shape is refused, nothing is sent
        for bad in ("", "low; ls", "a" * 33, "hi gh", "a/b", 3, None, ["low"]):
            w.push({"t": "model", "model": "gpt-5.5-codex", "effort": bad, "ack": "m2"})
        await settle()
        assert len(a.frames("model")) == 1
        assert w.frames("ack")[-8:] == [
            {"t": "ack", "ack": "m2", "ok": False, "reason": "bad_frame"}] * 8

        # a thought level of any case, digits and . _ - is passed on
        for good in ("LOW", "Medium", "thought_2.5-x", "a" * 32):
            w.push({"t": "model", "model": "gpt-5.5-codex", "effort": good, "ack": "m4"})
        await settle()
        assert [f["effort"] for f in a.frames("model")[1:]] == ["LOW", "Medium", "thought_2.5-x", "a" * 32]

        # the agent's refusal of the effort reaches the sender as its own word
        a.on_send = acker(ok=False, reason="bad_effort")
        w.push({"t": "model", "model": "gpt-5.5-codex", "effort": "max", "ack": "m3"})
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "m3", "ok": False, "reason": "bad_effort"}

    asyncio.run(body())


def test_mode_frame_bad_name_refused():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        for bad in ("", "PLAN", "plan\n", "plan ", "bypassPermissions", "acceptEdits",
                    "plan; ls", 3, None, ["plan"], {"mode": "plan"}):
            w.push({"t": "mode", "mode": bad, "ack": "m1"})
        w.push({"t": "mode", "ack": "m1"})
        await settle()
        assert a.frames("mode") == []
        acks = w.frames("ack")
        assert len(acks) == 12
        assert all(f == {"t": "ack", "ack": "m1", "ok": False, "reason": "bad_frame"}
                   for f in acks)

    asyncio.run(body())


def test_model_frame_shell_text_refused():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        for bad in ("", "opus; rm -rf /", "$(id)", "`id`", "opus --flag", "opus\n",
                    "../opus", "a" * 65, "mod\u00e9l", 3, None, ["opus"]):
            w.push({"t": "model", "model": bad, "ack": "m1"})
        w.push({"t": "model", "ack": "m1"})
        await settle()
        assert a.frames("model") == []
        acks = w.frames("ack")
        assert len(acks) == 13
        assert all(f == {"t": "ack", "ack": "m1", "ok": False, "reason": "bad_frame"}
                   for f in acks)

        w.push({"t": "model", "model": "a" * 64, "ack": "m2"})
        await settle()
        assert len(a.frames("model")) == 1

    asyncio.run(body())


def test_queued_ack_reaches_sender():
    async def body():
        w, _ = await viewer("1", 1)
        other, _ = await viewer("1", 1)
        a = await agent(1, acker(queued=True))
        w.push({"t": "prompt", "text": "next", "ack": "p1"})
        await settle()
        assert w.frames("ack") == [{"t": "ack", "ack": "p1", "ok": True, "queued": True}]
        assert other.frames("ack") == []
        assert len(a.frames("prompt")) == 1

        # `queued` is only ever the boolean true: anything else is not passed on.
        a.on_send = acker(queued="yes")
        w.push({"t": "prompt", "text": "later", "ack": "p2"})
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "p2", "ok": True}

    asyncio.run(body())


def test_steered_ack_reaches_sender():
    async def body():
        w, _ = await viewer("1", 1)
        other, _ = await viewer("1", 1)
        a = await agent(1, acker(steered=True))
        w.push({"t": "prompt", "text": "also this", "ack": "p1"})
        await settle()
        assert w.frames("ack") == [{"t": "ack", "ack": "p1", "ok": True, "steered": True}]
        assert other.frames("ack") == []

        # false passes too (the steer came too late and the text started a turn)
        a.on_send = acker(steered=False)
        w.push({"t": "prompt", "text": "later", "ack": "p2"})
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "p2", "ok": True, "steered": False}

        # only a boolean is passed on
        a.on_send = acker(steered="yes")
        w.push({"t": "prompt", "text": "again", "ack": "p3"})
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "p3", "ok": True}

    asyncio.run(body())


def test_next_turn_ack_reaches_sender():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker(next_turn=True))
        w.push({"t": "mode", "mode": "ask", "ack": "m1"})
        await settle()
        assert w.frames("ack") == [{"t": "ack", "ack": "m1", "ok": True, "next_turn": True}]
        a.on_send = acker(next_turn=False)
        w.push({"t": "model", "model": "gpt-5.5-codex", "ack": "m2"})
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "m2", "ok": True, "next_turn": False}
        a.on_send = acker(next_turn=1)
        w.push({"t": "mode", "mode": "full", "ack": "m3"})
        await settle()
        assert w.frames("ack")[-1] == {"t": "ack", "ack": "m3", "ok": True}

    asyncio.run(body())


@pytest.mark.parametrize("kind,fields", [("mode", {"mode": "plan"}), ("model", {"model": "opus"})])
def test_every_agent_refusal_of_a_mode_or_model_reaches_the_sender(kind, fields):
    async def body():
        w, _ = await viewer("1", 1)
        other, _ = await viewer("1", 1)
        a = await agent(1)
        for reason in ("bad_mode", "forbidden", "unknown_model", "busy", "stale",
                       "refused", "not_mapped", "bad_frame"):
            a.on_send = acker(ok=False, reason=reason)
            w.push({"t": kind, **fields, "ack": "r-" + reason})
            await settle()
            assert w.frames("ack")[-1] == {"t": "ack", "ack": "r-" + reason, "ok": False,
                                           "reason": reason}
        assert other.frames("ack") == []

    asyncio.run(body())


def test_keys_frame_is_refused():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1, acker())
        w.clear()
        a.clear()
        for gone in ("keys", "resize", "claim", "release", "attach", "nope"):
            w.push({"t": gone, "text": "ls\r", "cols": 80, "rows": 24, "target": "plan",
                    "ack": "k1"})
        w.push({"t": 3})
        await settle()
        assert w.frames() == [{"t": "error", "reason": "unknown_frame"}] * 7
        assert a.frames() == []
        # A frame that is not JSON is dropped without a word, as before.
        w.push("{not json")
        w.push([1])
        await settle()
        assert len(w.frames()) == 7

    asyncio.run(body())


def test_a_viewer_ack_the_agent_never_sends_is_forgotten(monkeypatch):
    monkeypatch.setattr(relay, "VIEWER_ACK_SECONDS", 0.05)

    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1)                     # never acks
        w.push({"t": "interrupt", "ack": "b1"})
        await settle()
        [frame] = a.frames("interrupt")
        assert relay.registry._viewer_acks
        await asyncio.sleep(0.1)
        assert relay.registry._viewer_acks == {}
        # A late ack reaches nobody.
        a.push({"t": "ack", "ack": frame["ack"], "ok": True})
        await settle()
        assert w.frames("ack") == []

    asyncio.run(body())


def test_a_closed_tab_takes_its_awaited_acks_with_it():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1)
        w.push({"t": "interrupt", "ack": "b1"})
        await settle()
        assert relay.registry._viewer_acks
        w.hang_up()
        await settle()
        assert relay.registry._viewer_acks == {}
        assert a.frames("interrupt") != []

    asyncio.run(body())


# --- the internal route's send ----------------------------------------------

def test_route_frame_says_sent_only_after_the_agent_acks():
    async def body():
        a = await agent(1, acker(delay=0.05))
        task = asyncio.create_task(relay.route_frame("1", 1, "prompt", {"text": "hi"}))
        await settle()
        assert not task.done()
        [frame] = a.frames("prompt")
        assert HEX_ID.match(frame.pop("ack"))
        assert frame == {"t": "prompt", "session": "1", "text": "hi"}
        assert await asyncio.wait_for(task, 1) == "sent"
        assert relay.registry._acks == {}

        assert await relay.route_frame("1", 1, "interrupt", {}) == "sent"
        assert a.frames("interrupt")[0]["session"] == "1"
        assert await relay.route_frame(
            "1", 1, "decide", {"request_id": "r", "decision": "allow"}) == "sent"
        assert a.frames("decide")[0]["request_id"] == "r"

    asyncio.run(body())


def test_route_frame_maps_the_agents_refusals():
    async def body():
        a = await agent(1, acker(ok=False, reason="stale"))
        for reason, outcome in (("stale", "stale"), ("busy", "busy"),
                                ("not_mapped", "not_platform"), ("too_long", "too_long"),
                                ("bad_decision", "bad_decision"), ("bad_frame", "bad_frame"),
                                ("model_command", "model_command"), ("weird", "offline")):
            a.on_send = acker(ok=False, reason=reason)
            assert await relay.route_frame("1", 1, "prompt", {"text": "x"}) == outcome, reason
        assert relay.registry._acks == {}

    asyncio.run(body())


def test_route_frame_answers_offline_without_an_agent_or_an_ack():
    async def body():
        assert await relay.route_frame("1", 1, "prompt", {"text": "x"}) == "offline"
        a = await agent(1)                                   # never acks
        started = time.monotonic()
        assert await relay.route_frame("1", 1, "prompt", {"text": "x"}, timeout=0.1) == "offline"
        assert time.monotonic() - started < 1
        assert len(a.frames("prompt")) == 1
        assert relay.registry._acks == {}

        # A spent budget sends nothing.
        assert await relay.route_frame("1", 1, "prompt", {"text": "x"}, timeout=0.0) == "offline"
        assert len(a.frames("prompt")) == 1

    asyncio.run(body())


# --- the agent socket --------------------------------------------------------

def test_an_agent_reconnect_tells_every_viewer_online_and_chat_viewers_to_reattach():
    async def body():
        wc, _ = await viewer("1", 1, ("chat",))
        wn, _ = await viewer("1", 1, ())
        old = await agent(1)
        wc.clear()
        wn.clear()

        new = await agent(1)
        assert new.frames() == []                      # no attach: the terminal is gone
        assert wc.frames("agent") == [{"t": "agent", "online": True}]
        assert wn.frames("agent") == [{"t": "agent", "online": True}]
        assert wc.frames("chat-reattach") == [{"t": "chat-reattach"}]
        assert wn.frames("chat-reattach") == []

        old.hang_up()
        await settle()
        assert relay.registry.has_agent(1)
        wc.push({"t": "interrupt", "ack": "i1"})
        await settle()
        assert len(new.frames("interrupt")) == 1 and old.frames("interrupt") == []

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
        route = asyncio.create_task(relay.route_frame("1", 1, "prompt", {"text": "hi"}))
        await settle()
        assert len(new.frames("prompt")) == 1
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


def test_a_replaced_agent_socket_speaks_for_the_machine_no_more():
    """Re-pairing keeps the machine id: a removed Mac's socket still open after another Mac
    pairs under that id must reach none of its viewers and answer none of its waits."""
    async def body():
        wc, c = await viewer("1", 1, ("chat",))
        old = await agent(1)
        new = await agent(1)
        wc.clear()
        query = asyncio.create_task(relay.request_query(1, "1", "/w", "files", {}))
        route = asyncio.create_task(relay.route_frame("1", 1, "prompt", {"text": "hi"},
                                                      timeout=1.0))
        await settle()
        [asked] = new.frames("query")
        [prompt] = new.frames("prompt")

        old.push({"t": "chat", "session": "1", "viewer": c.viewer_id, "items": []})
        old.push({"t": "answer", "id": asked["id"], "ok": True, "data": {"from": "old"}})
        old.push({"t": "ack", "ack": prompt["ack"], "ok": True})
        await settle()
        assert wc.sent == []
        assert not query.done() and not route.done()

        new.push({"t": "answer", "id": asked["id"], "ok": True, "data": {"from": "new"}})
        new.push({"t": "ack", "ack": prompt["ack"], "ok": True})
        assert await asyncio.wait_for(query, 1) == {"from": "new"}
        assert await asyncio.wait_for(route, 1) == "sent"

    asyncio.run(body())


def test_after_a_reconnect_the_new_socket_carries_the_machine():
    async def body():
        w, v = await viewer("1", 1)
        old = await agent(1)
        old.hang_up()
        await settle()
        new = await agent(1)
        w.clear()
        raw = json.dumps({"t": "chat", "session": "1", "viewer": v.viewer_id, "items": []})
        new.push(raw)
        await settle()
        assert w.sent == [raw]

    asyncio.run(body())


def test_closing_an_agent_closes_its_socket_and_tells_viewers_offline():
    async def body():
        w, _ = await viewer("1", 1)
        a = await agent(1)
        query = asyncio.create_task(relay.request_query(1, "1", "/w", "files", {}))
        await settle()
        w.clear()

        await relay.registry.close_agent(1)
        await settle()
        assert a.closed == relay.REMOVED_CLOSE
        assert not relay.registry.has_agent(1)
        assert w.frames("agent") == [{"t": "agent", "online": False}]
        with pytest.raises(relay.QueryUnavailable) as caught:
            await asyncio.wait_for(query, 1)
        assert caught.value.reason == "offline"

        # A machine with no socket: nothing to close.
        await relay.registry.close_agent(2)

    asyncio.run(body())


def test_the_terminal_and_writer_parts_are_gone():
    for name in ("claim_writer", "release_writer", "may_write", "relay_out", "terminal_viewers",
                 "_note_typed", "_browser_keys", "route_input", "_dimension", "_viewer_mode"):
        assert not hasattr(relay, name) and not hasattr(relay.Registry, name), name
    for name in ("WRITER_IDLE_SECONDS", "MAX_TERMINAL_DIMENSION", "MAX_KEYS_CHARS",
                 "MAX_EXPECT_CHARS", "MAX_MODE_CHARS", "TYPED_REPORT_SECONDS"):
        assert not hasattr(relay, name), name



def test_a_session_id_is_a_positive_decimal_and_nothing_else():
    for good in ("1", "7", "1234567890"):
        assert relay.is_session_id(good)
    for bad in ("0", "-1", "01", "cs-1", "1\n", "12345678901", "", None, 1):
        assert not relay.is_session_id(bad)


# --- read queries ------------------------------------------------------------

def answerer(data=None, ok=True, reason=None, delay=0.0):
    """An agent that answers every `query` frame."""
    def on_send(ws, frame):
        if frame["t"] == "query":
            answer = {"t": "answer", "id": frame["id"], "ok": ok}
            if ok:
                answer["data"] = data if data is not None else {"op": frame["op"]}
            if reason is not None:
                answer["reason"] = reason
            asyncio.get_running_loop().call_later(delay, ws.push, answer)
    return on_send


def test_query_round_trip_routed_by_machine():
    async def body():
        a = await agent(1)
        b = await agent(2)
        task = asyncio.create_task(relay.request_query(1, "7", "/w/repo", "files", {"q": "ma"}))
        await settle()
        [asked] = a.frames("query")
        assert HEX_ID.match(asked.pop("id")) and b.frames("query") == []
        assert asked == {"t": "query", "op": "files", "session": "7", "cwd": "/w/repo",
                         "args": {"q": "ma"}}
        query_id = a.frames("query")[0]["id"]
        # Machine 2 answering machine 1's id resolves nothing.
        b.push({"t": "answer", "id": query_id, "ok": True, "data": {"from": "b"}})
        await settle()
        assert not task.done()
        a.push({"t": "answer", "id": query_id, "ok": True, "data": {"from": "a"}})
        assert await asyncio.wait_for(task, 1) == {"from": "a"}
        assert relay.registry._queries == {}

    asyncio.run(body())


def test_query_offline_without_agent():
    async def body():
        started = time.monotonic()
        with pytest.raises(relay.QueryUnavailable) as caught:
            await relay.request_query(3, "7", "/w", "changes", {})
        assert caught.value.reason == "offline" and time.monotonic() - started < 0.1

        # The agent goes away while the query waits.
        a = await agent(1)
        task = asyncio.create_task(relay.request_query(1, "7", "/w", "changes", {}))
        await settle()
        assert len(a.frames("query")) == 1
        a.hang_up()
        with pytest.raises(relay.QueryUnavailable) as caught:
            await asyncio.wait_for(task, 1)
        assert caught.value.reason == "offline"
        assert relay.registry._queries == {}

    asyncio.run(body())


def test_query_timeout():
    async def body():
        assert inspect.signature(relay.request_query).parameters["timeout"].default == 12.0
        assert relay.QUERY_TIMEOUT_SECONDS == 12.0
        await agent(1)                                   # never answers
        with pytest.raises(relay.QueryUnavailable) as caught:
            await relay.request_query(1, "7", "/w", "diff", {"path": "a.py"}, timeout=0.1)
        assert caught.value.reason == "timeout"
        assert relay.registry._queries == {}

    asyncio.run(body())


def test_query_refused_reason_passed(caplog):
    async def body():
        await agent(1, answerer(ok=False, reason="not_a_repo"))
        with pytest.raises(relay.QueryRefused) as caught:
            await relay.request_query(1, "7", "/w", "changes", {})
        assert caught.value.reason == "not_a_repo"
        await agent(2, answerer(data={"files": ["secret/path.py"]}))
        assert await relay.request_query(2, "7", "/w", "files", {}) == {
            "files": ["secret/path.py"]}

    caplog.set_level("INFO")
    asyncio.run(body())
    assert "query changes not_a_repo" in caplog.text and "query files ok" in caplog.text
    assert "secret/path.py" not in caplog.text and "/w" not in caplog.text


# --- uploads -----------------------------------------------------------------

def upload_agent(path="/state/attachments/cs-7/0a1b2c3d-shot.png", refuse=None, hang_after=None):
    """An agent that acks `upload-end` with `path`, refuses the begin with `refuse`, or hangs
    up after `hang_after` frames of the upload."""
    def on_send(ws, frame):
        if not frame["t"].startswith("upload-"):
            return
        seen = len([f for f in ws.frames() if f["t"].startswith("upload-")])
        loop = asyncio.get_running_loop()
        if hang_after is not None and seen == hang_after:
            loop.call_soon(ws.hang_up)
        elif refuse is not None and frame["t"] == "upload-begin":
            loop.call_soon(ws.push, {"t": "ack", "ack": frame["id"], "ok": False,
                                     "reason": refuse})
        elif frame["t"] == "upload-end" and refuse is None:
            loop.call_soon(ws.push, {"t": "ack", "ack": frame["ack"], "ok": True, "path": path})
    return on_send


def test_upload_chunks_at_most_384k_in_order(caplog):
    data = bytes(range(256)) * (5 * 1024 * 1024 // 256)          # 5 MiB

    async def body():
        a = await agent(1, upload_agent())
        path = await relay.upload(1, "7", "shot.png", "image/png", data)
        assert path == "/state/attachments/cs-7/0a1b2c3d-shot.png"
        frames = [f for f in a.frames() if f["t"].startswith("upload-")]
        begin, chunks, end = frames[0], frames[1:-1], frames[-1]
        assert HEX_ID.match(begin["id"])
        assert begin == {"t": "upload-begin", "id": begin["id"], "session": "7",
                         "name": "shot.png", "mime": "image/png", "size": len(data)}
        assert [c["seq"] for c in chunks] == list(range(14))
        assert all(c["id"] == begin["id"] for c in chunks)
        raw = [base64.b64decode(c["b64"]) for c in chunks]
        assert max(map(len, raw)) <= relay.UPLOAD_CHUNK_BYTES == 384 * 1024
        assert b"".join(raw) == data
        assert all(len(json.dumps(c)) < 1024 * 1024 for c in chunks)
        assert end["t"] == "upload-end" and end["id"] == begin["id"]
        assert HEX_ID.match(end["ack"]) and end["ack"] != begin["id"]
        assert relay.registry._acks == {}

    caplog.set_level("INFO")
    asyncio.run(body())
    assert "upload 5242880 octets image/png: ok" in caplog.text
    assert "shot.png" not in caplog.text and "attachments" not in caplog.text


def test_upload_agent_drop_answers_offline():
    async def body():
        with pytest.raises(relay.QueryUnavailable) as caught:
            await relay.upload(1, "7", "a.txt", "text/plain", b"x")
        assert caught.value.reason == "offline"

        # Gone after the begin and two chunks: the chunks stop and the upload is offline.
        a = await agent(1, upload_agent(hang_after=3))
        with pytest.raises(relay.QueryUnavailable) as caught:
            await asyncio.wait_for(
                relay.upload(1, "7", "a.bin", "image/png", b"x" * (2 * 1024 * 1024)), 2)
        assert caught.value.reason == "offline"
        assert relay.registry._acks == {}

        # Gone after the end, before the ack.
        a = await agent(1, upload_agent(hang_after=3))
        with pytest.raises(relay.QueryUnavailable) as caught:
            await asyncio.wait_for(relay.upload(1, "7", "a.txt", "text/plain", b"x"), 2)
        assert caught.value.reason == "offline"
        assert [f["t"] for f in a.frames()] == ["upload-begin", "upload-chunk", "upload-end"]

        # No ack at all: a timeout.
        await agent(2)
        with pytest.raises(relay.QueryUnavailable) as caught:
            await relay.upload(2, "7", "a.txt", "text/plain", b"x", timeout=0.1)
        assert caught.value.reason == "timeout"
        assert relay.registry._acks == {}

    asyncio.run(body())


def test_upload_refusal_reason():
    async def body():
        a = await agent(1, upload_agent(refuse="quota"))
        with pytest.raises(relay.QueryRefused) as caught:
            await relay.upload(1, "7", "big.pdf", "application/pdf", b"%PDF" * 300_000)
        assert caught.value.reason == "quota"
        # The refused begin stopped the chunks before the end.
        assert "upload-end" not in [f["t"] for f in a.frames()]
        assert relay.registry._acks == {}

        def end_refuser(ws, frame):
            if frame["t"] == "upload-end":
                asyncio.get_running_loop().call_soon(ws.push, {
                    "t": "ack", "ack": frame["ack"], "ok": False, "reason": "bad_sequence"})
        await agent(2, end_refuser)
        with pytest.raises(relay.QueryRefused) as caught:
            await relay.upload(2, "7", "a.txt", "text/plain", b"x")
        assert caught.value.reason == "bad_sequence"

    asyncio.run(body())
