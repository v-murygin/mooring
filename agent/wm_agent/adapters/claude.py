"""The Claude adapter: Claude Code's stream-json protocol in, `agent.*` events out.

Adapted from herder-sh/herder@497cad0250eba8575721f75997c717a8a0294b6d
crates/herder-adapters/src/claude/mod.rs (Apache-2.0).

One long-lived `claude -p --input-format stream-json --output-format stream-json --verbose
--replay-user-messages --permission-prompt-tool stdio` per session, one JSON object per line both
ways. A prompt is one `user` line; a turn ends with one `result` line. Everything else rides the
control protocol: `control_request` and `control_response` lines in both directions, matched by
`request_id`.

- `begin` sends `initialize`, and the start's first prompt, if any, right after it: Claude reads
  its input in order, so it answers `initialize` before it reads the prompt, and the prompt waits
  in Claude's own input, not in Mooring. `agent.identified` goes out with the `initialize`
  response, and only then that prompt's `agent.turn_started`. `agent.identified` carries the
  session id, model, mode and effort the session was started with (Mooring names the session id
  itself). Claude writes its `system` `init` line once a turn starts, and perhaps after a
  `set_model`; where it reports a mode or model other than the last one reported, `agent.mode`
  or `agent.model` follows. An `init` never opens a turn.
  A `system` `status` message with a `permissionMode` (Claude left plan mode after a plan was
  approved, say) reports the mode the same way.
- The `initialize` answer carries the session's slash commands (`commands`, replaced on
  `system` `commands_changed`) and the models table (`models`). A session stores a model as the
  table's `value` (`opus`); the resolved id Claude reports (`claude-opus-5-5`) is mapped back
  to it, so an alias and its id are one model and send no `agent.model`. Until a table is
  known (passed in as `models`, or from the `initialize` answer) a reported id is held, and its
  `agent.model`, if any, goes out with the `initialize` answer.
- A prompt during a turn, or while a prompt queued before has not opened its turn yet, is
  written with `"priority": "later"`: Claude holds it until the turn ends and runs it as a turn
  of its own. It is acked `queued`. Its turn opens as one Claude opens itself, with its first
  turn line, so the opener has that line's id in a replay too. The `result` of an interrupted
  turn sets the count back to 0: a queued prompt Claude still runs opens its own turn anyway.
- `set_mode` and `set_model` write `set_permission_mode` and `set_model`; the ack waits for
  Claude's answer (an error answer is `refused`), and `agent.mode` or `agent.model` follows
  when the value changed. The adapter's own requests carry ids no other adapter of the session
  uses, so an answer to an earlier adapter's request is never taken for one of its own; `exited`
  answers the acks still waiting with `stale`.
- After the `initialize` answer the adapter asks `get_usage` once. Its answer and each
  `rate_limit_event` give `agent.usage` (`five_hour` and `seven_day`, percent used and reset),
  sent only when a window changed since the last one sent.
- A tool that needs permission arrives as a `can_use_tool` control request. `AskUserQuestion`
  becomes `agent.question`, any other tool `agent.approval`; the request id core sees is
  Claude's own. On interrupt Claude may withdraw an open request with
  `control_cancel_request`, and a turn's end cancels whatever is still open, so every request
  gets exactly one `agent.resolved`.
- A control request the adapter does not handle gets an error response, so Claude never waits.
- Claude may open a turn itself, with no prompt (a background task that finished, say). Its
  first turn line (`assistant`, `user`, a `can_use_tool` request or a `result`) opens a turn
  and `agent.turn_started` goes out; the turn's requests are held as any turn's, and its
  `result` ends it. A `result` alone is a turn that started and ended.
- In `full` Claude still asks when one of its own safety checks holds a call (writes to its
  settings, background jobs, an `rm` it cannot resolve). The owner chose a mode that asks
  nothing, so the adapter allows these itself, except a call that needs a person's answer
  (`requires_user_interaction`, such as `AskUserQuestion` or `ExitPlanMode`) and a removal
  Claude flags for its target (`decision_reason` `Dangerous ...`, other than a target it
  could not resolve statically).
- A prompt that opens with `/model` or `/effort` is refused (`model_command`): Claude Code would
  run it and save the Mac's default model or effort.
- Claude does not report the effort it runs with; the events carry the one the session was
  started with. It changes no effort live (`live_effort` false): a `set_model` with an effort is
  refused `bad_effort` and writes nothing. `history` is None: the transcript is the history.
- `resets_at` is the Unix time, in seconds, that Claude's rate limit info gives. A turn that
  fails after a `rate_limit_event` with status `rejected`, or with `errorCode`
  `credits_required`, ends as `limit`; `allowed_warning` is not a limit.
- `adopt` is for a session that ran before this adapter was made (the Mooring agent restarted,
  or the runtime rebuilt the adapter). The bridge replays the lines not yet acknowledged, and the
  runtime holds the acknowledgement from a turn's first line to its end, so a turn still running
  is in the replay. A replayed turn line opens that turn silently (its `agent.turn_started` went
  out before), and a prompt is queued behind it. A replayed request whose tool result
  follows in the replay was answered before and is let go; the answers the adapter itself gives
  to replayed requests wait for `settle`, the end of the replay, and are dropped the same way. A
  replayed `result` with no turn open ended its turn before. `adopt()` writes a fresh
  `initialize`, whose answer gives the commands, the models and the usage; it never sends
  `agent.identified` again. `adopt(identified=False)` is for a session whose Claude had not
  answered `initialize`: it waits for that answer as `begin` does. A `can_use_tool` Claude asks
  again for a request the adapter holds or answered is neither reported nor answered again.
- Lines are written with JSON escapes for everything outside ASCII, so text with an unpaired
  surrogate reaches Claude as that exact string.
- Chat items (docs/reference/chat-items.md) come from one `ClaudeItems` per adapter, keyed by
  the session's conversation: every `assistant` and `user` line (a prompt comes back with its
  transcript uuid, `--replay-user-messages`) and the `system` `init`, `status` and
  `compact_boundary` lines. A held request sets `request_id` on its tool or plan item; its
  `agent.resolved`, a tool result for its call and the turn's end clear it. An `init` that names
  another session id (`/clear`) makes it the conversation. A replayed request answered before
  clears it too, and so does `exited`. `Outgoing.facts` carries only the facts that changed
  since the last sent, so a live line never clears a fact it does not know (the title). Items
  and facts ride `Outgoing.items` and `Outgoing.facts` only; the events and their fields do not
  depend on them, and a line the converter fails on gives no items and its events as ever.
- A `user` line Claude echoes (`isReplay`: a prompt, a local command's output) is a line of the
  turn that runs, never a turn's opener.
"""
import json
import logging
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import claude_paths, transcript
from wm_agent.adapters import AgentEvent, Outgoing
from wm_agent.adapters.claude_items import ClaudeItems
from wm_agent.argv import (
    CLAUDE_MODE,
    MOORING_MODE,
    PERMISSION_MODES,
    SAVES_DEFAULT,
    TEXT_MAX_BYTES,
)
from wm_agent.chat_items import FACT_KEYS
from wm_agent.hook import call_key

log = logging.getLogger("wm.adapter.claude")

# How much of a conversation's transcript the adapter reads, on the runtime's thread, for the
# Task calls made before it took the session over (a resume, a fork, an adoption): one read
# of that many bytes at most, of which only the Task lines are parsed.
TASKS_SEED_MAX_BYTES = 4 * 1024 * 1024

AGENT = "claude"

# Never in the environment of `claude -p`: an API key there overrides the subscription and bills
# the API.
UNSET_ENV = ("ANTHROPIC_API_KEY",)

CAPABILITIES = {
    "live_mode": True,
    "live_model": True,
    "live_effort": False,
    "questions": True,
    "plan_mode": True,
    "resume": True,
    "fork": True,
    "fork_at": True,
    "chosen_session_id": True,
    "gates_commands": True,
    "usage_windows": True,
    "slash_commands": True,
    "continue_on_mac": True,
}

ASK_TOOL = "AskUserQuestion"
PLAN_TOOL = "ExitPlanMode"
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit")
COMMAND_TOOLS = ("Bash",)

ALLOW, ALLOW_ALWAYS, DENY = "allow", "allow_always", "deny"
ANSWERED, CANCELLED = "answered", "cancelled"
DENIED = "Denied in Mooring"
UNREADABLE_QUESTIONS = "Mooring could not read these questions"
UNHANDLED = "Mooring does not handle this request"

# Rate limit statuses under which requests still go through.
LIMIT_OK = ("allowed", "allowed_warning")
# A `rate_limit_event`'s `errorCode` for a subscription with no usage left.
CREDITS_REQUIRED = "credits_required"
LOGIN_RX = re.compile(r"\blog(?:ged)? ?in\b", re.IGNORECASE)
# The id `begin` gives `initialize`: an adapter's first request.
INITIALIZE_ID = "mooring-1"
# A model name as `set_model` takes it: a catalog value or a model id.
MODEL_RX = re.compile(r"^[A-Za-z0-9._\[\]-]{1,64}$")
# The usage windows `agent.usage` carries, in its order.
WINDOWS = ("five_hour", "seven_day")
# The catalog value that names whichever model is the account's default.
DEFAULT_MODEL = "default"
SET_MODE, SET_MODEL, GET_USAGE = "set_permission_mode", "set_model", "get_usage"
# The most answered request ids kept, the oldest dropped first: as many as the bridge keeps.
ANSWERED_MAX = 1024
# A removal Claude's `rm` check holds only because a glob's target depends on an earlier `cd`.
UNRESOLVED_TARGET = " operation on statically-unresolvable target: "


def _line(obj: dict) -> str:
    return json.dumps(obj, separators=(",", ":"))


def _user(text: str, priority: str | None = None) -> str:
    message = {"type": "user", "message": {"role": "user", "content": text},
               "parent_tool_use_id": None, "session_id": "default"}
    if priority is not None:
        message["priority"] = priority
    return _line(message)


def _ack(ack: str, reason: str | None = None) -> dict:
    if reason is None:
        return {"t": "ack", "ack": ack, "ok": True}
    return {"t": "ack", "ack": ack, "ok": False, "reason": reason}


def _commands(value: object) -> tuple[dict, ...] | None:
    """The slash commands of an `initialize` answer or a `commands_changed` message, or None
    when it carries no list."""
    if not isinstance(value, list):
        return None
    return tuple({
        "name": c["name"],
        "description": c["description"] if isinstance(c.get("description"), str) else None,
        "argument_hint": c["argumentHint"] if isinstance(c.get("argumentHint"), str)
        and c["argumentHint"] else None,
    } for c in value if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"])


def _models(value: object) -> tuple[dict, ...]:
    return tuple(dict(m) for m in value if isinstance(m, dict) and isinstance(m.get("value"), str)
                 ) if isinstance(value, list) else ()


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) \
        else None


def _percent(value: float) -> int:
    return min(100, max(0, round(value)))


def _epoch(value: object) -> int | None:
    """A reset time as Unix seconds: from seconds, or from an ISO time; 0 is none."""
    if isinstance(value, str):
        try:
            when = datetime.fromisoformat(value)
        except ValueError:
            return None
        return int((when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp())
    number = _number(value)
    return int(number) if number is not None and number > 0 else None


def _kind(tool_name: str) -> str:
    if tool_name == PLAN_TOOL:
        return "plan"
    if tool_name in EDIT_TOOLS:
        return "edit"
    if tool_name in COMMAND_TOOLS:
        return "command"
    return "tool"


def _questions(tool_input: object) -> list[dict] | None:
    """The questions of an `AskUserQuestion` input as `agent.question` carries them, or None
    when there is none to show."""
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    if not isinstance(questions, list) or not questions:
        return None
    shown = []
    for q in questions:
        if not isinstance(q, dict) or not isinstance(q.get("question"), str):
            return None
        options = q.get("options") if isinstance(q.get("options"), list) else []
        shown.append({
            "question": q["question"],
            "header": q.get("header") if isinstance(q.get("header"), str) else None,
            "options": [o["label"] for o in options
                        if isinstance(o, dict) and isinstance(o.get("label"), str)],
            "multi": q.get("multiSelect") is True,
        })
    return shown


class _Request:
    """A `can_use_tool` request Claude waits on."""

    def __init__(self, tool_input: object, suggestions: object, question: bool,
                 tool_use_id: object = None) -> None:
        self.input = tool_input
        self.suggestions = suggestions if isinstance(suggestions, list) and suggestions else None
        self.question = question
        self.tool_use_id = tool_use_id if isinstance(tool_use_id, str) else None

    def options(self) -> list[str]:
        if self.suggestions:
            return [ALLOW, ALLOW_ALWAYS, DENY]
        return [ALLOW, DENY]


class _Recent:
    """A set of at most `ANSWERED_MAX` ids, the oldest dropped first."""

    def __init__(self) -> None:
        self._ids: dict[str, None] = {}

    def add(self, item: str) -> None:
        self._ids.pop(item, None)
        self._ids[item] = None
        while len(self._ids) > ANSWERED_MAX:
            del self._ids[next(iter(self._ids))]

    def update(self, items) -> None:
        for item in items:
            self.add(item)

    def __contains__(self, item: object) -> bool:
        return item in self._ids

    def __len__(self) -> int:
        return len(self._ids)


class ClaudeAdapter:
    def __init__(self, session_id: int, mode: str | None, *, effort: str | None = None,
                 model: str | None = None, agent_session_id: str | None = None,
                 models: list[dict] | tuple[dict, ...] | None = None,
                 transcript_of: Callable[[str], Path | None] = claude_paths.find_transcript
                 ) -> None:
        """`mode`, `model` and `agent_session_id` are what the session was started with; None
        only for an adapter that is adopted, which learns them from Claude's next `init`.
        `models` is the models table when the caller knows it (the Mac's catalog), so a model
        id Claude reports maps to its value before Claude answers `initialize`.
        `transcript_of` finds a conversation's transcript, whose Task calls so far seed the
        chat's Task list each time the conversation is named."""
        if mode is not None and mode not in PERMISSION_MODES:
            raise ValueError(f"unknown mode {mode!r}")
        self.session_id = session_id
        self.mode = mode
        self.effort = effort
        self.model = model
        self.agent_session_id = agent_session_id
        # The adapter's own request ids, other than `begin`'s `initialize`, are
        # `mooring-<token>-<n>`: an answer to an earlier adapter's request is never one of these.
        self._token = uuid.uuid4().hex[:8]
        self._next_request = 0
        self._initialize_id: str | None = None
        self._agent_version: str | None = None
        self._initialized = False
        self._identified = False
        self._turn_id = 0
        self._turn: int | None = None
        self._interrupted = False
        # Prompts written during a turn that Claude runs as turns of their own.
        self._queued = 0
        self._limited = False
        self._limit_resets: int | None = None
        # `set_permission_mode`, `set_model` and `get_usage` requests Claude has not answered:
        # request id to (subtype, the ack waiting on it, the value asked for).
        self._own: dict[str, tuple[str, str | None, str | None]] = {}
        # The last usage sent: window kind to (percent used, reset).
        self._usage: dict[str, tuple[int, int | None]] = {}
        self._commands: tuple[dict, ...] = ()
        self._models: tuple[dict, ...] = _models(list(models)) if models else ()
        # A model id Claude's `init` reported while there was no table to map it.
        self._pending_model: str | None = None
        self._requests: dict[str, _Request] = {}
        self._closed = False
        # Answers to replayed requests, by request id, with the tool call each answers; written
        # at `settle`.
        self._deferred: dict[str, tuple[str | None, str]] = {}
        # `begin` wrote a prompt whose `agent.turn_started` follows `agent.identified`.
        self._owed_start = False
        # Requests answered: by this adapter, or as the bridge saw (its `hello`'s `answered`). A
        # replayed one is neither held nor answered again; one Claude asks again is skipped.
        self._answered = _Recent()
        self._items = ClaudeItems(agent_session_id)
        self._transcript_of = transcript_of
        self._seed_tasks(agent_session_id)
        # The facts as last sent; a fact never sent counts as unknown.
        self._facts_sent = dict.fromkeys(FACT_KEYS)

    @property
    def initialized(self) -> bool:
        """Claude answered `initialize`: its process runs and reads its input."""
        return self._initialized

    @property
    def identified(self) -> bool:
        return self._identified

    @property
    def in_turn(self) -> bool:
        return self._turn is not None

    @property
    def commands(self) -> tuple[dict, ...]:
        """The session's slash commands, `{name, description, argument_hint}`. The tuple is
        replaced, never changed, so another thread may read it."""
        return self._commands

    @property
    def models(self) -> tuple[dict, ...]:
        """The `initialize` answer's models table, each entry with its `value`."""
        return self._models

    def held(self) -> list[str]:
        """The ids of the requests Claude waits on, an approval or a question."""
        return list(self._requests)

    def adopt(self, *, identified: bool = True, prompted: bool = False) -> Outgoing:
        """Take up a running session: a fresh `initialize`, whose answer gives the commands,
        the models and the usage. Not `identified`: Claude's answer to `begin`'s `initialize`
        is still to come and gives them, and with `prompted` the start's prompt is its first
        turn, whose `agent.turn_started` follows `agent.identified` as after `begin`."""
        if not identified:
            self._initialize_id = INITIALIZE_ID
            if prompted:
                self._open_turn()
                self._owed_start = True
            return Outgoing()
        self._initialized = self._identified = True
        self._owed_start = False
        self._turn, self._turn_id, self._queued = None, 0, 0
        self._initialize_id = self._request_id()
        if self._closed:
            return Outgoing()
        return Outgoing(lines=[self._control_request(self._initialize_id,
                                                     {"subtype": "initialize", "hooks": None})])

    def note_answered(self, request_ids: list[str]) -> None:
        """The request ids the bridge saw a client answer, before the replay."""
        self._answered.update(request_ids)

    def settle(self) -> Outgoing:
        """The replay ended: the answers held back for replayed requests that no tool result
        showed answered."""
        if self._closed:
            self._deferred.clear()
            return Outgoing()
        lines = [line for _, line in self._deferred.values()]
        self._answered.update(self._deferred)
        self._deferred.clear()
        return Outgoing(lines=lines)

    def exited(self) -> Outgoing:
        """Claude's process ended: the acks still waiting on an answer of its are `stale`, and
        nothing is written after this."""
        self._closed = True
        acks = [_ack(ack, "stale") for _, ack, _ in self._own.values() if ack is not None]
        self._own.clear()
        return Outgoing(acks=acks, items=self._items.cancel_requests())

    # ---- Commands ----

    def begin(self, prompt: str | None = None) -> Outgoing:
        """`initialize`, then `prompt` (checked by the start already) as the first turn, whose
        `agent.turn_started` waits for Claude's answer to `initialize`."""
        self._initialize_id = INITIALIZE_ID
        lines = [self._control_request(self._initialize_id,
                                       {"subtype": "initialize", "hooks": None})]
        if prompt:
            self._open_turn()
            self._owed_start = True
            lines.append(_user(prompt))
        return Outgoing(lines=lines)

    def prompt(self, text: str, ack: str) -> Outgoing:
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if SAVES_DEFAULT.match(text.strip()):
            return Outgoing(acks=[_ack(ack, "model_command")])
        if len(text.encode(errors="surrogatepass")) > TEXT_MAX_BYTES:
            return Outgoing(acks=[_ack(ack, "too_long")])
        if not self._initialized:
            return Outgoing(acks=[_ack(ack, "busy")])
        if self._turn is not None or self._queued:
            # held by Claude until the running turn, and every prompt queued before, ended
            self._queued += 1
            return Outgoing(lines=[_user(text, priority="later")],
                            acks=[{**_ack(ack), "queued": True}])
        self._open_turn()
        return Outgoing(lines=[_user(text)], events=[self._event("agent.turn_started",
                                                           {"turn_id": self._turn})],
                        acks=[_ack(ack)])

    def decide(self, request_id: str, decision: str | None, answers: dict[str, str] | None,
               ack: str) -> Outgoing:
        request = None if self._closed else self._requests.get(request_id)
        if request is None:
            return Outgoing(acks=[_ack(ack, "stale")])
        if answers is not None:
            if decision is not None or not request.question or not _valid_answers(answers):
                return Outgoing(acks=[_ack(ack, "bad_decision")])
            permission = {"behavior": "allow", "updatedInput": {**request.input,
                                                                "answers": answers}}
            resolved = ANSWERED
        elif decision == DENY:
            permission = {"behavior": "deny", "message": DENIED}
            resolved = DENY
        elif decision in (ALLOW, ALLOW_ALWAYS) and not request.question \
                and decision in request.options():
            permission = {"behavior": "allow", "updatedInput": request.input}
            if decision == ALLOW_ALWAYS:
                permission["updatedPermissions"] = request.suggestions
            resolved = decision
        else:
            return Outgoing(acks=[_ack(ack, "bad_decision")])
        del self._requests[request_id]
        self._answered.add(request_id)
        return Outgoing(lines=[self._permission(request_id, permission)],
                        events=[self._resolved(request_id, resolved)], acks=[_ack(ack)],
                        items=self._unmark(request))

    def interrupt(self, ack: str) -> Outgoing:
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if self._turn is None:
            return Outgoing(acks=[_ack(ack)])
        self._interrupted = True
        return Outgoing(lines=[self._control_request(self._request_id(),
                                                     {"subtype": "interrupt"})],
                        acks=[_ack(ack)])

    def set_mode(self, mode: str, ack: str) -> Outgoing:
        """`set_permission_mode`; the ack waits for Claude's answer."""
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if not self._initialized:
            return Outgoing(acks=[_ack(ack, "busy")])
        if mode not in PERMISSION_MODES:
            return Outgoing(acks=[_ack(ack, "bad_mode")])
        return self._ask(SET_MODE, {"mode": CLAUDE_MODE[mode]}, ack, mode)

    def set_model(self, model: str, ack: str, effort: str | None = None) -> Outgoing:
        """`set_model` with a catalog value; the ack waits for Claude's answer. An effort is
        refused: Claude takes none live."""
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if effort is not None:
            return Outgoing(acks=[_ack(ack, "bad_effort")])
        if not self._initialized:
            return Outgoing(acks=[_ack(ack, "busy")])
        if not isinstance(model, str) or not MODEL_RX.match(model):
            return Outgoing(acks=[_ack(ack, "unknown_model")])
        return self._ask(SET_MODEL, {"model": model}, ack, model)

    def history(self, ack: str, after: int = 0) -> None:
        """None: Claude's history is its transcript, which the chat service reads."""

    def _ask(self, subtype: str, fields: dict, ack: str | None, value: str | None) -> Outgoing:
        request_id = self._request_id()
        self._own[request_id] = (subtype, ack, value)
        return Outgoing(lines=[self._control_request(request_id,
                                                     {"subtype": subtype, **fields})])

    def shutdown(self) -> Outgoing:
        """The caller closes Claude's stdin next; nothing is written after this."""
        self._closed = True
        return Outgoing()

    # ---- Lines from Claude ----

    def on_line(self, line: str, *, replayed: bool = False) -> Outgoing:
        """One line from Claude. `replayed` for a line the bridge replays to an adopted
        adapter before `settle`: it ran before this adapter was made."""
        try:
            message = json.loads(line)
        except ValueError:
            return Outgoing()
        if not isinstance(message, dict):
            return Outgoing()
        out = Outgoing()
        kind = message.get("type")
        self._chat(message, out)
        if kind == "control_response":
            self._control_response(message.get("response"), out)
        elif kind == "system" and message.get("subtype") == "init":
            # never a turn's opener: Claude may write one with no turn (after `set_model`), so
            # a turn it opens itself starts with the next turn line. Its events start at index
            # 1 as any line's that can open a turn and opens none.
            out.first_index = 1
            self._system_init(message, out)
        elif kind == "system" and message.get("subtype") == "status":
            if "permissionMode" in message:
                self._reported_mode(message.get("permissionMode"), out)
        elif kind == "system" and message.get("subtype") == "commands_changed":
            commands = _commands(message.get("commands"))
            if commands is not None:
                self._commands = commands
        elif kind == "control_request":
            self._control_request_in(message, replayed, out)
        elif kind == "control_cancel_request":
            request_id = message.get("request_id")
            request = self._requests.pop(request_id, None) if isinstance(request_id, str) \
                else None
            if request is not None:
                out.events.append(self._resolved(request_id, CANCELLED))
                out.items += self._unmark(request)
        elif kind == "rate_limit_event":
            self._rate_limit(message.get("rate_limit_info"), out)
        elif kind == "assistant":
            self._turn_line(replayed, out)
        elif kind == "user":
            if message.get("isReplay") is not True or self._turn is not None:
                self._turn_line(replayed, out)
            # a tool that ran across a restart: its request, held again from the replay, was
            # answered before
            out.items += self._answered_before(_tool_results(message))
        elif kind == "result" and (self._turn is not None or not replayed):
            # a replayed `result` with no turn open ended its turn before the restart
            self._turn_line(replayed, out)
            self._result(message, out)
        if self._closed:
            out.lines = []
        if self._items.facts_changed():
            changed = {k: v for k, v in self._items.facts().items() if self._facts_sent[k] != v}
            if changed:
                self._facts_sent.update(changed)
                out.facts = changed
        return out

    def _chat(self, message: dict, out: Outgoing) -> None:
        """The chat item updates of one line from Claude; none when the converter fails."""
        try:
            out.items += self._chat_items(message)
        except Exception as error:  # noqa: BLE001 - the chat never stops a session's events;
            # no traceback, as its message might hold item text
            log.error("session %s: chat items of a line failed (%s)", self.session_id,
                      type(error).__name__)

    def _chat_items(self, message: dict) -> list[dict]:
        items: list[dict] = []
        kind, subtype = message.get("type"), message.get("subtype")
        if kind == "system" and subtype == "init":
            session = message.get("session_id")
            if isinstance(session, str) and session and session != self._items.conversation:
                items += self._items.set_conversation(session)
                self._seed_tasks(session)
        elif kind not in ("assistant", "user") \
                and not (kind == "system" and subtype == "compact_boundary"):
            return items
        parent = message.get("parent_tool_use_id")
        return items + self._items.feed(message,
                                        parent=parent if isinstance(parent, str) else None)

    def _seed_tasks(self, conversation: str | None) -> None:
        """The Task calls already in `conversation`'s transcript, to the converter, so the
        list it publishes is whole; a transcript past TASKS_SEED_MAX_BYTES, or one it cannot
        read, leaves the list unknown and unpublished. None found is a new conversation."""
        if conversation is None:
            return
        try:
            path = self._transcript_of(conversation)
            size = path.stat().st_size if path is not None else 0
            lines = transcript.task_lines(path, size, TASKS_SEED_MAX_BYTES) if size else []
        except Exception as error:  # noqa: BLE001 - the chat never stops a session
            log.warning("session %s: the Task list could not be read (%s)", self.session_id,
                        type(error).__name__)
            lines = None
        self._items.seed_lines(lines, conversation)

    def _mark(self, request_id: str, request: _Request) -> list[dict]:
        """`request_id` on the item of the call Claude asks about."""
        if request.tool_use_id is None:
            return []
        return self._items.request(request.tool_use_id, request_id)

    def _unmark(self, request: _Request) -> list[dict]:
        if request.tool_use_id is None:
            return []
        return self._items.request(request.tool_use_id, None)

    def _turn_line(self, replayed: bool, out: Outgoing) -> None:
        """A line Claude writes only in a turn: with none open, Claude opened one itself, or a
        replayed one runs whose start went out before. The opener is the line's first event;
        a line that opens none starts its events at index 1, so a replay that leaves the opener
        out gives every other event the id it had."""
        if self._turn is None:
            self._open_turn()
            if self._queued:
                self._queued -= 1  # the turn of the oldest queued prompt
            if not replayed:
                out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
                return
        out.first_index = 1

    def _answered_before(self, tool_use_ids: set[str]) -> list[dict]:
        """Tool results: the requests of those calls were answered, before a restart when the
        request is held again from the replay. The updates that clear their items' requests."""
        items = []
        for request_id, request in list(self._requests.items()):
            if request.tool_use_id in tool_use_ids:
                del self._requests[request_id]
                items += self._unmark(request)
        for request_id, (tool_use_id, _) in list(self._deferred.items()):
            if tool_use_id in tool_use_ids:
                del self._deferred[request_id]
        return items

    def _answer(self, request_id: str, tool_use_id: object, line: str, replayed: bool,
                out: Outgoing) -> None:
        if replayed and request_id in self._answered:
            return
        if replayed:
            self._deferred[request_id] = (tool_use_id if isinstance(tool_use_id, str) else None,
                                          line)
        else:
            out.lines.append(line)
            self._answered.add(request_id)

    def _control_response(self, response: object, out: Outgoing) -> None:
        if not isinstance(response, dict):
            return
        request_id = response.get("request_id")
        ok = response.get("subtype") == "success"
        body = response.get("response") if isinstance(response.get("response"), dict) else {}
        if request_id == self._initialize_id:
            if ok:
                self._initialize_answered(body, out)
            return
        own = self._own.pop(request_id, None) if isinstance(request_id, str) else None
        if own is None:
            return
        subtype, ack, value = own
        if subtype == GET_USAGE:
            if ok:
                self._get_usage(body.get("rate_limits"), out)
            return
        if not ok:
            out.acks.append(_ack(ack, "refused"))
            return
        out.acks.append(_ack(ack))
        if subtype == SET_MODE:
            claude_mode = body.get("mode")
            mode = MOORING_MODE.get(claude_mode) if isinstance(claude_mode, str) else None
            self._mode_now(mode or value, out, learn=False)
        else:
            reported = body.get("model")
            if not self._models or not isinstance(reported, str) or not reported:
                reported = value
            self._pending_model = None
            self._model_now(self._catalog_value(reported, value), out, learn=False)

    def _initialize_answered(self, body: dict, out: Outgoing) -> None:
        version = body.get("claude_code_version")
        self._agent_version = version if isinstance(version, str) else None
        self._initialized = True
        self._commands = _commands(body.get("commands")) or ()
        self._models = _models(body.get("models")) or self._models
        out.lines.extend(self._ask(GET_USAGE, {}, None, None).lines)
        if not self._identified:
            self._identify(out)
        if self._pending_model is not None and self._models:
            reported, self._pending_model = self._pending_model, None
            self._model_now(self._catalog_value(reported, self.model), out)

    def _identify(self, out: Outgoing) -> None:
        self._identified = True
        out.events.append(self._event("agent.identified", {
            "agent": AGENT,
            "agent_session_id": self.agent_session_id,
            "model": self.model,
            "effort": self.effort,
            "mode": self.mode,
            "capabilities": CAPABILITIES,
            "agent_version": self._agent_version,
        }))
        if self._owed_start:
            self._owed_start = False
            out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))

    def _system_init(self, message: dict, out: Outgoing) -> None:
        """What Claude says it runs with. A value an adopted adapter did not know is learnt
        silently; one that differs from the last reported goes out as its own event, the mode
        before the model. A model id is compared only through the models table; before the
        table arrives it waits, and its `agent.model` goes out with the `initialize` answer."""
        session = message.get("session_id")
        if isinstance(session, str) and session:
            self.agent_session_id = session
        self._reported_mode(message.get("permissionMode"), out)
        model = message.get("model")
        if isinstance(model, str) and model:
            if self._models:
                self._pending_model = None
                self._model_now(self._catalog_value(model, self.model), out)
            else:
                # no table to say which value the id is: wait for the `initialize` answer
                self._pending_model = model

    def _reported_mode(self, claude_mode: object, out: Outgoing) -> None:
        """The mode Claude's `init` or `status` message reports."""
        mode = MOORING_MODE.get(claude_mode) if isinstance(claude_mode, str) else None
        if mode is None:
            log.warning("session %s: Claude reports an unknown mode %r; keeping %s",
                        self.session_id, claude_mode, self.mode)
            return
        self._mode_now(mode, out)

    def _mode_now(self, mode: str, out: Outgoing, *, learn: bool = True) -> None:
        """`agent.mode` when `mode` differs from the last reported. With `learn`, a mode an
        adopted adapter did not know is taken silently."""
        if mode == self.mode:
            return
        known, self.mode = self.mode, mode
        if known is not None or not learn:
            out.events.append(self._event("agent.mode", {"mode": mode}))

    def _model_now(self, model: str, out: Outgoing, *, learn: bool = True) -> None:
        if model == self.model:
            return
        known, self.model = self.model, model
        if known is not None or not learn:
            out.events.append(self._event("agent.model", {"model": model,
                                                          "effort": self.effort}))

    def _catalog_value(self, reported: str, prefer: str | None) -> str:
        """The catalog value of a model Claude reports: `prefer` when it is that model (an
        alias and its resolved id are one), else the table's entry for it (an entry other than
        `default` first), else the name as reported."""
        def resolved(value: str | None) -> str | None:
            return next((m.get("resolvedModel") for m in self._models
                         if m["value"] == value), None)
        if prefer is not None and reported in (prefer, resolved(prefer)):
            return prefer
        values = [m["value"] for m in self._models if reported == m["value"]] \
            or [m["value"] for m in self._models if reported == m.get("resolvedModel")]
        named = [v for v in values if v != DEFAULT_MODEL]
        return (named or values or [reported])[0]

    def _control_request_in(self, message: dict, replayed: bool, out: Outgoing) -> None:
        request_id = message.get("request_id")
        request = message.get("request")
        if not isinstance(request_id, str):
            return
        if not isinstance(request, dict) or request.get("subtype") != "can_use_tool":
            self._answer(request_id, None, _line({"type": "control_response", "response": {
                "subtype": "error", "request_id": request_id, "error": UNHANDLED}}),
                replayed, out)
            return
        if not replayed and (request_id in self._requests or request_id in self._answered):
            # Claude asks again (after a fresh `initialize`, say): reported or answered already
            return
        self._turn_line(replayed, out)
        tool_name = request.get("tool_name")
        tool_name = tool_name if isinstance(tool_name, str) else ""
        tool_input = request.get("input") if isinstance(request.get("input"), dict) else {}
        tool_use_id = request.get("tool_use_id")
        if tool_name == ASK_TOOL:
            questions = _questions(tool_input)
            if questions is None:
                self._answer(request_id, tool_use_id, self._permission(request_id, {
                    "behavior": "deny", "message": UNREADABLE_QUESTIONS}), replayed, out)
                return
            question = _Request(tool_input, None, question=True, tool_use_id=tool_use_id)
            if replayed and request_id in self._answered:
                out.items += self._unmark(question)
            else:
                self._requests[request_id] = question
                out.items += self._mark(request_id, question)
            out.events.append(self._event("agent.question", {"request_id": request_id,
                                                              "questions": questions}))
            return
        if self.mode == "full" and request.get("requires_user_interaction") is not True \
                and not _dangerous_removal(request.get("decision_reason")):
            self._answer(request_id, tool_use_id, self._permission(request_id, {
                "behavior": "allow", "updatedInput": tool_input}), replayed, out)
            return
        held = _Request(tool_input, request.get("permission_suggestions"), question=False,
                        tool_use_id=tool_use_id)
        if replayed and request_id in self._answered:
            # answered before the restart: its item waits on nothing
            out.items += self._unmark(held)
        else:
            self._requests[request_id] = held
            out.items += self._mark(request_id, held)
        agent_id = request.get("agent_id")
        out.events.append(self._event("agent.approval", {
            "request_id": request_id,
            "kind": _kind(tool_name),
            "tool_name": tool_name,
            "call_key": call_key(agent_id if isinstance(agent_id, str) else None, tool_name,
                                 tool_input),
            "options": held.options(),
        }))

    def _rate_limit(self, info: object, out: Outgoing) -> None:
        """The limit state for the turn's end, which the last event before it sets, and the
        usage of its windows: `utilization` from 0 to 1, the top-level `resetsAt` the reset of
        the window `rateLimitType` names."""
        if not isinstance(info, dict):
            return
        status = info.get("status")
        self._limited = (isinstance(status, str) and status not in LIMIT_OK) \
            or info.get("errorCode") == CREDITS_REQUIRED
        self._limit_resets = _epoch(info.get("resetsAt"))
        windows = info.get("unifiedWindows")
        if not isinstance(windows, dict):
            # an event without windows: its own `utilization` is the `rateLimitType` window's
            kind = info.get("rateLimitType")
            windows = {kind: {"utilization": info.get("utilization")}} \
                if kind in WINDOWS else {}
        found = {}
        for kind in WINDOWS:
            window = windows.get(kind)
            used = _number(window.get("utilization")) if isinstance(window, dict) else None
            if used is not None:
                resets = self._limit_resets if kind == info.get("rateLimitType") \
                    else _epoch(window.get("resetsAt"))
                found[kind] = (_percent(used * 100), resets)
        self._usage_now(found, out)

    def _get_usage(self, limits: object, out: Outgoing) -> None:
        """`get_usage`'s `rate_limits`: `utilization` in percent, `resets_at` an ISO time."""
        if not isinstance(limits, dict):
            return
        found = {}
        for kind in WINDOWS:
            window = limits.get(kind)
            used = _number(window.get("utilization")) if isinstance(window, dict) else None
            if used is not None:
                found[kind] = (_percent(used), _epoch(window.get("resets_at")))
        self._usage_now(found, out)

    def _usage_now(self, found: dict[str, tuple[int, int | None]], out: Outgoing) -> None:
        """`agent.usage` with every window known, when one changed since the last sent. A
        window reported without a reset keeps the one it had."""
        usage = dict(self._usage)
        for kind, (used, resets) in found.items():
            usage[kind] = (used, resets if resets is not None
                           else usage.get(kind, (0, None))[1])
        if usage == self._usage:
            return
        self._usage = usage
        out.events.append(self._event("agent.usage", {"windows": [
            {"kind": kind, "used_percent": usage[kind][0], "resets_at": usage[kind][1]}
            for kind in WINDOWS if kind in usage]}))

    def _result(self, message: dict, out: Outgoing) -> None:
        for request_id in list(self._requests):
            out.events.append(self._resolved(request_id, CANCELLED))
        self._requests.clear()
        out.items += self._items.cancel_requests()
        subtype = message.get("subtype")
        error_class = resets_at = None
        if subtype == "success" and message.get("is_error") is not True:
            status = "completed"
        elif subtype == "error_during_execution" and self._interrupted:
            status = "interrupted"
            # Claude may have dropped the prompts queued behind it; one it still runs opens its
            # own turn, so a count left high would only mark every later prompt queued
            self._queued = 0
        else:
            status = "failed"
            if self._limited:
                error_class, resets_at = "limit", self._limit_resets
            elif _names_login(message):
                error_class = "auth"
            else:
                error_class = "transient"
        out.events.append(self._event("agent.turn_ended", {
            "turn_id": self._turn, "status": status, "error_class": error_class,
            "resets_at": resets_at}))
        self._turn = None
        self._interrupted = False
        self._limited, self._limit_resets = False, None

    # ---- Helpers ----

    def _open_turn(self) -> None:
        self._turn_id += 1
        self._turn = self._turn_id
        self._interrupted = False

    def _request_id(self) -> str:
        self._next_request += 1
        return f"mooring-{self._token}-{self._next_request}"

    @staticmethod
    def _control_request(request_id: str, request: dict) -> str:
        return _line({"type": "control_request", "request_id": request_id, "request": request})

    @staticmethod
    def _permission(request_id: str, permission: dict) -> str:
        return _line({"type": "control_response", "response": {
            "subtype": "success", "request_id": request_id, "response": permission}})

    def _resolved(self, request_id: str, decision: str) -> AgentEvent:
        return self._event("agent.resolved", {"request_id": request_id, "decision": decision})

    def _event(self, event_type: str, fields: dict) -> AgentEvent:
        return AgentEvent(event_type, fields, self.agent_session_id)


def _valid_answers(answers: object) -> bool:
    return isinstance(answers, dict) and bool(answers) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in answers.items())


def _tool_results(message: dict) -> set[str]:
    """The tool calls a `user` line carries results for."""
    inner = message.get("message")
    content = inner.get("content") if isinstance(inner, dict) else None
    if not isinstance(content, list):
        return set()
    return {block["tool_use_id"] for block in content if isinstance(block, dict)
            and block.get("type") == "tool_result" and isinstance(block.get("tool_use_id"), str)}


def _dangerous_removal(reason: object) -> bool:
    """Claude's `rm` check holds a removal for its target: a system folder, the working folder
    or one above it, or one it could not analyse. A glob it could not resolve only because of an
    earlier `cd` is not one. Adapted from herder's `dangerous_removal`."""
    return isinstance(reason, str) and reason.startswith("Dangerous ") \
        and UNRESOLVED_TARGET not in reason


def _names_login(message: dict) -> bool:
    texts = [message.get("result")]
    if isinstance(message.get("errors"), list):
        texts += message["errors"]
    return any(isinstance(t, str) and LOGIN_RX.search(t) for t in texts)
