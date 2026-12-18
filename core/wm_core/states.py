"""Session state mapping: the effect of one event on one session.

`apply_event` is pure: the caller loads a `SessionView`, applies the returned `Effect` and writes
its notices in the event's transaction. `Event.fields` is the agent's hook allowlist
(`wm_agent.hook`); any other key is ignored.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import datetime

from wm_core import notify
from wm_core.notify import Notice

NEEDS_INPUT_KINDS = ("permission", "question", "elicitation", "notify", "ask", "startup", "quota")
DIALOG_KINDS = ("permission", "question", "elicitation", "notify")
END_REASONS = (
    "stopped", "handed_off", "exited", "crashed", "vanished", "rebooted", "start_failed",
)

# An agent is what a Mac reports: core holds no list of them, only the shape of a name.
AGENT_RX = re.compile(r"[a-z][a-z0-9-]{0,31}")
# An effort is the model's own (`machines.check_catalog`): core checks only its shape, the panel
# relay's rule. A model that lists no efforts takes Mooring's levels, as the agent does.
EFFORT_RX = re.compile(r"[A-Za-z0-9._-]{1,32}")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# The id an agent gives its conversation: a UUID for Claude, else letters, digits and `_.:-`, never
# a leading dash (it would read as a flag).
UUID_RX = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
AGENT_SESSION_ID_RX = re.compile(r"[A-Za-z0-9_.:][A-Za-z0-9_.:-]{0,127}")
# Mooring's own mode names; which of them an agent keeps is in its `agents` entry.
PERMISSION_MODES = ("ask", "auto_edit", "plan", "auto", "allowed_only", "full")
# The usage windows an account keeps; `agent.usage` names them by these kinds.
USAGE_KINDS = ("five_hour", "seven_day")

_TOOL_KINDS = ("permission", "question")
_QUOTA_OPEN = ("quota_auto_resume_stale", "quota_auto_resume_disabled")
_DIALOG_PROMPTS = ("permission_prompt", "elicitation_dialog", "elicitation_url_dialog")
# Kinds a dialog answered in the terminal leaves open, since no hook reports it.
_UNREPORTED = ("permission", "question", "notify")
# The tools whose PostToolUse input differs from their request's, so their call
# key cannot match; every other tool's input is identical.
_INPUT_CHANGES = ("AskUserQuestion", "ExitPlanMode")
_UNCHANGED = None


@dataclass(frozen=True)
class Question:
    """One question of an AskUserQuestion dialog: its text, option labels and whether it
    takes several options."""
    text: str
    options: tuple[str, ...]
    multi: bool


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
    questions: tuple[Question, ...] = ()  # every question of an AskUserQuestion dialog
    # The adapter's request this marker waits on (`agent.approval`, `agent.question`); for an
    # approval `options` holds the decisions it offers.
    request_id: str | None = None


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
    # The stop that counts carries `handoff` (Continue on the Mac): the end is `handed_off`.
    handoff_requested: bool = False
    marker_seq: int = 0
    saw_hook: bool = False
    # An `agent.identified` of this generation was applied: the agent answered its handshake.
    saw_identified: bool = False
    # The session's agent, for the words of its notices; `sessions.agent`'s own default.
    agent: str = "claude"


@dataclass(frozen=True)
class Event:
    event_id: str
    type: str
    at: datetime
    generation: int
    fields: dict
    agent_session_id: str | None = None


@dataclass(frozen=True)
class Effect:
    state: str
    needs_input_kind: str | None
    markers: tuple[Marker, ...]
    last_error: str | None
    end_reason: str | None
    exit_status: int | None
    start_result: bool
    agent_session_id: str | None
    notices: tuple[Notice, ...]
    marker_seq: int = 0
    # False for a Notification that changed nothing (Claude Code's idle reminder on an idle
    # session): it is not activity, so `last_activity_at` stays and a read row stays read.
    activity: bool = True
    # What `agent.identified` names for the session's own columns (`agent`, `model`, `effort`,
    # `permission_mode`, `capabilities`): only the keys it carries, so a missing one never
    # erases a stored value.
    identity: dict | None = None
    # What `agent.usage` reports, `{kind, used_percent, resets_at}` per window: for the session's
    # account on its machine, not for the session's own row.
    usage: tuple[dict, ...] | None = None


def valid_agent_session_id(agent: str, value) -> bool:
    """Whether `value` is a conversation id of `agent`'s shape."""
    rx = UUID_RX if agent == "claude" else AGENT_SESSION_ID_RX
    return isinstance(value, str) and rx.fullmatch(value) is not None


def is_hook(event_type: str) -> bool:
    """A Claude Code hook record, as against what the platform's own parts write: `wm.*` from
    the agent, `agent.*` from an adapter and `core.*` from core."""
    return not event_type.startswith(("wm.", "agent.", "core."))


def kind_of(markers: tuple[Marker, ...]) -> str | None:
    """The kind a reply or a button must respect: a dialog on screen wins over ask/startup/quota."""
    dialog = [m for m in markers if m.kind in DIALOG_KINDS]
    pool = dialog or list(markers)
    return max(pool, key=lambda m: m.id).kind if pool else None


def end_reason_for(exit_status: int | None, stop_requested: bool,
                   handoff_requested: bool) -> str:
    if handoff_requested:
        return "handed_off"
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
            "questions": [{"text": q.text, "options": list(q.options), "multi": q.multi}
                          for q in m.questions],
            "request_id": m.request_id,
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
            questions=tuple(Question(str(q.get("text") or ""), tuple(q.get("options") or ()),
                                     bool(q.get("multi")))
                            for q in r.get("questions") or ()),
            request_id=r.get("request_id"),
        )
        for r in rows
    )


def _settle(state: str, target: str | None, markers: list[Marker]) -> tuple[str, str | None]:
    """Open markers mean `needs_input`; otherwise the rule's target state, or the old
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
        self.agent_session_id = event.agent_session_id
        self.identity: dict | None = None
        self.usage: tuple[dict, ...] | None = None

    def current(self) -> SessionView:
        state, kind = _settle(self.view.state, self.target, self.markers)
        return replace(self.view, state=state, needs_input_kind=kind,
                       markers=tuple(self.markers), marker_seq=self.seq)

    def add(self, kind: str, *, call_key=None, agent_id=None, tool_name=None, options=(),
            multi=False, notified=False, text=None, questions=(), request_id=None) -> Marker:
        marker = Marker(id=next_marker_id(self.current()), kind=kind, call_key=call_key,
                        agent_id=agent_id, tool_name=tool_name, options=tuple(options),
                        multi=multi, notified=notified, text=text, questions=tuple(questions),
                        request_id=request_id)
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
        agent_session_id=None, notices=(), marker_seq=view.marker_seq,
    )


def _ended(view: SessionView, event: Event, reason: str, exit_status: int | None) -> Effect:
    return Effect(
        state="ended", needs_input_kind=None, markers=(), last_error=view.last_error,
        end_reason=reason, exit_status=exit_status, start_result=event.type != "wm.ended",
        agent_session_id=event.agent_session_id, notices=(), marker_seq=view.marker_seq,
    )


def _permission_detail(marker: Marker) -> str:
    """What the notice needs of a dialog: the question's text, else the tool's name."""
    if marker.kind == "question":
        return marker.text or ""
    return marker.tool_name or ""


# One rule per event type, each working on the `_Step`.

def _clear_conversation(s: _Step) -> None:
    """`/clear` in a platform session: a new conversation has no dialog open, so the
    kinds a terminal answer leaves behind go."""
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
    text = "\n".join(str(q.get("question") or "") for q in questions)
    s.add("question", call_key=s.fields.get("call_key"), agent_id=s.fields.get("agent_id"),
          tool_name="AskUserQuestion",
          options=(questions[0].get("options") or ()) if single else (), multi=not single,
          text=text, questions=[Question(str(q.get("question") or ""),
                                         tuple(q.get("options") or ()),
                                         bool(q.get("multi_select"))) for q in questions])


def _tool_done(s: _Step) -> None:
    """PostToolUse and PostToolUseFailure: the marker with the call's exact key. Only for a tool
    whose input changes on the way and with no exact match, the oldest marker of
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
    # an elicitation has no id of its own: its server name is the key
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
        # judged on the session as it stands after the startup and quota clears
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
        # a session started outside the platform gets no "failed" message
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
    s.notify_needs_input("startup", "")


def _report(s: _Step) -> None:
    s.notices.append(notify.report(s.view, s.fields.get("status") or "done",
                                   s.fields.get("summary") or "", s.view.generation))


# The adapters' events (`agent.*`). Adapters keep the order the protocol reference states, so these rules do
# not re-derive it: a turn starts before its approvals and ends after them.

_STOP_ERRORS = {"auth": "authentication_failed"}


def _request_id(s: _Step) -> str:
    request_id = s.fields.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        raise ValueError("request_id")
    return request_id


def _identified(s: _Step) -> None:
    s.remove(lambda m: m.kind == "startup")
    s.target = "running" if s.view.prompted else "idle"
    fields = s.fields
    identity = {key: fields[source] for key, source, kind in (
        ("agent", "agent", str), ("model", "model", str), ("effort", "effort", str),
        ("permission_mode", "mode", str), ("capabilities", "capabilities", dict),
    ) if isinstance(fields.get(source), kind) and fields[source]}
    # an unknown agent or mode is an unreadable event, as any bad spool field is: never written
    if "agent" in identity and not AGENT_RX.fullmatch(identity["agent"]):
        raise ValueError("agent")
    if identity.get("permission_mode", PERMISSION_MODES[0]) not in PERMISSION_MODES:
        raise ValueError("mode")
    s.identity = identity
    session = fields.get("agent_session_id")
    if isinstance(session, str) and session:
        s.agent_session_id = session


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _agent_mode(s: _Step) -> None:
    # a change of the live session: its state and markers stay (a `starting` one too)
    s.target = s.view.state
    mode = s.fields.get("mode")
    if mode not in PERMISSION_MODES:
        raise ValueError("mode")
    s.identity = {"permission_mode": mode}


def _agent_model(s: _Step) -> None:
    s.target = s.view.state
    model = _text(s.fields.get("model"))
    if model is None:
        raise ValueError("model")
    s.identity = {"model": model}
    effort = _text(s.fields.get("effort"))
    if effort is not None:
        s.identity["effort"] = effort


# The longest name kept: an agent's title is a short label, never a message.
TITLE_MAX = 120


def clean_title(value) -> str | None:
    """A name as one line of at most TITLE_MAX characters; None for anything else or blank."""
    if not isinstance(value, str):
        return None
    return " ".join(value.split())[:TITLE_MAX] or None


def _agent_title(s: _Step) -> None:
    # a name for the conversation: its state and markers stay
    s.target = s.view.state
    title = clean_title(s.fields.get("title"))
    if title is None:
        raise ValueError("title")
    s.identity = {"agent_title": title}


def _number(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _agent_usage(s: _Step) -> None:
    s.target = s.view.state
    windows = s.fields.get("windows")
    if not isinstance(windows, list):
        raise TypeError("windows")
    kept = []
    for window in windows:
        if window.get("kind") not in USAGE_KINDS:
            continue
        used, resets = window.get("used_percent"), window.get("resets_at")
        if not _number(used) or not 0 <= used <= 100 or not (
                resets is None or _number(resets) and 0 <= resets < 10**11):
            raise ValueError("windows")
        kept.append({"kind": window["kind"], "used_percent": used, "resets_at": resets})
    s.usage = tuple(kept) or None


def _turn_started(s: _Step) -> None:
    # not the startup marker: only the agent's own `agent.identified` or a hook answers it
    s.remove(lambda m: m.kind != "startup")
    s.last_error = None
    s.target = "running"


def _approval(s: _Step) -> None:
    request_id = _request_id(s)
    if any(m.request_id == request_id for m in s.markers):
        return
    tool = s.fields.get("tool_name")
    options = s.fields.get("options") or ()
    marker = s.add("permission", call_key=s.fields.get("call_key"), tool_name=tool,
                   options=[o for o in options if isinstance(o, str)], notified=True,
                   request_id=request_id)
    s.notify_needs_input("permission", tool if isinstance(tool, str) else "", marker.id)


def _agent_question(s: _Step) -> None:
    request_id = _request_id(s)
    if any(m.request_id == request_id for m in s.markers):
        return
    questions = s.fields.get("questions") or []
    single = len(questions) == 1 and not questions[0].get("multi")
    text = "\n".join(str(q.get("question") or "") for q in questions)
    marker = s.add(
        "question", tool_name="AskUserQuestion", request_id=request_id, notified=True,
        options=(questions[0].get("options") or ()) if single else (), multi=not single,
        text=text, questions=[Question(str(q.get("question") or ""),
                                       tuple(q.get("options") or ()), bool(q.get("multi")))
                              for q in questions])
    s.notify_needs_input("question", text, marker.id)


def _resolved(s: _Step) -> None:
    request_id = _request_id(s)
    if any(m.request_id == request_id for m in s.markers):
        s.remove(lambda m: m.request_id == request_id)
        s.target = "running"


def _turn_ended(s: _Step) -> None:
    s.markers = []
    s.target = "idle"
    if s.fields.get("status") != "failed":
        return
    error = s.fields.get("error_class") or "unknown"
    if error == "limit":
        s.last_error = "usage_limit"
        resets_at = s.fields.get("resets_at")
        s.notices.append(notify.paused(
            s.current(), s.event.event_id,
            resets_at if isinstance(resets_at, int) and not isinstance(resets_at, bool) else None,
            s.event.at))
        return
    s.last_error = error
    if s.view.origin != "external":
        s.notices.append(notify.failed(s.current(), "stop_failure",
                                       _STOP_ERRORS.get(error, "unknown"), s.event.event_id))


_RULES = {
    "agent.identified": _identified,
    "agent.mode": _agent_mode,
    "agent.model": _agent_model,
    "agent.usage": _agent_usage,
    "agent.title": _agent_title,
    "agent.turn_started": _turn_started,
    "agent.approval": _approval,
    "agent.question": _agent_question,
    "agent.resolved": _resolved,
    "agent.turn_ended": _turn_ended,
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
    if view.state == "ended" or event.generation != view.generation:
        return _recorded(view)
    hook = is_hook(event.type)
    # the two ends
    if event.type == "wm.ended":
        if view.origin == "external":
            return _ended(view, event, "exited", event.fields.get("exit_status"))
        status = event.fields.get("exit_status")
        reason = end_reason_for(status, view.stop_requested, view.handoff_requested)
        return _ended(view, event, reason, status)
    if (event.type == "SessionEnd" and view.origin == "external"
            and event.fields.get("reason") not in ("clear", "resume")):
        return _ended(view, event, "exited", None)
    # the agent spools `agent.identified` before it updates the map the timeout reads, so a
    # timeout can arrive after it
    if event.type == "wm.startup_timeout" and (view.saw_hook or view.saw_identified):
        return _recorded(view)

    if event.type.startswith("agent."):
        # the id an adapter reports, in the envelope or in `agent.identified`, is of its agent's
        # shape or the event is unreadable
        agent = event.fields.get("agent") if event.type == "agent.identified" else None
        agent = agent if isinstance(agent, str) and agent else view.agent
        for found in (event.agent_session_id, event.fields.get("agent_session_id")
                      if event.type == "agent.identified" else None):
            if found is not None and not valid_agent_session_id(agent, found):
                raise ValueError("agent_session_id")

    s = _Step(view, event)
    if hook:
        s.remove(lambda m: m.kind == "startup")
        if not (event.type == "Notification"
                and event.fields.get("notification_type") in _QUOTA_OPEN):
            s.remove(lambda m: m.kind == "quota")
    rule = _RULES.get(event.type)
    if rule is not None:
        rule(s)
    state, kind = _settle(view.state, s.target, s.markers)
    unchanged = (state, kind, tuple(s.markers)) == (view.state, view.needs_input_kind,
                                                     view.markers)
    return Effect(
        state=state, needs_input_kind=kind, markers=tuple(s.markers), last_error=s.last_error,
        end_reason=None, exit_status=None, start_result=event.type != "wm.startup_timeout",
        agent_session_id=s.agent_session_id, notices=tuple(s.notices), marker_seq=s.seq,
        activity=not (event.type == "Notification" and unchanged and not s.notices)
        and event.type not in ("agent.usage", "agent.title"),
        identity=s.identity, usage=s.usage,
    )
