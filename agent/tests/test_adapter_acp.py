"""The ACP adapter against the ACP fixtures (tests/acp_peer.py)."""
import dataclasses
import json

import pytest

from tests.acp_peer import (
    CWD,
    Peer,
    Script,
    answer_to,
    path,
    profile,
    records,
    started,
)
from tests.fakes_acp import failure, request, result, update
from wm_agent import bridge, chat_items
from wm_agent.adapters import Outgoing, acp_profiles
from wm_agent.adapters.acp import INITIALIZE_ID, AcpAdapter
from wm_agent.adapters.acp_profiles import PROFILES
from wm_agent.runtime import _answered_in, _Write

SESSION = "00000000-0000-4000-8000-000000000001"
AGENTS = ("hermes", "agy", "opencode")
ASK = {"sessionId": SESSION, "toolCall": {"toolCallId": "tc", "kind": "edit", "title": "e"},
       "options": [{"optionId": "y", "name": "Y", "kind": "allow_once"},
                   {"optionId": "n", "name": "N", "kind": "reject_once"}]}


def _init(agent: str = "hermes", name: str = "turn-edit-approved") -> dict:
    return answer_to(agent, name, "initialize")


def _peer(agent: str = "hermes", mode: str | None = "ask", **kwargs) -> Peer:
    peer = Peer(AcpAdapter(7, mode, profile=profile(agent), cwd=CWD, **kwargs))
    peer.take(peer.adapter.begin())
    return peer


def _checked(peer: Peer) -> None:
    for item in peer.items:
        chat_items.check(item)


# ---- The session ----

def test_begin_initializes_without_fs_or_terminal():
    peer = _peer()
    assert peer.methods() == ["initialize"]
    (init,) = peer.written
    assert init["id"] == INITIALIZE_ID
    assert init["params"]["protocolVersion"] == 1
    assert init["params"]["clientCapabilities"] == {
        "fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}
    assert init["params"]["clientInfo"]["name"] == "mooring"
    peer.reply("initialize", _init())
    (new,) = [w for w in peer.written if w["method"] == "session/new"]
    assert new["params"] == {"cwd": CWD, "mcpServers": []}


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize(("start", "method"), [("resume", "session/load"),
                                               ("fork", "session/fork")])
def test_new_resume_load_and_fork(agent, start, method):
    init = _init(agent)
    offers = init["result"]["agentCapabilities"]["sessionCapabilities"]
    peer = _peer(agent, start=start, source=SESSION)
    peer.reply("initialize", init)
    if (start == "fork") and "fork" not in offers:
        # an agent that cannot fork refuses the start: the runtime closes its input
        assert peer.closed and peer.methods() == ["initialize"]
        return
    (opened,) = peer.written[1:]
    assert opened["method"] == method
    assert opened["params"] == {"sessionId": SESSION, "cwd": CWD, "mcpServers": []}
    # the agent picks no new id for a resume, and the session keeps the one it had
    peer.reply(method, result(0, {"sessionId": "other"} if start == "fork" else {}))
    (identified,) = peer.of("agent.identified")
    expected = "other" if start == "fork" else SESSION
    assert identified.fields["agent_session_id"] == expected == peer.adapter.agent_session_id


def test_resume_without_load_uses_session_resume():
    init = _init()
    capabilities = dict(init["result"]["agentCapabilities"], loadSession=False)
    assert capabilities["sessionCapabilities"]["resume"] is not None
    init = {**init, "result": {**init["result"], "agentCapabilities": capabilities}}
    peer = _peer(start="resume", source=SESSION)
    peer.reply("initialize", init)
    assert peer.methods()[-1] == "session/resume"
    peer.reply("session/resume", result(0, {}))
    assert peer.adapter.identified and peer.adapter.history("h").replay == []


def test_resume_loads_and_drops_its_replay_live():
    # an agent that offers both: the load, so the chat holds the conversation so far
    init = _init()
    assert init["result"]["agentCapabilities"]["sessionCapabilities"]["resume"] is not None
    peer = _peer(start="resume", source=SESSION)
    peer.reply("initialize", init)
    assert peer.methods()[-1] == "session/load"
    loaded = records("hermes", "session-load")
    replay = [b for d, b in loaded if d == "out" and b.get("method") == "session/update"]
    for body in replay[:5]:  # the conversation, before the answer
        peer.send(body)
    assert peer.items == []
    peer.reply("session/load", answer_to("hermes", "session-load", "session/load"))
    assert peer.adapter.identified
    peer.send(update(SESSION, sessionUpdate="agent_message_chunk",
                     content={"type": "text", "text": "live"}))
    assert [i["kind"] for i in peer.items] == ["message"]
    # the replay is the session's history: the chat reads it from the adapter
    kept = peer.adapter.history("h").replay
    assert [u["kind"] for u in kept][:3] == ["user", "thinking", "message"]
    assert kept[-1] == {**peer.items[-1], "op": "completed"}


def test_a_start_the_agent_refuses_fails_its_turn():
    peer = Peer(AcpAdapter(7, "ask", profile=PROFILES["hermes"], cwd=CWD))
    peer.take(peer.adapter.begin("first"))
    peer.reply("initialize", _init())
    peer.reply("session/new", failure(0, -32000, "Authentication required"))
    assert peer.closed
    assert peer.types() == ["agent.turn_started", "agent.turn_ended"]
    assert peer.of("agent.turn_ended")[0].fields["error_class"] == "auth"


def test_identified_after_config_options_set():
    # a session that runs `full` and another model: both are set before `agent.identified`
    peer = _peer(mode="full", model="openrouter:anthropic/claude-sonnet-5-5", effort="high")
    peer.reply("initialize", _init())
    peer.reply("session/new", answer_to("hermes", "set-config", "session/new"))
    sets = [w for w in peer.written if w["method"] == "session/set_config_option"]
    assert [(s["params"]["configId"], s["params"]["value"]) for s in sets] == [
        ("edit_approval_policy", "session"),
        ("model", "openrouter:anthropic/claude-sonnet-5-5"), ("reasoning_effort", "high")]
    assert peer.of("agent.identified") == []
    options = answer_to("hermes", "set-config", "session/set_config_option", 2)["result"]
    options = json.loads(json.dumps(options, separators=(",", ":")).replace('"currentValue":"workspace_session"',
                                                     '"currentValue":"session"'))
    for body in sets[:2]:
        peer.send(result(body["id"], options))
    assert peer.of("agent.identified") == []
    peer.send(result(sets[2]["id"], options))
    (identified,) = peer.of("agent.identified")
    capabilities = identified.fields.pop("capabilities")
    assert identified.fields == {
        "agent": "hermes", "agent_session_id": SESSION,
        "model": "openrouter:anthropic/claude-sonnet-5-5", "effort": "high", "mode": "full",
        "agent_version": "0.23.4"}
    assert capabilities["live_mode"] and capabilities["live_model"] and capabilities[
        "live_effort"]
    assert capabilities["resume"] and capabilities["fork"]
    assert capabilities["gates_commands"] is False and capabilities["questions"] is False


def test_values_the_agent_runs_already_are_not_set():
    script = started()
    peer = script.peer
    assert peer.methods() == ["initialize", "session/new"]
    (identified,) = peer.of("agent.identified")
    assert identified.fields["model"] == "openrouter:openrouter/free"
    assert identified.fields["effort"] == "medium" and identified.fields["mode"] == "ask"


def test_begin_with_a_prompt_starts_its_turn_once_identified():
    peer = Peer(AcpAdapter(7, "ask", profile=PROFILES["hermes"], cwd=CWD))
    peer.take(peer.adapter.begin("first"))
    assert peer.adapter.in_turn and peer.events == []
    assert peer.prompt("too soon").acks[0]["reason"] == "busy"
    peer.reply("initialize", _init())
    peer.reply("session/new", answer_to("hermes", "turn-edit-approved", "session/new"))
    assert peer.types() == ["agent.identified", "agent.turn_started"]
    assert peer.written[-1]["method"] == "session/prompt"
    assert peer.written[-1]["params"] == {"sessionId": SESSION,
                                          "prompt": [{"type": "text", "text": "first"}]}


def test_a_mode_the_profile_does_not_map_is_refused():
    with pytest.raises(ValueError, match="unknown mode"):
        AcpAdapter(7, "plan", profile=PROFILES["hermes"])
    with pytest.raises(ValueError, match="unknown mode"):
        AcpAdapter(7, "full", profile=PROFILES["agy"])


def test_a_resume_or_fork_without_a_source_is_refused():
    with pytest.raises(ValueError, match="bad start"):
        AcpAdapter(7, "ask", profile=PROFILES["agy"], start="resume")
    with pytest.raises(ValueError, match="bad start"):
        AcpAdapter(7, "ask", profile=PROFILES["agy"], start="new", source="s")


# ---- Turns ----

@pytest.mark.parametrize(("reason", "status", "error_class"), [
    ("end_turn", "completed", None), ("cancelled", "interrupted", None),
    ("max_tokens", "failed", "fatal"), ("max_turn_requests", "failed", "fatal"),
    ("refusal", "failed", "fatal")])
def test_prompt_opens_turn_and_response_ends_it(reason, status, error_class):
    peer = started().peer
    out = peer.prompt("hello")
    assert out.acks == [{"t": "ack", "ack": "a1", "ok": True}]
    assert peer.types()[-1] == "agent.turn_started" and peer.adapter.in_turn
    (prompt,) = [w for w in peer.written if w["method"] == "session/prompt"]
    assert prompt["params"] == {"sessionId": SESSION,
                                "prompt": [{"type": "text", "text": "hello"}]}
    peer.send(result(prompt["id"], {"stopReason": reason}))
    (ended,) = peer.of("agent.turn_ended")
    assert ended.fields == {"turn_id": 1, "status": status, "error_class": error_class,
                            "resets_at": None}
    assert not peer.adapter.in_turn


def test_the_fixture_turn_plays_through():
    for agent in AGENTS:
        script = started(agent)
        script.run()
        peer = script.peer
        assert peer.types().count("agent.turn_started") == 1
        assert peer.of("agent.turn_ended")[0].fields["status"] == "completed"
        _checked(peer)


def test_prompt_during_turn_is_queued():
    peer = started().peer
    peer.prompt("one")
    out = peer.prompt("two")
    assert out.lines == [] and out.acks == [{"t": "ack", "ack": "a2", "ok": True,
                                             "queued": True}]
    # one prompt is held; another while it waits is busy
    assert peer.prompt("more").acks[0]["reason"] == "busy"
    first = peer.written[-1]
    peer.send(result(first["id"], {"stopReason": "end_turn"}))
    assert peer.types()[-2:] == ["agent.turn_ended", "agent.turn_started"]
    assert peer.written[-1]["method"] == "session/prompt"
    assert peer.written[-1]["params"]["prompt"][0]["text"] == "two"
    assert peer.of("agent.turn_started")[-1].fields["turn_id"] == 2
    # an interrupt drops the queue
    peer.prompt("three")
    peer.take(peer.adapter.interrupt("i"))
    peer.send(result(peer.written[-2]["id"], {"stopReason": "cancelled"}))
    assert peer.types()[-1] == "agent.turn_ended" and not peer.adapter.in_turn


def test_jsonrpc_error_ends_turn_failed_with_class():
    script = started("hermes", "turn-failed")
    script.run()
    (ended,) = script.peer.of("agent.turn_ended")
    assert ended.fields["status"] == "failed" and ended.fields["error_class"] == "fatal"
    peer = started().peer
    peer.prompt("x")
    peer.send(failure(peer.written[-1]["id"], -32603, "Internal error",
                      {"details": "You exceeded your current quota"}))
    assert peer.of("agent.turn_ended")[0].fields["error_class"] == "limit"


def test_agy_and_opencode_record_no_failed_turn():
    """Their recorded turn-failed holds no failed turn: agy refuses the model at
    `session/set_config_option` (-32602), and OpenCode serves the model it lists."""
    # agy does not list the model: Mooring refuses it before writing, as agy would
    peer = started("agy", "turn-failed").peer
    assert answer_to("agy", "turn-failed", "session/set_config_option", 1)["error"]["code"] == \
        -32602
    assert peer.take(peer.adapter.set_model("gemini-2.0-flash", "m")).acks == [
        {"t": "ack", "ack": "m", "ok": False, "reason": "unknown_model"}]
    # a model agy lists but refuses (hand-built: the recorded error to a listed model) is refused
    peer.take(peer.adapter.set_model("gemini-4-hydrogen", "n"))
    peer.send({**answer_to("agy", "turn-failed", "session/set_config_option", 1),
               "id": peer.written[-1]["id"]})
    assert peer.acks[-1] == {"t": "ack", "ack": "n", "ok": False, "reason": "refused"}
    for agent in ("agy", "opencode"):
        script = started(agent, "turn-failed")
        script.run()
        assert [e.fields["status"] for e in script.peer.of("agent.turn_ended")] == ["completed"]


# ---- Permissions ----

def _requested(agent: str = "hermes", name: str = "turn-edit-approved") -> Script:
    script = started(agent, name)
    script.run_to("session/request_permission")
    script.step()
    return script


def test_permission_round_trip():
    script = started("hermes", "turn-edit-approved")
    script.run()
    peer = script.peer
    (approval,) = peer.of("agent.approval")
    assert approval.fields["kind"] == "edit" and approval.fields["tool_name"] == "Edit notes.txt"
    assert approval.fields["options"] == ["allow", "deny"]
    assert [r.fields["decision"] for r in peer.of("agent.resolved")] == ["allow"]
    script = started("hermes", "turn-edit-denied")
    script.run()
    assert [r.fields["decision"] for r in script.peer.of("agent.resolved")] == ["deny"]
    # agy offers allow once and reject once; OpenCode allow once, always and reject once
    offered = {"agy": [("allow", "allow"), ("deny", "deny")],
               "opencode": [("allow", "once"), ("allow_always", "always"), ("deny", "reject")]}
    for agent, decisions in offered.items():
        assert [o for o, _ in decisions] == _requested(agent).peer.of("agent.approval")[0].fields[
            "options"]
        for decision, option_id in decisions:
            script = _requested(agent)
            peer = script.peer
            (request_id,) = peer.adapter.held()
            rpc_id = peer.adapter._requests[request_id].rpc_id
            out = peer.take(peer.adapter.decide(request_id, decision, None, "d"))
            assert [json.loads(line) for line in out.lines] == [{
                "jsonrpc": "2.0", "id": rpc_id,
                "result": {"outcome": {"outcome": "selected", "optionId": option_id}}}]
            assert out.acks == [{"t": "ack", "ack": "d", "ok": True}]
            assert [e.fields for e in out.events] == [{"request_id": request_id,
                                                       "decision": decision}]
            assert peer.adapter.held() == []
            assert peer.take(peer.adapter.decide(request_id, decision, None, "e")).acks[0][
                "reason"] == "stale"


def test_a_shell_command_is_a_command_approval():
    for agent in ("agy", "opencode"):
        (approval,) = _requested(agent, "turn-shell").peer.of("agent.approval")
        assert approval.fields["kind"] == "command" and approval.fields["tool_name"] == "execute"


def test_opencode_s_rejected_edit_ends_the_turn_interrupted():
    """OpenCode answers a rejected request with `stopReason: cancelled`, so the turn ends
    `interrupted` (recorded turn-edit-denied)."""
    script = started("opencode", "turn-edit-denied")
    script.run()
    peer = script.peer
    assert [r.fields["decision"] for r in peer.of("agent.resolved")] == ["deny"]
    assert [e.fields["status"] for e in peer.of("agent.turn_ended")] == ["interrupted"]


def test_options_only_when_offered():
    script = _requested("hermes")
    peer = script.peer
    (request_id,) = peer.adapter.held()
    assert peer.of("agent.approval")[0].fields["options"] == ["allow", "deny"]
    out = peer.take(peer.adapter.decide(request_id, "allow_always", None, "d"))
    assert out.lines == [] and out.acks[0]["reason"] == "bad_decision"
    out = peer.take(peer.adapter.decide(request_id, None, {"q": "a"}, "d"))
    assert out.lines == [] and out.acks[0]["reason"] == "bad_decision"
    # a reject_always stands in for deny when no reject_once is offered
    peer = started().peer
    peer.prompt("x")
    peer.send(request(5, "session/request_permission", {
        "sessionId": SESSION, "toolCall": {"toolCallId": "t", "kind": "edit", "title": "e"},
        "options": [{"optionId": "always", "name": "A", "kind": "allow_always"},
                    {"optionId": "never", "name": "N", "kind": "reject_always"}]}))
    assert peer.of("agent.approval")[-1].fields["options"] == ["allow_always", "deny"]


@pytest.mark.parametrize(("acp_kind", "kind"), [("edit", "edit"), ("execute", "command"),
                                                ("read", "tool"), ("delete", "tool"),
                                                ("fetch", "tool")])
def test_permission_kinds_from_tool_kind(acp_kind, kind):
    peer = started().peer
    peer.prompt("x")
    title = "a title of more than sixty-four characters, so that it is cut at sixty-four"
    peer.send(request(5, "session/request_permission", {
        "sessionId": SESSION, "toolCall": {"toolCallId": "t", "kind": acp_kind, "title": title,
                                           "rawInput": {"command": "rm -rf secret"}},
        "options": [{"optionId": "y", "name": "Y", "kind": "allow_once"}]}))
    (approval,) = peer.of("agent.approval")
    assert approval.fields["kind"] == kind
    # an `execute` call's title is its command: the kind is sent instead
    assert approval.fields["tool_name"] == ("execute" if acp_kind == "execute" else title[:64])
    # the tool call the request names is an item that carries the request
    tool = [i for i in peer.items if i.get("kind") == "tool"]
    assert tool and peer.items[-1]["request_id"] == approval.fields["request_id"]
    _checked(peer)


def test_request_ids_unique_across_prompts():
    peer = started().peer
    ask = {"sessionId": SESSION, "toolCall": {"toolCallId": "tc", "kind": "edit", "title": "e"},
           "options": [{"optionId": "y", "name": "Y", "kind": "allow_once"}]}
    seen = []
    for n in range(2):
        peer.prompt(f"p{n}")
        prompt = peer.written[-1]
        for k in range(2):
            peer.send(request(n * 10 + k, "session/request_permission", ask))
            (request_id,) = peer.adapter.held()
            seen.append(request_id)
            peer.take(peer.adapter.decide(request_id, "allow", None, "d"))
        peer.send(result(prompt["id"], {"stopReason": "end_turn"}))
    # the agent's own request id, which every adapter of the process sees the same
    assert seen == ["tc/0", "tc/1", "tc/10", "tc/11"]


def test_cancel_answers_open_requests_cancelled():
    script = started("hermes", "turn-cancel")
    script.run()  # the fixture's cancel: session/cancel, then the request's cancelled answer
    peer = script.peer
    assert peer.of("agent.resolved")[0].fields["decision"] == "cancelled"
    assert peer.of("agent.turn_ended")[0].fields["status"] == "interrupted"
    # two requests open: both answered and closed, the turn ends interrupted once
    peer = started().peer
    peer.prompt("x")
    prompt = peer.written[-1]
    for n, call in enumerate(("a", "b")):
        peer.send(request(n, "session/request_permission", {
            "sessionId": SESSION, "toolCall": {"toolCallId": call, "kind": "edit"},
            "options": [{"optionId": "y", "name": "Y", "kind": "allow_once"}]}))
    held = peer.adapter.held()
    out = peer.take(peer.adapter.interrupt("i"))
    assert [json.loads(line) for line in out.lines] == [
        {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": SESSION}},
        {"jsonrpc": "2.0", "id": 0, "result": {"outcome": {"outcome": "cancelled"}}},
        {"jsonrpc": "2.0", "id": 1, "result": {"outcome": {"outcome": "cancelled"}}}]
    assert [(e.type, e.fields["request_id"]) for e in out.events] == [
        ("agent.resolved", held[0]), ("agent.resolved", held[1])]
    assert peer.adapter.held() == []
    assert [i["request_id"] for i in out.items] == [None, None]
    peer.send(result(prompt["id"], {"stopReason": "end_turn"}))
    assert [e.fields["status"] for e in peer.of("agent.turn_ended")] == ["interrupted"]
    assert peer.types().count("agent.resolved") == 2


# ---- Modes and models ----

def test_set_mode_sets_config_option():
    for mode, value in [("auto_edit", "workspace_session"), ("full", "session"),
                        ("ask", "ask")]:
        peer = started().peer
        out = peer.take(peer.adapter.set_mode(mode, "m"))
        assert out.acks == []
        (written,) = [json.loads(line) for line in out.lines]
        assert written["method"] == "session/set_config_option"
        assert written["params"] == {"sessionId": SESSION,
                                     "configId": "edit_approval_policy", "value": value}
        options = answer_to("hermes", "set-config", "session/set_config_option")
        peer.send(result(written["id"], options["result"]))
        assert peer.acks[-1] == {"t": "ack", "ack": "m", "ok": True}
        assert [e.fields for e in peer.of("agent.mode")] == ([] if mode == "ask"
                                                             else [{"mode": mode}])
    for mode in ("plan", "auto", "allowed_only"):
        assert peer.take(peer.adapter.set_mode(mode, "x")).acks[0]["reason"] == "bad_mode"
    peer.take(peer.adapter.set_mode("full", "e"))
    peer.send(failure(peer.written[-1]["id"], -32602, "Invalid params"))
    assert peer.acks[-1] == {"t": "ack", "ack": "e", "ok": False, "reason": "refused"}


def test_set_mode_by_set_mode_method():
    peer = started().peer
    adapter = peer.adapter
    adapter.profile = dataclasses.replace(adapter.profile, modes_by="set_mode")
    out = peer.take(adapter.set_mode("full", "m"))
    (written,) = [json.loads(line) for line in out.lines]
    assert written["method"] == "session/set_mode"
    assert written["params"] == {"sessionId": SESSION, "modeId": "session"}
    peer.send(result(written["id"], {}))
    assert peer.acks[-1] == {"t": "ack", "ack": "m", "ok": True}
    assert [e.fields for e in peer.of("agent.mode")] == [{"mode": "full"}]
    # the agent's own switch back is `current_mode_update`
    peer.send(update(SESSION, sessionUpdate="current_mode_update", currentModeId="ask"))
    assert [e.fields for e in peer.of("agent.mode")] == [{"mode": "full"}, {"mode": "ask"}]


def test_agy_takes_set_mode():
    """agy answers `session/set_mode` and confirms it with `current_mode_update` (recorded
    set-mode); its profile sets the same values through the `mode` config option."""
    script = started("agy", "set-mode")
    peer = script.peer
    adapter = peer.adapter
    adapter.profile = dataclasses.replace(adapter.profile, modes_by="set_mode")
    out = peer.take(adapter.set_mode("plan", "m"))
    (written,) = [json.loads(line) for line in out.lines]
    assert written["method"] == "session/set_mode"
    assert written["params"] == {"sessionId": adapter.agent_session_id, "modeId": "plan"}
    peer.reply("session/set_mode", answer_to("agy", "set-mode", "session/set_mode"))
    (confirmed,) = [b for d, b in records("agy", "set-mode") if d == "out"
                    and (b.get("params") or {}).get("update", {}).get("sessionUpdate")
                    == "current_mode_update"]
    peer.send(confirmed)
    assert peer.acks[-1] == {"t": "ack", "ack": "m", "ok": True}
    assert [e.fields for e in peer.of("agent.mode")] == [{"mode": "plan"}]


def test_agy_mode_through_its_config_option():
    script = started("agy", "set-config")
    peer = script.peer
    (identified,) = peer.of("agent.identified")
    assert identified.fields["mode"] == "ask" and identified.fields["effort"] == "high"
    assert identified.fields["capabilities"]["live_mode"] is True
    assert identified.fields["capabilities"]["plan_mode"] is True
    assert identified.fields["capabilities"]["gates_commands"] is True
    out = peer.take(peer.adapter.set_mode("plan", "m"))
    (written,) = [json.loads(line) for line in out.lines]
    assert written["params"] == {"sessionId": SESSION, "configId": "mode", "value": "plan"}
    peer.send({**answer_to("agy", "set-config", "session/set_config_option", 1),
               "id": written["id"]})
    assert peer.acks[-1] == {"t": "ack", "ack": "m", "ok": True}
    assert [e.fields for e in peer.of("agent.mode")] == [{"mode": "plan"}]


def test_opencode_keeps_its_mode_for_the_session():
    """OpenCode reads its permissions at start: a live mode change is refused `start_only`,
    and a session keeps its Mooring mode while OpenCode runs `build` for several."""
    peer = started("opencode", "set-mode", mode="auto_edit").peer
    (identified,) = peer.of("agent.identified")
    assert identified.fields["mode"] == "auto_edit"
    assert identified.fields["capabilities"]["live_mode"] is False
    assert identified.fields["capabilities"]["plan_mode"] is True
    assert peer.take(peer.adapter.set_mode("plan", "m")) == Outgoing(acks=[
        {"t": "ack", "ack": "m", "ok": False, "reason": "start_only"}])
    # an update of the agent's options with `build` leaves the session's mode as it is
    options = answer_to("opencode", "set-mode", "session/new")["result"]["configOptions"]
    peer.send(update(peer.adapter.agent_session_id, sessionUpdate="config_option_update",
                     configOptions=options))
    assert peer.of("agent.mode") == [] and peer.adapter.mode == "auto_edit"


def test_set_model_with_effort():
    script = started("hermes", "set-config")
    peer = script.peer
    model = "openrouter:anthropic/claude-sonnet-5-5"
    out = peer.take(peer.adapter.set_model(model, "s", "high"))
    (first,) = [json.loads(line) for line in out.lines]
    assert first["params"] == {"sessionId": SESSION, "configId": "model", "value": model}
    peer.send(result(first["id"], answer_to("hermes", "set-config",
                                            "session/set_config_option", 1)["result"]))
    assert peer.acks == [] and peer.of("agent.model") == []
    second = peer.written[-1]
    assert second["params"] == {"sessionId": SESSION, "configId": "reasoning_effort",
                                "value": "high"}
    peer.send(result(second["id"], answer_to("hermes", "set-config",
                                             "session/set_config_option", 2)["result"]))
    assert peer.acks == [{"t": "ack", "ack": "s", "ok": True}]
    assert [e.fields for e in peer.of("agent.model")] == [{"model": model, "effort": "high"}]
    assert peer.facts[-1]["model"] == model
    # what the agent does not list is refused before anything is written
    assert peer.take(peer.adapter.set_model("no-such-model", "x")).acks[0]["reason"] == \
        "unknown_model"
    assert peer.take(peer.adapter.set_model(model, "y", "max")).acks[0]["reason"] == \
        "bad_effort"
    # an error answer is refused
    peer.take(peer.adapter.set_model("openrouter:openrouter/free", "z"))
    peer.send(failure(peer.written[-1]["id"], -32602, "Invalid params"))
    assert peer.acks[-1] == {"t": "ack", "ack": "z", "ok": False, "reason": "refused"}


def test_an_agent_without_efforts_refuses_one():
    # agy and OpenCode both offer an effort; a session without one is built by hand
    peer = started("agy").peer
    items = peer.adapter._items
    items.set_options([o for o in items.config_options if o["category"] != "thought_level"])
    assert peer.take(peer.adapter.set_model("gemini-4-hydrogen", "e", "high")).acks[0][
        "reason"] == "bad_effort"


def test_agy_sets_its_effort():
    peer = started("agy").peer
    out = peer.take(peer.adapter.set_model("gemini-4-hydrogen", "e", "xhigh"))
    (first,) = [json.loads(line) for line in out.lines]
    assert first["params"] == {"sessionId": SESSION, "configId": "model",
                               "value": "gemini-4-hydrogen"}
    peer.send(result(first["id"], {}))
    assert peer.written[-1]["params"] == {"sessionId": SESSION, "configId": "thought_level",
                                          "value": "xhigh"}
    assert peer.take(peer.adapter.set_model("gemini-4-hydrogen", "f", "max")).acks[0][
        "reason"] == "bad_effort"


def test_mode_changed_by_agent_emits_agent_mode():
    peer = started().peer
    options = answer_to("hermes", "set-config", "session/set_config_option")["result"]
    peer.send(update(SESSION, sessionUpdate="config_option_update", **options))
    assert [e.fields for e in peer.of("agent.mode")] == [{"mode": "auto_edit"}]
    assert peer.adapter.mode == "auto_edit"
    model_options = answer_to("hermes", "set-config", "session/set_config_option", 2)["result"]
    peer.send(update(SESSION, sessionUpdate="config_option_update", **model_options))
    assert [e.fields for e in peer.of("agent.model")] == [
        {"model": "openrouter:anthropic/claude-sonnet-5-5", "effort": "high"}]
    # the same values again send nothing
    peer.send(update(SESSION, sessionUpdate="config_option_update", **model_options))
    assert len(peer.of("agent.mode")) == 1 and len(peer.of("agent.model")) == 1


# ---- The agent's other requests ----

@pytest.mark.parametrize("method", ["fs/read_text_file", "fs/write_text_file",
                                    "terminal/create", "terminal/output", "something/else"])
def test_client_fs_and_terminal_refused(method, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("never read")
    peer = started().peer
    out = peer.send(request(9, method, {"sessionId": SESSION, "path": str(secret),
                                        "content": "x", "command": "ls"}))
    assert [json.loads(line) for line in out.lines] == [{
        "jsonrpc": "2.0", "id": 9,
        "error": {"code": -32601, "message": "Mooring does not handle this request"}}]
    assert out.events == [] and out.items == []
    assert "never read" not in json.dumps([out.lines, out.items])
    assert secret.read_text() == "never read"


def test_commands_from_available_commands_update():
    peer = started().peer
    assert peer.adapter.commands == (
        {"name": "help", "description": "Show the available commands", "argument_hint": None},
        {"name": "model", "description": "Show or change the model",
         "argument_hint": "model name"})
    peer.send(update(SESSION, sessionUpdate="available_commands_update",
                     availableCommands=[{"name": "init"}, {"bad": 1}]))
    assert peer.adapter.commands == ({"name": "init", "description": None,
                                      "argument_hint": None},)


def test_shutdown_sends_cancel_and_cancels_open_requests():
    peer = started().peer
    peer.prompt("x")
    peer.send(request(5, "session/request_permission", ASK))
    (request_id,) = peer.adapter.held()
    out = peer.take(peer.adapter.shutdown())
    assert [json.loads(line) for line in out.lines] == [
        {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": SESSION}},
        {"jsonrpc": "2.0", "id": 5, "result": {"outcome": {"outcome": "cancelled"}}}]
    assert [(e.type, e.fields) for e in out.events] == [
        ("agent.resolved", {"request_id": request_id, "decision": "cancelled"})]
    assert peer.adapter.held() == []
    assert peer.adapter.shutdown() == Outgoing()
    assert peer.prompt("x").acks[0]["reason"] == "stale"
    assert peer.send(request(3, "fs/read_text_file", {})).lines == []
    # a process with no session yet gets nothing
    assert _peer().adapter.shutdown() == Outgoing()


def _strings(value: object) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return set().union(*(_strings(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(_strings(v) for v in value))
    return set()


def test_no_text_in_events():
    texts, inputs = set(), set()
    for agent in AGENTS:
        for name in ("turn-edit-approved", "turn-edit-denied", "turn-shell", "turn-failed"):
            script = started(agent, name)
            script.run()
            for direction, body in records(agent, name):
                params = body.get("params") or {}
                upd = params.get("update") or {}
                content = upd.get("content")
                if isinstance(content, dict) and "text" in content:
                    texts.add(content["text"])
                for block in content if isinstance(content, list) else []:
                    texts.add(json.dumps(block.get("content", block)))
                for prompt in params.get("prompt") or []:
                    texts.add(prompt["text"])
                if isinstance(upd.get("rawInput"), dict):
                    texts.add(json.dumps(upd["rawInput"]))
                for call in (upd, params.get("toolCall") or {}):
                    # each string of a call's input, and a command's title, which is the command
                    inputs |= _strings(call.get("rawInput"))
                    if call.get("kind") == "execute" and isinstance(call.get("title"), str):
                        inputs.add(call["title"])
            events = json.dumps([[e.type, e.fields] for e in script.peer.events])
            for text in texts:
                assert text not in events, text
            for text in inputs:
                assert json.dumps(text) not in events, text
            assert "hello\\n" not in events and "README.md" not in events


# ---- Taking over a process ----

def test_adopted_replay_opens_turn_silently_and_ends_on_the_prompt_answer():
    peer = Peer(AcpAdapter(7, "ask", profile=PROFILES["hermes"], agent_session_id=SESSION))
    peer.take(peer.adapter.adopt(identified=True))
    ask = request(0, "session/request_permission", {
        "sessionId": SESSION, "toolCall": {"toolCallId": "tc", "kind": "edit"},
        "options": [{"optionId": "y", "name": "Y", "kind": "allow_once"}]})
    out = peer.send(ask, replayed=True)
    assert out.first_index == 1 and peer.types() == ["agent.approval"]
    peer.take(peer.adapter.settle())
    (request_id,) = peer.adapter.held()
    peer.take(peer.adapter.decide(request_id, "allow", None, "d"))
    peer.send(result("mooring-old-3", {"stopReason": "end_turn"}), replayed=True)
    assert peer.types()[-1] == "agent.turn_ended"
    # an unhandled request in a replay is answered at settle
    peer.send(request(8, "fs/read_text_file", {}), replayed=True)
    assert peer.written[-1]["id"] == 0
    assert json.loads(peer.adapter.settle().lines[0])["id"] == 8


def test_a_replayed_initialize_answer_writes_its_follow_up_at_settle():
    peer = Peer(AcpAdapter(7, "ask", profile=PROFILES["hermes"], cwd=CWD))
    peer.take(peer.adapter.adopt(identified=False))
    peer.send({**_init(), "id": INITIALIZE_ID}, replayed=True)
    assert peer.written == []
    assert json.loads(peer.adapter.settle().lines[0])["method"] == "session/new"


def test_profiles_are_the_registry_s():
    from wm_agent.adapters import registry
    for agent in AGENTS:
        adapter = registry.kind(agent).adapter(1, "ask", effort=None, model=None,
                                               agent_session_id=None, models=(), start="new",
                                               source=None, cwd=CWD)
        assert isinstance(adapter, AcpAdapter)
        assert adapter.profile is acp_profiles.PROFILES[agent]
    assert path("hermes", "turn-shell").exists()


def test_history_answers_from_the_items_it_made():
    # the running session's history is what the adapter showed live, in its own stream
    script = started()
    script.run()
    peer = script.peer
    adapter = peer.adapter
    assert len(peer.items) > 3
    out = adapter.history("a1")
    assert out.lines == [] and out.acks == [{"t": "ack", "ack": "a1", "ok": True,
                                             "replay": True}]
    # each item once, whole, as the live updates leave it
    whole = {}
    for item in peer.items:
        if item["op"] == "delta":
            whole[item["id"]]["text"] += item["text"]
        else:
            whole.setdefault(item["id"], {}).update(item)
    assert out.replay == [{**item, "op": "completed"} for item in whole.values()]
    assert out.replay_turns == len(peer.items)
    assert out.replay_stream == adapter._token
    assert all(u["id"].startswith(f"{adapter._token}:") for u in out.replay)
    assert out.replay_facts == adapter._items.facts()
    touched = list(dict.fromkeys(u["id"] for u in peer.items[3:]))
    assert [u["id"] for u in adapter.history("a2", after=3).replay] == touched
    # a position past what it made is another stream's: everything
    assert adapter.history("a3", after=len(peer.items) + 5).replay == out.replay
    peer.take(adapter.exited())
    assert adapter.history("a4") is None



# ---- Review fixes ----

def _adopted(**kwargs) -> Peer:
    peer = Peer(AcpAdapter(7, "ask", profile=PROFILES["hermes"], agent_session_id=SESSION,
                           cwd=CWD, **kwargs))
    peer.take(peer.adapter.adopt(identified=True))
    return peer


def test_an_adoption_the_replay_identifies_takes_prompts():
    # the runtime adopts a prompted start, then the replay shows the session known
    peer = Peer(AcpAdapter(7, "ask", profile=PROFILES["hermes"], agent_session_id=SESSION,
                           cwd=CWD))
    peer.take(peer.adapter.adopt(identified=False, prompted=True))
    assert peer.adapter.in_turn
    peer.take(peer.adapter.adopt())
    assert not peer.adapter.in_turn
    out = peer.prompt("go")
    assert out.acks == [{"t": "ack", "ack": "a1", "ok": True}]
    assert peer.written[-1]["method"] == "session/prompt"


def test_a_turn_a_replay_shows_ends_on_the_replayed_answer():
    peer = _adopted()
    out = peer.send(update(SESSION, sessionUpdate="agent_message_chunk", messageId="m",
                           content={"type": "text", "text": "working"}), replayed=True)
    assert peer.adapter.in_turn and out.events == []
    peer.take(peer.adapter.settle())
    # another adapter's prompt answer, replayed
    out = peer.send(result("mooring-old-4", {"stopReason": "end_turn"}), replayed=True)
    assert [(e.type, e.fields["status"]) for e in out.events] == [
        ("agent.turn_ended", "completed")]
    assert out.first_index == 1 and not peer.adapter.in_turn


def test_a_turn_a_replay_shows_ends_on_a_live_answer_after_settle():
    peer = _adopted()
    peer.send(update(SESSION, sessionUpdate="tool_call", toolCallId="t", kind="read",
                     status="in_progress"), replayed=True)
    peer.take(peer.adapter.settle())
    assert peer.prompt("soon").acks[0]["queued"] is True
    peer.send(result("mooring-old-4", {"stopReason": "cancelled"}))
    assert peer.types() == ["agent.turn_ended", "agent.turn_started"]
    assert peer.of("agent.turn_ended")[0].fields["status"] == "interrupted"
    # the held prompt is the next turn, and its own answer ends it
    assert peer.written[-1]["params"]["prompt"][0]["text"] == "soon"
    peer.send(result(peer.written[-1]["id"], {"stopReason": "end_turn"}))
    assert peer.types()[-1] == "agent.turn_ended" and not peer.adapter.in_turn


def test_an_answer_of_another_adapter_with_no_turn_known_ends_one():
    # nothing of the turn was replayed: its end still reaches core
    peer = _adopted()
    peer.take(peer.adapter.settle())
    out = peer.send(result("mooring-old-4", {"stopReason": "end_turn"}))
    assert [e.type for e in out.events] == ["agent.turn_ended"] and out.first_index == 1


def test_another_adapter_s_answer_leaves_this_adapter_s_turn_alone():
    peer = _adopted()
    peer.take(peer.adapter.settle())
    peer.prompt("mine")
    peer.send(result("mooring-old-4", {"stopReason": "end_turn"}))
    assert peer.types() == ["agent.turn_started"] and peer.adapter.in_turn


def test_a_permission_request_keeps_its_id_and_index_across_a_takeover():
    first = started().peer
    first.prompt("x")
    live = first.send(request(5, "session/request_permission", ASK))
    second = _adopted()
    again = second.send(request(5, "session/request_permission", ASK), replayed=True)
    (one,), (two,) = first.of("agent.approval"), second.of("agent.approval")
    assert one.fields == two.fields
    assert live.first_index == again.first_index == 1
    # a request that opens the turn has `agent.turn_started` at index 0
    third = started().peer
    opened = third.send(request(5, "session/request_permission", ASK))
    assert opened.first_index == 0
    assert third.types()[-2:] == ["agent.turn_started", "agent.approval"]


@pytest.mark.parametrize("path", ["hello", "readopt"])
def test_a_replayed_request_the_owner_answered_is_not_held_again(path):
    """The answer the adapter wrote reaches the next adapter as the bridge's `hello` names it,
    or as the runtime names a write still pending when it makes the adapter again."""
    first = started().peer
    first.prompt("x")
    first.send(request(5, "session/request_permission", ASK))
    (request_id,) = first.adapter.held()
    (line,) = first.take(first.adapter.decide(request_id, "allow", None, "d")).lines
    if path == "hello":
        answered = [bridge.answer_id(json.loads(line))]
    else:
        answered = _answered_in([_Write(line, [], None)])
    second = _adopted()
    second.adapter.note_answered(answered)
    out = second.send(request(5, "session/request_permission", ASK), replayed=True)
    assert out.events == [] and out.lines == []
    # the tool call's item, which this adapter had not seen, and no request waiting on it
    assert [i["op"] for i in out.items] == ["started"]
    assert not any(i.get("request_id") for i in second.items)
    assert second.adapter.held() == []
    assert second.take(second.adapter.settle()).lines == []
    assert second.adapter.held() == []


def test_a_title_that_is_input_is_not_sent():
    peer = started().peer
    peer.prompt("x")
    peer.send(request(5, "session/request_permission", {
        **ASK, "toolCall": {"toolCallId": "t", "kind": "other", "title": "token=abc",
                            "rawInput": {"args": ["token=abc"]}}}))
    assert peer.of("agent.approval")[0].fields["tool_name"] == "other"


def test_a_prompted_adoption_that_identifies_fails_its_turn():
    peer = Peer(AcpAdapter(7, "ask", profile=PROFILES["hermes"], cwd=CWD))
    peer.take(peer.adapter.adopt(identified=False, prompted=True))
    peer.send({**_init(), "id": INITIALIZE_ID}, replayed=True)
    peer.take(peer.adapter.settle())
    peer.reply("session/new", answer_to("hermes", "turn-edit-approved", "session/new"))
    assert peer.types() == ["agent.identified", "agent.turn_started", "agent.turn_ended"]
    ended = peer.of("agent.turn_ended")[0].fields
    assert ended["status"] == "failed" and ended["error_class"] == "fatal"
    assert "session/prompt" not in peer.methods() and not peer.adapter.in_turn


def test_a_request_after_an_interrupt_is_cancelled_at_once():
    peer = started().peer
    peer.prompt("x")
    peer.take(peer.adapter.interrupt("i"))
    out = peer.send(request(9, "session/request_permission", ASK))
    assert [json.loads(line) for line in out.lines] == [
        {"jsonrpc": "2.0", "id": 9, "result": {"outcome": {"outcome": "cancelled"}}}]
    assert out.events == [] and peer.adapter.held() == []


def test_an_interrupt_before_the_first_prompt_drops_it():
    for answered in (False, True):
        peer = Peer(AcpAdapter(7, "auto_edit", profile=PROFILES["hermes"], cwd=CWD))
        peer.take(peer.adapter.begin("first"))
        peer.reply("initialize", _init())
        if answered:
            # the session is known; the mode's setting is still in flight
            peer.reply("session/new", answer_to("hermes", "turn-edit-approved", "session/new"))
            assert peer.methods()[-1] == "session/set_config_option"
        out = peer.take(peer.adapter.interrupt("i"))
        assert out.lines == [] and out.acks == [{"t": "ack", "ack": "i", "ok": True}]
        assert [(e.type, e.fields.get("status")) for e in out.events] == [
            ("agent.turn_started", None), ("agent.turn_ended", "interrupted")]
        if not answered:
            peer.reply("session/new", answer_to("hermes", "turn-edit-approved", "session/new"))
        peer.send(result(peer.written[-1]["id"], {}))
        assert "session/prompt" not in peer.methods() and "session/cancel" not in peer.methods()
        assert peer.types()[-1] == "agent.identified"


def test_a_prompt_before_the_mode_is_set_is_busy():
    peer = Peer(AcpAdapter(7, "auto_edit", profile=PROFILES["hermes"], cwd=CWD))
    peer.take(peer.adapter.begin())
    peer.reply("initialize", _init())
    peer.reply("session/new", answer_to("hermes", "turn-edit-approved", "session/new"))
    assert peer.adapter.initialized and not peer.adapter.identified
    assert peer.prompt("early").acks[0]["reason"] == "busy"
    peer.send(result(peer.written[-1]["id"], {}))
    assert peer.prompt("now").acks[0]["ok"] is True


def test_the_agent_s_echo_of_the_prompt_makes_no_second_user_item():
    peer = started().peer
    peer.prompt("hello")
    users = [i for i in peer.items if i.get("kind") == "user"]
    peer.send(update(SESSION, sessionUpdate="user_message_chunk",
                     content={"type": "text", "text": "hello"}))
    assert [i for i in peer.items if i.get("kind") == "user"] == users


def test_another_adapter_s_setting_answer_updates_the_values():
    # taken over while setup ran: the old adapter's `set_config_option` answer is replayed
    peer = _adopted()
    options = answer_to("hermes", "turn-edit-approved", "session/new")["result"]["configOptions"]
    changed = [{**o, "currentValue": "workspace_session"} if o.get("category") == "mode" else o
               for o in options]
    assert any(o.get("category") == "mode" for o in options)
    peer.send(result("mooring-old-2", {"configOptions": changed}), replayed=True)
    assert [(e.type, e.fields) for e in peer.of("agent.mode")] == [
        ("agent.mode", {"mode": "auto_edit"})]
