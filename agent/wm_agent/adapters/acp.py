"""The ACP adapter: an ACP agent's JSON-RPC 2.0 in, `agent.*` events out, for every profile.

Adapted from herder-sh/herder@9602a7f7c618346313aa25dc5b119a5b098bd442
crates/herder-adapters/src/acp/session.rs (Apache-2.0) and from
slopus/happy@ad2052b78bca43fdfde5b10ac220a572a87419d1 packages/happy-cli/src/agent/acp/AcpBackend.ts
(MIT). What differs between agents is the session's `Profile` (adapters/acp_profiles.py).

One `<program> acp` per session, one JSON-RPC 2.0 message per line.

- `begin` writes `initialize` with no client file system and no terminal; its answer is followed
  by `session/new`, `session/load` (or `session/resume` for an agent without `loadSession`;
  the load's replay gives no live items, and the history read has it as the conversation so
  far), or `session/fork` of `source`, with `cwd` and no MCP servers. An agent that offers
  neither a load nor a resume for a resume, or no fork for a fork, is refused, as an agent's
  error answer is: the start's turn fails and the runtime closes the agent's input. Then each
  of the session's mode, model and effort that the agent offers and runs another value of is
  set (`session/set_config_option`, or `session/set_mode` for a profile with `modes_by:
  "set_mode"`); `agent.identified` follows once those are answered, with the session id the
  agent picked, the values it runs and the capabilities the profile and the agent's answers
  give. Then the start's first prompt, if any, opens the first turn. A prompt before
  `agent.identified` is `busy`, so none runs in the agent's own default mode.
- A prompt between turns is `session/prompt`; it opens the turn at once (`agent.turn_started`),
  and its answer ends it: `end_turn` is `completed`, `cancelled` `interrupted`, any other
  reason `failed` and `fatal`, and an error answer `failed` with the class of its message and
  data (`classify.error_class`). A prompt answer opens no turn, so its events start at index 1.
  One prompt during a turn is held, acked `queued`, and sent as the next turn when the running
  one ends; another while one is held is `busy`. An interrupt drops the held prompt, and so does
  the agent's exit, without a word: its ack went out already.
- A `session/request_permission` becomes `agent.approval`: `kind` `edit` for an `edit` tool
  call, `command` for `execute`, else `tool`; `tool_name` its title cut to 64 characters;
  `options` `allow` (the first `allow_once`), `allow_always` (the first `allow_always`) and
  `deny` (the first `reject_once`, else `reject_always`), each only when offered. Its
  `request_id` is `<toolCallId>/<JSON-RPC id of the request>`, the same for every adapter of
  the process. `tool_name` is the ACP kind instead of the title for an `execute` call, and for
  a title that is one of the call's input strings, since a command's title is the command. A
  request that opens no turn starts its events at index 1. A decision answers the matching
  option `selected`; `answers` are refused.
- `interrupt` writes `session/cancel` and answers every open request `cancelled`; the turn
  then ends `interrupted`, whatever its answer says. A permission request the agent raises
  after it is answered `cancelled` at once, with no `agent.approval`. An interrupt before the
  start's first prompt went out drops that prompt and ends its turn `interrupted`, with no
  `session/cancel`.
- `set_mode` and `set_model` write the config option (a model with an effort: the model, then
  the effort) and ack once the agent answered: `ok`, with `agent.mode` or `agent.model` when
  the value changed; an error answer acks `refused`. A profile whose modes are permission
  files read at start (`mode_files`, OpenCode) acks `set_mode` `start_only` and writes nothing.
  Several Mooring modes may share an agent value (OpenCode's `build`): the session's own mode
  is kept while the agent runs its value. A `config_option_update` or
  `current_mode_update` that changes the mode or the model outside a `set_*` sends `agent.mode`
  or `agent.model` too.
- `commands` are the latest `available_commands_update`'s.
- `history` answers from the items the adapter made since it began or adopted the process,
  live or from a `session/load` start's replay (which goes out as no live item), as
  `Outgoing.replay`: each item an update after the first `after` touched, whole, the count of
  updates, and the adapter's token as the stream they count in.
- Any other request of the agent (`fs/*`, `terminal/*`) gets a JSON-RPC error: Mooring is no
  file system and no terminal.
- `adopt` takes up a process another adapter began: nothing is written. A replayed permission
  request or update of a turn (a chunk, a tool call, a plan) opens a running turn silently, and
  a prompt answer (its `stopReason`) to a request of another adapter, replayed or live, ends the
  running turn (opened silently first when none is known), unless this adapter's own prompt
  runs. An answer of another adapter's request that carries config options updates them, with
  `agent.mode` or `agent.model` when the values changed. The answers to replayed requests wait
  for `settle`. A prompted adoption cannot know its prompt's text: when its session is
  identified, the start's turn opens and fails at once (`fatal`), unless the replay shows the
  turn ran.
- `shutdown` gives `session/cancel` and answers every open request `cancelled` (with
  `agent.resolved`), and writes nothing after them; the caller closes stdin.
  Events never carry a prompt, a message, tool input or output, or a diff.
"""
import json
import logging
import uuid
from pathlib import Path

from wm_agent.adapters import AgentEvent, Outgoing, acp_profiles
from wm_agent.adapters.acp_items import AcpItems
from wm_agent.adapters.acp_profiles import Profile
from wm_agent.adapters.classify import error_class
from wm_agent.adapters.jsonrpc import Codec, JsonRpcError, Notification, Request, Result
from wm_agent.argv import TEXT_MAX_BYTES
from wm_agent.chat_items import cut
from wm_agent.hook import call_key

log = logging.getLogger("wm.adapter.acp")

STARTS = ("new", "resume", "fork")
ALLOW, ALLOW_ALWAYS, DENY = "allow", "allow_always", "deny"
CANCELLED = "cancelled"
# A Mooring decision to the ACP option kinds that answer it, the first offered taken.
OPTION_KINDS = {ALLOW: ("allow_once",), ALLOW_ALWAYS: ("allow_always",),
                DENY: ("reject_once", "reject_always")}
APPROVAL_KIND = {"edit": "edit", "execute": "command"}
STOP = {"end_turn": "completed", "cancelled": "interrupted"}
# The `session/update` kinds that belong to a running turn.
TURN_UPDATES = ("user_message_chunk", "agent_message_chunk", "agent_thought_chunk", "tool_call",
                "tool_call_update", "plan")
# A turn's end to the status of its tools still running (docs/reference/chat-items.md).
TOOL_END = {"interrupted": "cancelled", "failed": "error"}
TOOL_NAME_MAX = 64
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
UNHANDLED = "Mooring does not handle this request"
# The ids of `begin`'s requests, so an adapter that adopts a process knows their answers.
INITIALIZE_ID = "mooring-init"
SESSION_ID = "mooring-session"
ANSWERED_MAX = 1024
COMMANDS_MAX = 256


def _ack(ack: str, reason: str | None = None, **fields) -> dict:
    if reason is None:
        return {"t": "ack", "ack": ack, "ok": True, **fields}
    return {"t": "ack", "ack": ack, "ok": False, "reason": reason}


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _rpc_key(rpc_id: object) -> str:
    return json.dumps(rpc_id)


def _error_text(message: JsonRpcError) -> str:
    """An error answer's message and data, only to be searched by the classifier."""
    data = message.data
    if data is None:
        return message.message
    return f"{message.message} {data if isinstance(data, str) else json.dumps(data)}"


def _choices(option: dict | None) -> list[str]:
    values = []
    for choice in (option or {}).get("options") or []:
        if isinstance(choice, dict) and isinstance(choice.get("options"), list):
            values += _choices(choice)
        elif isinstance(choice, dict) and isinstance(choice.get("value"), str):
            values.append(choice["value"])
    return values


def _strings(value: object) -> set[str]:
    """Every string inside a JSON value."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return set().union(*(_strings(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(_strings(v) for v in value))
    return set()


def _option(options: list[dict] | None, category: str) -> dict | None:
    return acp_profiles.config_option({"configOptions": options or []}, category)


class _Request:
    """A permission request the agent waits on, by the request id core sees."""

    def __init__(self, rpc_id: int | str, tool_call_id: str, options: dict[str, str]) -> None:
        self.rpc_id = rpc_id
        self.tool_call_id = tool_call_id
        # Mooring decision to the agent's optionId.
        self.options = options


class _Recent:
    """At most `ANSWERED_MAX` keys, the oldest dropped first."""

    def __init__(self) -> None:
        self._keys: dict[str, None] = {}

    def add(self, key: str) -> None:
        self._keys.pop(key, None)
        self._keys[key] = None
        while len(self._keys) > ANSWERED_MAX:
            del self._keys[next(iter(self._keys))]

    def __contains__(self, key: object) -> bool:
        return key in self._keys


class AcpAdapter:
    def __init__(self, session_id: int, mode: str | None, *, profile: Profile,
                 model: str | None = None, effort: str | None = None,
                 agent_session_id: str | None = None,
                 models: list[dict] | tuple[dict, ...] | None = None, start: str = "new",
                 source: str | None = None, cwd: str | Path | None = None) -> None:
        """`start` is `new`, `resume` or `fork`; `source` the session a resume or a fork names;
        `cwd` the session's folder. `models` is accepted for the registry's factory; an ACP
        agent's model ids are the catalog's values."""
        if mode is not None and mode not in acp_profiles.offered_modes(profile):
            raise ValueError(f"unknown mode {mode!r}")
        if start not in STARTS or (start != "new") != (source is not None):
            raise ValueError(f"bad start {start!r}")
        self.session_id = session_id
        self.profile = profile
        self.mode = mode or "ask"
        self.model = model
        self.effort = effort
        self.agent_session_id = agent_session_id
        self._start = start
        self._source = source
        self._cwd = str(cwd) if cwd is not None else None
        self._codec = Codec(with_version=True)
        self._token = uuid.uuid4().hex[:8]
        self._next_request = 0
        self._initialized = False
        self._identified = False
        self._closed = False
        self._init: dict = {}
        self._agent_version: str | None = None
        self._modes: dict | None = None
        # A replayed `initialize` answer: the session request waits for `settle`.
        self._initialize_owed = False
        # `session/load`'s replay runs until its answer: no live items.
        self._loading = False
        self._setup_pending = 0
        # The open turn: Mooring's prompt number, and whether it was interrupted.
        self._turn_id = 0
        self._turn: int | None = None
        self._interrupted = False
        self._first_prompt: str | None = None
        self._owed_start = False
        # The open turn was opened by a replay, with no `agent.turn_started`.
        self._silent = False
        self._held: str | None = None
        # The adapter's own requests the agent has not answered: id to (method, ack, value).
        self._own: dict[str, tuple[str, str | None, object]] = {}
        # A `set_*` in flight, by what it sets, so an update meanwhile sends no event.
        self._setting = {"mode": 0, "model": 0}
        self._requests: dict[str, _Request] = {}
        self._answered = _Recent()
        self._deferred: dict[str, str] = {}
        self._commands: tuple[dict, ...] = ()
        self._items = AcpItems(f"{self._token}:")
        self._items.set_model(model)

    # ---- State ----

    @property
    def initialized(self) -> bool:
        """The session is known: the agent takes prompts."""
        return self._initialized

    @property
    def identified(self) -> bool:
        return self._identified

    @property
    def in_turn(self) -> bool:
        return self._turn is not None

    @property
    def commands(self) -> tuple[dict, ...]:
        return self._commands

    def held(self) -> list[str]:
        return list(self._requests)

    # ---- Lifecycle ----

    def begin(self, prompt: str | None = None) -> Outgoing:
        """`initialize`; the rest follows its answer. `prompt` (checked by the start already)
        is the first turn, whose `agent.turn_started` follows `agent.identified`."""
        if prompt:
            self._first_prompt = prompt
            self._open_turn()
            self._owed_start = True
        return Outgoing(lines=[self._line(INITIALIZE_ID, "initialize",
                                          acp_profiles.initialize_params())])

    def adopt(self, *, identified: bool = True, prompted: bool = False) -> Outgoing:
        """A process another adapter began. `identified`: its session is known and runs; else
        the answers to `begin`'s requests are still to come, and with `prompted` the start's
        turn waits for them as after `begin`."""
        if identified:
            self._initialized = self._identified = True
            # what an earlier `adopt` or `begin` opened is the replay's to show
            self._turn = None
            self._owed_start = self._silent = self._interrupted = False
            self._first_prompt = self._held = None
            return Outgoing()
        if prompted:
            self._open_turn()
            self._owed_start = True
        return Outgoing()

    def note_answered(self, request_ids: list[str]) -> None:
        """The JSON-RPC ids (as JSON) of agent requests the bridge saw answered."""
        for key in request_ids:
            self._answered.add(key)

    def settle(self) -> Outgoing:
        lines = [] if self._closed else list(self._deferred.values())
        out = Outgoing(lines=lines)
        if self._initialize_owed and not self._closed:
            self._open_session(out)
        self._initialize_owed = False
        for key in self._deferred:
            self._answered.add(key)
        self._deferred.clear()
        return out

    def exited(self) -> Outgoing:
        self._closed = True
        acks = [_ack(ack, "stale") for _, ack, _ in self._own.values() if ack is not None]
        self._own.clear()
        self._held = None
        return Outgoing(acks=acks, items=self._items.cancel_requests())

    def shutdown(self) -> Outgoing:
        """`session/cancel` and every open request answered `cancelled`, as an interrupt
        does; the caller closes the agent's stdin next."""
        if self._closed:
            return Outgoing()
        self._closed = True
        self._held = None
        if self.agent_session_id is None:
            return Outgoing()
        out = Outgoing(lines=[self._codec.notify("session/cancel",
                                                 {"sessionId": self.agent_session_id})])
        self._cancel_requests(out, answer=True)
        return out

    # ---- Commands ----

    def prompt(self, text: str, ack: str) -> Outgoing:
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if len(text.encode(errors="surrogatepass")) > TEXT_MAX_BYTES:
            return Outgoing(acks=[_ack(ack, "too_long")])
        if not self._identified:
            # the session's mode is not set yet
            return Outgoing(acks=[_ack(ack, "busy")])
        if self._turn is not None:
            if self._held is not None:
                return Outgoing(acks=[_ack(ack, "busy")])
            self._held = text
            return Outgoing(acks=[_ack(ack, queued=True)])
        self._open_turn()
        out = Outgoing(events=[self._event("agent.turn_started", {"turn_id": self._turn})],
                       acks=[_ack(ack)])
        self._send_prompt(text, out)
        return out

    def decide(self, request_id: str, decision: str | None, answers: dict[str, str] | None,
               ack: str) -> Outgoing:
        request = None if self._closed else self._requests.get(request_id)
        if request is None:
            return Outgoing(acks=[_ack(ack, "stale")])
        if answers is not None or decision not in request.options:
            return Outgoing(acks=[_ack(ack, "bad_decision")])
        del self._requests[request_id]
        self._answered.add(_rpc_key(request.rpc_id))
        line = self._codec.result(request.rpc_id, {"outcome": {
            "outcome": "selected", "optionId": request.options[decision]}})
        return Outgoing(lines=[line], events=[self._resolved(request_id, decision)],
                        acks=[_ack(ack)], items=self._items.request(request.tool_call_id, None))

    def interrupt(self, ack: str) -> Outgoing:
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if self._owed_start or self._first_prompt is not None:
            # the start's prompt has not gone out: it never will, and nothing runs to cancel
            out = Outgoing(acks=[_ack(ack)])
            if self._owed_start:
                self._owed_start = False
                out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
            self._first_prompt = None
            self._end_turn("interrupted", None, out)
            return out
        if self._turn is None or self.agent_session_id is None:
            return Outgoing(acks=[_ack(ack)])
        self._interrupted = True
        self._held = None
        out = Outgoing(lines=[self._codec.notify("session/cancel",
                                                 {"sessionId": self.agent_session_id})],
                       acks=[_ack(ack)])
        self._cancel_requests(out, answer=True)
        return out

    def set_mode(self, mode: str, ack: str) -> Outgoing:
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if mode not in self.profile.modes:
            return Outgoing(acks=[_ack(ack, "bad_mode")])
        if self.profile.mode_files:
            # the agent read its permissions at start: a new session takes another mode
            return Outgoing(acks=[_ack(ack, "start_only")])
        if not self._initialized or self.agent_session_id is None:
            return Outgoing(acks=[_ack(ack, "busy")])
        self._setting["mode"] += 1
        return Outgoing(lines=[self._set_mode_line(mode, ("set_mode", ack, mode))])

    def set_model(self, model: str, ack: str, effort: str | None = None) -> Outgoing:
        """The model's config option, then the effort's when one is given; an effort the agent
        has no option for is refused, and a model it does not list is unknown."""
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if not self._initialized or self.agent_session_id is None:
            return Outgoing(acks=[_ack(ack, "busy")])
        options = self._items.config_options
        model_option = _option(options, "model")
        if model_option is None or model not in _choices(model_option):
            return Outgoing(acks=[_ack(ack, "unknown_model")])
        effort_option = _option(options, "thought_level")
        if effort is not None and (effort_option is None or effort not in _choices(
                effort_option)):
            return Outgoing(acks=[_ack(ack, "bad_effort")])
        self._setting["model"] += 1
        state = {"effort": effort, "before": (self.model, self.effort), "ok": True}
        return Outgoing(lines=[self._config_line(model_option["id"], model,
                                                 ("set_model", ack, state))])

    def history(self, ack: str, after: int = 0) -> Outgoing | None:
        """The items an update after this adapter's first `after` touched, whole, from the
        converter's log: what it showed live and a `session/load` start's replay. Its position counts in
        the adapter's own stream, its token, which its item ids carry. None once the agent
        exited."""
        if self._closed:
            return None
        log_ = self._items.log
        return Outgoing(acks=[_ack(ack, replay=True)], replay=log_.since(after),
                        replay_facts=self._items.facts(), replay_turns=log_.count,
                        replay_stream=self._token)

    # ---- Lines from the agent ----

    def on_line(self, line: str, *, replayed: bool = False) -> Outgoing:
        message = self._codec.parse(line)
        out = Outgoing()
        if isinstance(message, Notification):
            if message.method == "session/update":
                self._update(message.params, replayed, out)
        elif isinstance(message, Request):
            self._agent_request(message, replayed, out)
        elif isinstance(message, Result | JsonRpcError):
            self._answer(message, replayed, out)
        if self._closed:
            out.lines = []
        facts = self._items.take_facts()
        if facts:
            out.facts = facts
        return out

    def _update(self, params: object, replayed: bool, out: Outgoing) -> None:
        update = params.get("update") if isinstance(params, dict) else None
        if not isinstance(update, dict):
            return
        kind = update.get("sessionUpdate")
        if kind == "available_commands_update":
            self._set_commands(update.get("availableCommands"))
            return
        if kind == "user_message_chunk" and self._turn is not None and not self._loading:
            # the agent's echo of the prompt that opened the turn: its item is made already
            return
        if replayed and kind in TURN_UPDATES and self._turn is None and not self._loading:
            # a turn the adapter before this one saw open
            self._open_turn()
            self._silent = True
        try:
            items = self._items.feed(update)
        except Exception as error:  # noqa: BLE001 - the chat never stops a session's events;
            # no traceback, as its message might hold item text
            log.error("session %s: chat items of a line failed (%s)", self.session_id,
                      type(error).__name__)
            items = []
        if not self._loading:
            out.items += items
        if kind in ("config_option_update", "current_mode_update") and self._identified:
            self._agent_changed(out)

    def _set_commands(self, commands: object) -> None:
        found = []
        for command in commands if isinstance(commands, list) else []:
            if not isinstance(command, dict) or not isinstance(command.get("name"), str):
                continue
            spec = command.get("input")
            hint = spec.get("hint") if isinstance(spec, dict) else None
            description = command.get("description")
            found.append({"name": cut(command["name"], 64)[0],
                          "description": cut(description, 512)[0]
                          if isinstance(description, str) else None,
                          "argument_hint": cut(hint, 256)[0] if isinstance(hint, str) else None})
        self._commands = tuple(found[:COMMANDS_MAX])

    def _agent_changed(self, out: Outgoing) -> None:
        """A mode or model the agent changed itself, outside a `set_*`."""
        if not self._setting["mode"]:
            mode = self._agent_mode()
            if mode is not None and mode != self.mode:
                self.mode = mode
                out.events.append(self._event("agent.mode", {"mode": mode}))
        if not self._setting["model"]:
            self._model_event(out)

    def _model_event(self, out: Outgoing) -> None:
        model, effort = self._agent_model()
        if (model, effort) != (self.model, self.effort):
            self.model, self.effort = model, effort
            out.events.append(self._event("agent.model", {"model": model, "effort": effort}))

    def _agent_mode(self) -> str | None:
        """The Mooring mode the agent's current value maps to, the session's own first, or
        None."""
        modes = sorted(self.profile.modes.items(), key=lambda item: item[0] != self.mode)
        if self.profile.modes_by == "set_mode":
            current = self._items.current_mode
            return next((m for m, (_, value) in modes if value == current), None)
        for mode, (config_id, value) in modes:
            option = next((o for o in self._items.config_options or []
                           if o.get("id") == config_id), None)
            if option is not None and option.get("currentValue") == value:
                return mode
        return None

    def _agent_model(self) -> tuple[str | None, str | None]:
        options = self._items.config_options
        model_option, effort_option = _option(options, "model"), _option(options, "thought_level")
        model = _str((model_option or {}).get("currentValue")) if model_option else self.model
        effort = _str((effort_option or {}).get("currentValue")) if effort_option else None
        return model, effort

    def _answer(self, message: Result | JsonRpcError, replayed: bool, out: Outgoing) -> None:
        key = message.id
        ok = isinstance(message, Result)
        value = message.value if ok and isinstance(message.value, dict) else {}
        if key == SESSION_ID:
            self._initialize_owed = False
        if key == INITIALIZE_ID:
            if not ok:
                log.error("session %s: the agent refused initialize (%s)", self.session_id,
                          message.code)
                self._refused(message, out)
                return
            self._init = value
            info = value.get("agentInfo") if isinstance(value.get("agentInfo"), dict) else {}
            self._agent_version = _str(info.get("version"))
            if replayed:
                # the adapter before this one wrote what follows, unless the replay shows not
                self._initialize_owed = not self._identified
            else:
                self._open_session(out)
            return
        if key == SESSION_ID:
            self._loading = False
            if ok:
                self._session_answered(value, replayed, out)
            else:
                log.error("session %s: the agent refused the session (%s)", self.session_id,
                          message.code)
                self._refused(message, out)
            return
        own = self._own.pop(key, None) if isinstance(key, str) else None
        if own is None:
            self._other_answer(ok, value, message, out)
            return
        method, ack, state = own
        if ok and isinstance(value.get("configOptions"), list):
            self._items.set_options(value["configOptions"])
        if method == "session/prompt":
            self._prompt_answered(message, out)
        elif method == "setup":
            if not ok:
                log.error("session %s: the agent refused a setting (%s)", self.session_id,
                          message.code)
            elif isinstance(state, str):
                self._items.current_mode = state
            self._setup_pending -= 1
            if self._setup_pending == 0:
                self._identify(out)
        elif method == "set_mode":
            self._mode_set(ok, ack, state, out)
        elif method == "set_model":
            self._model_set(ok, ack, state, out)

    def _other_answer(self, ok: bool, value: dict, message: Result | JsonRpcError,
                      out: Outgoing) -> None:
        """An answer to a request of the adapter before this one, replayed or live."""
        if ok and isinstance(value.get("configOptions"), list):
            # its setup or a `set_*` the owner made: the session runs these values now
            self._items.set_options(value["configOptions"])
            if self._identified:
                self._agent_changed(out)
        if ok and "stopReason" in value and not any(
                method == "session/prompt" for method, _, _ in self._own.values()):
            # its prompt's answer: the turn that ran when this adapter took over ends
            if self._turn is None:
                self._open_turn()
                self._silent = True
            self._prompt_answered(message, out)

    def _open_session(self, out: Outgoing) -> None:
        """The session request a start makes after `initialize`."""
        agent = self._init.get("agentCapabilities")
        agent = agent if isinstance(agent, dict) else {}
        session = agent.get("sessionCapabilities")
        session = session if isinstance(session, dict) else {}
        params: dict = {"cwd": self._cwd, "mcpServers": []}
        if self._start == "new":
            method = "session/new"
        elif self._start == "fork" and session.get("fork") is not None:
            method = "session/fork"
        elif self._start == "resume" and agent.get("loadSession") is True:
            # the load's replay is the conversation so far: the history read gives it
            method = "session/load"
            self._loading = True
        elif self._start == "resume" and session.get("resume") is not None:
            method = "session/resume"
        else:
            log.error("session %s: the agent cannot %s a session", self.session_id,
                      self._start)
            self._refused(None, out)
            return
        if self._source is not None:
            params = {"sessionId": self._source, **params}
        out.lines.append(self._line(SESSION_ID, method,
                                    {k: v for k, v in params.items() if v is not None}))

    def _session_answered(self, value: dict, replayed: bool, out: Outgoing) -> None:
        if self._identified:
            # a second session answer (a replay): the session keeps its id
            return
        if self._silent:
            # what a replayed `session/load` showed is no turn of this session
            self._turn = None
            self._silent = False
        session_id = _str(value.get("sessionId")) or self._source
        if session_id is None:
            log.error("session %s: the agent's session answer names no session",
                      self.session_id)
            self._refused(None, out)
            return
        self.agent_session_id = session_id
        if isinstance(value.get("configOptions"), list):
            self._items.set_options(value["configOptions"])
        modes = value.get("modes")
        if isinstance(modes, dict):
            self._modes = modes
            if isinstance(modes.get("currentModeId"), str):
                self._items.current_mode = modes["currentModeId"]
        self._initialized = True
        if not replayed:
            for line in self._setup_lines():
                out.lines.append(line)
                self._setup_pending += 1
        if self._setup_pending == 0:
            self._identify(out)

    def _setup_lines(self) -> list[str]:
        """The session's mode, model and effort where the agent runs another value."""
        lines = []
        options = self._items.config_options or []
        if self.mode in self.profile.modes:
            config_id, value = self.profile.modes[self.mode]
            if self.profile.modes_by == "set_mode":
                if self._modes is not None and self._items.current_mode != value:
                    lines.append(self._set_mode_line(self.mode, ("setup", None, value)))
            else:
                option = next((o for o in options if o.get("id") == config_id), None)
                if option is not None and option.get("currentValue") != value:
                    lines.append(self._config_line(config_id, value, ("setup", None, None)))
        for category, wanted in (("model", self.model), ("thought_level", self.effort)):
            option = _option(options, category)
            if wanted is not None and option is not None and option.get("currentValue") \
                    != wanted and wanted in _choices(option):
                lines.append(self._config_line(option["id"], wanted, ("setup", None, None)))
        return lines

    def _identify(self, out: Outgoing) -> None:
        self.model, self.effort = self._agent_model()
        self.mode = self._agent_mode() or self.mode
        self._items.set_model(self.model)
        self._identified = True
        seen = {**self._init, "configOptions": self._items.config_options or []}
        if self._modes is not None:
            seen["modes"] = self._modes
        out.events.append(self._event("agent.identified", {
            "agent": self.profile.agent,
            "agent_session_id": self.agent_session_id,
            "model": self.model,
            "effort": self.effort,
            "mode": self.mode,
            "capabilities": acp_profiles.capabilities(self.profile, seen),
            "agent_version": self._agent_version,
        }))
        owed, self._owed_start = self._owed_start, False
        if owed:
            out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
        if self._first_prompt is not None:
            text, self._first_prompt = self._first_prompt, None
            self._send_prompt(text, out)
        elif owed:
            # a prompted adoption: the prompt's text went with the adapter before this one
            self._end_turn("failed", "fatal", out)

    def _refused(self, message: JsonRpcError | None, out: Outgoing) -> None:
        """No session to run in: the start's turn, if it had a prompt, fails at once with the
        refusal's class, and the runtime closes the agent's input, so the process ends."""
        if self._turn is not None:
            if self._owed_start:
                self._owed_start = False
                out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
            self._first_prompt = None
            self._end_turn("failed", error_class(_error_text(message)) if message else "fatal",
                           out)
        self._closed = True
        out.close = True

    def _prompt_answered(self, message: Result | JsonRpcError, out: Outgoing) -> None:
        if self._turn is None:
            return
        out.first_index = 1
        if self._interrupted:
            self._end_turn("interrupted", None, out)
        elif isinstance(message, JsonRpcError):
            self._end_turn("failed", error_class(_error_text(message)), out)
        else:
            reason = message.value.get("stopReason") if isinstance(message.value, dict) \
                else None
            status = STOP.get(reason, "failed")
            self._end_turn(status, "fatal" if status == "failed" else None, out)

    def _mode_set(self, ok: bool, ack: str | None, mode: object, out: Outgoing) -> None:
        self._setting["mode"] -= 1
        if not ok:
            if ack is not None:
                out.acks.append(_ack(ack, "refused"))
            return
        if self.profile.modes_by == "set_mode" and isinstance(mode, str):
            self._items.current_mode = self.profile.modes[mode][1]
        if ack is not None:
            out.acks.append(_ack(ack))
        if isinstance(mode, str) and mode != self.mode:
            self.mode = mode
            out.events.append(self._event("agent.mode", {"mode": mode}))

    def _model_set(self, ok: bool, ack: str | None, state: object, out: Outgoing) -> None:
        state = state if isinstance(state, dict) else {}
        effort = state.get("effort")
        effort_option = _option(self._items.config_options, "thought_level")
        if ok and effort is not None and effort_option is not None:
            # the model is set: its effort next, acked once that is answered
            state["effort"] = None
            out.lines.append(self._config_line(effort_option["id"], effort,
                                               ("set_model", ack, state)))
            return
        self._setting["model"] -= 1
        if ack is not None:
            out.acks.append(_ack(ack) if ok else _ack(ack, "refused"))
        self._model_event(out)
        self._items.set_model(self.model)

    def _agent_request(self, message: Request, replayed: bool, out: Outgoing) -> None:
        key = _rpc_key(message.id)
        answered = replayed and key in self._answered
        if message.method != "session/request_permission":
            if not answered:
                self._reply(key, self._codec.error(message.id, METHOD_NOT_FOUND, UNHANDLED),
                            replayed, out)
            return
        params = message.params if isinstance(message.params, dict) else {}
        tool = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
        call_id = _str(tool.get("toolCallId"))
        options = self._options(params.get("options"))
        if call_id is None or not options:
            if not answered:
                self._reply(key, self._codec.error(message.id, INVALID_PARAMS,
                                                   "no tool call or no options"), replayed, out)
            return
        request_id = f"{call_id}/{message.id}"
        if request_id in self._requests:
            return
        if self._interrupted and not answered:
            # raised after `session/cancel` went: cancelled at once, as the agent asks
            self._reply(key, self._codec.result(message.id, {"outcome": {"outcome": CANCELLED}}),
                        replayed, out)
            return
        out.first_index = 1
        if self._turn is None:
            # a request of a turn this adapter did not see open: one a replay runs
            self._open_turn()
            if replayed:
                self._silent = True
            else:
                out.first_index = 0
                out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
        if not self._items.knows(call_id):
            out.items += self._items.feed({**tool, "sessionUpdate": "tool_call"})
        if answered:
            return
        self._requests[request_id] = _Request(message.id, call_id, options)
        acp_kind = tool.get("kind") if isinstance(tool.get("kind"), str) else "other"
        tool_name = self._tool_name(tool, acp_kind)
        out.items += self._items.request(call_id, request_id)
        out.events.append(self._event("agent.approval", {
            "request_id": request_id,
            "kind": APPROVAL_KIND.get(acp_kind, "tool"),
            "tool_name": tool_name,
            "call_key": call_key(None, tool_name, {"call": call_id, "request": str(message.id)}),
            "options": list(options),
        }))

    @staticmethod
    def _tool_name(tool: dict, acp_kind: str) -> str:
        """The call's title, unless it may be the call's input: an `execute` call's title is
        its command, and any title equal to a string of `rawInput` is input."""
        title = _str(tool.get("title"))
        if title is None or acp_kind == "execute" or title in _strings(tool.get("rawInput")):
            return acp_kind
        return cut(title, TOOL_NAME_MAX)[0]

    @staticmethod
    def _options(offered: object) -> dict[str, str]:
        """Mooring decision to the agent's optionId, in the order `allow`, `allow_always`,
        `deny`, each only when the agent offers a kind of it."""
        offered = [o for o in offered if isinstance(o, dict)
                   and isinstance(o.get("optionId"), str)] if isinstance(offered, list) else []
        found = {}
        for decision, kinds in OPTION_KINDS.items():
            for kind in kinds:
                option = next((o for o in offered if o.get("kind") == kind), None)
                if option is not None:
                    found[decision] = option["optionId"]
                    break
        return found

    def _reply(self, key: str, line: str, replayed: bool, out: Outgoing) -> None:
        """An answer the adapter gives itself; for a replayed request, at `settle`."""
        if replayed:
            self._deferred[key] = line
        else:
            out.lines.append(line)
            self._answered.add(key)

    # ---- Turns ----

    def _open_turn(self) -> None:
        self._turn_id += 1
        self._turn = self._turn_id
        self._interrupted = False
        self._silent = False

    def _send_prompt(self, text: str, out: Outgoing) -> None:
        out.items += self._items.prompt(text)
        out.lines.append(self._request("session/prompt", {
            "sessionId": self.agent_session_id, "prompt": [{"type": "text", "text": text}]},
            None))

    def _cancel_requests(self, out: Outgoing, *, answer: bool) -> None:
        """Every open request closed `cancelled`; with `answer`, answered so to the agent."""
        for request_id, request in self._requests.items():
            if answer:
                out.lines.append(self._codec.result(request.rpc_id,
                                                    {"outcome": {"outcome": CANCELLED}}))
                self._answered.add(_rpc_key(request.rpc_id))
            out.events.append(self._resolved(request_id, CANCELLED))
        self._requests.clear()
        out.items += self._items.cancel_requests()

    def _end_turn(self, status: str, error_class_: str | None, out: Outgoing) -> None:
        self._cancel_requests(out, answer=False)
        out.items += self._items.end_turn(TOOL_END.get(status))
        out.events.append(self._event("agent.turn_ended", {
            "turn_id": self._turn, "status": status, "error_class": error_class_,
            "resets_at": None}))
        self._turn = None
        self._interrupted = self._silent = False
        if self._held is not None and not self._closed:
            text, self._held = self._held, None
            self._open_turn()
            out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
            self._send_prompt(text, out)

    # ---- Helpers ----

    def _line(self, rpc_id: str, method: str, params: dict) -> str:
        return json.dumps({"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params},
                          separators=(",", ":"), ensure_ascii=False)

    def _request(self, method: str, params: dict, ack: str | None,
                 state: object = None, kind: str | None = None) -> str:
        """A request with an id no other adapter of the session uses."""
        self._next_request += 1
        rpc_id = f"mooring-{self._token}-{self._next_request}"
        self._own[rpc_id] = (kind or method, ack, state)
        return self._line(rpc_id, method, params)

    def _config_line(self, config_id: str, value: str,
                     own: tuple[str, str | None, object]) -> str:
        kind, ack, state = own
        return self._request("session/set_config_option", {
            "sessionId": self.agent_session_id, "configId": config_id, "value": value},
            ack, state, kind)

    def _set_mode_line(self, mode: str, own: tuple[str, str | None, object]) -> str:
        """A Mooring mode's value, by the profile's way of setting it."""
        kind, ack, state = own
        config_id, value = self.profile.modes[mode]
        if self.profile.modes_by == "set_mode":
            return self._request("session/set_mode", {
                "sessionId": self.agent_session_id, "modeId": value}, ack, state, kind)
        return self._config_line(config_id, value, own)

    def _resolved(self, request_id: str, decision: str) -> AgentEvent:
        return self._event("agent.resolved", {"request_id": request_id, "decision": decision})

    def _event(self, event_type: str, fields: dict) -> AgentEvent:
        return AgentEvent(event_type, fields, self.agent_session_id)
