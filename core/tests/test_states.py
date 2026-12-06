import uuid
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from wm_core import notify, states
from wm_core.states import Event, Marker, SessionView, apply_event

AT = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def view(**overrides) -> SessionView:
    base = {
        "id": 7, "machine_id": 1, "origin": "platform", "state": "running",
        "needs_input_kind": None, "markers": (), "generation": 1, "prompted": True,
        "title": None, "machine_name": "studio",
    }
    base.update(overrides)
    return SessionView(**base)


def ev(type_: str, *, generation: int = 1, agent_session_id: str | None = None, **fields):
    return Event(
        event_id=str(uuid.uuid4()), type=type_, at=AT, generation=generation,
        fields=fields, agent_session_id=agent_session_id,
    )


def apply_to(v: SessionView, effect: states.Effect, e: Event) -> SessionView:
    counted = v.state != "ended" and e.generation == v.generation
    hook = states.is_hook(e.type) and counted
    return replace(
        v, state=effect.state, needs_input_kind=effect.needs_input_kind, markers=effect.markers,
        last_error=effect.last_error, marker_seq=effect.marker_seq, saw_hook=v.saw_hook or hook,
        saw_identified=v.saw_identified or (e.type == "agent.identified" and counted),
    )


def step(v: SessionView, e: Event) -> SessionView:
    return apply_to(v, apply_event(v, e), e)


def run(v: SessionView, events: list[Event]) -> tuple[SessionView, list[notify.Notice]]:
    notices = []
    for e in events:
        effect = apply_event(v, e)
        notices.extend(effect.notices)
        v = apply_to(v, effect, e)
    return v, notices


def kinds(v: SessionView) -> list[str]:
    return [m.kind for m in v.markers]


def keys_of(v: SessionView, events: list[Event], tokens: list) -> list[str]:
    """An int names the event whose id keys the notice; a str is a per-generation kind."""
    return [
        notify.key_event(v.id, events[t].event_id) if isinstance(t, int)
        else notify.key_generation(v.id, v.generation, t)
        for t in tokens
    ]


def perm(key, tool="Bash", agent=None):
    return ev("PermissionRequest", call_key=key, tool_name=tool, agent_id=agent)


def post(key, tool="Bash", agent=None, type_="PostToolUse"):
    return ev(type_, call_key=key, tool_name=tool, agent_id=agent)


def note(kind, message="Claude needs your permission"):
    return ev("Notification", notification_type=kind, message=message)


def question(key, *qs, agent=None):
    items = [{"question": q, "options": ["Yes", "No"], "multi_select": False} for q in qs]
    return ev("PreToolUse", call_key=key, tool_name="AskUserQuestion", agent_id=agent,
              questions=items)


ASK = ev("wm.ask", text="Which branch?")

# (name, start view, events, expected (state, kind, marker kinds, notice key tokens))
CASES = [
    ("prompt_clears_every_marker_and_last_error",
     view(state="needs_input", last_error="boom"),
     [perm("k1"), ASK, ev("UserPromptSubmit")],
     ("running", None, [], [1])),
    ("permission_request_waits_silently",
     view(), [perm("k1")], ("needs_input", "permission", ["permission"], [])),
    ("permission_prompt_sends_the_message",
     view(), [perm("k1"), note("permission_prompt")],
     ("needs_input", "permission", ["permission"], [1])),
    ("post_tool_use_clears_the_permission",
     view(), [perm("k1"), note("permission_prompt"), post("k1")], ("running", None, [], [1])),
    ("permission_denied_needs_the_exact_key",
     view(), [perm("k1"), ev("PermissionDenied", call_key="k2", tool_name="Bash")],
     ("needs_input", "permission", ["permission"], [])),
    ("permission_denied_with_the_key_clears",
     view(), [perm("k1"), ev("PermissionDenied", call_key="k1", tool_name="Bash")],
     ("running", None, [], [])),
    ("question_marker_then_its_prompt",
     view(), [question("q1", "Which?"), perm("q1", tool="AskUserQuestion"),
              note("permission_prompt")],
     ("needs_input", "question", ["question"], [2])),
    ("other_pre_tool_use_is_recorded",
     view(state="idle"), [ev("PreToolUse", call_key="k1", tool_name="Bash")],
     ("idle", None, [], [])),
    ("stop_goes_idle", view(), [ev("Stop", background_tasks=0)], ("idle", None, [], [])),
    ("stop_clears_notify_and_question_keeps_permission",
     view(), [perm("k1"), question("q1", "Which?"), note("permission_prompt"),
              ev("Stop", background_tasks=0)],
     ("needs_input", "permission", ["permission"], [2])),
    ("stop_keeps_ask", view(), [ASK, ev("Stop", background_tasks=0)],
     ("needs_input", "ask", ["ask"], [0])),
    ("idle_prompt_repairs_running", view(), [note("idle_prompt", "waiting")],
     ("idle", None, [], [])),
    ("idle_prompt_clears_permission",
     view(), [perm("k1"), note("permission_prompt"), note("permission_prompt"),
              note("idle_prompt")],
     ("idle", None, [], [1])),
    ("idle_prompt_clears_notify",
     view(), [note("permission_prompt", "A sandboxed command needs network access"),
              note("idle_prompt")],
     ("idle", None, [], [0])),
    ("idle_prompt_after_a_quota_clear_goes_idle", view(state="idle"),
     [note("quota_auto_resume_stale"), note("idle_prompt")], ("idle", None, [], [0])),
    ("idle_prompt_in_idle_stays_idle", view(state="idle"), [note("idle_prompt")],
     ("idle", None, [], [])),
    ("quota_stale_opens_a_quota_marker", view(state="idle"),
     [note("quota_auto_resume_stale", "Auto-resume is stale")],
     ("needs_input", "quota", ["quota"], [0])),
    ("quota_disabled_opens_a_quota_marker", view(state="idle"),
     [note("quota_auto_resume_disabled", "Auto-resume is off")],
     ("needs_input", "quota", ["quota"], [0])),
    ("quota_fired_runs", view(state="idle"),
     [note("quota_auto_resume_stale"), note("quota_auto_resume_fired")],
     ("running", None, [], [0])),
    ("any_hook_event_clears_quota", view(state="idle"),
     [note("quota_auto_resume_stale"), ev("SubagentStop", agent_id="a1")],
     ("running", None, [], [0])),
    ("agent_events_keep_quota", view(state="idle"),
     [note("quota_auto_resume_stale"), ev("wm.meta", meta={"label": "x"})],
     ("needs_input", "quota", ["quota"], [0])),
    ("ask_replaces_an_open_ask", view(), [ASK, ev("wm.ask", text="Again?")],
     ("needs_input", "ask", ["ask"], [0, 1])),
    ("report_sends_once_per_generation", view(),
     [ev("wm.report", status="done", summary="All good", attachments=[])],
     ("running", None, [], ["report"])),
    ("meta_is_recorded", view(state="idle"), [ev("wm.meta", meta={"label": "x"})],
     ("idle", None, [], [])),
    ("unknown_events_are_recorded", view(state="idle"),
     [ev("SubagentStart", agent_id="a1"), note("elicitation_response", "accept")],
     ("idle", None, [], [])),
    ("a_hook_event_leaves_starting", view(state="starting"),
     [ev("PreToolUse", call_key="k1", tool_name="Bash")], ("running", None, [], [])),
    ("a_permission_before_the_start_result_is_kept", view(state="starting"), [perm("k1")],
     ("needs_input", "permission", ["permission"], [])),
    ("startup_timeout_opens_the_startup_marker", view(state="starting"),
     [ev("wm.startup_timeout")], ("needs_input", "startup", ["startup"], ["startup"])),
    ("a_dialog_wins_over_ask_for_the_kind", view(), [ASK, perm("k1")],
     ("needs_input", "permission", ["ask", "permission"], [0])),
]


@pytest.mark.parametrize(("name", "start", "events", "expected"), CASES, ids=[c[0] for c in CASES])
def test_state_table(name, start, events, expected):
    end, notices = run(start, events)
    state, kind, marker_kinds, tokens = expected
    assert (end.state, end.needs_input_kind, kinds(end)) == (state, kind, marker_kinds)
    assert [n.dedupe_key for n in notices] == keys_of(start, events, tokens)


def test_ask_survives_post_tool_use_stop_and_idle_prompt():
    v = view(state="running")
    v = step(v, ev("wm.ask", text="Which branch?"))
    for e in (ev("PostToolUse", call_key="k1", tool_name="Bash"), ev("Stop", background_tasks=0),
              ev("Notification", notification_type="idle_prompt")):
        v = step(v, e)
        assert (v.state, v.needs_input_kind, kinds(v)) == ("needs_input", "ask", ["ask"])
    v = step(v, ev("UserPromptSubmit"))
    assert (v.state, kinds(v)) == ("running", [])


def test_parallel_subagents_keep_separate_call_key_markers():
    v, _ = run(view(), [perm("k1", agent="a1"), perm("k2", agent="a2"), post("k1", agent="a1")])
    assert v.state == "needs_input"
    assert [(m.kind, m.call_key, m.agent_id) for m in v.markers] == [("permission", "k2", "a2")]


def test_updated_input_falls_back_to_oldest_same_agent_and_tool():
    v, _ = run(view(), [perm("k1", tool="ExitPlanMode"), perm("k2", tool="ExitPlanMode"),
                        post("k9", tool="ExitPlanMode")])
    assert [m.call_key for m in v.markers] == ["k2"]
    v = step(v, ev("PermissionDenied", call_key="k9", tool_name="ExitPlanMode"))
    assert [m.call_key for m in v.markers] == ["k2"]
    v = step(v, post("k2", tool="ExitPlanMode"))
    v = step(v, question("q1", "Which?"))
    assert kinds(v) == ["question"]
    v = step(v, post("q2", tool="AskUserQuestion"))
    assert (v.state, kinds(v)) == ("running", [])
    v, _ = run(view(), [perm("k1", tool="ExitPlanMode", agent="a1"),
                        post("k2", tool="ExitPlanMode", agent="a2")])
    assert kinds(v) == ["permission"]


def test_the_exact_call_key_is_tried_first():
    v, _ = run(view(), [perm("k1", tool="ExitPlanMode"), perm("k2", tool="ExitPlanMode"),
                        post("k2", tool="ExitPlanMode")])
    assert [m.call_key for m in v.markers] == ["k1"]


@pytest.mark.parametrize("tool", ["Bash", "Edit", "Write", "mcp__probe__ask"])
def test_an_auto_allowed_call_of_the_same_tool_never_clears_a_waiting_one(tool):
    # these tools' inputs are identical, so a PostToolUse with another key is
    # another call - one the mode allowed without a dialog
    v, _ = run(view(), [perm("k1", tool=tool), note("permission_prompt"), post("k2", tool=tool)])
    assert (v.state, v.needs_input_kind, [m.call_key for m in v.markers]) == (
        "needs_input", "permission", ["k1"])
    v = step(v, post("k1", tool=tool))
    assert (v.state, kinds(v)) == ("running", [])


def test_an_oversize_post_tool_use_clears_an_oversize_request():
    # a payload too large to read has no call key, tool or agent on either side
    oversize = ev("PermissionRequest", oversize=True)
    v, _ = run(view(), [perm("k1"), oversize, ev("PostToolUse", oversize=True)])
    assert [m.call_key for m in v.markers] == ["k1"]


def test_a_task_notification_prompt_is_not_owner_input():
    v = step(view(), ASK)
    v = step(v, ev("UserPromptSubmit", internal=True))
    assert (v.state, v.needs_input_kind, kinds(v)) == ("needs_input", "ask", ["ask"])
    v = step(view(state="idle"), ev("UserPromptSubmit", internal=True))
    assert (v.state, kinds(v)) == ("running", [])


def test_waiting_notify_is_cleared_by_the_next_tool_event():
    for type_ in ("PostToolUse", "PostToolUseFailure", "PermissionDenied"):
        v = step(view(), note("permission_prompt", "A sandboxed command needs network access"))
        assert (v.state, v.needs_input_kind) == ("needs_input", "notify")
        v = step(v, post("k1", type_=type_))
        assert (v.state, kinds(v)) == ("running", [])


def test_a_failed_tool_after_allow_clears_like_success():
    v, notices = run(view(), [perm("k1"), note("permission_prompt"),
                              post("k1", type_="PostToolUseFailure")])
    assert (v.state, kinds(v)) == ("running", [])
    assert len(notices) == 1


def test_elicitation_marker_and_its_result():
    elicit = ev("Elicitation", server_name="probe", message="Pick a color",
                elicitation_field={"name": "color", "kind": "enum",
                                   "values": ["red", "green"]})
    v, notices = run(view(), [elicit, note("elicitation_dialog", "Claude Code needs your input")])
    assert (v.state, v.needs_input_kind, kinds(v)) == ("needs_input", "elicitation",
                                                      ["elicitation"])
    (m,) = v.markers
    assert (m.call_key, m.tool_name, m.options, m.multi, m.notified) == (
        "probe", "enum", ("red", "green"), False, True)
    assert [(n.quote, n.dedupe_key, n.marker_id) for n in notices] == [
        ("Pick a color", notify.key_event(7, elicit.event_id), m.id)]
    v = step(v, ev("ElicitationResult", server_name="probe"))
    assert (v.state, kinds(v)) == ("running", [])
    v2, notices = run(v, [note("elicitation_response", "accept")])
    assert (v2.state, kinds(v2), notices) == ("running", [], [])

    v, notices = run(view(), [
        ev("PreToolUse", call_key="t1", tool_name="mcp__probe__ask_flag"),
        perm("t1", tool="mcp__probe__ask_flag"), note("permission_prompt"),
        ev("Elicitation", server_name="probe", message="Confirm?"),
    ])
    assert kinds(v) == ["elicitation"] and v.markers[0].multi is True
    assert len(notices) == 2
    v = step(v, ev("ElicitationResult", server_name="other"))
    assert kinds(v) == ["elicitation"]


def test_sandbox_permission_prompt_without_permission_request_enters_notify():
    v, notices = run(view(), [ev("PreToolUse", call_key="k1", tool_name="Bash"),
                              note("permission_prompt", "A sandboxed command needs network access")])
    assert (v.state, v.needs_input_kind, kinds(v)) == ("needs_input", "notify", ["notify"])
    assert v.markers[0].notified is True
    assert [(n.title, n.text, n.marker_id) for n in notices] == [
        ("⏸️ Needs input · Session 7", "A sandboxed command needs network access",
         v.markers[0].id)]
    v, notices = run(v, [note("permission_prompt")])
    assert notices == [] and kinds(v) == ["notify"]


def test_permission_request_for_ask_user_question_adds_no_permission_marker():
    events = [question("q1", "Deploy now?"), perm("q1", tool="AskUserQuestion"),
              perm("q1", tool="Other"), note("permission_prompt")]
    v, notices = run(view(), events)
    (m,) = v.markers
    assert (m.kind, m.call_key, m.options, m.multi) == ("question", "q1", ("Yes", "No"), False)
    assert [(n.quote, n.marker_id) for n in notices] == [("Deploy now?", m.id)]
    v, notices = run(view(), [question("q2", "One?", "Two?"), note("permission_prompt")])
    assert (v.markers[0].options, v.markers[0].multi) == ((), True)
    assert [q.text for q in v.markers[0].questions] == ["One?", "Two?"]
    assert [n.quote for n in notices] == ["One?\nTwo?"]


def test_stop_with_background_subagents_changes_nothing():
    v = step(view(), ev("Stop", background_tasks=2))
    assert (v.state, kinds(v)) == ("running", [])
    v, _ = run(view(), [question("q1", "Which?"), note("permission_prompt", "x")])
    v = step(v, note("permission_prompt"))
    v = step(v, ev("Stop", background_tasks=1))
    assert (v.state, kinds(v)) == ("needs_input", ["question"])


def test_rate_limit_stop_failure_is_silent_paused():
    e = ev("StopFailure", error="rate_limit")
    effect = apply_event(step(view(), ASK), e)
    assert (effect.state, effect.markers, effect.last_error) == ("idle", (), "usage_limit")
    (n,) = effect.notices
    assert (n.kind, n.title, n.silent, n.dedupe_key) == (
        "paused", "💤 Paused at the usage limit · Session 7", True, notify.key_event(7, e.event_id))


def test_other_stop_failure_sends_failed():
    e = ev("StopFailure", error="server_error")
    effect = apply_event(step(view(), perm("k1")), e)
    assert (effect.state, effect.markers, effect.last_error) == ("idle", (), "server_error")
    (n,) = effect.notices
    assert (n.kind, n.title, n.text, n.silent, n.dedupe_key) == (
        "failed", "❌ Stopped on an error · Session 7", "Anthropic's servers had a problem.", False,
        notify.key_event(7, e.event_id))


def test_an_external_stop_failure_sends_no_failed_message():
    # external sessions get no "failed"; the state still follows the event
    effect = apply_event(step(view(origin="external"), perm("k1")),
                         ev("StopFailure", error="server_error"))
    assert (effect.state, effect.markers, effect.last_error, effect.notices) == (
        "idle", (), "server_error", ())


def test_two_permission_prompts_in_one_generation_both_notify():
    events = [perm("k1"), note("permission_prompt"), post("k1"), perm("k3"),
              note("permission_prompt")]
    _, notices = run(view(id=7), events)
    assert [n.dedupe_key for n in notices] == [
        f"platform:7:e:{events[1].event_id}", f"platform:7:e:{events[4].event_id}"]


def test_two_open_dialogs_each_get_their_own_message_oldest_first():
    events = [perm("k1", agent="a1"), perm("k2", agent="a2"), note("permission_prompt"),
              note("permission_prompt"), note("permission_prompt")]
    v, notices = run(view(), events)
    assert [(n.marker_id, n.dedupe_key) for n in notices] == [
        (1, notify.key_event(7, events[2].event_id)), (2, notify.key_event(7, events[3].event_id))]
    assert [m.notified for m in v.markers] == [True, True]


def test_clear_closes_the_dialogs_a_terminal_answer_leaves_open():
    """A dialog answered "No" in the terminal fires no hook; `/clear` then starts a
    conversation with no dialog on screen."""
    elicit = ev("Elicitation", server_name="s", message="m")
    opened, _ = run(view(), [
        ASK, perm("k1"), question("q1", "Which?"), elicit,
        note("permission_prompt", "A sandboxed command needs network access")])
    assert kinds(opened) == ["ask", "permission", "question", "elicitation"]
    for e in (ev("SessionEnd", reason="clear"), ev("SessionStart", source="clear")):
        v = step(opened, e)
        assert (v.state, v.needs_input_kind, kinds(v)) == (
            "needs_input", "elicitation", ["ask", "elicitation"]), e.type
    v, _ = run(view(), [perm("k1"), ev("SessionEnd", reason="clear"),
                        ev("SessionStart", source="clear")])
    assert (v.state, kinds(v)) == ("idle", [])
    v = step(view(), note("permission_prompt", "A sandboxed command"))
    assert kinds(v) == ["notify"]
    assert (step(v, ev("SessionStart", source="clear")).state, kinds(step(
        v, ev("SessionEnd", reason="clear")))) == ("idle", [])
    for e in (ev("SessionEnd", reason="other"), ev("SessionStart", source="compact")):
        assert kinds(step(opened, e)) == kinds(opened)
    ext = view(origin="external", generation=0)
    opened = step(ext, ev("PermissionRequest", generation=0, call_key="k1", tool_name="Bash"))
    for e in (ev("SessionEnd", generation=0, reason="clear"),
              ev("SessionStart", generation=0, source="clear")):
        assert kinds(step(opened, e)) == ["permission"]


def test_one_end_notifies_once_per_generation():
    assert notify.ended(view(id=7, generation=2), "crashed").dedupe_key == "platform:7:g2:end"
    assert notify.ended(view(origin="external"), "exited") is None
    assert notify.ended(view(), "stopped") is None


def test_permission_message_waits_for_permission_prompt():
    effect = apply_event(view(), perm("k1", tool="Edit"))
    assert effect.notices == () and effect.markers[0].notified is False
    v, notices = run(view(), [perm("k1", tool="Edit"), note("permission_prompt"),
                              note("permission_prompt")])
    assert [(n.kind, n.title, n.text, n.marker_id, n.facts) for n in notices] == [
        ("needs_input", "⏸️ Needs your OK · Session 7", "Claude wants to use Edit.", 1, ("studio",))]
    assert v.markers[0].notified is True


def test_marker_ids_are_never_reused_in_a_session():
    v = step(view(), perm("k1"))
    assert [m.id for m in v.markers] == [1]
    v = step(v, post("k1"))
    effect = apply_event(v, perm("k2"))
    assert [m.id for m in effect.markers] == [2] and effect.marker_seq == 2
    assert states.next_marker_id(view(marker_seq=5)) == 6


def test_events_of_an_old_generation_and_of_an_ended_session_are_recorded_only():
    start = step(view(generation=2), ev("wm.ask", generation=2, text="Q?"))
    for v, e in ((start, ev("UserPromptSubmit", generation=1, agent_session_id="c1")),
                 (replace(start, state="ended"), ev("UserPromptSubmit", generation=2))):
        effect = apply_event(v, e)
        assert (effect.state, effect.needs_input_kind, effect.markers, effect.marker_seq) == (
            v.state, v.needs_input_kind, v.markers, v.marker_seq)
        assert (effect.start_result, effect.notices, effect.agent_session_id) == (
            False, (), None)
        assert (effect.end_reason, effect.exit_status) == (None, None)


def test_session_start_prompted_or_not_clear_and_compact():
    for source in ("startup", "resume", "fork"):
        assert step(view(state="starting", prompted=True),
                    ev("SessionStart", source=source)).state == "running"
        assert step(view(state="starting", prompted=False),
                    ev("SessionStart", source=source)).state == "idle"
    assert step(view(state="running"), ev("SessionStart", source="clear")).state == "idle"
    assert step(view(state="starting"), ev("SessionStart", source="compact")).state == "running"
    assert step(view(state="idle"), ev("SessionStart", source="compact")).state == "idle"
    v = step(view(), ASK)
    v = step(v, ev("SessionStart", source="clear"))
    assert (v.state, kinds(v)) == ("needs_input", ["ask"])
    effect = apply_event(view(state="starting"),
                         ev("SessionStart", source="startup", agent_session_id="c-new"))
    assert (effect.start_result, effect.agent_session_id) == (True, "c-new")


def test_idle_prompt_never_clears_ask_or_elicitation():
    v, _ = run(view(), [ASK, perm("k1"), note("idle_prompt")])
    assert (v.state, v.needs_input_kind, kinds(v)) == ("needs_input", "ask", ["ask"])
    v, _ = run(view(), [perm("k1"), ev("Elicitation", server_name="s", message="m"),
                        note("idle_prompt")])
    assert (v.needs_input_kind, kinds(v)) == ("elicitation", ["permission", "elicitation"])
    effect = apply_event(step(view(), ASK), note("idle_prompt"))
    assert effect.notices == ()


def test_wm_ended_reason_uses_stop_requested_and_exit_status():
    cases = [
        (view(stop_requested=True), {"exit_status": 1, "pane_dead": True}, "stopped", 1),
        (view(), {"exit_status": 0, "pane_dead": True}, "exited", 0),
        (view(), {"exit_status": 137, "pane_dead": True}, "crashed", 137),
        (view(origin="external", generation=0), {"pid_gone": True}, "exited", None),
    ]
    for v, fields, reason, status in cases:
        v = step(v, ev("wm.ask", generation=v.generation, text="Q?"))
        effect = apply_event(v, ev("wm.ended", generation=v.generation, **fields))
        assert (effect.state, effect.end_reason, effect.exit_status) == ("ended", reason, status)
        assert (effect.markers, effect.needs_input_kind) == ((), None)
        assert (effect.start_result, effect.notices) == (False, ())
    assert states.end_reason_for(None, False, False) == "crashed"
    assert states.end_reason_for(0, True, False) == "stopped"


def test_end_reason_for_handoff():
    assert "handed_off" in states.END_REASONS
    for status in (0, 1, 137, None):
        assert states.end_reason_for(status, True, True) == "handed_off", status
    assert states.end_reason_for(0, False, False) == "exited"
    v = view(stop_requested=True, handoff_requested=True)
    effect = apply_event(v, ev("wm.ended", exit_status=1, pane_dead=True))
    assert (effect.state, effect.end_reason, effect.exit_status) == ("ended", "handed_off", 1)
    assert effect.notices == ()
    # an external row never hands off: its process ended on its own
    ext = view(origin="external", generation=0, handoff_requested=True)
    assert apply_event(ext, ev("wm.ended", generation=0, pid_gone=True)).end_reason == "exited"


def test_external_session_end_rekeys_on_clear_and_ends_otherwise():
    ext = view(origin="external", generation=0, state="idle")
    for reason in ("clear", "resume"):
        effect = apply_event(ext, ev("SessionEnd", generation=0, reason=reason))
        assert (effect.state, effect.end_reason, effect.notices) == ("idle", None, ())
    effect = apply_event(ext, ev("SessionEnd", generation=0, reason="prompt_input_exit"))
    assert (effect.state, effect.end_reason, effect.exit_status, effect.notices) == (
        "ended", "exited", None, ())
    effect = apply_event(view(state="idle"), ev("SessionEnd", reason="other"))
    assert (effect.state, effect.end_reason) == ("idle", None)


def test_startup_marker_is_cleared_by_any_hook_event():
    for e in (ev("PreToolUse", call_key="k", tool_name="Bash"), note("elicitation_response"),
              ev("SessionStart", source="startup"), ev("SubagentStop", agent_id="a")):
        start = view(state="starting")
        timeout = ev("wm.startup_timeout")
        effect = apply_event(start, timeout)
        assert effect.start_result is False
        (n,) = effect.notices
        assert (n.text, n.dedupe_key) == (
            "Claude did not start on studio. Check that it is signed in there.",
            "platform:7:g1:startup")
        v = apply_to(start, effect, timeout)
        assert (v.state, v.needs_input_kind) == ("needs_input", "startup")
        v = step(v, e)
        assert (v.state, kinds(v)) == ("running", [])
    v, _ = run(view(state="starting"), [ev("wm.startup_timeout"), ev("wm.meta", meta={})])
    assert kinds(v) == ["startup"]
    v, _ = run(view(state="starting"), [ev("wm.startup_timeout"),
                                        ev("wm.ended", exit_status=1, pane_dead=True)])
    assert (v.state, kinds(v)) == ("ended", [])


def test_startup_timeout_after_a_hook_event_is_recorded_only():
    v = view(state="running", saw_hook=True)
    effect = apply_event(v, ev("wm.startup_timeout"))
    assert (effect.state, effect.markers, effect.notices, effect.start_result) == (
        "running", (), (), False)


def test_markers_round_trip_through_rows():
    # `states.Marker`: test_events reloads `states`, and the reloaded `markers_from_rows` builds
    # the reloaded class
    markers = (
        states.Marker(id=1, kind="permission", call_key="k1", agent_id="a1", tool_name="Bash",
                      options=(), multi=False, notified=False),
        states.Marker(id=3, kind="question", call_key="q1", agent_id=None,
                      tool_name="AskUserQuestion", options=("Yes", "No"), multi=False,
                      notified=True, text="Deploy now?"),
    )
    rows = states.markers_to_rows(markers)
    assert rows[1]["options"] == ["Yes", "No"]
    assert states.markers_from_rows(rows) == markers
    assert states.markers_from_rows([]) == ()


def test_kind_of_prefers_the_newest_dialog():
    ask = Marker(5, "ask", None, None, None, (), False, True)
    perm_m = Marker(2, "permission", "k", None, "Bash", (), False, False)
    assert states.kind_of((ask, perm_m)) == "permission"
    assert states.kind_of((ask,)) == "ask"
    assert states.kind_of(()) is None


def test_an_idle_reminder_on_an_idle_session_is_not_activity():
    # a read row must not turn unread on Claude Code's idle Notification
    idle = view(state="idle")
    assert apply_event(idle, ev("Notification", notification_type="idle_prompt",
                                message="waiting")).activity is False
    # A Notification that changes the session, and any other event, still is.
    assert apply_event(view(), ev("Notification", notification_type="idle_prompt")).activity
    assert apply_event(idle, ev("Notification", notification_type="permission_prompt",
                                message="Allow?")).activity
    assert apply_event(idle, ev("UserPromptSubmit")).activity


# --- agent events (the headless engine) ---------------------------------------------------------


def approval(request_id="r1", options=("allow", "deny"), tool="Bash", **over):
    return ev("agent.approval", request_id=request_id, kind="command", tool_name=tool,
              call_key="ck", options=list(options), **over)


def agent_question(request_id="q1", *texts):
    items = [{"question": t, "header": None, "options": ["Yes", "No"], "multi": False}
             for t in texts or ("Which?",)]
    return ev("agent.question", request_id=request_id, questions=items)


SESSION = "3f2b7c1e-5d4a-4b8e-9c61-0a1b2c3d4e5f"


def identified(**over):
    fields = {"agent": "claude", "agent_session_id": SESSION, "model": "opus", "effort": "high",
              "mode": "auto_edit", "capabilities": {"chat": True}, "agent_version": "2.1.0"}
    fields.update(over)
    return ev("agent.identified", **fields)


def test_is_hook_names_only_claude_hook_records():
    assert states.is_hook("PreToolUse") and states.is_hook("Stop")
    assert not any(states.is_hook(t) for t in ("wm.ask", "agent.turn_started", "core.x"))


def test_agent_events_do_not_count_as_hooks():
    start = view(state="starting")
    v = step(start, ev("wm.startup_timeout"))
    assert kinds(v) == ["startup"]
    v = step(v, ev("agent.turn_started", turn_id="t1"))
    assert (v.state, kinds(v), v.saw_hook) == ("needs_input", ["startup"], False)
    # a later startup timeout is therefore still recorded as a marker
    assert kinds(step(replace(v, markers=()), ev("wm.startup_timeout"))) == ["startup"]


def test_identified_idles_a_session_not_given_a_prompt_and_runs_a_prompted_one():
    for prompted, state in ((False, "idle"), (True, "running")):
        v = step(view(state="starting", prompted=prompted), identified())
        assert (v.state, v.markers) == (state, ())


def test_identified_clears_the_startup_marker():
    v = step(view(state="starting"), ev("wm.startup_timeout"))
    assert kinds(v) == ["startup"]
    v = step(v, identified())
    assert (v.state, kinds(v)) == ("running", [])


def test_identified_stores_what_it_names():
    effect = apply_event(view(state="starting"), identified())
    assert effect.identity == {
        "agent": "claude", "model": "opus", "effort": "high", "permission_mode": "auto_edit",
        "capabilities": {"chat": True}}
    assert effect.agent_session_id == SESSION


@pytest.mark.parametrize("over", [{"agent": "Codex"}, {"agent": "1x"}, {"agent": "a b"},
                                  {"agent": "a" * 33}, {"mode": "bypassPermissions"},
                                  {"mode": "default"}, {"mode": "Plan"}])
def test_identified_with_a_bad_agent_name_or_mode_is_unreadable(over):
    # core rejects the event (`events._UNREADABLE`) instead of writing the value to the row
    with pytest.raises(ValueError):
        apply_event(view(state="starting"), identified(**over))


def test_identified_accepts_any_agent_name_and_every_mode():
    for mode in states.PERMISSION_MODES:
        effect = apply_event(view(state="starting"), identified(mode=mode))
        assert effect.identity["permission_mode"] == mode
    assert states.PERMISSION_MODES == ("ask", "auto_edit", "plan", "auto", "allowed_only", "full")
    # an agent is what a Mac reports: only the shape of its name is checked here
    for agent in ("claude", "codex", "hermes", "open-code", "a" * 32):
        effect = apply_event(view(state="starting"), identified(agent=agent))
        assert effect.identity["agent"] == agent
    assert not hasattr(states, "AGENTS")


@pytest.mark.parametrize("agent, bad", [
    ("claude", "sess-1"), ("claude", ""), ("claude", "3f2b7c1e-5d4a-4b8e-9c61-0a1b2c3d4e5"),
    ("codex", "-flag"), ("codex", "a b"), ("codex", "x" * 129), ("codex", "a/b"),
])
def test_an_agent_event_with_a_misshapen_session_id_is_unreadable(agent, bad):
    starting = view(state="starting", agent=agent)
    with pytest.raises(ValueError):
        apply_event(starting, identified(agent=agent, agent_session_id=bad))
    # the envelope of every agent.* event is held to the same shape, by the session's agent
    with pytest.raises(ValueError):
        apply_event(starting, ev("agent.turn_started", agent_session_id=bad, turn_id="t1"))
    # a hook event is Claude's own record: not checked here
    apply_event(starting, ev("SessionStart", source="startup", agent_session_id=bad))


def test_agent_session_id_shapes_that_are_readable():
    uuid_id = "3F2B7C1E-5D4A-4B8E-9C61-0A1B2C3D4E5F"
    apply_event(view(state="starting"), identified(agent_session_id=uuid_id))
    for good in ("thr_9", "019f-aa:bb.cc", "x" * 128, "7"):
        apply_event(view(state="starting", agent="codex"),
                    identified(agent="codex", agent_session_id=good))
        apply_event(view(state="running", agent="codex"),
                    ev("agent.turn_started", agent_session_id=good, turn_id="t1"))
    # the agent an identified event names is the one its id is checked against
    apply_event(view(state="starting", agent="claude"),
                identified(agent="codex", agent_session_id="thr_9"))
    with pytest.raises(ValueError):
        apply_event(view(state="starting", agent="codex"),
                    identified(agent="claude", agent_session_id="thr_9"))


def test_a_startup_timeout_after_identified_is_recorded_only():
    # the agent spools identified before it updates its map, so the timeout can come second
    v = step(view(state="starting"), identified())
    assert v.saw_identified is True
    effect = apply_event(v, ev("wm.startup_timeout"))
    assert (effect.state, effect.markers, effect.notices, effect.start_result) == (
        v.state, (), (), False)


def test_identified_mode_is_stored():
    effect = apply_event(view(state="starting"), identified(mode="plan"))
    assert effect.identity["permission_mode"] == "plan"
    # a field the adapter does not know stays out, so it never erases a stored value
    effect = apply_event(view(state="starting"),
                         identified(model=None, effort=None, mode=None, capabilities=None))
    assert effect.identity == {"agent": "claude"}


def test_agent_mode_stores_mode():
    for state in ("starting", "idle", "running"):
        effect = apply_event(view(state=state), ev("agent.mode", mode="plan"))
        assert effect.identity == {"permission_mode": "plan"}
        assert (effect.state, effect.markers, effect.notices) == (state, (), ())
    for bad in ({"mode": "bypassPermissions"}, {"mode": None}, {}):
        with pytest.raises(ValueError):
            apply_event(view(), ev("agent.mode", **bad))


def test_agent_model_stores_model_and_effort():
    effect = apply_event(view(), ev("agent.model", model="sonnet", effort="high"))
    assert effect.identity == {"model": "sonnet", "effort": "high"}
    # no effort in the event: the stored effort stays
    effect = apply_event(view(), ev("agent.model", model="haiku"))
    assert effect.identity == {"model": "haiku"}
    for bad in ({"model": ""}, {"model": None}, {}):
        with pytest.raises(ValueError):
            apply_event(view(), ev("agent.model", **bad))


def usage(*windows, **over):
    return ev("agent.usage", windows=list(windows), **over)


def test_agent_usage_changes_no_state():
    five = {"kind": "five_hour", "used_percent": 42, "resets_at": 1_800_000_000}
    seven = {"kind": "seven_day", "used_percent": 7, "resets_at": None}
    for state in ("starting", "idle", "running", "needs_input"):
        effect = apply_event(view(state=state), usage(five, seven))
        assert effect.usage == (five, seven)
        assert (effect.state, effect.markers, effect.notices, effect.identity) == (
            state, (), (), None)
        assert effect.activity is False
        assert effect.agent_session_id is None and effect.last_error is None


def test_agent_usage_keeps_only_the_known_windows():
    five = {"kind": "five_hour", "used_percent": 1.5, "resets_at": 5}
    assert apply_event(view(), usage(five, {"kind": "seven_day_opus", "used_percent": 3,
                                             "resets_at": 1})).usage == (five,)
    assert apply_event(view(), usage()).usage is None
    for bad in ({"kind": "five_hour", "used_percent": "9", "resets_at": None},
                {"kind": "five_hour", "used_percent": True, "resets_at": None},
                {"kind": "five_hour", "used_percent": float("nan"), "resets_at": None},
                {"kind": "five_hour", "used_percent": 100.5, "resets_at": None},
                {"kind": "seven_day", "used_percent": -1, "resets_at": None},
                {"kind": "five_hour", "used_percent": 9, "resets_at": "soon"}):
        with pytest.raises(ValueError):
            apply_event(view(), usage(bad))
    with pytest.raises(TypeError):
        apply_event(view(), ev("agent.usage", windows="x"))


def test_agent_mode_during_needs_input_keeps_marker():
    v = step(view(), perm("k1"))
    assert (v.state, kinds(v)) == ("needs_input", ["permission"])
    for event in (ev("agent.mode", mode="auto"), ev("agent.model", model="opus"), usage()):
        effect = apply_event(v, event)
        assert (effect.state, effect.needs_input_kind, effect.markers) == (
            "needs_input", "permission", v.markers)
        assert effect.notices == ()


def test_turn_started_runs_and_clears_markers_and_the_last_error():
    v, _ = run(view(state="needs_input", last_error="server_error"),
               [approval(), agent_question("q1")])
    assert kinds(v) == ["permission", "question"]
    v = step(v, ev("agent.turn_started", turn_id="t2"))
    assert (v.state, v.markers, v.needs_input_kind, v.last_error) == ("running", (), None, None)


def test_approval_opens_a_permission_marker_keyed_by_request_id():
    e = approval("r7", options=("allow", "allow_always", "deny"))
    effect = apply_event(view(), e)
    assert (effect.state, effect.needs_input_kind) == ("needs_input", "permission")
    (m,) = effect.markers
    assert (m.kind, m.request_id, m.tool_name, m.call_key, m.options) == (
        "permission", "r7", "Bash", "ck", ("allow", "allow_always", "deny"))
    (n,) = effect.notices
    assert (n.kind, n.dedupe_key, n.marker_id) == (
        "needs_input", notify.key_event(7, e.event_id), m.id)
    assert n.text == "Claude wants to use Bash."


def test_an_approval_repeating_an_open_request_id_adds_no_second_marker():
    v = step(view(), approval("r1"))
    effect = apply_event(v, approval("r1"))
    assert (len(effect.markers), effect.notices) == (1, ())


def test_question_opens_a_question_marker_with_its_questions():
    e = agent_question("q9", "One?", "Two?")
    effect = apply_event(view(), e)
    assert (effect.state, effect.needs_input_kind) == ("needs_input", "question")
    (m,) = effect.markers
    assert (m.kind, m.request_id, m.tool_name, m.multi, m.text) == (
        "question", "q9", "AskUserQuestion", True, "One?\nTwo?")
    assert [(q.text, q.options, q.multi) for q in m.questions] == [
        ("One?", ("Yes", "No"), False), ("Two?", ("Yes", "No"), False)]
    (n,) = effect.notices
    assert (n.kind, n.quote) == ("needs_input", "One?\nTwo?")
    single = apply_event(view(), agent_question("q2", "Only?")).markers[0]
    assert (single.options, single.multi) == (("Yes", "No"), False)


def test_resolved_closes_its_marker_and_runs_unless_another_is_open():
    v, _ = run(view(), [approval("r1"), approval("r2")])
    v = step(v, ev("agent.resolved", request_id="r1", decision="allow"))
    assert (v.state, [m.request_id for m in v.markers]) == ("needs_input", ["r2"])
    v = step(v, ev("agent.resolved", request_id="r2", decision="deny"))
    assert (v.state, v.markers, v.needs_input_kind) == ("running", (), None)


def test_resolved_for_unknown_request_is_recorded_only():
    v = step(view(), approval("r1"))
    effect = apply_event(v, ev("agent.resolved", request_id="nope", decision="cancelled"))
    assert (effect.state, effect.markers, effect.notices) == (v.state, v.markers, ())
    idle = view(state="idle")
    effect = apply_event(idle, ev("agent.resolved", request_id="nope", decision="allow"))
    assert (effect.state, effect.markers) == ("idle", ())


def test_approval_then_turn_end_closes_marker():
    v = step(view(), approval("r1"))
    v = step(v, ev("agent.turn_ended", turn_id="t1", status="interrupted", error_class=None,
                   resets_at=None))
    assert (v.state, v.markers, v.needs_input_kind) == ("idle", (), None)
    # the late resolve of that request changes nothing
    assert step(v, ev("agent.resolved", request_id="r1", decision="cancelled")).state == "idle"


def test_a_completed_turn_end_is_silent():
    effect = apply_event(view(), ev("agent.turn_ended", turn_id="t1", status="completed",
                                    error_class=None, resets_at=None))
    assert (effect.state, effect.notices, effect.last_error) == ("idle", (), None)


def test_a_failed_turn_end_writes_the_failed_notice():
    e = ev("agent.turn_ended", turn_id="t1", status="failed", error_class="transient",
           resets_at=None)
    effect = apply_event(step(view(), approval("r1")), e)
    assert (effect.state, effect.markers, effect.last_error) == ("idle", (), "transient")
    (n,) = effect.notices
    assert (n.kind, n.silent, n.dedupe_key) == ("failed", False, notify.key_event(7, e.event_id))
    assert apply_event(view(origin="external"), e).notices == ()


def test_a_limit_turn_end_writes_the_paused_notice_with_the_reset():
    resets = int(datetime(2026, 11, 20, 18, 30, tzinfo=UTC).timestamp())
    e = ev("agent.turn_ended", turn_id="t1", status="failed", error_class="limit",
           resets_at=resets)
    effect = apply_event(view(), e)
    assert (effect.state, effect.last_error) == ("idle", "usage_limit")
    (n,) = effect.notices
    assert (n.kind, n.silent, n.dedupe_key) == ("paused", True, notify.key_event(7, e.event_id))
    assert "13:30" in n.text  # 18:30 UTC on the owner's New York clock
    bare = apply_event(view(), ev("agent.turn_ended", turn_id="t1", status="failed",
                                  error_class="limit", resets_at=None))
    assert bare.notices[0].text == "It can go on after the limit resets, or on another account."


def test_markers_with_a_request_id_round_trip_through_rows():
    markers = (states.Marker(id=2, kind="permission", call_key="ck", agent_id=None,
                             tool_name="Bash", options=("allow", "deny"), multi=False,
                             notified=True, request_id="r1"),)
    rows = states.markers_to_rows(markers)
    assert rows[0]["request_id"] == "r1"
    assert states.markers_from_rows(rows) == markers
    old = [{k: v for k, v in rows[0].items() if k != "request_id"}]
    assert states.markers_from_rows(old)[0].request_id is None
