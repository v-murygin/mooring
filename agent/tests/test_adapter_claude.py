import json
import os
from pathlib import Path

import pytest

from tests import fakes_claude as fc
from wm_agent.adapters import claude
from wm_agent.adapters.claude import CAPABILITIES, ClaudeAdapter
from wm_agent.hook import call_key


def _peer(mode: str = "ask", effort: str | None = None, model: str | None = fc.MODEL
          ) -> fc.ClaudePeer:
    return fc.ClaudePeer(ClaudeAdapter(7, mode, effort=effort, model=model,
                                       agent_session_id=fc.SESSION))


def _running(mode: str = "ask") -> fc.ClaudePeer:
    peer = _peer(mode)
    peer.start()
    peer.turn()
    return peer


def test_begin_writes_initialize():
    peer = _peer()
    peer.take(peer.adapter.begin())
    (request,) = peer.written
    assert request["type"] == "control_request"
    assert request["request"] == {"subtype": "initialize", "hooks": None}


def test_begin_writes_the_first_prompt_and_its_turn_starts_once_identified():
    peer = _peer()
    out = peer.take(peer.adapter.begin(fc.PROMPT))
    assert [w["type"] for w in peer.written] == ["control_request", "user"]
    assert peer.written[1]["message"] == {"role": "user", "content": fc.PROMPT}
    assert out.events == [] and peer.adapter.in_turn
    assert peer.take(peer.adapter.prompt("again", "a1")).acks[0]["reason"] == "busy"
    peer.send(fc.hook_started(), fc.initialize_response("mooring-1"))
    assert [e.type for e in peer.events] == ["agent.identified", "agent.turn_started"]
    peer.send(fc.system_init(), fc.result())
    assert [e.type for e in peer.events] == ["agent.identified", "agent.turn_started",
                                             "agent.turn_ended"]
    assert peer.of("agent.turn_ended")[0].fields["turn_id"] == 1


def test_identified_once_claude_answers_initialize_before_any_prompt():
    peer = _peer(effort="high")
    peer.take(peer.adapter.begin())
    assert peer.of("agent.identified") == []
    peer.start()
    (identified,) = peer.of("agent.identified")
    assert identified.fields == {
        "agent": "claude", "agent_session_id": fc.SESSION, "model": fc.MODEL, "effort": "high",
        "mode": "ask", "capabilities": CAPABILITIES, "agent_version": fc.VERSION}
    assert identified.agent_session_id == fc.SESSION
    assert CAPABILITIES["live_effort"] is False and CAPABILITIES["plan_mode"] is True
    peer.turn()
    assert [e.type for e in peer.events] == ["agent.identified", "agent.turn_started"]


def test_init_that_matches_the_start_adds_nothing():
    peer = _peer("full")
    peer.start()
    peer.take(peer.adapter.prompt(fc.PROMPT, "a1"))
    peer.send(fc.system_init(mode="bypassPermissions"))
    assert peer.of("agent.identified")[0].fields["mode"] == "full"
    assert [e.type for e in peer.events] == ["agent.identified", "agent.turn_started"]


def test_init_that_differs_from_the_start_reports_mode_and_model():
    peer = _peer("ask", effort="max", model="sonnet")
    peer.start()
    peer.turn()
    assert [e.type for e in peer.events] == [
        "agent.identified", "agent.turn_started", "agent.model"]
    # the catalog value of the id Claude reports, never the alias "default"
    assert peer.of("agent.model")[0].fields == {"model": "opus", "effort": "max"}
    peer.send(fc.result())
    peer.turn()  # the next turn's init: nothing changed since
    assert len(peer.of("agent.model")) == 1 and peer.of("agent.mode") == []
    peer.send(fc.system_init(mode="plan"))
    assert [e.fields for e in peer.of("agent.mode")] == [{"mode": "plan"}]
    assert len(peer.of("agent.identified")) == 1


def test_prompt_text_is_one_json_string():
    peer = _peer()
    peer.start()
    text = 'line one\nline "two"\n$(rm -rf ~)\n/compact\n\\ `tick`   end'
    out = peer.take(peer.adapter.prompt(text, "a1"))
    assert len(out.lines) == 1 and "\n" not in out.lines[0]
    message = json.loads(out.lines[0])
    assert message["type"] == "user"
    assert message["message"] == {"role": "user", "content": text}
    assert out.acks == [{"t": "ack", "ack": "a1", "ok": True}]
    assert [e.fields for e in out.events] == [{"turn_id": 1}]
    assert out.events[0].type == "agent.turn_started"

    lone = _peer()
    lone.start()
    out = lone.take(lone.adapter.prompt("/compact", "a2"))
    assert json.loads(out.lines[0])["message"]["content"] == "/compact"

    big = _peer()
    big.start()
    out = big.take(big.adapter.prompt("x" * (256 * 1024 + 1), "a3"))
    assert out.lines == [] and out.events == []
    assert out.acks == [{"t": "ack", "ack": "a3", "ok": False, "reason": "too_long"}]


def test_prompt_during_turn_is_queued_later():
    peer = _running()
    out = peer.take(peer.adapter.prompt("again", "a2"))
    (line,) = out.lines
    assert json.loads(line)["priority"] == "later"
    assert json.loads(line)["message"] == {"role": "user", "content": "again"}
    assert out.events == []
    assert out.acks == [{"t": "ack", "ack": "a2", "ok": True, "queued": True}]
    peer.send(fc.assistant_text())
    out = peer.take(peer.adapter.on_line(fc.result()))
    assert [(e.type, e.fields) for e in out.events] == [
        ("agent.turn_ended", {"turn_id": 1, "status": "completed", "error_class": None,
                              "resets_at": None})]
    assert not peer.adapter.in_turn
    # a prompt in the gap before the queued turn's first line is queued behind it
    out = peer.take(peer.adapter.prompt("gap", "a3"))
    assert json.loads(out.lines[0])["priority"] == "later" and out.acks[0]["queued"] is True
    assert out.events == []
    # the queued turn opens with its first turn line, the opener at index 0; init opens none
    out = peer.take(peer.adapter.on_line(fc.system_init()))
    assert out.events == [] and out.first_index == 1
    out = peer.take(peer.adapter.on_line(fc.assistant_text()))
    assert [(e.type, e.fields) for e in out.events] == [("agent.turn_started", {"turn_id": 2})]
    assert out.first_index == 0
    peer.send(fc.result(), fc.system_init(), fc.assistant_text(), fc.result())
    assert [e.fields["turn_id"] for e in peer.of("agent.turn_started")] == [1, 2, 3]
    assert [e.fields["turn_id"] for e in peer.of("agent.turn_ended")] == [1, 2, 3]
    assert not peer.adapter.in_turn
    out = peer.take(peer.adapter.prompt("fourth", "a4"))
    assert "priority" not in json.loads(out.lines[0])
    assert out.acks[0] == {"t": "ack", "ack": "a4", "ok": True}
    assert out.events[0].fields == {"turn_id": 4}


def test_two_queued_prompts_are_two_turns():
    peer = _running()
    peer.take(peer.adapter.prompt("two", "a2"))
    peer.take(peer.adapter.prompt("three", "a3"))
    peer.send(fc.result(), fc.system_init(), fc.assistant_text(), fc.result(),
              fc.system_init(), fc.assistant_text(), fc.result())
    assert [e.fields["turn_id"] for e in peer.of("agent.turn_started")] == [1, 2, 3]
    assert [e.fields["turn_id"] for e in peer.of("agent.turn_ended")] == [1, 2, 3]
    assert not peer.adapter.in_turn
    assert peer.take(peer.adapter.prompt("next", "a4")).acks[0] == {
        "t": "ack", "ack": "a4", "ok": True}


def test_a_merged_result_for_two_queued_prompts_leaves_no_stuck_turn():
    peer = _running()
    peer.take(peer.adapter.prompt("two", "a2"))
    peer.take(peer.adapter.prompt("three", "a3"))
    # Claude runs both as one turn, with one result
    peer.send(fc.result(), fc.system_init(), fc.assistant_text(), fc.result())
    assert [e.fields["turn_id"] for e in peer.of("agent.turn_started")] == [1, 2]
    assert [e.fields["turn_id"] for e in peer.of("agent.turn_ended")] == [1, 2]
    assert not peer.adapter.in_turn
    # an init after a model change, with the count still at one, opens nothing
    peer.take(peer.adapter.set_model("sonnet", "s1"))
    peer.send(fc.control_success(peer.requested("set_model"), {"model": fc.SONNET}),
              fc.system_init(model=fc.SONNET))
    assert not peer.adapter.in_turn
    # the next prompt is queued behind the count and opens one turn when it runs
    assert peer.take(peer.adapter.prompt("four", "a4")).acks[0]["queued"] is True
    peer.send(fc.system_init(model=fc.SONNET), fc.assistant_text(), fc.result())
    assert [e.fields["turn_id"] for e in peer.of("agent.turn_ended")] == [1, 2, 3]
    assert len(peer.of("agent.turn_started")) == 3 and not peer.adapter.in_turn


def test_queued_prompt_then_interrupt_keeps_turns_paired():
    peer = _running()
    assert peer.take(peer.adapter.prompt("queued", "a2")).acks[0]["queued"] is True
    peer.take(peer.adapter.interrupt("i1"))
    peer.send(fc.result("error_during_execution", True, None))
    assert [(e.type, e.fields["turn_id"]) for e in peer.events
            if e.type in ("agent.turn_started", "agent.turn_ended")] == [
        ("agent.turn_started", 1), ("agent.turn_ended", 1)]
    assert peer.of("agent.turn_ended")[0].fields["status"] == "interrupted"
    assert not peer.adapter.in_turn
    # Claude still runs the queued prompt: its lines open its turn, once
    peer.send(fc.system_init(), fc.assistant_text(), fc.result())
    # the count is spent: the next prompt is a turn of its own at once
    out = peer.take(peer.adapter.prompt("next", "a3"))
    assert out.acks[0] == {"t": "ack", "ack": "a3", "ok": True}
    peer.send(fc.system_init(), fc.result())
    # a result with no line before it is a turn that starts and ends
    peer.send(fc.result())
    pairs = [(e.type, e.fields["turn_id"]) for e in peer.events
             if e.type in ("agent.turn_started", "agent.turn_ended")]
    assert pairs == [("agent.turn_started", 1), ("agent.turn_ended", 1),
                     ("agent.turn_started", 2), ("agent.turn_ended", 2),
                     ("agent.turn_started", 3), ("agent.turn_ended", 3),
                     ("agent.turn_started", 4), ("agent.turn_ended", 4)]


def test_a_restart_before_the_queued_turns_first_line_gives_one_start():
    live = _running()
    live.take(live.adapter.prompt("queued", "a2"))
    lines = [fc.result(), fc.system_init(), fc.assistant_text(), fc.result()]
    outs = [live.take(live.adapter.on_line(line)) for line in lines]
    # the same lines through an adapter adopted after the first `result`: same ids, once
    adopted = _peer(None)
    adopted.adapter.adopt()
    adopted.replay(lines[0])
    adopted.take(adopted.adapter.settle())
    again = [adopted.take(adopted.adapter.on_line(line)) for line in lines[1:]]
    for live_out, adopted_out in zip(outs[1:], again, strict=True):
        assert [(n, e.type) for n, e in enumerate(live_out.events, live_out.first_index)] == \
            [(n, e.type) for n, e in enumerate(adopted_out.events, adopted_out.first_index)]
    assert len(adopted.of("agent.turn_started")) == 1


def test_a_prompt_before_claude_answers_initialize_is_busy():
    peer = _peer()
    peer.take(peer.adapter.begin())
    out = peer.take(peer.adapter.prompt(fc.PROMPT, "a1"))
    assert out.lines == [] and out.acks[0]["reason"] == "busy"


def test_can_use_tool_becomes_approval_and_allow_answers():
    peer = _running()
    peer.send(fc.bash("r1"))
    (approval,) = peer.of("agent.approval")
    tool_input = {"command": fc.COMMAND, "description": "Create a file"}
    assert approval.fields == {"request_id": "r1", "kind": "command", "tool_name": "Bash",
                               "call_key": call_key(None, "Bash", tool_input),
                               "options": ["allow", "deny"]}
    out = peer.take(peer.adapter.decide("r1", "allow", None, "d1"))
    assert peer.response_to("r1") == {
        "subtype": "success", "request_id": "r1",
        "response": {"behavior": "allow", "updatedInput": tool_input}}
    assert [(e.type, e.fields) for e in out.events] == [
        ("agent.resolved", {"request_id": "r1", "decision": "allow"})]
    assert out.acks == [{"t": "ack", "ack": "d1", "ok": True}]


def test_approval_kinds():
    peer = _running()
    peer.send(fc.write_file("w1"), fc.can_use_tool("n1", "NotebookEdit", {"cell": 1}),
              fc.can_use_tool("t1", "WebFetch", {"url": "https://example.com"}),
              fc.can_use_tool("e1", "Edit", {"file_path": "a.py"}))
    kinds = {e.fields["request_id"]: e.fields["kind"] for e in peer.of("agent.approval")}
    assert kinds == {"w1": "edit", "n1": "edit", "t1": "tool", "e1": "edit"}


def test_deny_writes_message():
    peer = _running()
    peer.send(fc.bash("r1"))
    peer.take(peer.adapter.decide("r1", "deny", None, "d1"))
    assert peer.response_to("r1")["response"] == {"behavior": "deny",
                                                  "message": "Denied in Mooring"}
    assert peer.of("agent.resolved")[0].fields == {"request_id": "r1", "decision": "deny"}


def test_allow_always_only_with_suggestions():
    peer = _running()
    peer.send(fc.bash("plain"), fc.bash("suggested", fc.BASH_SUGGESTIONS))
    options = {e.fields["request_id"]: e.fields["options"] for e in peer.of("agent.approval")}
    assert options == {"plain": ["allow", "deny"],
                       "suggested": ["allow", "allow_always", "deny"]}

    out = peer.take(peer.adapter.decide("plain", "allow_always", None, "d1"))
    assert out.lines == [] and out.events == []
    assert out.acks == [{"t": "ack", "ack": "d1", "ok": False, "reason": "bad_decision"}]

    peer.take(peer.adapter.decide("suggested", "allow_always", None, "d2"))
    response = peer.response_to("suggested")["response"]
    assert response["behavior"] == "allow"
    assert response["updatedPermissions"] == fc.BASH_SUGGESTIONS
    assert response["updatedInput"]["command"] == fc.COMMAND
    assert peer.acks[-1] == {"t": "ack", "ack": "d2", "ok": True}


def test_bad_decisions_are_refused():
    peer = _running()
    peer.send(fc.bash("r1"), fc.ask_user_question("q1"))
    for request_id, decision, answers in (("r1", "maybe", None), ("r1", None, None),
                                          ("r1", None, {"x": "y"}), ("q1", "allow", None),
                                          ("q1", "allow", {"x": "y"}), ("q1", None, {})):
        out = peer.take(peer.adapter.decide(request_id, decision, answers, "d"))
        assert out.lines == [] and out.events == []
        assert out.acks[0]["reason"] == "bad_decision", (request_id, decision, answers)


def test_ask_user_question_becomes_question_and_answers():
    peer = _running()
    peer.send(fc.ask_user_question("q1"))
    assert peer.of("agent.approval") == []
    (question,) = peer.of("agent.question")
    assert question.fields == {"request_id": "q1", "questions": [
        {"question": "Which color do you prefer?", "header": "Color",
         "options": ["Red", "Blue"], "multi": False},
        {"question": "Which sizes?", "header": "Size", "options": ["S", "L"], "multi": True}]}

    answers = {"Which color do you prefer?": "Red", "Which sizes?": "S, L"}
    out = peer.take(peer.adapter.decide("q1", None, answers, "d1"))
    assert peer.response_to("q1")["response"] == {
        "behavior": "allow",
        "updatedInput": {"questions": fc.QUESTIONS, "answers": answers}}
    assert out.events[0].fields == {"request_id": "q1", "decision": "answered"}
    assert out.acks == [{"t": "ack", "ack": "d1", "ok": True}]


def test_unreadable_questions_are_denied():
    peer = _running()
    peer.send(fc.can_use_tool("q1", "AskUserQuestion", {"questions": "nope"}))
    assert peer.of("agent.question") == []
    assert peer.response_to("q1")["response"]["behavior"] == "deny"


def test_exit_plan_mode_is_plan_approval():
    peer = _running("plan")
    peer.send(fc.exit_plan_mode("p1"))
    (approval,) = peer.of("agent.approval")
    assert approval.fields["kind"] == "plan"
    assert approval.fields["tool_name"] == "ExitPlanMode"
    assert approval.fields["options"] == ["allow", "deny"]
    peer.take(peer.adapter.decide("p1", "allow", None, "d1"))
    assert peer.response_to("p1")["response"]["updatedInput"]["plan"] == fc.PLAN


def test_decide_for_unknown_request_is_stale():
    peer = _running()
    out = peer.take(peer.adapter.decide("nope", "allow", None, "d1"))
    assert out.lines == [] and out.events == []
    assert out.acks == [{"t": "ack", "ack": "d1", "ok": False, "reason": "stale"}]

    peer.send(fc.bash("r1"))
    peer.take(peer.adapter.decide("r1", "allow", None, "d2"))
    out = peer.take(peer.adapter.decide("r1", "deny", None, "d3"))
    assert out.lines == [] and out.acks[0]["reason"] == "stale"
    peer.response_to("r1")

    peer.send(fc.bash("r2"), fc.cancel("r2"))
    assert peer.of("agent.resolved")[-1].fields == {"request_id": "r2",
                                                    "decision": "cancelled"}
    out = peer.take(peer.adapter.decide("r2", "allow", None, "d4"))
    assert out.lines == [] and out.acks[0]["reason"] == "stale"


def test_interrupt_ends_turn_interrupted_and_cancels_open_requests():
    peer = _running()
    peer.send(fc.bash("r1"), fc.ask_user_question("q1"))
    out = peer.take(peer.adapter.interrupt("i1"))
    (request,) = out.lines
    assert json.loads(request)["request"] == {"subtype": "interrupt"}
    assert out.acks == [{"t": "ack", "ack": "i1", "ok": True}]
    peer.send(fc.cancel("q1"))
    peer.send(fc.result("error_during_execution", True, None))
    tail = [(e.type, e.fields) for e in peer.events[-3:]]
    assert tail == [
        ("agent.resolved", {"request_id": "q1", "decision": "cancelled"}),
        ("agent.resolved", {"request_id": "r1", "decision": "cancelled"}),
        ("agent.turn_ended", {"turn_id": 1, "status": "interrupted", "error_class": None,
                              "resets_at": None})]
    out = peer.take(peer.adapter.decide("r1", "allow", None, "d1"))
    assert out.acks[0]["reason"] == "stale"


def test_interrupt_without_a_turn_writes_nothing():
    peer = _peer()
    peer.start()
    out = peer.take(peer.adapter.interrupt("i1"))
    assert out.lines == [] and out.acks == [{"t": "ack", "ack": "i1", "ok": True}]


def test_turn_end_statuses():
    peer = _running()
    peer.send(fc.result())
    peer.turn()
    peer.send(fc.result("error_during_execution", True, None))
    peer.turn()
    peer.send(fc.result("success", True, "API Error: Not logged in - Please run /login"))
    peer.turn()
    peer.send(fc.result("error_max_turns", True, None))
    ended = [e.fields for e in peer.of("agent.turn_ended")]
    assert [(f["turn_id"], f["status"], f["error_class"]) for f in ended] == [
        (1, "completed", None), (2, "failed", "transient"), (3, "failed", "auth"),
        (4, "failed", "transient")]


def test_rejected_limit_ends_turn_as_limit():
    peer = _running()
    peer.send(fc.rate_limit("rejected", 1796440000), fc.result("success", True, "limit"))
    (ended,) = peer.of("agent.turn_ended")
    assert ended.fields == {"turn_id": 1, "status": "failed", "error_class": "limit",
                            "resets_at": 1796440000}
    # a turn Claude opens itself after the event that says the limit is hit
    peer.send(fc.rate_limit("rejected", 1796440000), fc.system_init(),
              fc.result("success", True, "limit"))
    assert peer.of("agent.turn_ended")[-1].fields["error_class"] == "limit"
    # the next turn starts clean
    peer.turn()
    peer.send(fc.result("success", True, "Overloaded"))
    assert peer.of("agent.turn_ended")[-1].fields["error_class"] == "transient"


def test_credits_required_is_limit():
    peer = _running()
    peer.send(fc.rate_limit("allowed_warning", 0, error_code="credits_required"),
              fc.result("success", True, "Credit balance too low"))
    (ended,) = peer.of("agent.turn_ended")
    assert ended.fields["error_class"] == "limit" and ended.fields["resets_at"] is None


def test_allowed_warning_is_not_a_limit():
    peer = _running()
    peer.send(fc.rate_limit("allowed_warning"), fc.result("success", True, "Overloaded"))
    assert peer.of("agent.turn_ended")[0].fields["error_class"] == "transient"
    peer.turn()
    peer.send(fc.rate_limit("allowed_warning"), fc.result())
    assert peer.of("agent.turn_ended")[-1].fields["status"] == "completed"


def test_limit_turn_end_carries_class_and_reset():
    peer = _running()
    peer.send(fc.rate_limit("allowed"), fc.rate_limit("rejected", 1796440000),
              fc.result("success", True, "You've hit your limit"))
    (ended,) = peer.of("agent.turn_ended")
    assert ended.fields == {"turn_id": 1, "status": "failed", "error_class": "limit",
                            "resets_at": 1796440000}

    peer.turn()
    peer.send(fc.rate_limit("allowed"), fc.result("success", True, "Overloaded"))
    assert peer.of("agent.turn_ended")[-1].fields["error_class"] == "transient"
    assert peer.of("agent.turn_ended")[-1].fields["resets_at"] is None


def test_unhandled_control_request_is_answered_with_an_error():
    peer = _running()
    peer.send(fc.other_control_request("h1"))
    response = peer.response_to("h1")
    assert response["subtype"] == "error" and response["error"]
    assert peer.events[-1].type == "agent.turn_started"


def test_claude_opening_a_turn_itself_starts_and_ends_one():
    peer = _peer()
    peer.start()
    out = peer.take(peer.adapter.on_line(fc.system_init()))
    assert out.events == [] and not peer.adapter.in_turn
    peer.send(fc.bash("r1"))
    assert [e.type for e in peer.events] == [
        "agent.identified", "agent.turn_started", "agent.approval"]
    assert peer.of("agent.turn_started")[0].fields == {"turn_id": 1}
    assert peer.adapter.in_turn and peer.adapter.held() == ["r1"]
    peer.take(peer.adapter.decide("r1", "allow", None, "d1"))
    assert peer.response_to("r1")["response"]["behavior"] == "allow"
    peer.send(fc.result())
    assert peer.of("agent.turn_ended")[0].fields["turn_id"] == 1
    assert not peer.adapter.in_turn
    # a result alone is a turn too
    peer.send(fc.result())
    assert [e.type for e in peer.events[-2:]] == ["agent.turn_started", "agent.turn_ended"]
    assert peer.of("agent.turn_ended")[-1].fields["turn_id"] == 2
    # a prompt during a turn Claude opened itself is queued too
    peer.send(fc.assistant_text())
    assert peer.take(peer.adapter.prompt(fc.PROMPT, "a1")).acks[0]["queued"] is True


def test_lines_outside_a_turn_open_none():
    peer = _peer()
    peer.start()
    peer.send(fc.hook_started(), fc.rate_limit(), fc.other_control_request("h1"), fc.cancel("x"),
              json.dumps({"type": "system", "subtype": "post_turn_summary"}))
    assert [e.type for e in peer.events] == ["agent.identified", "agent.usage"]
    assert not peer.adapter.in_turn


def test_garbage_lines_are_ignored():
    peer = _running()
    before = len(peer.events)
    peer.send("not json", "[1, 2]", '{"type": "stream_event"}', fc.assistant_text())
    assert len(peer.events) == before


def test_no_text_in_events():
    peer = _running()
    calls = [json.loads(line(rid))["request"] for line, rid in (
        (fc.bash, "r1"), (fc.write_file, "w1"), (fc.exit_plan_mode, "p1"),
        (fc.ask_user_question, "q1"))]
    peer.send(fc.echoed_prompt(), fc.assistant_text(),
              *(fc.assistant_tool_use(c["tool_use_id"], c["tool_name"], c["input"], f"m{n}")
                for n, c in enumerate(calls)))
    peer.send(fc.bash("r1", fc.BASH_SUGGESTIONS), fc.write_file("w1"))
    peer.take(peer.adapter.decide("r1", "allow_always", None, "d1"))
    peer.take(peer.adapter.decide("w1", "deny", None, "d2"))
    peer.send(fc.tool_result(tool_use_id="toolu_r1"), fc.exit_plan_mode("p1"),
              fc.ask_user_question("q1"))
    peer.take(peer.adapter.decide("p1", "allow", None, "d3"))
    peer.send(fc.rate_limit(), fc.assistant_text(), fc.result())
    peer.turn("second prompt " + fc.PROMPT)
    peer.take(peer.adapter.prompt("queued " + fc.PROMPT, "a3"))
    peer.take(peer.adapter.set_mode("plan", "m1"))
    peer.send(fc.control_success(peer.requested("set_permission_mode"), {"mode": "plan"}),
              fc.status("acceptEdits"))
    peer.take(peer.adapter.set_model("sonnet", "m2"))
    peer.send(fc.control_success(peer.requested("set_model"), {"model": fc.SONNET}),
              fc.usage_response(peer.requested("get_usage")),
              fc.commands_changed([{"name": "plan", "description": fc.PLAN}]))
    peer.send(fc.result("success", True, fc.REPLY), fc.system_init(model=fc.SONNET),
              fc.result())
    assert {e.type for e in peer.events} >= {
        "agent.identified", "agent.turn_started", "agent.approval", "agent.question",
        "agent.resolved", "agent.turn_ended", "agent.mode", "agent.model", "agent.usage"}

    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for k, v in value.items():
                yield k
                yield from strings(v)
        elif isinstance(value, list):
            for v in value:
                yield from strings(v)

    def values(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict | list):
            for v in value.values() if isinstance(value, dict) else value:
                yield from values(v)

    # every text an item holds
    item_texts = set()
    for update in peer.items:
        for key in ("text", "title", "input", "detail", "output", "todos"):
            item_texts.update(s for s in values(update.get(key)) if len(s) >= 8)
    assert set(fc.TEXTS) <= item_texts
    for event in peer.events:
        # `agent.question` carries its questions by design, which the question's item holds too
        texts = fc.TEXTS if event.type == "agent.question" else item_texts
        for s in strings(event.fields):
            for text in texts:
                assert text not in s and (len(s) < 8 or s not in text), (event.type, s)


def _items_peer(mode: str = "ask") -> fc.ClaudePeer:
    """A running session whose prompt Claude echoed back."""
    peer = _running(mode)
    peer.send(fc.echoed_prompt())
    return peer


def test_assistant_and_user_lines_become_items():
    peer = _items_peer()
    peer.send(fc.assistant_text(),
              fc.assistant_tool_use("toolu_r1", "Bash", {"command": fc.COMMAND}),
              fc.tool_result(tool_use_id="toolu_r1"))
    assert peer.item("msg_text/0") == {"id": "msg_text/0", "kind": "message", "text": fc.REPLY}
    tool = peer.item("toolu_r1")
    assert tool["kind"] == "tool" and tool["name"] == "Bash" and tool["tool_kind"] == "command"
    assert tool["detail"] == {"command": fc.COMMAND}
    assert tool["status"] == "done"
    assert tool["output"] == {"text": fc.FILE_CONTENT, "truncated": False, "is_error": False}
    # a subagent's line names its call: it goes inside it
    peer.send(fc.assistant_text("inner words", msg_id="msg_sub", parent_tool_use_id="toolu_t"))
    assert peer.item("msg_sub/0")["parent"] == "toolu_t"
    assert peer.item("toolu_t")["kind"] == "subagent"
    # the events of these lines do not change: they open no turn in a turn
    assert [e.type for e in peer.events].count("agent.turn_started") == 1


def test_echoed_prompt_is_a_user_item_with_its_uuid():
    peer = _items_peer()
    assert peer.item(fc.PROMPT_UUID) == {"id": fc.PROMPT_UUID, "kind": "user",
                                         "text": fc.PROMPT, "fork_at": fc.PROMPT_UUID}
    # the echo is a turn line of the prompt's turn, not a turn of its own
    assert [e.type for e in peer.events].count("agent.turn_started") == 1


@pytest.mark.parametrize(("line", "kind"), [
    (fc.bash, "tool"), (fc.exit_plan_mode, "plan"), (fc.ask_user_question, "tool")])
def test_can_use_tool_marks_its_item(line, kind):
    peer = _items_peer()
    tool = json.loads(line("r1"))["request"]
    peer.send(fc.assistant_tool_use("toolu_r1", tool["tool_name"], tool["input"]), line("r1"))
    item = peer.item("toolu_r1")
    assert item["kind"] == kind and item["request_id"] == "r1"


def test_full_mode_asks_nothing_and_marks_nothing():
    peer = _peer("full")
    peer.start()
    peer.take(peer.adapter.prompt(fc.PROMPT, "a1"))
    peer.send(fc.system_init(mode="bypassPermissions"))
    peer.send(fc.assistant_tool_use("toolu_r1", "Bash", {"command": fc.COMMAND}), fc.bash("r1"))
    assert "request_id" not in peer.item("toolu_r1")


@pytest.mark.parametrize("how", ["decide", "cancel", "tool_result"])
def test_resolved_clears_request_id(how):
    peer = _items_peer()
    peer.send(fc.assistant_tool_use("toolu_r1", "Bash", {"command": fc.COMMAND}), fc.bash("r1"))
    assert peer.item("toolu_r1")["request_id"] == "r1"
    if how == "decide":
        peer.take(peer.adapter.decide("r1", "allow", None, "d1"))
    elif how == "cancel":
        peer.send(fc.cancel("r1"))
    else:
        peer.send(fc.tool_result(tool_use_id="toolu_r1"))
    assert peer.item("toolu_r1")["request_id"] is None
    # the request is the converter's no more: the turn's end clears nothing again
    before = len(peer.items)
    peer.send(fc.result())
    assert [u for u in peer.items[before:] if "request_id" in u] == []


def test_turn_end_clears_open_requests():
    peer = _items_peer()
    peer.send(fc.assistant_tool_use("toolu_r1", "Bash", {"command": fc.COMMAND}),
              fc.assistant_tool_use("toolu_p1", "ExitPlanMode", {"plan": fc.PLAN}, "msg_2"),
              fc.bash("r1"), fc.exit_plan_mode("p1"))
    peer.take(peer.adapter.interrupt("i1"))
    peer.send(fc.result("error_during_execution", True))
    assert peer.item("toolu_r1")["request_id"] is None
    assert peer.item("toolu_p1")["request_id"] is None
    assert {e.fields["request_id"] for e in peer.of("agent.resolved")} == {"r1", "p1"}


def test_init_and_status_change_facts():
    peer = _peer()
    peer.start()
    assert peer.facts == []
    peer.turn()
    assert peer.facts[-1]["model"] == fc.MODEL
    count = len(peer.facts)
    peer.send(fc.status("plan"))
    assert len(peer.facts) == count  # the mode is no fact; unchanged facts are not sent again
    peer.send(fc.compact_boundary())
    assert peer.items[-1]["kind"] == "notice" and peer.items[-1]["notice_kind"] == "divider"


def _merge(facts: dict, update: dict) -> dict:
    """The browser's rule: a shallow merge, where null clears a key."""
    merged = {**facts, **update}
    return {k: v for k, v in merged.items() if v is not None}


def test_live_facts_keep_what_the_transcript_gave():
    # the replay of the transcript gave the title; the live lines know none and keep it
    merged = {"title": "A title from the transcript", "model": "opus"}
    peer = _peer()
    peer.start()
    peer.turn()
    peer.send(fc.status("plan"))
    for update in peer.facts:
        merged = _merge(merged, update)
    assert merged["title"] == "A title from the transcript"
    assert merged["model"] == fc.MODEL
    assert all("title" not in update for update in peer.facts)
    # a real reset still goes out: compaction clears the context size
    usage = {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 5}
    peer.send(json.dumps({"type": "assistant", "message": {
        "id": "msg_u", "role": "assistant", "model": fc.MODEL, "usage": usage,
        "content": [{"type": "text", "text": "sized"}]},
        "parent_tool_use_id": None, "session_id": fc.SESSION}))
    assert peer.facts[-1] == {"context_tokens": 15}
    peer.send(fc.compact_boundary())
    assert peer.facts[-1] == {"context_tokens": None}


def test_an_echo_outside_a_turn_opens_none():
    peer = _running()
    peer.send(fc.result())
    started = len(peer.of("agent.turn_started"))
    peer.send(fc.echoed_prompt("a late echo of a prompt", "00000000-0000-4000-8000-0000000000a2"))
    assert len(peer.of("agent.turn_started")) == started
    assert not peer.adapter.in_turn
    assert peer.item("00000000-0000-4000-8000-0000000000a2")["kind"] == "user"


def test_a_replayed_request_answered_before_clears_its_item():
    peer = fc.ClaudePeer(ClaudeAdapter(7, None, agent_session_id=fc.SESSION))
    peer.take(peer.adapter.adopt())
    peer.adapter.note_answered(["r1", "q1"])
    peer.replay(fc.assistant_tool_use("toolu_r1", "Bash", {"command": fc.COMMAND}),
                fc.bash("r1"), fc.ask_user_question("q1"))
    assert peer.item("toolu_r1")["request_id"] is None
    assert peer.item("toolu_q1")["request_id"] is None
    assert peer.adapter.held() == []


def test_exited_clears_open_requests():
    peer = _items_peer()
    peer.send(fc.assistant_tool_use("toolu_r1", "Bash", {"command": fc.COMMAND}), fc.bash("r1"))
    assert peer.item("toolu_r1")["request_id"] == "r1"
    peer.take(peer.adapter.exited())
    assert peer.item("toolu_r1")["request_id"] is None


def test_a_converter_that_fails_drops_the_items_and_keeps_the_events(caplog):
    peer = _items_peer()

    def broken(*_args, **_kwargs):
        raise RuntimeError(fc.REPLY)

    peer.adapter._items.feed = broken
    before = len(peer.items)
    peer.send(fc.assistant_text(), fc.result())
    assert len(peer.items) == before
    assert peer.of("agent.turn_ended")
    assert "RuntimeError" in caplog.text and fc.REPLY not in caplog.text


def test_a_new_session_id_in_init_moves_the_fork_points():
    # `/clear` starts a new conversation: the prompts of the old one fork no more
    peer = _items_peer()
    other = "00000000-0000-4000-8000-000000000002"
    peer.send(fc.result(), fc.system_init(session=other))
    assert peer.item(fc.PROMPT_UUID)["fork_at"] is None
    assert peer.adapter.agent_session_id == other


def test_shutdown_refuses_later_commands():
    peer = _peer()
    peer.start()
    assert peer.adapter.shutdown().lines == []
    out = peer.take(peer.adapter.prompt(fc.PROMPT, "a1"))
    assert out.lines == [] and out.acks[0]["ok"] is False


def test_adopting_after_shutdown_writes_no_initialize():
    # the runtime rebuilds the adapter of a closing session: nothing goes to Claude's stdin
    peer = _peer()
    peer.adapter.shutdown()
    assert peer.adapter.adopt(identified=True, prompted=False).lines == []


def test_mode_names_come_from_argv():
    from wm_agent import argv
    from wm_agent.adapters import claude
    assert claude.MOORING_MODE is argv.MOORING_MODE


def test_an_unknown_mooring_mode_is_refused():
    for mode in ("manual", "bypassPermissions", "Full", ""):
        with pytest.raises(ValueError, match="mode"):
            ClaudeAdapter(7, mode)


def test_an_unknown_claude_mode_is_logged_and_the_sessions_own_kept(caplog):
    peer = _peer("plan")
    peer.start()
    peer.take(peer.adapter.prompt(fc.PROMPT, "a1"))
    with caplog.at_level("WARNING"):
        peer.send(fc.system_init(mode="someNewMode"))
    assert peer.of("agent.identified")[0].fields["mode"] == "plan"
    assert "someNewMode" in caplog.text and peer.of("agent.mode") == []


def test_shutdown_stops_answers_to_later_lines():
    peer = _running()
    peer.adapter.shutdown()
    before = len(peer.written)
    peer.send(json.dumps({"type": "control_request", "request_id": "x1",
                          "request": {"subtype": "hook_callback"}}))
    peer.send(fc.result())
    assert len(peer.written) == before
    assert [e.fields["status"] for e in peer.of("agent.turn_ended")] == ["completed"]


def test_a_lone_surrogate_in_text_is_sent_as_an_escape():
    peer = _peer()
    peer.start()
    text = "half \ud83d pair"
    out = peer.take(peer.adapter.prompt(text, "a1"))
    assert out.acks == [{"t": "ack", "ack": "a1", "ok": True}]
    (line,) = out.lines
    line.encode()  # the bridge encodes it; an unpaired surrogate would raise here
    assert json.loads(line)["message"]["content"] == text
    big = _peer()
    big.start()
    out = big.take(big.adapter.prompt("\ud83d" * (256 * 1024 // 3 + 1), "a2"))
    assert out.acks[0]["reason"] == "too_long"


def test_initialized_once_claude_answers_initialize():
    peer = _peer()
    assert peer.adapter.initialized is False
    peer.start()
    assert peer.adapter.initialized is True


def test_an_adopted_adapter_takes_up_the_replayed_turn_and_is_busy_until_its_result():
    peer = _peer(None)
    peer.adapter.adopt()
    assert peer.adapter.initialized is True and not peer.adapter.in_turn
    peer.replay(fc.system_init(), fc.bash("r1"))
    assert peer.of("agent.identified") == [] and peer.of("agent.turn_started") == []
    assert len(peer.of("agent.approval")) == 1 and peer.adapter.in_turn
    assert peer.take(peer.adapter.settle()).lines == []
    out = peer.take(peer.adapter.prompt(fc.PROMPT, "a1"))
    assert out.acks[0]["queued"] is True and json.loads(out.lines[0])["priority"] == "later"
    peer.take(peer.adapter.decide("r1", "allow", None, "d1"))
    assert peer.response_to("r1")["response"]["behavior"] == "allow"
    peer.send(fc.result())
    assert [e.fields["status"] for e in peer.of("agent.turn_ended")] == ["completed"]
    peer.send(fc.system_init(), fc.result())
    assert [e.type for e in peer.events[-2:]] == ["agent.turn_started", "agent.turn_ended"]
    out = peer.take(peer.adapter.prompt(fc.PROMPT, "a2"))
    assert out.acks[0] == {"t": "ack", "ack": "a2", "ok": True}
    assert out.events[0].type == "agent.turn_started"


def test_an_adopted_adapter_holds_a_live_request_of_a_turn_it_did_not_start():
    peer = _peer(None)
    peer.adapter.adopt()
    peer.take(peer.adapter.settle())
    peer.send(fc.bash("r1"))
    assert [e.type for e in peer.events] == ["agent.turn_started", "agent.approval"]
    assert not [w for w in peer.written if w.get("type") == "control_response"]


def test_a_replayed_result_with_no_turn_ran_before_and_is_ignored():
    peer = _peer(None)
    peer.adapter.adopt()
    peer.replay(fc.result())
    assert peer.events == [] and not peer.adapter.in_turn
    peer.take(peer.adapter.settle())
    assert peer.take(peer.adapter.prompt(fc.PROMPT, "a1")).acks[0]["ok"] is True


def test_a_replayed_request_answered_before_the_restart_is_let_go():
    peer = _peer(None)
    peer.adapter.adopt()
    peer.replay(fc.system_init(), fc.bash("r1"), fc.tool_result(tool_use_id="toolu_r1"),
                fc.bash("r2"))
    assert peer.adapter.held() == ["r2"]
    peer.send(fc.result())
    assert [e.fields["request_id"] for e in peer.of("agent.resolved")] == ["r2"]


def test_answers_to_replayed_requests_wait_for_the_end_of_the_replay():
    peer = _peer(None)
    peer.adapter.adopt()
    peer.replay(fc.other_control_request("h1"), fc.system_init(mode="bypassPermissions"),
                fc.can_use_tool("s1", "Bash", {"command": "ls"}, decision_reason="safety"),
                fc.tool_result(tool_use_id="toolu_s1"),
                fc.can_use_tool("s2", "Bash", {"command": "ls"}, decision_reason="safety"))
    assert peer.written == []
    peer.take(peer.adapter.settle())
    assert [w["response"]["request_id"] for w in peer.written] == ["h1", "s2"]
    assert peer.take(peer.adapter.settle()).lines == []


def test_an_adopted_adapter_not_yet_identified_waits_for_the_first_initialize():
    peer = _peer("auto", effort="high", model="opus")
    peer.adapter.adopt(identified=False)
    assert peer.adapter.initialized is False
    peer.replay(fc.hook_started())
    peer.send(fc.initialize_response("mooring-1"))
    (identified,) = peer.of("agent.identified")
    assert identified.fields["mode"] == "auto" and peer.adapter.initialized


def test_full_mode_allows_safety_checks_itself():
    peer = _peer("full")
    peer.start()
    peer.take(peer.adapter.prompt(fc.PROMPT, "a1"))
    peer.send(fc.system_init(mode="bypassPermissions"))
    rm = {"command": "cd /w && rm -f sub/*"}
    peer.send(fc.can_use_tool("s1", "Bash", {"command": "echo hi > .claude/x"},
                              decision_reason="Claude settings",
                              decision_reason_type="safetyCheck"),
              fc.can_use_tool("s2", "Bash", rm, decision_reason=(
                  "Dangerous rm operation on statically-unresolvable target: /w/sub/sub/*")))
    assert peer.of("agent.approval") == [] and peer.adapter.held() == []
    assert peer.response_to("s1")["response"] == {
        "behavior": "allow", "updatedInput": {"command": "echo hi > .claude/x"}}
    assert peer.response_to("s2")["response"]["behavior"] == "allow"
    # still asked: a person's answer, and removals of what cannot come back
    peer.send(fc.exit_plan_mode("p1"), fc.ask_user_question("q1"),
              fc.can_use_tool("d1", "Bash", {"command": "rm -rf /"},
                              decision_reason="Dangerous rm operation on critical path: /"),
              fc.can_use_tool("d2", "Bash", {"command": "rm -rf ."}, decision_reason=(
                  "Dangerous rm operation on working directory or its ancestor: /w")))
    assert sorted(peer.adapter.held()) == ["d1", "d2", "p1", "q1"]


def test_full_mode_follows_the_mode_claude_reports():
    peer = _running("ask")
    peer.send(fc.system_init(mode="bypassPermissions"),
              fc.can_use_tool("s1", "Bash", {"command": "ls"}, decision_reason="safety"))
    assert peer.response_to("s1")["response"]["behavior"] == "allow"
    peer.send(fc.system_init(mode="default"), fc.bash("r1"))
    assert peer.adapter.held() == ["r1"]


def test_a_prompt_that_is_model_or_effort_is_refused():
    for text in ("/model sonnet", "  /MODEL", "/effort\thigh", " /effort max", "/model"):
        peer = _peer()
        peer.start()
        out = peer.take(peer.adapter.prompt(text, "a1"))
        assert out.lines == [] and out.events == [], text
        assert out.acks == [{"t": "ack", "ack": "a1", "ok": False, "reason": "model_command"}]
    for text in ("/models", "/modelx", "use /model later", "/compact"):
        peer = _peer()
        peer.start()
        assert peer.take(peer.adapter.prompt(text, "a1")).acks[0]["ok"] is True, text




def test_set_mode_writes_control_and_emits_on_success():
    peer = _peer("ask")
    peer.start()
    out = peer.take(peer.adapter.set_mode("auto_edit", "m1"))
    (line,) = out.lines
    request = json.loads(line)
    assert request["type"] == "control_request"
    assert request["request"] == {"subtype": "set_permission_mode", "mode": "acceptEdits"}
    assert out.acks == [] and out.events == []
    out = peer.take(peer.adapter.on_line(fc.control_success(request["request_id"],
                                                             {"mode": "acceptEdits"})))
    assert out.acks == [{"t": "ack", "ack": "m1", "ok": True}]
    assert [(e.type, e.fields) for e in out.events] == [("agent.mode", {"mode": "auto_edit"})]
    assert peer.adapter.mode == "auto_edit"
    # Claude's status message for the same change says nothing new
    peer.send(fc.status("acceptEdits"))
    assert len(peer.of("agent.mode")) == 1
    # the same mode again: acked, no event
    peer.take(peer.adapter.set_mode("auto_edit", "m2"))
    peer.send(fc.control_success(peer.requested("set_permission_mode"),
                                 {"mode": "acceptEdits"}))
    assert peer.acks[-1] == {"t": "ack", "ack": "m2", "ok": True}
    assert len(peer.of("agent.mode")) == 1
    # full is Claude's bypassPermissions
    peer.take(peer.adapter.set_mode("full", "m3"))
    assert peer.written[-1]["request"]["mode"] == "bypassPermissions"


def test_set_mode_error_acks_refused():
    peer = _peer("ask")
    peer.start()
    peer.take(peer.adapter.set_mode("full", "m1"))
    out = peer.take(peer.adapter.on_line(fc.control_error(
        peer.requested("set_permission_mode"))))
    assert out.acks == [{"t": "ack", "ack": "m1", "ok": False, "reason": "refused"}]
    assert out.events == [] and peer.adapter.mode == "ask"
    # a second answer to the same request is no one's
    out = peer.take(peer.adapter.on_line(fc.control_success(
        peer.requested("set_permission_mode"))))
    assert out.acks == [] and out.events == []


def test_set_mode_and_model_check_their_names_and_the_session():
    peer = _peer()
    peer.start()
    out = peer.take(peer.adapter.set_mode("bypassPermissions", "m1"))
    assert out.lines == [] and out.acks[0]["reason"] == "bad_mode"
    for model in ("", "x" * 65, "opus; rm -rf /", 7):
        out = peer.take(peer.adapter.set_model(model, "m2"))
        assert out.lines == [] and out.acks[0]["reason"] == "unknown_model", model
    peer.adapter.shutdown()
    assert peer.take(peer.adapter.set_mode("plan", "m3")).acks[0]["reason"] == "stale"
    assert peer.take(peer.adapter.set_model("opus", "m4")).acks[0]["reason"] == "stale"


def test_set_model_with_an_effort_is_refused_and_history_is_the_transcript():
    """Claude changes no effort live (`live_effort` false)."""
    peer = _peer(effort="high")
    peer.start()
    out = peer.take(peer.adapter.set_model("sonnet", "m1", effort="low"))
    assert out.lines == []
    assert out.acks == [{"t": "ack", "ack": "m1", "ok": False, "reason": "bad_effort"}]
    assert peer.adapter.effort == "high"
    assert peer.adapter.history("h") is None


def test_status_message_mode_change_emits_agent_mode():
    peer = _peer("plan")
    peer.start()
    peer.take(peer.adapter.prompt(fc.PROMPT, "a1"))
    peer.send(fc.system_init(mode="plan"))
    peer.send(fc.exit_plan_mode("p1"))
    peer.take(peer.adapter.decide("p1", "allow", None, "d1"))
    out = peer.take(peer.adapter.on_line(fc.status("default")))
    assert [(e.type, e.fields) for e in out.events] == [("agent.mode", {"mode": "ask"})]
    assert out.first_index == 0 and peer.adapter.mode == "ask"
    peer.send(fc.status("default"), fc.system_init(mode="default"))
    assert len(peer.of("agent.mode")) == 1
    # a status message without a mode, or outside a turn, opens nothing
    peer.send(fc.result())
    peer.send(json.dumps({"type": "system", "subtype": "status", "status": "compacting"}),
              fc.status("auto"))
    assert [e.fields for e in peer.of("agent.mode")] == [{"mode": "ask"}, {"mode": "auto"}]
    assert not peer.adapter.in_turn


def test_alias_and_resolved_id_are_one_model():
    peer = _peer(effort="high", model="opus")
    peer.start()
    peer.turn()
    assert peer.of("agent.model") == [] and peer.adapter.model == "opus"
    assert [m["value"] for m in peer.adapter.models] == ["default", "opus", "sonnet"]
    peer.send(fc.result())
    out = peer.take(peer.adapter.set_model("sonnet", "s1"))
    assert json.loads(out.lines[0])["request"] == {"subtype": "set_model", "model": "sonnet"}
    out = peer.take(peer.adapter.on_line(fc.control_success(peer.requested("set_model"),
                                                             {"model": fc.SONNET})))
    assert out.acks == [{"t": "ack", "ack": "s1", "ok": True}]
    assert [(e.type, e.fields) for e in out.events] == [
        ("agent.model", {"model": "sonnet", "effort": "high"})]
    # the init Claude writes after the switch reports the resolved id: the same model, and
    # with no turn open it opens none
    out = peer.take(peer.adapter.on_line(fc.system_init(model=fc.SONNET)))
    assert out.events == [] and not peer.adapter.in_turn
    peer.take(peer.adapter.prompt(fc.PROMPT, "a2"))
    peer.send(fc.system_init(model=fc.SONNET))
    assert len(peer.of("agent.model")) == 1 and peer.adapter.model == "sonnet"


def test_set_model_error_acks_refused_and_an_unlisted_id_is_kept_as_it_is():
    peer = _peer(model="opus")
    peer.start()
    peer.take(peer.adapter.set_model("haiku", "s1"))
    peer.send(fc.control_error(peer.requested("set_model"), "unknown model"))
    assert peer.acks[-1] == {"t": "ack", "ack": "s1", "ok": False, "reason": "refused"}
    assert peer.adapter.model == "opus" and peer.of("agent.model") == []
    peer.take(peer.adapter.set_model("claude-haiku-5-5", "s2"))
    peer.send(fc.control_success(peer.requested("set_model"), {"model": "claude-haiku-5-5"}))
    assert [e.fields for e in peer.of("agent.model")] == [
        {"model": "claude-haiku-5-5", "effort": None}]


def test_usage_from_get_usage_and_rate_limit_event():
    peer = _peer()
    peer.take(peer.adapter.begin())
    assert [w["request"]["subtype"] for w in peer.written] == ["initialize"]
    out = peer.take(peer.adapter.on_line(fc.initialize_response("mooring-1")))
    # one get_usage right after Claude answered initialize
    assert [json.loads(line)["request"] for line in out.lines] == [{"subtype": "get_usage"}]
    out = peer.take(peer.adapter.on_line(fc.usage_response(peer.requested("get_usage"))))
    assert out.acks == [] and out.lines == []
    assert [(e.type, e.fields) for e in out.events] == [("agent.usage", {"windows": [
        {"kind": "five_hour", "used_percent": 63, "resets_at": 1796464800},
        {"kind": "seven_day", "used_percent": 15, "resets_at": 1796803200}]})]
    peer.turn()
    out = peer.take(peer.adapter.on_line(fc.rate_limit("allowed", 1796470000, five=0.705,
                                                       seven=0.2)))
    assert [(e.type, e.fields) for e in out.events] == [("agent.usage", {"windows": [
        {"kind": "five_hour", "used_percent": 70, "resets_at": 1796470000},
        {"kind": "seven_day", "used_percent": 20, "resets_at": 1796803200}]})]
    # the top-level reset belongs to the window rateLimitType names; 0 is none
    peer.send(fc.rate_limit("allowed", 0, kind="seven_day", five=0.71, seven=1.4))
    assert peer.of("agent.usage")[-1].fields == {"windows": [
        {"kind": "five_hour", "used_percent": 71, "resets_at": 1796470000},
        {"kind": "seven_day", "used_percent": 100, "resets_at": 1796803200}]}
    assert len(peer.of("agent.turn_started")) == 1


def test_usage_unchanged_is_not_sent_again():
    peer = _peer()
    peer.start()
    peer.send(fc.usage_response(peer.requested("get_usage"), five=64.0, seven=15.0))
    assert len(peer.of("agent.usage")) == 1
    peer.turn()
    # the same percent and reset from a rate_limit_event: nothing new
    peer.send(fc.rate_limit("allowed", 1796464800, five=0.64))
    assert len(peer.of("agent.usage")) == 1
    peer.send(fc.rate_limit("allowed", 1796464800, five=0.641))
    assert len(peer.of("agent.usage")) == 1
    peer.send(fc.rate_limit("allowed", 1796464800, five=0.66))
    assert len(peer.of("agent.usage")) == 2
    # an answer with nothing usable sends nothing
    peer.take(peer.adapter.on_line(fc.control_success("mooring-x", {"rate_limits": None})))
    peer.send(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}))
    assert len(peer.of("agent.usage")) == 2


def test_commands_from_initialize_and_commands_changed():
    peer = _peer()
    assert peer.adapter.commands == ()
    peer.start()
    assert peer.adapter.commands == (
        {"name": "compact", "description": "Compact the conversation",
         "argument_hint": "<instructions>"},
        {"name": "review", "description": "Review a pull request", "argument_hint": None})
    assert isinstance(peer.adapter.commands, tuple)
    peer.send(fc.commands_changed([{"name": "plan", "description": "Plan it"},
                                   {"description": "no name"}, "junk"]))
    assert peer.adapter.commands == ({"name": "plan", "description": "Plan it",
                                      "argument_hint": None},)
    assert [e.type for e in peer.events] == ["agent.identified"]
    # a message without a list keeps the commands
    peer.send(json.dumps({"type": "system", "subtype": "commands_changed"}))
    assert len(peer.adapter.commands) == 1


def test_adopt_reinitializes_without_second_identified():
    peer = _peer(None)
    out = peer.take(peer.adapter.adopt())
    (line,) = out.lines
    request = json.loads(line)
    assert request["request"] == {"subtype": "initialize", "hooks": None}
    assert request["request_id"] != "mooring-1"
    peer.replay(fc.system_init(), fc.bash("r1"))
    peer.take(peer.adapter.settle())
    assert peer.adapter.commands == ()
    peer.send(fc.initialize_response(request["request_id"]))
    assert peer.of("agent.identified") == []
    assert peer.adapter.commands[0]["name"] == "compact"
    assert [m["value"] for m in peer.adapter.models] == ["default", "opus", "sonnet"]
    assert peer.written[-1]["request"] == {"subtype": "get_usage"}
    # Claude asks again for a request the adapter holds: reported once
    peer.send(fc.bash("r1"))
    assert len(peer.of("agent.approval")) == 1 and peer.adapter.held() == ["r1"]
    peer.take(peer.adapter.decide("r1", "allow", None, "d1"))
    # and asked again after the answer: never answered twice
    peer.send(fc.bash("r1"))
    peer.response_to("r1")
    assert len(peer.of("agent.approval")) == 1 and peer.adapter.held() == []
    assert peer.of("agent.identified") == []


def test_adopt_not_identified_writes_nothing_and_waits_for_the_first_answer():
    peer = _peer("ask")
    assert peer.take(peer.adapter.adopt(identified=False)).lines == []
    peer.send(fc.initialize_response("mooring-1"))
    assert len(peer.of("agent.identified")) == 1
    assert peer.adapter.commands[0]["name"] == "compact"


def test_an_answer_to_another_adapters_request_is_not_this_ones():
    first = _peer()
    first.start()
    first.take(first.adapter.set_mode("plan", "m1"))
    second = _peer()
    second.adapter.adopt()
    second.take(second.adapter.set_mode("auto", "m2"))
    assert first.requested("set_permission_mode") != second.requested("set_permission_mode")
    second.send(fc.control_success(first.requested("set_permission_mode"), {"mode": "plan"}))
    assert second.acks == [] and second.events == []


def test_pending_acks_are_stale_when_claude_exits():
    peer = _peer()
    peer.start()
    peer.take(peer.adapter.set_mode("plan", "m1"))
    peer.take(peer.adapter.set_model("sonnet", "s1"))
    out = peer.take(peer.adapter.exited())
    assert sorted(out.acks, key=lambda a: a["ack"]) == [
        {"t": "ack", "ack": "m1", "ok": False, "reason": "stale"},
        {"t": "ack", "ack": "s1", "ok": False, "reason": "stale"}]
    assert out.lines == [] and out.events == []
    assert peer.take(peer.adapter.exited()).acks == []
    # an answer after that is no one's
    peer.send(fc.control_success(peer.requested("set_model"), {"model": fc.SONNET}))
    assert peer.of("agent.model") == []


def test_a_replayed_init_with_the_resolved_id_sends_no_model_before_the_table():
    for mode in ("default", "plan"):
        adopted = fc.ClaudePeer(ClaudeAdapter(7, "ask", model="opus",
                                              agent_session_id=fc.SESSION))
        request = json.loads(adopted.take(adopted.adapter.adopt()).lines[0])
        out = adopted.take(adopted.adapter.on_line(fc.system_init(mode=mode), replayed=True))
        live = _running("ask")
        live_out = live.take(live.adapter.on_line(fc.system_init(mode=mode)))
        # the same types at the same indices as a live adapter that knows the table
        assert [(n, e.type) for n, e in enumerate(out.events, out.first_index)] == \
            [(n, e.type) for n, e in enumerate(live_out.events, live_out.first_index)]
        assert adopted.of("agent.model") == [] and adopted.adapter.model == "opus"
        out = adopted.take(adopted.adapter.on_line(
            fc.initialize_response(request["request_id"])))
        assert [e.type for e in out.events] == [] and adopted.adapter.model == "opus"


def test_a_held_model_id_that_differs_goes_out_with_the_initialize_answer():
    adopted = fc.ClaudePeer(ClaudeAdapter(7, "ask", model="sonnet",
                                          agent_session_id=fc.SESSION))
    request = json.loads(adopted.take(adopted.adapter.adopt()).lines[0])
    adopted.replay(fc.system_init())
    assert adopted.of("agent.model") == []
    out = adopted.take(adopted.adapter.on_line(fc.initialize_response(request["request_id"])))
    assert [(e.type, e.fields) for e in out.events] == [
        ("agent.model", {"model": "opus", "effort": None})]
    assert out.first_index == 0


def test_a_fresh_init_before_the_initialize_answer_waits_for_the_table():
    peer = _peer(model="sonnet")
    peer.take(peer.adapter.begin())
    out = peer.take(peer.adapter.on_line(fc.system_init()))
    assert out.events == [] and not peer.adapter.in_turn
    out = peer.take(peer.adapter.on_line(fc.initialize_response("mooring-1")))
    assert [(e.type, e.fields.get("model")) for e in out.events] == [
        ("agent.identified", "sonnet"), ("agent.model", "opus")]


def test_a_models_table_given_at_construction_maps_ids_at_once():
    peer = fc.ClaudePeer(ClaudeAdapter(7, "ask", model="opus", agent_session_id=fc.SESSION,
                                       models=fc.MODELS))
    peer.adapter.adopt()
    peer.replay(fc.system_init())
    assert peer.of("agent.model") == [] and peer.adapter.model == "opus"
    peer.replay(fc.system_init(model=fc.SONNET))
    assert [e.fields for e in peer.of("agent.model")] == [{"model": "sonnet", "effort": None}]


def test_set_mode_and_model_before_initialize_are_busy():
    peer = _peer()
    peer.take(peer.adapter.begin())
    for out in (peer.take(peer.adapter.set_mode("plan", "m1")),
                peer.take(peer.adapter.set_model("sonnet", "s1"))):
        assert out.lines == [] and out.acks[0]["reason"] == "busy"
    assert [w["request"]["subtype"] for w in peer.written] == ["initialize"]


def test_answered_ids_are_bounded_and_get_usage_is_dropped_once_answered():
    from wm_agent.adapters import claude
    peer = _running()
    peer.send(fc.usage_response(peer.requested("get_usage")))
    assert peer.adapter._own == {}
    for n in range(claude.ANSWERED_MAX + 5):
        peer.send(fc.bash(f"r{n}"))
        peer.take(peer.adapter.decide(f"r{n}", "allow", None, f"d{n}"))
    assert len(peer.adapter._answered) == claude.ANSWERED_MAX
    assert "r0" not in peer.adapter._answered
    assert f"r{claude.ANSWERED_MAX + 4}" in peer.adapter._answered


def test_a_rate_limit_event_without_windows_reads_its_own_utilization():
    peer = _running()
    peer.send(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": "allowed_warning", "rateLimitType": "seven_day", "resetsAt": 1796803200,
        "utilization": 0.82}}))
    assert peer.of("agent.usage")[-1].fields == {"windows": [
        {"kind": "seven_day", "used_percent": 82, "resets_at": 1796803200}]}
    peer.send(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": "allowed", "rateLimitType": "overage", "utilization": 0.1}}))
    assert len(peer.of("agent.usage")) == 1


def test_an_interrupted_turn_drops_the_queue_count():
    peer = _running()
    for n in (2, 3):
        assert peer.take(peer.adapter.prompt(f"queued {n}", f"a{n}")).acks[0]["queued"] is True
    peer.take(peer.adapter.interrupt("i1"))
    peer.send(fc.result("error_during_execution", True, None))
    assert not peer.adapter.in_turn
    out = peer.take(peer.adapter.prompt("fresh", "a4"))
    assert out.acks == [{"t": "ack", "ack": "a4", "ok": True}]
    assert "priority" not in json.loads(out.lines[0])
    assert [(e.type, e.fields) for e in out.events] == [("agent.turn_started", {"turn_id": 2})]
    peer.send(fc.system_init(), fc.result())
    assert [e.fields["turn_id"] for e in peer.of("agent.turn_ended")] == [1, 2]


def _task_lines(n: int, subject: str) -> list[str]:
    return [fc.assistant_tool_use(f"toolu_t{n}", "TaskCreate", {"subject": subject},
                                  f"msg_t{n}"),
            fc.tool_result(f"Task #{n} created successfully: {subject}", f"toolu_t{n}")]


def _transcript(session: str, lines: list[str]):
    path = (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / "-work-project"
            / f"{session}.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(line + "\n" for line in lines))
    return path


def _task_texts(peer: fc.ClaudePeer, session: str) -> list[list[str]]:
    return [[t["text"] for t in u["todos"]] for u in peer.items if u["id"] == f"tasks:{session}"]


def test_a_resumed_run_publishes_the_whole_task_list_or_none(monkeypatch):
    # The conversation it resumes made two tasks before this run.
    _transcript(fc.SESSION, _task_lines(1, "First") + _task_lines(2, "Second"))
    peer = _running()
    peer.send(*_task_lines(3, "Third"))
    assert _task_texts(peer, fc.SESSION) == [["First", "Second", "Third"]]
    # A task fed again (a replay to a remade adapter) is not a second one.
    peer.send(*_task_lines(1, "First"))
    assert _task_texts(peer, fc.SESSION) == [["First", "Second", "Third"]]

    # Too long a transcript to read: no list rather than a part of one.
    monkeypatch.setattr(claude, "TASKS_SEED_MAX_BYTES", 100)
    peer = _running()
    peer.send(*_task_lines(3, "Third"))
    assert _task_texts(peer, fc.SESSION) == []


def test_a_forked_run_seeds_the_list_of_the_conversation_its_init_names():
    fork = "00000000-0000-4000-8000-0000000000f1"
    _transcript(fork, _task_lines(1, "Copied"))
    peer = _peer()
    peer.start()
    peer.take(peer.adapter.prompt(fc.PROMPT, "a-prompt"))
    peer.send(fc.system_init(session=fork))
    peer.send(*_task_lines(2, "New"))
    assert _task_texts(peer, fork) == [["Copied", "New"]]
