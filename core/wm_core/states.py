"""Session state mapping (spec 8): the effect of one event on one session.

`apply_event` is pure: C3 loads a `SessionView`, applies the returned `Effect` and writes its
notices in the event's transaction.

The `fields` contract. `Event.fields` is the hook allowlist as A2 normalized it ("The `fields`
allowlist" in Task A2). These are the only names read here; any other key (`oversize`, `signal`,
`blob_missing`) is ignored.
- Hook events: `notification_type`, `message`, `transcript_path`, `source` (SessionStart),
  `reason` (SessionEnd), `call_key`, `agent_id`, `tool_name`, `is_interrupt`, `server_name`
  (Elicitation, ElicitationResult - the server name is the key, there is no elicitation id),
  `internal` (UserPromptSubmit only: true for the `<task-notification>` prompt Claude Code injects
  when a background subagent finishes - not owner input), `background_tasks` (int: the count of
  the payload's subagent or workflow `background_tasks` entries), `error` (StopFailure),
  `questions` (AskUserQuestion only: `[{"question": str, "options": [str], "multi_select": bool}]`),
  `elicitation_field` (`{"name": str, "kind": "enum" | "boolean", "values": [str]}`, absent when
  the schema is not one such field).
- Agent events: `exit_status`, `pane_dead`, `pid_gone` (`wm.ended`), `text` (`wm.ask`), `status`,
  `summary`, `attachments` (`wm.report`), `meta` (`wm.meta`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from wm_core import notify
from wm_core.notify import Notice

NEEDS_INPUT_KINDS = ("permission", "question", "elicitation", "notify", "ask", "startup", "quota")
DIALOG_KINDS = ("permission", "question", "elicitation", "notify")
END_REASONS = ("stopped", "exited", "crashed", "vanished", "rebooted", "start_failed")

_TOOL_KINDS = ("permission", "question")
_QUOTA_OPEN = ("quota_auto_resume_stale", "quota_auto_resume_disabled")
_DIALOG_PROMPTS = ("permission_prompt", "elicitation_dialog", "elicitation_url_dialog")
# Kinds a dialog answered in the terminal leaves open, since no hook reports it (spike row 6).
_UNREPORTED = ("permission", "question", "notify")
# The tools whose PostToolUse input differs from their request's (spike row 3), so their call
# key cannot match; every other tool's input is identical.
_INPUT_CHANGES = ("AskUserQuestion", "ExitPlanMode")
_UNCHANGED = None


@dataclass(frozen=True)
class Marker:
    id: int
    kind: str
    call_key: str | None
    agent_id: str | None
    tool_name: str | None
    options: tuple[str, ...]
    multi: bool
    notified: bool
    text: str | None = None  # a question's message, sent later at its `permission_prompt`


@dataclass(frozen=True)
class SessionView:
    id: int
    machine_id: int
    origin: str
    state: str
    needs_input_kind: str | None
    markers: tuple[Marker, ...]
    generation: int
    prompted: bool
    title: str | None
    machine_name: str = ""
    last_error: str | None = None
    stop_requested: bool = False
    marker_seq: int = 0
    saw_hook: bool = False


@dataclass(frozen=True)
class Event:
    event_id: str
    type: str
    at: datetime
    generation: int
    fields: dict
    claude_session_id: str | None = None


@dataclass(frozen=True)
class Effect:
    state: str
    needs_input_kind: str | None
    markers: tuple[Marker, ...]
    last_error: str | None
    end_reason: str | None
    exit_status: int | None
    start_result: bool
    claude_session_id: str | None
    notices: tuple[Notice, ...]
    marker_seq: int = 0
    # False for a Notification that changed nothing (Claude Code's idle reminder on an idle
    # session): it is not activity, so `last_activity_at` stays and a read row stays read.
    activity: bool = True


def kind_of(markers: tuple[Marker, ...]) -> str | None:
    """The kind a reply or a button must respect: a dialog on screen wins over ask/startup/quota."""
    dialog = [m for m in markers if m.kind in DIALOG_KINDS]
    pool = dialog or list(markers)
    return max(pool, key=lambda m: m.id).kind if pool else None


def end_reason_for(exit_status: int | None, stop_requested: bool) -> str:
    if stop_requested:
        return "stopped"
    return "exited" if exit_status == 0 else "crashed"


def next_marker_id(view: SessionView) -> int:
    """Ids are never reused in a session, so a stale button can never answer a newer dialog."""
    return view.marker_seq + 1


def markers_to_rows(markers) -> list[dict]:
    return [
        {
            "id": m.id, "kind": m.kind, "call_key": m.call_key, "agent_id": m.agent_id,
            "tool_name": m.tool_name, "options": list(m.options), "multi": m.multi,
            "notified": m.notified, "text": m.text,
        }
        for m in markers
    ]


def markers_from_rows(rows: list[dict]) -> tuple[Marker, ...]:
    return tuple(
        Marker(
            id=int(r["id"]), kind=r["kind"], call_key=r.get("call_key"),
            agent_id=r.get("agent_id"), tool_name=r.get("tool_name"),
            options=tuple(r.get("options") or ()), multi=bool(r.get("multi")),
            notified=bool(r.get("notified")), text=r.get("text"),
        )
        for r in rows
    )


def _settle(state: str, target: str | None, markers: list[Marker]) -> tuple[str, str | None]:
    """Rule 16: open markers mean `needs_input`; otherwise the rule's target state, or the old
    state when the rule names none (`starting` and a marker-less `needs_input` become `running`)."""
    if markers:
        return "needs_input", kind_of(tuple(markers))
    if target is not _UNCHANGED:
        return target, None
    return ("running" if state in ("starting", "needs_input") else state), None


class _Step:
    """One event's work on a copy of the view's markers."""

    def __init__(self, view: SessionView, event: Event):
        self.view = view
        self.event = event
        self.fields = event.fields
        self.markers = list(view.markers)
        self.seq = view.marker_seq
        self.target: str | None = _UNCHANGED
        self.last_error = view.last_error
        self.notices: list[Notice] = []

    def current(self) -> SessionView:
        state, kind = _settle(self.view.state, self.target, self.markers)
        return replace(self.view, state=state, needs_input_kind=kind,
                       markers=tuple(self.markers), marker_seq=self.seq)

    def add(self, kind: str, *, call_key=None, agent_id=None, tool_name=None, options=(),
            multi=False, notified=False, text=None) -> Marker:
        marker = Marker(id=next_marker_id(self.current()), kind=kind, call_key=call_key,
                        agent_id=agent_id, tool_name=tool_name, options=tuple(options),
                        multi=multi, notified=notified, text=text)
        self.seq = marker.id
        self.markers.append(marker)
        return marker

    def remove(self, pred) -> None:
        self.markers = [m for m in self.markers if not pred(m)]

    def notify_needs_input(self, kind: str, detail: str, marker_id: int | None = None) -> None:
        self.notices.append(
            notify.needs_input(self.current(), kind, detail, self.event.event_id, marker_id)
        )


def _recorded(view: SessionView) -> Effect:
    return Effect(
        state=view.state, needs_input_kind=view.needs_input_kind, markers=view.markers,
        last_error=view.last_error, end_reason=None, exit_status=None, start_result=False,
        claude_session_id=None, notices=(), marker_seq=view.marker_seq,
    )


def _ended(view: SessionView, event: Event, reason: str, exit_status: int | None) -> Effect:
    return Effect(
        state="ended", needs_input_kind=None, markers=(), last_error=view.last_error,
        end_reason=reason, exit_status=exit_status, start_result=event.type != "wm.ended",
        claude_session_id=event.claude_session_id, notices=(), marker_seq=view.marker_seq,
    )


def _permission_detail(marker: Marker) -> str:
    if marker.kind == "question":
        return marker.text or "A question"
    return f"Permission: {marker.tool_name}"


# Rules 3-15, one function per event type, each working on the `_Step`.

def _clear_conversation(s: _Step) -> None:
    """`/clear` in a platform or local session: a new conversation has no dialog open, so the
    kinds a terminal answer leaves behind go (spike row 6)."""
    if s.view.origin != "external":
        s.remove(lambda m: m.kind in _UNREPORTED)


def _session_start(s: _Step) -> None:
    source = s.fields.get("source")
    if source in ("startup", "resume", "fork"):
        s.target = "running" if s.view.prompted else "idle"
    elif source == "clear":
        _clear_conversation(s)
        s.target = "idle"


def _session_end(s: _Step) -> None:
    if s.fields.get("reason") == "clear":
        _clear_conversation(s)


def _user_prompt_submit(s: _Step) -> None:
    if not s.fields.get("internal"):
        s.markers = []
        s.last_error = None
    s.target = "running"


def _permission_request(s: _Step) -> None:
    key = s.fields.get("call_key")
    tool = s.fields.get("tool_name")
    if tool == "AskUserQuestion" or any(
        m.kind == "question" and m.call_key == key for m in s.markers
    ):
        return
    s.add("permission", call_key=key, agent_id=s.fields.get("agent_id"), tool_name=tool)


def _pre_tool_use(s: _Step) -> None:
    if s.fields.get("tool_name") != "AskUserQuestion":
        return
    questions = s.fields.get("questions") or []
    single = len(questions) == 1 and not questions[0].get("multi_select")
    text = questions[0].get("question") if len(questions) == 1 else f"{len(questions)} questions"
    s.add("question", call_key=s.fields.get("call_key"), agent_id=s.fields.get("agent_id"),
          tool_name="AskUserQuestion",
          options=(questions[0].get("options") or ()) if single else (), multi=not single,
          text=text)


def _tool_done(s: _Step) -> None:
    """PostToolUse and PostToolUseFailure: the marker with the call's exact key. Only for a tool
    whose input changes on the way (spike row 3) and with no exact match, the oldest marker of
    the same agent and tool - one agent shows one dialog at a time - so an auto-allowed call of
    another tool never clears a waiting dialog."""
    key, agent, tool = (s.fields.get("call_key"), s.fields.get("agent_id"),
                        s.fields.get("tool_name"))
    if any(m.kind in _TOOL_KINDS and m.call_key == key for m in s.markers):
        _clear_tool_marker(s, lambda m: m.call_key == key)
    elif tool in _INPUT_CHANGES:
        _clear_tool_marker(s, lambda m: (m.agent_id, m.tool_name) == (agent, tool))
    else:
        _clear_tool_marker(s, lambda m: False)


def _permission_denied(s: _Step) -> None:
    key = s.fields.get("call_key")
    _clear_tool_marker(s, lambda m: m.call_key == key)


def _clear_tool_marker(s: _Step, match) -> None:
    """Remove the oldest matching permission/question marker and every notify marker."""
    same = [m for m in s.markers if m.kind in _TOOL_KINDS and match(m)]
    if same:
        oldest = min(same, key=lambda m: m.id)
        s.remove(lambda m: m is oldest)
    s.remove(lambda m: m.kind == "notify")
    s.target = "running"


def _elicitation(s: _Step) -> None:
    server = s.fields.get("server_name")
    prefix = f"mcp__{server}__"
    s.remove(lambda m: m.kind == "elicitation" and m.call_key == server)
    s.remove(lambda m: m.kind == "permission" and (m.tool_name or "").startswith(prefix))
    field = s.fields.get("elicitation_field")
    message = s.fields.get("message") or ""
    s.add("elicitation", call_key=server, agent_id=s.fields.get("agent_id"),
          tool_name=field.get("kind") if field else None,
          options=(field.get("values") or ()) if field else (), multi=field is None,
          notified=True)
    s.notify_needs_input("elicitation", message)


def _elicitation_result(s: _Step) -> None:
    server = s.fields.get("server_name")
    s.remove(lambda m: m.kind == "elicitation" and m.call_key == server)
    s.target = "running"


def _notification(s: _Step) -> None:
    kind = s.fields.get("notification_type")
    message = s.fields.get("message") or ""
    if kind in _DIALOG_PROMPTS:
        dialogs = [m for m in s.markers if m.kind in DIALOG_KINDS]
        if not dialogs:
            s.add("notify", notified=True)
            s.notify_needs_input("notify", message)
            return
        # The oldest one not yet messaged: with two dialogs open (parallel subagents) each
        # prompt then messages its own, in the order they were asked.
        waiting = [m for m in dialogs if not m.notified]
        if not waiting:
            return
        oldest = min(waiting, key=lambda m: m.id)
        s.markers = [replace(m, notified=True) if m is oldest else m for m in s.markers]
        s.notify_needs_input(oldest.kind, _permission_detail(oldest), oldest.id)
    elif kind in _QUOTA_OPEN:
        s.remove(lambda m: m.kind == "quota")
        s.add("quota", notified=True)
        s.notify_needs_input("quota", message)
    elif kind == "quota_auto_resume_fired":
        s.remove(lambda m: m.kind == "quota")
        s.target = "running"
    elif kind == "idle_prompt":
        # judged on the session as it stands after rule 2's clears
        state, current_kind = _settle(s.view.state, _UNCHANGED, s.markers)
        if state == "running" or (
            state == "needs_input" and current_kind in ("permission", "question", "notify")
        ):
            s.remove(lambda m: m.kind in ("permission", "question", "notify"))
            s.target = "idle"


def _stop(s: _Step) -> None:
    if (s.fields.get("background_tasks") or 0) > 0:
        return
    s.remove(lambda m: m.kind in ("notify", "question"))
    s.target = "idle"


def _stop_failure(s: _Step) -> None:
    s.markers = []
    s.target = "idle"
    error = s.fields.get("error")
    if error == "rate_limit":
        s.last_error = "usage_limit"
        s.notices.append(notify.paused(s.current(), s.event.event_id))
    else:
        s.last_error = error
        # spec 13: a session started outside the platform gets no "failed" message
        if s.view.origin != "external":
            s.notices.append(notify.failed(s.current(), "stop_failure", error,
                                           s.event.event_id))


def _ask(s: _Step) -> None:
    text = s.fields.get("text") or ""
    s.remove(lambda m: m.kind == "ask")
    s.add("ask", notified=True)
    s.notify_needs_input("ask", text)


def _startup_timeout(s: _Step) -> None:
    s.remove(lambda m: m.kind == "startup")
    s.add("startup", notified=True)
    s.notify_needs_input("startup", notify.STARTUP_TEXT)


def _report(s: _Step) -> None:
    s.notices.append(notify.report(s.view, s.fields.get("status") or "done",
                                   s.fields.get("summary") or "", s.view.generation))


_RULES = {
    "SessionStart": _session_start,
    "SessionEnd": _session_end,
    "UserPromptSubmit": _user_prompt_submit,
    "PermissionRequest": _permission_request,
    "PreToolUse": _pre_tool_use,
    "PostToolUse": _tool_done,
    "PostToolUseFailure": _tool_done,
    "PermissionDenied": _permission_denied,
    "Elicitation": _elicitation,
    "ElicitationResult": _elicitation_result,
    "Notification": _notification,
    "Stop": _stop,
    "StopFailure": _stop_failure,
    "wm.ask": _ask,
    "wm.startup_timeout": _startup_timeout,
    "wm.report": _report,
}


def apply_event(view: SessionView, event: Event) -> Effect:
    # rule 1
    if view.state == "ended" or event.generation != view.generation:
        return _recorded(view)
    hook = not event.type.startswith("wm.")
    # rules 13 and 14: the two ends
    if event.type == "wm.ended":
        if view.origin == "external":
            return _ended(view, event, "exited", event.fields.get("exit_status"))
        status = event.fields.get("exit_status")
        return _ended(view, event, end_reason_for(status, view.stop_requested), status)
    if (event.type == "SessionEnd" and view.origin == "external"
            and event.fields.get("reason") not in ("clear", "resume")):
        return _ended(view, event, "exited", None)
    if event.type == "wm.startup_timeout" and view.saw_hook:
        return _recorded(view)

    s = _Step(view, event)
    # rule 2
    if hook:
        s.remove(lambda m: m.kind == "startup")
        if not (event.type == "Notification"
                and event.fields.get("notification_type") in _QUOTA_OPEN):
            s.remove(lambda m: m.kind == "quota")
    rule = _RULES.get(event.type)
    if rule is not None:
        rule(s)
    # rule 16
    state, kind = _settle(view.state, s.target, s.markers)
    unchanged = (state, kind, tuple(s.markers)) == (view.state, view.needs_input_kind,
                                                     view.markers)
    return Effect(
        state=state, needs_input_kind=kind, markers=tuple(s.markers), last_error=s.last_error,
        end_reason=None, exit_status=None, start_result=event.type != "wm.startup_timeout",
        claude_session_id=event.claude_session_id, notices=tuple(s.notices), marker_seq=s.seq,
        activity=not (event.type == "Notification" and unchanged and not s.notices),
    )
