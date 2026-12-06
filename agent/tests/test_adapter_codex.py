"""The Codex adapter against the fixtures beside the pinned schema (tests/codex_peer.py)."""
import json

import pytest

from tests.codex_peer import Peer, Script, records, start_of
from tests.fakes_codex import FIXTURES
from wm_agent import bridge, chat_items
from wm_agent.adapters.codex import (
    CAPABILITIES,
    CODEX_MODE,
    INITIALIZE_ID,
    THREAD_ID,
    CodexAdapter,
)
from wm_agent.runtime import _answered_in, _Write

TURNS = sorted(p.stem for p in FIXTURES.glob("turn-*.jsonl"))


def _out(name: str, method: str, nth: int = 0) -> dict:
    """The `nth` line of `method` Codex sends in a fixture."""
    return [b for d, b in records(name) if d == "out" and b.get("method") == method][nth]


def _answer_to(name: str, method: str) -> dict:
    """The answer Codex gives the fixture's request of `method`."""
    found = records(name)
    ids = [b["id"] for d, b in found if d == "in" and b.get("method") == method]
    return next(b for d, b in found if d == "out" and "method" not in b and b["id"] == ids[0])


def _plan_turn(name: str) -> bool:
    """Whether the fixture's first turn ran in Codex's plan collaboration mode."""
    start = next(b for d, b in records(name) if d == "in" and b.get("method") == "turn/start")
    return (start["params"].get("collaborationMode") or {}).get("mode") == "plan"


def _started(name: str) -> Script:
    """The fixture played up to its thread: the adapter knows it and takes prompts, in Tether's
    plan mode when the fixture's turn ran in Codex's."""
    script = Script.begin(name)
    script.run(until=lambda d, b: d == "in" and b.get("method") == "turn/start")
    assert script.peer.adapter.initialized
    if _plan_turn(name):
        script.peer.take(script.peer.adapter.set_mode("plan", "plan"))
    return script


def _rate_limits_read(peer: Peer) -> None:
    """The recorded `account/rateLimits/read` answer, to the adapter's own request."""
    request = next(w for w in peer.written if w.get("method") == "account/rateLimits/read")
    peer.send({**_answer_to("rate-limits-read", "account/rateLimits/read"),
               "id": request["id"]})


# ---- The thread ----

def test_begin_starts_thread_with_session_model_and_mode():
    script = Script.begin("turn-command-approvals")
    peer = script.peer
    assert peer.methods() == ["initialize"]
    assert peer.written[0]["params"]["capabilities"] == {"experimentalApi": True}
    assert peer.written[0]["params"]["clientInfo"]["name"] == "tether"
    script.run(until=lambda d, b: d == "in" and b.get("method") == "turn/start")
    assert peer.methods() == ["initialize", "initialized", "account/rateLimits/read",
                              "thread/start"]
    params = peer.written[3]["params"]
    args = start_of("turn-command-approvals")
    assert (params["approvalPolicy"], params["sandbox"]) == CODEX_MODE[args["mode"]]
    assert params["model"] == args["model"] and params["cwd"] == args["cwd"]


@pytest.mark.parametrize("start", ["resume", "fork"])
def test_fork_sends_model_explicitly(start):
    peer = Peer(CodexAdapter(7, "ask", model="gpt-5.5-codex", start=start, source="thread-0"))
    peer.take(peer.adapter.begin())
    peer.send({"id": INITIALIZE_ID, "result": _answer_to("thread-read", "initialize")["result"]})
    (thread,) = [w for w in peer.written if w.get("method", "").startswith("thread/")]
    assert thread["method"] == f"thread/{start}" and thread["id"] == THREAD_ID
    assert thread["params"]["threadId"] == "thread-0"
    assert thread["params"]["model"] == "gpt-5.5-codex"


def test_a_resume_needs_its_source():
    with pytest.raises(ValueError):
        CodexAdapter(7, "ask", start="resume")
    with pytest.raises(ValueError):
        CodexAdapter(7, "auto")


def test_identified_carries_thread_id_and_capabilities():
    script = _started("turn-command-approvals")
    peer = script.peer
    (identified,) = peer.of("agent.identified")
    thread = _answer_to("turn-command-approvals", "thread/start")["result"]
    assert identified.fields == {
        "agent": "codex", "agent_session_id": thread["thread"]["id"], "model": thread["model"],
        "effort": thread["reasoningEffort"], "mode": "ask", "capabilities": CAPABILITIES,
        "agent_version": thread["thread"]["cliVersion"]}
    assert identified.agent_session_id == thread["thread"]["id"]
    assert peer.adapter.agent_session_id == thread["thread"]["id"]
    assert CAPABILITIES["chosen_session_id"] is False and CAPABILITIES["continue_on_mac"]


def test_begin_with_a_prompt_starts_its_turn_once_the_thread_is_known():
    args = start_of("turn-command-approvals")
    peer = Peer(CodexAdapter(7, args.pop("mode"), **args))
    peer.take(peer.adapter.begin("first"))
    assert peer.adapter.in_turn and peer.events == []
    assert peer.prompt("too soon").acks[0]["reason"] == "busy"
    script = Script(peer, "turn-command-approvals")
    script.run(until=lambda d, b: d == "in" and b.get("method") == "turn/start")
    assert peer.types() == ["agent.identified", "agent.turn_started"]
    assert peer.written[-1]["method"] == "turn/start"
    assert peer.written[-1]["params"]["input"] == [{"type": "text", "text": "first"}]


# ---- Prompts ----

def test_prompt_between_turns_starts_a_turn():
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run(until=lambda d, b: d == "out" and "method" not in b)  # the turn/start answer
    (start,) = [w for w in peer.written if w.get("method") == "turn/start"]
    assert start["params"]["model"] == peer.adapter.model
    # the thread runs the session's mode already: no override that would drop config.toml's
    # network access and writable roots
    assert "approvalPolicy" not in start["params"] and "sandboxPolicy" not in start["params"]
    assert peer.types()[-1] == "agent.turn_started"
    assert peer.acks[-1] == {"t": "ack", "ack": "a1", "ok": True}
    script.run()
    assert peer.types().count("agent.turn_started") == 1
    (ended,) = peer.of("agent.turn_ended")
    assert ended.fields == {"turn_id": 1, "status": "completed", "error_class": None,
                            "resets_at": None}


def test_prompt_during_turn_steers():
    script = _started("turn-steer")
    peer = script.peer
    script.run_to("turn/completed")
    steers = [w for w in peer.written if w.get("method") == "turn/steer"]
    assert len(steers) == 1
    turn_id = _out("turn-steer", "turn/started")["params"]["turn"]["id"]
    assert steers[0]["params"]["expectedTurnId"] == turn_id
    assert set(steers[0]["params"]) == {"threadId", "input", "expectedTurnId"}
    assert peer.acks[-1] == {"t": "ack", "ack": "a2", "ok": True, "steered": True}
    assert peer.types().count("agent.turn_started") == 1


def test_steer_after_turn_end_starts_a_turn():
    script = _started("turn-steer")
    peer = script.peer
    script.run_to("turn/completed")
    late = [b for d, b in script.records if d == "in" and b.get("method") == "turn/steer"][-1]
    text = late["params"]["input"][0]["text"]
    peer.prompt(text)  # sent before the turn's end reached the adapter
    assert peer.written[-1]["method"] == "turn/steer"
    script.run()
    assert peer.written[-1]["method"] == "turn/start"
    assert peer.written[-1]["params"]["input"] == [{"type": "text", "text": text}]
    assert peer.acks[-1] == {"t": "ack", "ack": "a3", "ok": True, "steered": False}
    assert peer.types().count("agent.turn_started") == 2
    assert peer.types().count("agent.turn_ended") == 1
    assert peer.types()[-2:] == ["agent.turn_ended", "agent.turn_started"]


def test_prompt_before_codex_names_the_turn_is_busy():
    script = _started("turn-steer")
    peer = script.peer
    script.run(until=lambda d, b: d == "out" and "method" not in b)
    assert peer.prompt("again").acks[-1]["reason"] == "busy"


# ---- Approvals ----

def _held(script: Script) -> str:
    (request_id,) = script.peer.adapter.held()
    return request_id


def test_command_approval_round_trip():
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run()  # the fixture's own decisions: accept, then decline
    approvals = peer.of("agent.approval")
    assert [a.fields["kind"] for a in approvals] == ["command", "command"]
    assert approvals[0].fields["tool_name"] == "commandExecution"
    assert approvals[0].fields["options"] == ["allow", "allow_always", "deny"]
    assert [r.fields["decision"] for r in peer.of("agent.resolved")] == ["allow", "deny"]
    assert peer.adapter.held() == []

    # the recorded request lists `accept`, an exec-policy amendment and `cancel`; the
    # amendment, which Codex keeps past the session, is never sent
    listed = _out("turn-command-approvals",
                  "item/commandExecution/requestApproval")["params"]["availableDecisions"]
    assert "acceptWithExecpolicyAmendment" in listed[1]
    for decision, wire in [("allow", "accept"), ("allow_always", "acceptForSession"),
                           ("deny", "decline")]:
        script = _started("turn-command-approvals")
        script.run_to("item/commandExecution/requestApproval")
        script.position += 1
        request = script.records[script.position - 1][1]
        script.peer.send(request)
        out = script.peer.take(script.peer.adapter.decide(_held(script), decision, None, "d"))
        assert [json.loads(line) for line in out.lines] == [
            {"id": request["id"], "result": {"decision": wire}}]
        assert out.acks == [{"t": "ack", "ack": "d", "ok": True}]


def test_file_change_approval_is_edit():
    script = _started("turn-file-change")
    peer = script.peer
    script.run()
    (approval,) = peer.of("agent.approval")
    assert approval.fields["kind"] == "edit" and approval.fields["tool_name"] == "fileChange"
    item_id = _out("turn-file-change", "item/fileChange/requestApproval")["params"]["itemId"]
    marks = [u for u in peer.items if u["id"] == item_id and "request_id" in u]
    assert [m["request_id"] for m in marks][:1] == [approval.fields["request_id"]]
    assert marks[-1]["request_id"] is None


def _listed(decisions: list | None) -> tuple[Script, dict]:
    """The recorded command request with `availableDecisions` set to `decisions` (left out
    when None), sent to an adapter that knows its thread and turn."""
    script = _started("turn-command-approvals")
    script.run_to("item/commandExecution/requestApproval")
    request = script.next_record()[1]
    params = {k: v for k, v in request["params"].items() if k != "availableDecisions"}
    if decisions is not None:
        params["availableDecisions"] = decisions
    request = {**request, "params": params}
    script.peer.send(request)
    return script, request


def _options(script: Script) -> list[str]:
    return script.peer.of("agent.approval")[-1].fields["options"]


def test_options_follow_available_decisions():
    """`accept` offers `allow` and `allow_always`, `acceptForSession` `allow_always`; an
    exec-policy amendment offers nothing; `deny` is always offered, since Codex takes
    `decline` unlisted."""
    amendment = {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": ["rm", "x"]}}
    for listed, options in [
        (["accept", "cancel"], ["allow", "allow_always", "deny"]),
        (["cancel"], ["deny"]),
        (["accept", "acceptForSession", "decline"], ["allow", "allow_always", "deny"]),
        ([amendment, "cancel"], ["deny"]),
        (["accept", amendment, "cancel"], ["allow", "allow_always", "deny"]),
        (["acceptForSession", "cancel"], ["allow_always", "deny"]),
        ([], ["deny"]),
        (None, ["allow", "allow_always", "deny"]),
    ]:
        script, _ = _listed(listed)
        assert _options(script) == options, listed


def test_allow_always_sends_the_listed_decision():
    amendment = {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": ["rm", "x"]}}
    for listed, wire in [([amendment, "acceptForSession"], "acceptForSession"),
                         (["acceptForSession", amendment], "acceptForSession"),
                         (["accept", amendment], "acceptForSession"),
                         (None, "acceptForSession")]:
        script, request = _listed(listed)
        out = script.peer.take(script.peer.adapter.decide(_held(script), "allow_always", None,
                                                          "d"))
        assert [json.loads(line) for line in out.lines] == [
            {"id": request["id"], "result": {"decision": wire}}]


def test_decision_not_offered_is_refused():
    script, request = _listed(["cancel"])
    request_id = _held(script)
    out = script.peer.adapter.decide(request_id, "allow_always", None, "d1")
    assert out.acks == [{"t": "ack", "ack": "d1", "ok": False, "reason": "bad_decision"}]
    assert out.lines == [] and out.events == []
    assert script.peer.adapter.held() == [request_id]
    out = script.peer.take(script.peer.adapter.decide(request_id, "deny", None, "d2"))
    assert [json.loads(line) for line in out.lines] == [
        {"id": request["id"], "result": {"decision": "decline"}}]
    assert out.acks == [{"t": "ack", "ack": "d2", "ok": True}]


def test_allow_always_offered_without_a_list():
    """A file change request carries no list of decisions and takes `acceptForSession`, so
    all three are offered; the recorded command request lists `accept`, so it offers
    `allow_always` too. A question takes none."""
    for name in ("turn-command-approvals", "turn-file-change"):
        script = _started(name)
        script.run()
        assert all(a.fields["options"] == ["allow", "allow_always", "deny"]
                   for a in script.peer.of("agent.approval"))
    script = _started("turn-question")
    script.run_to("item/tool/requestUserInput")
    script.peer.send(script.next_record()[1])
    out = script.peer.adapter.decide(_held(script), "allow_always", None, "d")
    assert out.acks[0]["reason"] == "bad_decision" and out.lines == []


def test_second_approval_for_one_item_has_new_id():
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run_to("item/commandExecution/requestApproval")
    request = script.next_record()[1]
    peer.send(request)
    first = _held(script)
    peer.take(peer.adapter.decide(first, "allow", None, "d1"))
    peer.send({**request, "id": 99})
    second = _held(script)
    turn, item = request["params"]["turnId"], request["params"]["itemId"]
    assert first == f"{turn}/{item}/1" and second == f"{turn}/{item}/2"


def test_request_ids_unique_across_resume():
    seen = []
    old = _started("turn-command-approvals")
    old.run_to("item/commandExecution/requestApproval")
    old.peer.send(old.next_record()[1])
    seen.append(_held(old))
    thread_id = old.peer.adapter.agent_session_id
    # a new process on the same thread numbers its server requests from 0 again
    new = Script.begin("turn-command-approvals", start="resume", source=thread_id)
    new.run(until=lambda d, b: d == "in" and b.get("method") == "turn/start")
    request = old.next_record()[1]
    turn = "00000000-0000-4000-8000-0000000000ff"
    new.peer.send({"method": "turn/started", "params": {
        "threadId": thread_id, "turn": {"id": turn, "items": [], "status": "inProgress"}}})
    new.peer.send({**request, "params": {**request["params"], "turnId": turn}})
    seen.append(_held(new))
    assert len(set(seen)) == 2
    assert new.peer.adapter.decide(seen[0], "allow", None, "d").acks[0]["reason"] == "stale"


def test_stale_decide_acked_stale():
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run_to("item/commandExecution/requestApproval")
    peer.send(script.next_record()[1])
    request_id = _held(script)
    peer.take(peer.adapter.decide(request_id, "allow", None, "d1"))
    out = peer.adapter.decide(request_id, "allow", None, "d2")
    assert out.acks == [{"t": "ack", "ack": "d2", "ok": False, "reason": "stale"}]
    assert out.lines == []
    assert peer.adapter.decide("nope", "deny", None, "d3").acks[0]["reason"] == "stale"


# ---- Questions and other requests ----

def test_question_round_trip():
    script = _started("turn-question")
    peer = script.peer
    script.run()
    (question,) = peer.of("agent.question")
    recorded = _out("turn-question", "item/tool/requestUserInput")["params"]["questions"]
    assert question.fields["questions"] == [
        {"question": q["question"], "header": q["header"],
         "options": [o["label"] for o in q["options"]], "multi": False} for q in recorded]
    assert peer.of("agent.resolved")[0].fields["decision"] == "answered"
    # Codex asks only in its plan collaboration mode: the turn ran in it
    (start,) = [w for w in peer.written if w.get("method") == "turn/start"]
    assert start["params"]["collaborationMode"]["mode"] == "plan"


def test_question_answer_must_name_its_questions():
    script = _started("turn-question")
    script.run_to("item/tool/requestUserInput")
    script.peer.send(script.next_record()[1])
    adapter = script.peer.adapter
    assert adapter.decide(_held(script), None, {"Unasked?": "x"}, "d").acks[0]["reason"] \
        == "bad_decision"
    assert adapter.decide(_held(script), "allow", None, "d").acks[0]["reason"] == "bad_decision"


def _in_turn() -> Script:
    script = _started("turn-command-approvals")
    script.run_to("item/started")
    return script


@pytest.mark.parametrize(("method", "result"), [
    ("item/permissions/requestApproval", {"permissions": {}, "scope": "turn"}),
    ("mcpServer/elicitation/request", {"action": "decline"}),
])
def test_permissions_and_elicitation_declined_with_notice(method, result):
    script = _in_turn()
    peer = script.peer
    turn = _out("turn-command-approvals", "turn/started")["params"]["turn"]["id"]
    out = peer.send({"id": 5, "method": method, "params": {
        "threadId": peer.adapter.agent_session_id, "turnId": turn, "itemId": "x",
        "cwd": "/home/user/proj", "startedAtMs": 1, "permissions": {}}})
    assert [json.loads(line) for line in out.lines] == [{"id": 5, "result": result}]
    assert out.events == [] and peer.adapter.held() == []
    (notice,) = out.items
    assert notice["kind"] == "notice" and "declined" in notice["text"]


@pytest.mark.parametrize("method", ["item/tool/call", "account/chatgptAuthTokens/refresh"])
def test_unhandled_server_request_gets_error(method):
    script = _in_turn()
    out = script.peer.send({"id": 6, "method": method, "params": {}})
    (line,) = out.lines
    assert json.loads(line)["id"] == 6 and json.loads(line)["error"]["code"] == -32601
    assert out.events == []


def test_turn_end_closes_open_requests():
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run_to("item/commandExecution/requestApproval")
    request = script.next_record()[1]
    peer.send(request)
    first = _held(script)
    # Codex resolved it itself (the turn was interrupted, say)
    peer.send({"method": "serverRequest/resolved", "params": {
        "threadId": request["params"]["threadId"], "requestId": request["id"]}})
    assert peer.of("agent.resolved")[-1].fields == {"request_id": first,
                                                     "decision": "cancelled"}
    peer.send({**request, "id": 50})
    second = _held(script)
    peer.send(_out("turn-command-approvals", "turn/completed"))
    assert peer.of("agent.resolved")[-1].fields == {"request_id": second,
                                                     "decision": "cancelled"}
    assert peer.types()[-1] == "agent.turn_ended" and peer.adapter.held() == []
    item = request["params"]["itemId"]
    assert [u for u in peer.items if u["id"] == item and "request_id" in u][-1][
        "request_id"] is None


# ---- Interrupt and failures ----

def test_interrupt_ends_turn_interrupted():
    script = _started("turn-interrupt")
    peer = script.peer
    script.run()
    (interrupt,) = [w for w in peer.written if w.get("method") == "turn/interrupt"]
    assert interrupt["params"]["turnId"] == _out("turn-interrupt", "turn/started")["params"][
        "turn"]["id"]
    assert peer.of("agent.turn_ended")[0].fields["status"] == "interrupted"
    assert peer.take(peer.adapter.interrupt("i")).acks == [{"t": "ack", "ack": "i", "ok": True}]


def test_interrupt_before_codex_names_the_turn_waits_for_it():
    script = _started("turn-interrupt")
    peer = script.peer
    script.run(until=lambda d, b: d == "out" and "method" not in b)
    peer.take(peer.adapter.interrupt("i"))
    assert "turn/interrupt" not in peer.methods()
    script.run_to("turn/started")
    assert peer.methods()[-1] == "turn/interrupt"


def _failed(info: object, message: str | None = None, *, limited: bool = False) -> Peer:
    script = _started("turn-failed-model")
    peer = script.peer
    if limited:
        _rate_limits_read(peer)
    script.run_to("error")
    completed = _out("turn-failed-model", "turn/completed")
    error = {**completed["params"]["turn"]["error"], "codexErrorInfo": info}
    if message is not None:
        error["message"] = message
    peer.send({**completed, "params": {**completed["params"], "turn": {
        **completed["params"]["turn"], "error": error}}})
    return peer


def test_unsupported_model_turn_is_fatal():
    script = _started("turn-failed-model")
    script.run()
    (ended,) = script.peer.of("agent.turn_ended")
    assert ended.fields["status"] == "failed" and ended.fields["error_class"] == "fatal"


def test_failed_turn_classes():
    peer = _failed("usageLimitExceeded", limited=True)
    ended = peer.of("agent.turn_ended")[0].fields
    snapshot = _answer_to("rate-limits-read", "account/rateLimits/read")["result"]["rateLimits"]
    reached = [w["resetsAt"] for w in (snapshot["primary"], snapshot["secondary"])
               if w["usedPercent"] >= 100]
    assert ended["error_class"] == "limit" and ended["resets_at"] == max(reached)

    assert _failed("unauthorized").of("agent.turn_ended")[0].fields["error_class"] == "auth"
    assert _failed({"httpConnectionFailed": {"httpStatusCode": 401}}).of(
        "agent.turn_ended")[0].fields["error_class"] == "auth"
    assert _failed("serverOverloaded").of("agent.turn_ended")[0].fields["error_class"] \
        == "transient"
    assert _failed("other", "You've hit your usage limit").of(
        "agent.turn_ended")[0].fields["error_class"] == "limit"


# ---- Usage ----

def test_usage_windows_from_read_and_updated():
    script = _started("turn-command-approvals")
    peer = script.peer
    _rate_limits_read(peer)
    snapshot = _answer_to("rate-limits-read", "account/rateLimits/read")["result"]["rateLimits"]
    (usage,) = peer.of("agent.usage")
    assert usage.fields == {"windows": [
        {"kind": "five_hour", "used_percent": snapshot["primary"]["usedPercent"],
         "resets_at": snapshot["primary"]["resetsAt"]},
        {"kind": "seven_day", "used_percent": snapshot["secondary"]["usedPercent"],
         "resets_at": snapshot["secondary"]["resetsAt"]}]}
    script.run()
    updated = _out("turn-command-approvals", "account/rateLimits/updated")["params"]["rateLimits"]
    assert peer.of("agent.usage")[-1].fields["windows"][0]["used_percent"] == \
        updated["primary"]["usedPercent"]


def test_usage_unchanged_not_sent_again():
    script = _started("turn-command-approvals")
    peer = script.peer
    update = _out("turn-command-approvals", "account/rateLimits/updated")
    peer.send(update)
    peer.send(update)
    assert len(peer.of("agent.usage")) == 1
    over = json.loads(json.dumps(update))
    over["params"]["rateLimits"]["primary"]["usedPercent"] = 130
    peer.send(over)
    assert peer.of("agent.usage")[-1].fields["windows"][0]["used_percent"] == 100


# ---- Mode, model, effort ----

def test_mode_and_model_carried_by_next_turn():
    script = _started("turn-command-approvals")
    peer = script.peer
    out = peer.take(peer.adapter.set_mode("full", "m"))
    assert out.acks == [{"t": "ack", "ack": "m", "ok": True, "next_turn": False}]
    assert [(e.type, e.fields) for e in out.events] == [("agent.mode", {"mode": "full"})]
    assert out.lines == []
    out = peer.take(peer.adapter.set_model("gpt-5.5", "n"))
    assert out.acks[0]["next_turn"] is False
    assert out.events[0].fields == {"model": "gpt-5.5", "effort": peer.adapter.effort}
    script.run(until=lambda d, b: d == "out" and b.get("method") == "item/started")
    (start,) = [w for w in peer.written if w.get("method") == "turn/start"]
    assert start["params"]["approvalPolicy"] == "never"
    assert start["params"]["sandboxPolicy"] == {"type": "dangerFullAccess"}
    assert start["params"]["model"] == "gpt-5.5"
    # during a turn: acked for the next one, nothing written
    out = peer.take(peer.adapter.set_mode("allowed_only", "m2"))
    assert out.acks[0]["next_turn"] is True and out.lines == []
    assert peer.take(peer.adapter.set_mode("allowed_only", "m3")).events == []
    assert peer.adapter.set_mode("auto", "m4").acks[0]["reason"] == "bad_mode"
    assert peer.adapter.set_model("bad model!", "n2").acks[0]["reason"] == "unknown_model"


def test_effort_is_live():
    script = _started("turn-command-approvals")
    peer = script.peer
    model = peer.adapter.model
    effort = "low" if peer.adapter.effort != "low" else "high"
    out = peer.take(peer.adapter.set_model(model, "e", effort=effort))
    assert out.events[0].fields == {"model": model, "effort": effort}
    script.run(until=lambda d, b: d == "out" and b.get("method") == "item/started")
    (start,) = [w for w in peer.written if w.get("method") == "turn/start"]
    assert start["params"]["effort"] == effort
    assert start["params"]["collaborationMode"]["settings"]["reasoning_effort"] == effort
    assert CAPABILITIES["live_effort"] is True


# ---- Shutdown, adoption, history ----

def test_shutdown_closes_input_only():
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run_to("item/commandExecution/requestApproval")
    written = len(peer.written)
    assert peer.adapter.shutdown().lines == []
    peer.send(script.next_record()[1])
    assert len(peer.written) == written
    assert peer.prompt("x").acks[-1]["reason"] == "stale"
    assert peer.adapter.interrupt("i").acks[0]["reason"] == "stale"


def test_exited_answers_waiting_acks_stale():
    script = _started("turn-steer")
    peer = script.peer
    script.run(until=lambda d, b: d == "in" and b.get("method") == "turn/steer")
    peer.prompt("more")
    out = peer.take(peer.adapter.exited())
    assert out.acks == [{"t": "ack", "ack": "a2", "ok": False, "reason": "stale"}]


def test_adopted_adapter_takes_prompts_and_replayed_turn_opens_silently():
    thread = _answer_to("turn-command-approvals", "thread/start")["result"]["thread"]["id"]
    peer = Peer(CodexAdapter(7, "ask", model="gpt-5.5-codex", agent_session_id=thread))
    assert peer.take(peer.adapter.adopt()).lines == []
    assert peer.adapter.initialized and peer.adapter.identified
    started = peer.send(_out("turn-command-approvals", "turn/started"), replayed=True)
    assert started.events == [] and started.first_index == 1 and peer.adapter.in_turn
    request = _out("turn-command-approvals", "item/commandExecution/requestApproval")
    peer.send(request, replayed=True)
    assert len(peer.adapter.held()) == 1
    # a declined request the replay shows resolved is not answered at `settle`
    peer.send({"id": 8, "method": "item/tool/call", "params": {}}, replayed=True)
    peer.send({"method": "serverRequest/resolved", "params": {"threadId": thread,
                                                              "requestId": 8}}, replayed=True)
    peer.send({"id": 9, "method": "item/tool/call", "params": {}}, replayed=True)
    lines = [json.loads(line) for line in peer.adapter.settle().lines]
    assert [b["id"] for b in lines] == [9]
    assert peer.prompt("more").lines[0].startswith('{"id":"tether-')


def test_history_reads_the_thread_as_a_replay():
    script = _started("turn-command-approvals")
    peer = script.peer
    out = peer.take(peer.adapter.history("h"))
    (read,) = [json.loads(line) for line in out.lines]
    assert read["method"] == "thread/read"
    assert read["params"] == {"threadId": peer.adapter.agent_session_id, "includeTurns": True}
    answer = _answer_to("thread-read", "thread/read")
    out = peer.send({**answer, "id": read["id"]})
    assert out.acks == [{"t": "ack", "ack": "h", "ok": True, "replay": True}]
    # history is its own channel: never live items, never the live facts
    assert out.items == [] and out.facts is None and out.events == []
    assert out.replay and all(chat_items.check(u) is None for u in out.replay)
    assert out.replay_facts["model"] == peer.adapter.model
    assert Peer(CodexAdapter(7, "ask")).adapter.history("h") is None


def test_history_after_turns_leaves_earlier_turns_out():
    """A read for a viewer's `since` sends the items of later turns only, and says how many
    turns had ended: the viewer's next `since`."""
    script = _started("turn-command-approvals")
    peer = script.peer
    whole = peer.take(peer.adapter.history("h1"))
    later = peer.take(peer.adapter.history("h2", 1))
    answer = _answer_to("thread-read", "thread/read")
    (first,), (second,) = ([json.loads(line) for line in out.lines] for out in (whole, later))
    all_items = peer.send({**answer, "id": first["id"]})
    after_one = peer.send({**answer, "id": second["id"]})
    turns = answer["result"]["thread"]["turns"]
    assert all_items.replay_turns == after_one.replay_turns == len(turns) > 1
    first = [u for u in all_items.replay if u["turn"] == all_items.replay[0]["id"]]
    assert [u["id"] for u in after_one.replay] == [u["id"] for u in all_items.replay][len(first):]
    assert after_one.replay[0]["turn"] == after_one.replay[0]["id"]


def test_a_tool_the_read_shows_running_ends_with_its_turn():
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run_to("item/started")
    running = _out("turn-command-approvals", "turn/started")["params"]["turn"]["id"]
    (read,) = [json.loads(line) for line in peer.take(peer.adapter.history("h")).lines]
    answer = _answer_to("thread-read", "thread/read")
    thread = json.loads(json.dumps(answer["result"]["thread"]))
    turn = thread["turns"][-1]
    turn["id"], turn["status"] = running, "inProgress"
    turn["items"].append({"type": "commandExecution", "id": "cmd-open", "command": "sleep 60",
                          "cwd": "/home/user/proj", "status": "inProgress"})
    out = peer.send({**answer, "id": read["id"], "result": {**answer["result"],
                                                            "thread": thread}})
    started = next(u for u in out.replay if u["id"] == "cmd-open")
    assert started["op"] == "started" and started["status"] == "running"
    out = peer.send({"method": "turn/completed", "params": {
        "threadId": peer.adapter.agent_session_id, "turn": {
            "id": turn["id"], "items": [], "status": "interrupted", "error": None}}})
    assert {"op": "completed", "id": "cmd-open", "status": "cancelled"} in out.items


# ---- Takeover ----

def test_adoption_keeps_ids_after_an_answered_request_of_the_item():
    """Two approvals on one item, the first answered, then a takeover: the replay holds the
    whole running turn, and the open request keeps the id core knows."""
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run_to("item/commandExecution/requestApproval")
    first = script.next_record()[1]
    peer.send(first)
    peer.take(peer.adapter.decide(_held(script), "allow", None, "d1"))
    second = {**first, "id": 77}
    peer.send(second)
    turn, item = first["params"]["turnId"], first["params"]["itemId"]
    assert peer.adapter.held() == [f"{turn}/{item}/2"]

    new = Peer(CodexAdapter(7, "ask", model=peer.adapter.model,
                            agent_session_id=peer.adapter.agent_session_id))
    new.take(new.adapter.adopt())
    new.adapter.note_answered([json.dumps(first["id"])])
    new.send(_out("turn-command-approvals", "turn/started"), replayed=True)
    assert new.send(first, replayed=True).events == []
    new.send(second, replayed=True)
    assert new.adapter.held() == [f"{turn}/{item}/2"]
    assert new.take(new.adapter.settle()).lines == []
    out = new.take(new.adapter.decide(f"{turn}/{item}/2", "deny", None, "d2"))
    assert [json.loads(line) for line in out.lines] == [
        {"id": 77, "result": {"decision": "decline"}}]


@pytest.mark.parametrize("path", ["hello", "readopt"])
def test_a_replayed_request_the_owner_answered_is_not_held_again(path):
    """The answer the adapter wrote reaches the next adapter as the bridge's `hello` names it,
    or as the runtime names a write still pending when it makes the adapter again."""
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run_to("item/commandExecution/requestApproval")
    asked = script.next_record()[1]
    peer.send(asked)
    (line,) = peer.take(peer.adapter.decide(_held(script), "allow", None, "d1")).lines
    if path == "hello":
        answered = [bridge.answer_id(json.loads(line))]
    else:
        answered = _answered_in([_Write(line, [], None)])

    new = Peer(CodexAdapter(7, "ask", model=peer.adapter.model,
                            agent_session_id=peer.adapter.agent_session_id))
    new.take(new.adapter.adopt())
    new.adapter.note_answered(answered)
    new.send(_out("turn-command-approvals", "turn/started"), replayed=True)
    out = new.send(asked, replayed=True)
    assert out.events == [] and out.items == [] and out.lines == []
    assert new.adapter.held() == []
    assert new.take(new.adapter.settle()).lines == []


def _adopted_before_the_thread() -> Peer:
    """An adapter that takes over a process whose thread answer no adapter has seen."""
    args = start_of("turn-steer")
    peer = Peer(CodexAdapter(7, args.pop("mode"), **args))
    peer.take(peer.adapter.adopt(identified=False))
    return peer


def _initialize_answer() -> dict:
    return {**_answer_to("turn-steer", "initialize"), "id": INITIALIZE_ID}


def test_replayed_initialize_answer_writes_nothing_before_settle():
    peer = _adopted_before_the_thread()
    assert peer.send(_initialize_answer(), replayed=True).lines == []
    # the replay showed no thread: the requests may never have reached Codex
    peer.take(peer.adapter.settle())
    assert peer.methods() == ["initialized", "account/rateLimits/read", "thread/start"]


@pytest.mark.parametrize("shown", ["thread/started", "answer"])
def test_replay_that_shows_the_thread_owes_nothing(shown):
    peer = _adopted_before_the_thread()
    peer.send(_initialize_answer(), replayed=True)
    if shown == "thread/started":
        peer.send(_out("turn-steer", "thread/started"), replayed=True)
    else:
        peer.send({**_answer_to("turn-steer", "thread/start"), "id": THREAD_ID}, replayed=True)
    assert peer.take(peer.adapter.settle()).lines == []
    assert peer.written == []


def test_thread_answer_once_identified_is_ignored():
    script = _started("turn-steer")
    peer = script.peer
    thread = peer.adapter.agent_session_id
    other = json.loads(json.dumps(_answer_to("turn-steer", "thread/start")))
    other["result"]["thread"]["id"] = "00000000-0000-4000-8000-0000000000ee"
    out = peer.send({**other, "id": THREAD_ID})
    assert out.events == [] and out.lines == []
    assert peer.adapter.agent_session_id == thread
    assert len(peer.of("agent.identified")) == 1


def test_notice_id_is_the_same_after_a_takeover():
    script = _in_turn()
    turn = _out("turn-command-approvals", "turn/started")["params"]["turn"]["id"]
    request = {"id": 5, "method": "mcpServer/elicitation/request", "params": {
        "threadId": script.peer.adapter.agent_session_id, "turnId": turn}}
    (live,) = script.peer.send(request).items
    new = Peer(CodexAdapter(7, "ask", agent_session_id=script.peer.adapter.agent_session_id))
    new.take(new.adapter.adopt())
    new.send(_out("turn-command-approvals", "turn/started"), replayed=True)
    (again,) = new.send(request, replayed=True).items
    assert again["id"] == live["id"] == f"notice:{turn}:5"


# ---- Review fixes: steering, mode, usage, questions, tools ----

def _steer_refusal(steer: dict) -> dict:
    return {"id": steer["id"], "error": {"code": -32600, "message": "no active turn to steer"}}


def test_steer_refused_before_the_turn_ends_is_the_next_turn():
    script = _started("turn-steer")
    peer = script.peer
    script.run_to("turn/completed")
    peer.prompt("one more")
    out = peer.send(_steer_refusal(peer.written[-1]))
    assert out.acks == [] and out.lines == []
    peer.prompt("and another")
    out = peer.send(_steer_refusal(peer.written[-1]))
    assert out.acks == [{"t": "ack", "ack": "a4", "ok": False, "reason": "busy"}]
    out = peer.send(_out("turn-steer", "turn/completed"))
    assert peer.written[-1]["method"] == "turn/start"
    assert peer.written[-1]["params"]["input"] == [{"type": "text", "text": "one more"}]
    assert out.acks == [{"t": "ack", "ack": "a3", "ok": True, "steered": False}]
    assert [e.type for e in out.events] == ["agent.turn_ended", "agent.turn_started"]


def test_held_steer_goes_stale_when_codex_exits():
    script = _started("turn-steer")
    peer = script.peer
    script.run_to("turn/completed")
    peer.prompt("one more")
    peer.send(_steer_refusal(peer.written[-1]))
    assert peer.take(peer.adapter.exited()).acks == [
        {"t": "ack", "ack": "a3", "ok": False, "reason": "stale"}]


def _turn(peer: Peer, text: str) -> dict:
    """A prompt's `turn/start` params; Codex opens and ends its turn."""
    peer.prompt(text)
    params = peer.written[-1]["params"]
    peer.send({"method": "turn/started", "params": {"threadId": "t", "turn": {
        "id": f"turn-{text}", "items": [], "status": "inProgress"}}})
    peer.send({"method": "turn/completed", "params": {"threadId": "t", "turn": {
        "id": f"turn-{text}", "items": [], "status": "completed"}}})
    return params


def test_turn_start_sends_only_what_the_mode_changed():
    peer = Peer(CodexAdapter(7, "ask", model="gpt-5.5-codex", agent_session_id="t"))
    peer.take(peer.adapter.adopt())
    peer.take(peer.adapter.set_mode("auto_edit", "m1"))
    params = _turn(peer, "a")
    assert params["approvalPolicy"] == "on-request" and "sandboxPolicy" not in params
    peer.take(peer.adapter.set_mode("full", "m2"))
    params = _turn(peer, "b")
    assert params["approvalPolicy"] == "never"
    assert params["sandboxPolicy"] == {"type": "dangerFullAccess"}
    params = _turn(peer, "c")
    assert "approvalPolicy" not in params and "sandboxPolicy" not in params


def test_plan_mode_runs_codex_s_plan_collaboration_mode():
    peer = Peer(CodexAdapter(7, "ask", model="gpt-5.5-codex", effort="high",
                             agent_session_id="t"))
    peer.take(peer.adapter.adopt())
    params = _turn(peer, "a")
    assert params["collaborationMode"] == {"mode": "default", "settings": {
        "model": "gpt-5.5-codex", "reasoning_effort": "high", "developer_instructions": None}}
    out = peer.take(peer.adapter.set_mode("plan", "m1"))
    assert [(e.type, e.fields) for e in out.events] == [("agent.mode", {"mode": "plan"})]
    params = _turn(peer, "b")
    assert params["collaborationMode"]["mode"] == "plan"
    assert params["collaborationMode"]["settings"]["model"] == "gpt-5.5-codex"
    assert params["approvalPolicy"] == "on-request"
    assert params["sandboxPolicy"] == {"type": "readOnly"}
    # still plan: the collaboration mode again, the policies Codex keeps
    params = _turn(peer, "c")
    assert params["collaborationMode"]["mode"] == "plan"
    assert "approvalPolicy" not in params and "sandboxPolicy" not in params
    # leaving plan mode leaves Codex's too
    peer.take(peer.adapter.set_mode("auto_edit", "m2"))
    params = _turn(peer, "d")
    assert params["collaborationMode"]["mode"] == "default"
    assert params["sandboxPolicy"] == {"type": "workspaceWrite"}
    assert "approvalPolicy" not in params
    assert CAPABILITIES["plan_mode"] is True and "plan" in CODEX_MODE


def test_a_session_started_in_plan_mode():
    args = {**start_of("turn-question"), "mode": "plan"}
    peer = Peer(CodexAdapter(7, args.pop("mode"), **args))
    peer.take(peer.adapter.begin())
    peer.send({**_answer_to("turn-question", "initialize"), "id": INITIALIZE_ID})
    thread = next(w for w in peer.written if w.get("method") == "thread/start")
    assert (thread["params"]["approvalPolicy"], thread["params"]["sandbox"]) == (
        "on-request", "read-only")
    peer.send({**_answer_to("turn-question", "thread/start"), "id": THREAD_ID})
    assert peer.of("agent.identified")[0].fields["mode"] == "plan"
    peer.prompt("Ask me which color I prefer.")
    start = peer.written[-1]
    assert start["method"] == "turn/start"
    assert start["params"]["collaborationMode"]["mode"] == "plan"
    assert "approvalPolicy" not in start["params"] and "sandboxPolicy" not in start["params"]
    peer.send(_out("turn-question", "turn/started"))
    peer.send(_out("turn-question", "item/tool/requestUserInput"))
    assert len(peer.of("agent.question")) == 1


def test_a_session_without_a_mode_reports_ask():
    args = {**start_of("turn-command-approvals"), "mode": None}
    peer = Peer(CodexAdapter(7, args.pop("mode"), **args))
    peer.take(peer.adapter.begin())
    script = Script(peer, "turn-command-approvals")
    script.run(until=lambda d, b: d == "in" and b.get("method") == "turn/start")
    (identified,) = peer.of("agent.identified")
    thread = next(w for w in peer.written if w.get("method") == "thread/start")
    assert identified.fields["mode"] == "ask"
    assert (thread["params"]["approvalPolicy"], thread["params"]["sandbox"]) == CODEX_MODE["ask"]


def test_sparse_rate_limit_update_merges_into_the_snapshot():
    script = _started("turn-failed-model")
    peer = script.peer
    _rate_limits_read(peer)
    snapshot = _answer_to("rate-limits-read", "account/rateLimits/read")["result"]["rateLimits"]
    assert snapshot["primary"]["usedPercent"] >= 100
    earlier = snapshot["primary"]["resetsAt"] - 1000
    # the update names the second window alone; the first, used up, stays as the read gave it
    peer.send({"method": "account/rateLimits/updated", "params": {"rateLimits": {
        "secondary": {"usedPercent": 100, "windowDurationMins": 10080, "resetsAt": earlier}}}})
    script.run_to("error")
    completed = _out("turn-failed-model", "turn/completed")
    turn = completed["params"]["turn"]
    peer.send({**completed, "params": {**completed["params"], "turn": {
        **turn, "error": {**turn["error"], "codexErrorInfo": "usageLimitExceeded"}}}})
    (ended,) = peer.of("agent.turn_ended")
    assert ended.fields["error_class"] == "limit"
    assert ended.fields["resets_at"] == snapshot["primary"]["resetsAt"]


def test_question_texts_repeated_in_one_request_are_dropped():
    script = _started("turn-question")
    script.run_to("item/tool/requestUserInput")
    request = json.loads(json.dumps(script.next_record()[1]))
    first = request["params"]["questions"][0]
    request["params"]["questions"].append({**first, "id": "again"})
    script.peer.send(request)
    (question,) = script.peer.of("agent.question")
    texts = [q["question"] for q in question.fields["questions"]]
    assert texts.count(first["question"]) == 1
    request_id = _held(script)
    answers = {q["question"]: q["options"][0] for q in question.fields["questions"]}
    out = script.peer.take(script.peer.adapter.decide(request_id, None, answers, "d"))
    (line,) = [json.loads(line) for line in out.lines]
    assert "again" not in line["result"]["answers"] and first["id"] in line["result"]["answers"]


@pytest.mark.parametrize(("status", "tool"), [("interrupted", "cancelled"),
                                              ("failed", "error")])
def test_tools_running_at_the_turn_end_end_with_it(status, tool):
    script = _started("turn-command-approvals")
    peer = script.peer
    script.run_to("item/started")
    turn = _out("turn-command-approvals", "turn/started")["params"]["turn"]["id"]
    peer.send({"method": "item/started", "params": {
        "threadId": peer.adapter.agent_session_id, "turnId": turn, "item": {
            "type": "commandExecution", "id": "cmd-open", "command": "sleep 60",
            "cwd": "/home/user/proj", "status": "inProgress"}}})
    out = peer.send({"method": "turn/completed", "params": {
        "threadId": peer.adapter.agent_session_id, "turn": {
            "id": turn, "items": [], "status": status,
            "error": {"message": "x"} if status == "failed" else None}}})
    assert {"op": "completed", "id": "cmd-open", "status": tool} in out.items
    assert all(chat_items.check(u) is None for u in out.items)


# ---- Effort ----

def test_another_model_without_an_effort_takes_its_default():
    script = _started("turn-command-approvals")
    peer = script.peer
    peer.take(peer.adapter.set_model(peer.adapter.model, "e1", effort="high"))
    out = peer.take(peer.adapter.set_model(peer.adapter.model, "e2"))
    assert out.events == [] and peer.adapter.effort == "high"
    out = peer.take(peer.adapter.set_model("gpt-5.5", "e3"))
    assert out.events[0].fields == {"model": "gpt-5.5", "effort": None}
    script.run(until=lambda d, b: d == "out" and b.get("method") == "item/started")
    (start,) = [w for w in peer.written if w.get("method") == "turn/start"]
    assert start["params"]["model"] == "gpt-5.5" and "effort" not in start["params"]


# ---- Content stays out of events ----

def _texts(value: object) -> set[str]:
    if isinstance(value, str):
        return {value} if len(value) > 3 else set()
    if isinstance(value, dict):
        # an item's id is an id; events carry ids
        kept = [v for k, v in value.items() if k != "id"]
        return set().union(*(_texts(v) for v in kept)) if kept else set()
    if isinstance(value, list):
        return set().union(*(_texts(v) for v in value)) if value else set()
    return set()


def _content(name: str) -> set[str]:
    """Every prompt, command, output, diff and message text of a fixture. A question's text
    and options are not among them: `agent.question` carries them (docs/reference/protocol.md, Agent events)."""
    found: set[str] = set()
    for _, body in records(name):
        params = body.get("params") if isinstance(body.get("params"), dict) else {}
        for key in ("input", "item", "delta", "command", "changes"):
            if key in params:
                found |= _texts(params[key])
    ids = {"commandExecution", "fileChange", "agentMessage", "userMessage", "text",
           "inProgress", "completed", "declined", "failed", "agent", "unknown", "/home/user/proj"}
    # a streamed piece of text that is part of a question's words is the question's
    asked = [q for _, body in records(name) if body.get("method") == "item/tool/requestUserInput"
             for q in _texts(body["params"]["questions"])]
    return {t for t in found if t not in ids and not t.startswith("00000000-")
            and not any(t in q for q in asked)}


@pytest.mark.parametrize("name", TURNS)
def test_no_text_in_events(name):
    script = _started(name)
    if name == "turn-steer":
        script.run_to("turn/completed")
        late = [b for d, b in script.records if d == "in" and b.get("method") == "turn/steer"][-1]
        script.peer.prompt(late["params"]["input"][0]["text"])
    script.run()
    shown = json.dumps([e.fields for e in script.peer.events])
    leaked = [t for t in _content(name) if t in shown]
    assert leaked == []
