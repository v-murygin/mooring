"""The Codex adapter: `codex app-server`'s JSON-RPC in, `agent.*` events out.

Adapted from slopus/happy@7ae2baae0edf04aaebb135f131f1b0f5e703f24b
packages/happy-cli/src/codex/codexAppServerClient.ts (MIT), the mode table from
slopus/happy@07732a9752ad6aa59031ebad6939762473ad7017 packages/happy-cli/src/codex/executionPolicy.ts
(MIT), and herder-sh/herder@48340d37baea85d44f30ae3465342f61c789706a
crates/herder-adapters/src/codex/session.rs and codex/mod.rs (Apache-2.0). The request and answer
shapes are those of the pinned schema (agent/tests/fixtures/codex/<version>/schema).

One `codex app-server` per session, one JSON-RPC message per line without the `jsonrpc` field.

- `begin` writes `initialize` (with `experimentalApi`, which `turn/steer` and
  `item/tool/requestUserInput` belong to); its answer is followed by `initialized`,
  `account/rateLimits/read`, and `thread/start`, `thread/resume` or `thread/fork` with the
  session's folder, model and mode, always with the model, since Codex otherwise takes
  `config.toml`'s, also for a fork. The thread's answer makes the adapter `initialized`, sends
  `agent.identified` with the thread id as `agent_session_id`, and then the start's first prompt,
  if any, as the first `turn/start`.
- A prompt between turns is `turn/start` with the current model and effort; it opens the turn
  at once (`agent.turn_started`). A `turn/start` carries `approvalPolicy` and `sandboxPolicy`
  only when the mode changed them since the thread's start or the last turn, each alone, since
  Codex keeps them for later turns and a bare `sandboxPolicy` drops `config.toml`'s network
  access and writable roots. Every `turn/start` carries `collaborationMode`: `plan` in Tether's
  `plan` mode (on-request, read-only), `default` in any other, so leaving plan mode leaves
  Codex's too; its settings hold the model and the effort, since it takes precedence over
  both, and null developer instructions, Codex's own for the mode. Codex asks questions
  (`item/tool/requestUserInput`) only in its plan mode. A prompt during a turn is
  `turn/steer` into it; its ack waits for Codex's answer and says `steered: true`. When Codex
  refuses the steer, the same text goes as the next `turn/start`, at once when the turn has
  ended, else when it ends, and the ack says
  `steered: false`; a second refused steer while one waits so is acked `busy`. A prompt in the
  moment between a `turn/start` and Codex's turn id is acked `busy`. A turn Codex starts
  itself opens with its `turn/started`.
- `set_mode` and `set_model` store the value, carried by the next `turn/start`, and ack at once
  with `next_turn` (true while a turn runs); `agent.mode` or `agent.model` follows when the
  value changed. The effort changes live too (`live_effort`): `set_model` with an effort sets
  both, another model without one takes that model's default effort (none is sent), the same
  model without one keeps its effort. A session started without a mode runs `ask`.
- An approval (`item/commandExecution/requestApproval`, `item/fileChange/requestApproval`)
  becomes `agent.approval`, a question (`item/tool/requestUserInput`) `agent.question`. The
  `request_id` core sees is `<turn id>/<item id>/<n>`, `n` counting the requests of one item
  from 1, so a second request for an item gets a new id, and a resumed process, whose JSON-RPC
  ids start again, repeats none. A replayed request already answered still counts. A
  question's texts are kept by Codex's question id; a text repeated in one request is
  dropped, since answers come back by text. An approval offers the decisions its
  `availableDecisions` lists, all three when it has none: `allow` answers `accept`,
  `allow_always` `acceptForSession` and `deny` `decline`. `allow_always` is offered with
  `accept` even unlisted, and `deny` always: Codex takes both unlisted, and its command
  requests list an exec-policy amendment in place of `acceptForSession`. An amendment, which
  Codex keeps past the session, and `cancel` are never sent. A decision not offered is acked
  `bad_decision`.
- `item/permissions/requestApproval` and `mcpServer/elicitation/request` are declined and leave
  a notice; any other server request gets a JSON-RPC error, so Codex never waits.
- `serverRequest/resolved` for a request still held, and a turn's end, close it with
  `agent.resolved` `cancelled`.
- `turn/completed` ends the turn: `completed`, `interrupted` or `failed`. A failed turn's class
  comes from its `codexErrorInfo` where that names a usage limit, an auth failure or a transient
  fault, else from the phrase classifier; a `limit` carries the reached window's `resetsAt`.
- `account/rateLimits/read` and `account/rateLimits/updated` give `agent.usage`: a window of 300
  minutes is `five_hour`, one of 10080 `seven_day`; sent only when a window changed. An update
  names only what changed, so each slot merges into the last snapshot.
- `history` asks `thread/read` with turns; its answer gives the thread's items from a fresh
  converter, but those of the turns the read leaves out, with its facts and the count of its
  ended turns, as `Outgoing.replay`, `replay_facts` and `replay_turns`, never as live items, and
  an ack marked `replay`.
- `adopt` takes up a process another adapter began: the thread is known, nothing is written.
  Lines the bridge replays open a running turn silently; the adapter's own answers to replayed
  requests wait for `settle`, and a request the replay shows resolved is let go. A replayed
  `initialize` answer writes nothing: what follows it waits for `settle`, and is dropped when
  the replay showed the thread's answer or `thread/started`. Once identified, a thread answer
  is ignored, so the session's thread never changes.
- `shutdown` writes nothing more; the caller closes stdin. Events never carry a prompt, a
  command, an output or a diff.
"""
import json
import logging
import re
import uuid
from importlib import metadata

from wm_agent.adapters import AgentEvent, Outgoing
from wm_agent.adapters.classify import error_class
from wm_agent.adapters.codex_items import CodexItems, finished_turns
from wm_agent.adapters.jsonrpc import Codec, JsonRpcError, Notification, Request, Result
from wm_agent.argv import TEXT_MAX_BYTES
from wm_agent.hook import call_key

log = logging.getLogger("wm.adapter.codex")

AGENT = "codex"

CAPABILITIES = {
    "live_mode": True,
    "live_model": True,
    "live_effort": True,
    "questions": True,
    "plan_mode": True,
    "resume": True,
    "fork": True,
    "fork_at": False,
    "chosen_session_id": False,
    "gates_commands": True,
    "usage_windows": True,
    "slash_commands": False,
    "continue_on_mac": True,
}

# Tether mode to Codex's approval policy and sandbox. `plan` also runs Codex's `plan`
# collaboration mode, the only one in which Codex asks questions.
CODEX_MODE = {
    "ask": ("untrusted", "workspace-write"),
    "auto_edit": ("on-request", "workspace-write"),
    "plan": ("on-request", "read-only"),
    "allowed_only": ("never", "read-only"),
    "full": ("never", "danger-full-access"),
}
MODES = tuple(CODEX_MODE)
# A thread's sandbox mode as a turn's sandbox policy.
SANDBOX_POLICY = {
    "workspace-write": {"type": "workspaceWrite"},
    "read-only": {"type": "readOnly"},
    "danger-full-access": {"type": "dangerFullAccess"},
}
STARTS = {"new": "thread/start", "resume": "thread/resume", "fork": "thread/fork"}

ALLOW, ALLOW_ALWAYS, DENY = "allow", "allow_always", "deny"
ANSWERED, CANCELLED = "answered", "cancelled"
DECISIONS = {ALLOW: "accept", ALLOW_ALWAYS: "acceptForSession", DENY: "decline"}
APPROVALS = {"item/commandExecution/requestApproval": ("command", "commandExecution"),
             "item/fileChange/requestApproval": ("edit", "fileChange")}
QUESTION = "item/tool/requestUserInput"
DECLINED = {
    "item/permissions/requestApproval": {"permissions": {}, "scope": "turn"},
    "mcpServer/elicitation/request": {"action": "decline"},
}
DECLINED_NOTICE = "Codex asked for more access; Tether declined it"
METHOD_NOT_FOUND = -32601
UNHANDLED = "Tether does not handle this request"

# `codexErrorInfo` values that name a class; any other falls to the phrases.
LIMIT_INFO = ("usageLimitExceeded",)
AUTH_INFO = ("unauthorized",)
TRANSIENT_INFO = ("rateLimitExceeded", "serverOverloaded", "internalServerError",
                  "httpConnectionFailed", "responseStreamConnectionFailed",
                  "responseStreamDisconnected", "responseTooManyFailedAttempts")

WINDOWS = {300: "five_hour", 10080: "seven_day"}
WINDOW_ORDER = ("five_hour", "seven_day")
MODEL_RX = re.compile(r"^[A-Za-z0-9._\[\]-]{1,64}$")
EFFORT_RX = re.compile(r"^[a-z]{1,16}$")
# The ids of `begin`'s requests, so an adapter that adopts a process before its answers came
# knows them.
INITIALIZE_ID = "tether-init"
THREAD_ID = "tether-thread"
ANSWERED_MAX = 1024
# A turn's end to the status of its tools still running (docs/reference/chat-items.md).
TOOL_END = {"interrupted": "cancelled", "failed": "error"}


def _client_version() -> str:
    try:
        return metadata.version("tether")
    except metadata.PackageNotFoundError:
        return "0+unknown"


CLIENT_VERSION = _client_version()


def _line(body: dict) -> str:
    return json.dumps(body, separators=(",", ":"))


def _ack(ack: str, reason: str | None = None, **fields) -> dict:
    if reason is None:
        return {"t": "ack", "ack": ack, "ok": True, **fields}
    return {"t": "ack", "ack": ack, "ok": False, "reason": reason}


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _input(text: str) -> list[dict]:
    return [{"type": "text", "text": text}]


def _info_name(info: object) -> str | None:
    """A `codexErrorInfo`'s name: the string, or the one key of its object form."""
    if isinstance(info, str):
        return info
    if isinstance(info, dict) and len(info) == 1:
        return next(iter(info))
    return None


def _http_status(info: object) -> int | None:
    if isinstance(info, dict) and len(info) == 1:
        inner = next(iter(info.values()))
        status = inner.get("httpStatusCode") if isinstance(inner, dict) else None
        return status if isinstance(status, int) else None
    return None


def _class_of(error: object) -> str:
    """A failed turn's class, from its `TurnError`. Adapted from herder's `classify`."""
    if not isinstance(error, dict):
        return "fatal"
    info = error.get("codexErrorInfo")
    name = _info_name(info)
    if _http_status(info) == 401 or name in AUTH_INFO:
        return "auth"
    if name in LIMIT_INFO:
        return "limit"
    if name in TRANSIENT_INFO:
        return "transient"
    texts = [t for t in (error.get("message"), error.get("additionalDetails"))
             if isinstance(t, str)]
    return error_class(" ".join(texts))


def _offered(listed: object) -> dict[str, object]:
    """Tether's decisions to the answers Codex takes, from a request's `availableDecisions`."""
    if not isinstance(listed, list):
        return dict(DECISIONS)
    offered: dict[str, object] = {DENY: DECISIONS[DENY]}
    if DECISIONS[ALLOW] in listed:
        offered[ALLOW] = DECISIONS[ALLOW]
    if DECISIONS[ALLOW] in listed or DECISIONS[ALLOW_ALWAYS] in listed:
        offered[ALLOW_ALWAYS] = DECISIONS[ALLOW_ALWAYS]
    return {d: offered[d] for d in (ALLOW, ALLOW_ALWAYS, DENY) if d in offered}


class _Request:
    """A server request Codex waits on, by the request id core sees."""

    def __init__(self, rpc_id: int | str, item_id: str,
                 questions: dict[str, str] | None,
                 decisions: dict[str, object] | None = None) -> None:
        self.rpc_id = rpc_id
        self.item_id = item_id
        # Codex's question ids to their texts, for a question.
        self.questions = questions
        # The decisions offered to the answers they send, for an approval.
        self.decisions = decisions or {}

    def options(self) -> list[str]:
        return list(self.decisions)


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


def _rpc_key(rpc_id: object) -> str:
    return json.dumps(rpc_id)


class CodexAdapter:
    def __init__(self, session_id: int, mode: str | None, *, model: str | None = None,
                 effort: str | None = None, agent_session_id: str | None = None,
                 models: list[dict] | tuple[dict, ...] | None = None, start: str = "new",
                 source: str | None = None, cwd: str | None = None) -> None:
        """`start` is `new`, `resume` or `fork`; `source` the thread a resume or a fork names.
        `cwd` the session's folder, or None for the process's own. `models` is accepted for
        the registry's factory; Codex's model ids are the catalog's values."""
        if mode is not None and mode not in CODEX_MODE:
            raise ValueError(f"unknown mode {mode!r}")
        if start not in STARTS or (start != "new") != (source is not None):
            raise ValueError(f"bad start {start!r}")
        self.session_id = session_id
        self.mode = mode or "ask"
        self.model = model
        self.effort = effort
        self.agent_session_id = agent_session_id
        self._start = start
        self._source = source
        self._cwd = cwd
        self._codec = Codec(with_version=False)
        self._token = uuid.uuid4().hex[:8]
        self._next_request = 0
        self._initialized = False
        self._identified = False
        self._agent_version: str | None = None
        self._closed = False
        # The open turn: Tether's number and Codex's id, once known.
        self._turn_id = 0
        self._turn: int | None = None
        self._codex_turn: str | None = None
        self._interrupt_owed = False
        self._turn_error: dict | None = None
        # The start's first prompt, sent once the thread is known.
        self._first_prompt: str | None = None
        self._owed_start = False
        # A replayed `initialize` answer: its follow-up waits for `settle`.
        self._initialize_owed = False
        # The approval policy and sandbox Codex runs with: the thread's, then the last turn's.
        self._sent_mode = CODEX_MODE[self.mode]
        # A refused steer's text and ack, the next turn once the running one ends.
        self._held_steer: tuple[str, str] | None = None
        # The adapter's own requests Codex has not answered: id to (method, ack, text).
        self._own: dict[str, tuple[str, str | None, str | None]] = {}
        # A history read's request id to the turns it leaves out.
        self._reads: dict[str, int] = {}
        self._requests: dict[str, _Request] = {}
        self._per_item: dict[str, int] = {}
        self._answered = _Recent()
        # Answers to replayed requests, by JSON-RPC id, written at `settle`.
        self._deferred: dict[str, str] = {}
        self._usage: dict[str, tuple[int, int | None]] = {}
        self._snapshot: dict | None = None
        self._items = CodexItems()
        self._items.set_model(model)

    # ---- State ----

    @property
    def initialized(self) -> bool:
        """The thread is known: Codex takes prompts."""
        return self._initialized

    @property
    def identified(self) -> bool:
        return self._identified

    @property
    def in_turn(self) -> bool:
        return self._turn is not None

    @property
    def commands(self) -> tuple[dict, ...]:
        return ()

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
        return Outgoing(lines=[self._initialize()])

    def adopt(self, *, identified: bool = True, prompted: bool = False) -> Outgoing:
        """A process another adapter began. `identified`: its thread is known and runs; else
        the answers to `begin`'s requests are still to come, and with `prompted` the start's
        prompt waits for them as after `begin`. A prompted adoption cannot know the prompt's
        text; its turn opens with Codex's `turn/started`."""
        if identified:
            self._initialized = self._identified = True
            return Outgoing()
        if prompted:
            self._open_turn()
            self._owed_start = True
        return Outgoing()

    def note_answered(self, request_ids: list[str]) -> None:
        """The JSON-RPC ids (as JSON) of server requests the bridge saw answered."""
        for key in request_ids:
            self._answered.add(key)

    def settle(self) -> Outgoing:
        lines = [] if self._closed else list(self._deferred.values())
        if self._initialize_owed and not self._closed:
            lines += self._after_initialize()
        self._initialize_owed = False
        for key in self._deferred:
            self._answered.add(key)
        self._deferred.clear()
        return Outgoing(lines=lines)

    def exited(self) -> Outgoing:
        self._closed = True
        acks = [_ack(ack, "stale") for _, ack, _ in self._own.values() if ack is not None]
        if self._held_steer is not None:
            acks.append(_ack(self._held_steer[1], "stale"))
            self._held_steer = None
        self._own.clear()
        self._reads.clear()
        return Outgoing(acks=acks, items=self._items.cancel_requests())

    def shutdown(self) -> Outgoing:
        """The caller closes Codex's stdin next; nothing is written after this."""
        self._closed = True
        return Outgoing()

    # ---- Commands ----

    def prompt(self, text: str, ack: str) -> Outgoing:
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if len(text.encode(errors="surrogatepass")) > TEXT_MAX_BYTES:
            return Outgoing(acks=[_ack(ack, "too_long")])
        if not self._initialized:
            return Outgoing(acks=[_ack(ack, "busy")])
        if self._turn is None:
            return self._turn_start(text, ack)
        if self._codex_turn is None:
            return Outgoing(acks=[_ack(ack, "busy")])
        return self._steer(text, ack, self._codex_turn)

    def decide(self, request_id: str, decision: str | None, answers: dict[str, str] | None,
               ack: str) -> Outgoing:
        request = None if self._closed else self._requests.get(request_id)
        if request is None:
            return Outgoing(acks=[_ack(ack, "stale")])
        if request.questions is not None:
            result = self._answers(request, decision, answers)
            if result is None:
                return Outgoing(acks=[_ack(ack, "bad_decision")])
            resolved = ANSWERED
        elif answers is None and decision in request.decisions:
            result = {"decision": request.decisions[decision]}
            resolved = decision
        else:
            return Outgoing(acks=[_ack(ack, "bad_decision")])
        del self._requests[request_id]
        self._answered.add(_rpc_key(request.rpc_id))
        return Outgoing(lines=[self._codec.result(request.rpc_id, result)],
                        events=[self._resolved(request_id, resolved)], acks=[_ack(ack)],
                        items=self._items.request(request.item_id, None))

    @staticmethod
    def _answers(request: _Request, decision: str | None,
                 answers: dict[str, str] | None) -> dict | None:
        if decision is not None or not isinstance(answers, dict) or not answers:
            return None
        by_text = {text: qid for qid, text in (request.questions or {}).items()}
        mapped = {}
        for text, label in answers.items():
            if not isinstance(text, str) or not isinstance(label, str) or text not in by_text:
                return None
            mapped[by_text[text]] = {"answers": [label]}
        return {"answers": mapped}

    def interrupt(self, ack: str) -> Outgoing:
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if self._turn is None:
            return Outgoing(acks=[_ack(ack)])
        if self._codex_turn is None:
            # sent once Codex names the turn
            self._interrupt_owed = True
            return Outgoing(acks=[_ack(ack)])
        return Outgoing(lines=[self._interrupt_line()], acks=[_ack(ack)])

    def set_mode(self, mode: str, ack: str) -> Outgoing:
        """Stored and carried by the next `turn/start`."""
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if mode not in CODEX_MODE:
            return Outgoing(acks=[_ack(ack, "bad_mode")])
        out = Outgoing(acks=[_ack(ack, next_turn=self.in_turn)])
        if mode != self.mode:
            self.mode = mode
            out.events.append(self._event("agent.mode", {"mode": mode}))
        return out

    def set_model(self, model: str, ack: str, effort: str | None = None) -> Outgoing:
        """Stored and carried by the next `turn/start`; `effort` (checked against the catalog
        by the caller) too. Without one, the same model keeps its effort and another takes its
        default."""
        if self._closed:
            return Outgoing(acks=[_ack(ack, "stale")])
        if not isinstance(model, str) or not MODEL_RX.match(model):
            return Outgoing(acks=[_ack(ack, "unknown_model")])
        if effort is not None and (not isinstance(effort, str) or not EFFORT_RX.match(effort)):
            return Outgoing(acks=[_ack(ack, "bad_effort")])
        out = Outgoing(acks=[_ack(ack, next_turn=self.in_turn)])
        if effort is None:
            effort = self.effort if model == self.model else None
        if (model, effort) != (self.model, self.effort):
            self.model, self.effort = model, effort
            self._items.set_model(model)
            out.events.append(self._event("agent.model", {"model": model, "effort": effort}))
            out.facts = self._items.take_facts()
        return out

    def history(self, ack: str, after: int = 0) -> Outgoing | None:
        """`thread/read` with turns, for the items of the turns after the first `after`, or
        None while the thread is not known."""
        if self._closed or not self._initialized or self.agent_session_id is None:
            return None
        return Outgoing(lines=[self._request("thread/read", {
            "threadId": self.agent_session_id, "includeTurns": True}, ack, after=after)])

    # ---- Lines from Codex ----

    def on_line(self, line: str, *, replayed: bool = False) -> Outgoing:
        message = self._codec.parse(line)
        out = Outgoing()
        if isinstance(message, Notification):
            self._chat(message, out)
            self._notification(message, replayed, out)
        elif isinstance(message, Request):
            self._server_request(message, replayed, out)
        elif isinstance(message, Result | JsonRpcError):
            self._answer(message, replayed, out)
        if self._closed:
            out.lines = []
        facts = self._items.take_facts()
        if facts:
            out.facts = facts
        return out

    def _chat(self, message: Notification, out: Outgoing) -> None:
        try:
            out.items += self._items.feed(message)
        except Exception as error:  # noqa: BLE001 - the chat never stops a session's events;
            # no traceback, as its message might hold item text
            log.error("session %s: chat items of a line failed (%s)", self.session_id,
                      type(error).__name__)

    def _answer(self, message: Result | JsonRpcError, replayed: bool, out: Outgoing) -> None:
        key = message.id
        ok = isinstance(message, Result)
        value = message.value if ok and isinstance(message.value, dict) else {}
        if key == THREAD_ID:
            # the thread request went out: a replayed `initialize` answer owes nothing more
            self._initialize_owed = False
        if key == INITIALIZE_ID:
            if ok and replayed:
                # the adapter before this one wrote what follows, unless the replay shows not
                self._initialize_owed = not self._identified
            elif ok:
                out.lines += self._after_initialize()
            else:
                log.error("session %s: Codex refused initialize (%s)", self.session_id,
                          message.code)
            return
        if key == THREAD_ID:
            if ok:
                self._thread_answered(value, out)
            else:
                log.error("session %s: Codex refused %s (%s)", self.session_id,
                          STARTS[self._start], message.code)
                self._thread_refused(message, out)
            return
        own = self._own.pop(key, None) if isinstance(key, str) else None
        if own is None:
            return
        method, ack, text = own
        if method == "account/rateLimits/read":
            if ok:
                self._rate_limits(value.get("rateLimits"), out)
        elif method == "turn/start":
            self._started(ok, value, ack, text, out, message)
        elif method == "turn/steer":
            self._steered(ok, ack, text, out)
        elif method == "thread/read":
            self._read(ok, value, ack, self._reads.pop(key, 0), out)

    def _after_initialize(self) -> list[str]:
        lines = [self._codec.notify("initialized", None),
                 self._request("account/rateLimits/read", None, None)]
        approval, sandbox = self._sent_mode = CODEX_MODE[self.mode]
        params: dict = {"model": self.model, "approvalPolicy": approval, "sandbox": sandbox}
        if self._cwd is not None:
            params["cwd"] = self._cwd
        if self._source is not None:
            params["threadId"] = self._source
        params = {k: v for k, v in params.items() if v is not None}
        lines.append(_line({"id": THREAD_ID, "method": STARTS[self._start], "params": params}))
        return lines

    def _thread_answered(self, value: dict, out: Outgoing) -> None:
        if self._identified:
            # a second thread answer (a replay, a second request): the session keeps its thread
            return
        thread = value.get("thread") if isinstance(value.get("thread"), dict) else {}
        thread_id = _str(thread.get("id"))
        if thread_id is None:
            log.error("session %s: Codex's thread answer names no thread", self.session_id)
            return
        self.agent_session_id = thread_id
        self._agent_version = _str(thread.get("cliVersion"))
        self.model = _str(value.get("model")) or self.model
        self.effort = self.effort or _str(value.get("reasoningEffort"))
        self._items.set_model(self.model)
        self._initialized = True
        self._identified = True
        out.events.append(self._event("agent.identified", {
            "agent": AGENT,
            "agent_session_id": thread_id,
            "model": self.model,
            "effort": self.effort,
            "mode": self.mode,
            "capabilities": CAPABILITIES,
            "agent_version": self._agent_version,
        }))
        if self._owed_start:
            self._owed_start = False
            out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
        if self._first_prompt is not None:
            text, self._first_prompt = self._first_prompt, None
            out.lines.append(self._request("turn/start", self._turn_params(text), None, text))

    def _thread_refused(self, message: JsonRpcError, out: Outgoing) -> None:
        """No thread to run in: the start's turn, if it had a prompt, fails at once with the
        refusal's class (the failed notice says why), and the runtime closes Codex's input, so
        the process ends and the pane's end ends the session."""
        if self._turn is not None:
            if self._owed_start:
                self._owed_start = False
                out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
            self._first_prompt = None
            self._end_turn("failed", error_class(message.message or ""), None, out)
        self._closed = True
        out.close = True

    def _started(self, ok: bool, value: dict, ack: str | None, text: str | None,
                 out: Outgoing, message: Result | JsonRpcError) -> None:
        if ok:
            turn = value.get("turn") if isinstance(value.get("turn"), dict) else {}
            self._turn_known(_str(turn.get("id")), out)
            return
        # Codex never opened the turn the prompt opened here
        if self._turn is not None and self._codex_turn is None:
            reason = message.message if isinstance(message, JsonRpcError) else ""
            self._end_turn("failed", error_class(reason), None, out)

    def _steered(self, ok: bool, ack: str | None, text: str | None, out: Outgoing) -> None:
        if ok:
            if ack is not None:
                out.acks.append(_ack(ack, steered=True))
            return
        if text is None or ack is None:
            return
        if self._turn is None:
            # the turn ended before the steer reached it: the text is the next turn
            self._merge(self._turn_start(text, ack, steered=False), out)
        elif self._held_steer is None:
            # refused before the turn's end came: the text is the turn after it
            self._held_steer = (text, ack)
        else:
            out.acks.append(_ack(ack, "busy"))

    def _read(self, ok: bool, value: dict, ack: str | None, after: int, out: Outgoing) -> None:
        if ack is None:
            return
        if not ok:
            out.acks.append(_ack(ack, "refused"))
            return
        thread = value.get("thread")
        items = CodexItems()
        items.set_model(self.model)
        out.replay = items.thread(thread, after=after)
        self._items.track(items)
        out.replay_facts = items.facts()
        out.replay_turns = finished_turns(thread)
        out.acks.append(_ack(ack, replay=True))

    def _notification(self, message: Notification, replayed: bool, out: Outgoing) -> None:
        params = message.params if isinstance(message.params, dict) else {}
        method = message.method
        if method == "turn/started":
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            if self._turn is None:
                self._open_turn()
                if not replayed:
                    out.events.append(self._event("agent.turn_started",
                                                  {"turn_id": self._turn}))
                else:
                    out.first_index = 1
            else:
                out.first_index = 1
            self._turn_known(_str(turn.get("id")), out)
        elif method == "turn/completed":
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            self._completed(turn, out)
        elif method == "thread/started":
            # the thread request went out: a replayed `initialize` answer owes nothing more
            self._initialize_owed = False
        elif method == "error":
            if params.get("willRetry") is False and isinstance(params.get("error"), dict):
                self._turn_error = params["error"]
        elif method == "serverRequest/resolved":
            key = _rpc_key(params.get("requestId"))
            self._deferred.pop(key, None)
            for request_id, request in list(self._requests.items()):
                if _rpc_key(request.rpc_id) == key:
                    del self._requests[request_id]
                    out.events.append(self._resolved(request_id, CANCELLED))
                    out.items += self._items.request(request.item_id, None)
        elif method == "account/rateLimits/updated":
            self._rate_limits(params.get("rateLimits"), out)

    def _turn_known(self, codex_turn: str | None, out: Outgoing) -> None:
        if codex_turn is None or self._turn is None or self._codex_turn is not None:
            return
        self._codex_turn = codex_turn
        if self._interrupt_owed:
            self._interrupt_owed = False
            out.lines.append(self._interrupt_line())

    def _completed(self, turn: dict, out: Outgoing) -> None:
        if self._turn is None:
            # a replayed end of a turn that ended before
            return
        status = turn.get("status")
        error_class_ = resets_at = None
        if status == "interrupted":
            ended = "interrupted"
        elif status == "failed":
            ended = "failed"
            error = turn.get("error") if isinstance(turn.get("error"), dict) else self._turn_error
            error_class_ = _class_of(error)
            if error_class_ == "limit":
                resets_at = self._reached_reset()
        else:
            ended = "completed"
        self._end_turn(ended, error_class_, resets_at, out)

    def _end_turn(self, status: str, error_class_: str | None, resets_at: int | None,
                  out: Outgoing) -> None:
        for request_id in list(self._requests):
            out.events.append(self._resolved(request_id, CANCELLED))
        self._requests.clear()
        out.items += self._items.cancel_requests()
        if status in TOOL_END:
            out.items += self._items.end_tools(TOOL_END[status])
        out.events.append(self._event("agent.turn_ended", {
            "turn_id": self._turn, "status": status, "error_class": error_class_,
            "resets_at": resets_at}))
        self._turn = None
        self._codex_turn = None
        self._interrupt_owed = False
        self._turn_error = None
        if self._held_steer is not None and not self._closed:
            (text, ack), self._held_steer = self._held_steer, None
            self._merge(self._turn_start(text, ack, steered=False), out)

    def _server_request(self, message: Request, replayed: bool, out: Outgoing) -> None:
        params = message.params if isinstance(message.params, dict) else {}
        key = _rpc_key(message.id)
        answered = replayed and key in self._answered
        method = message.method
        if method in DECLINED:
            if not answered:
                self._reply(key, self._codec.result(message.id, DECLINED[method]), replayed, out)
                out.items += self._items.notice(_str(params.get("turnId")), key,
                                                DECLINED_NOTICE)
            return
        turn_id, item_id = _str(params.get("turnId")), _str(params.get("itemId"))
        if (method not in APPROVALS and method != QUESTION) or turn_id is None \
                or item_id is None:
            if not answered:
                self._reply(key, self._codec.error(message.id, METHOD_NOT_FOUND, UNHANDLED),
                            replayed, out)
            return
        if any(_rpc_key(r.rpc_id) == key for r in self._requests.values()):
            return
        if self._turn is None:
            # a request of a turn this adapter did not see open: one a replay runs, or one
            # whose `turn/started` it missed
            self._open_turn()
            self._codex_turn = turn_id
            if replayed:
                out.first_index = 1
            else:
                out.events.append(self._event("agent.turn_started", {"turn_id": self._turn}))
        self._per_item[f"{turn_id}/{item_id}"] = n = self._per_item.get(
            f"{turn_id}/{item_id}", 0) + 1
        request_id = f"{turn_id}/{item_id}/{n}"
        if answered:
            # counted, so the requests after it keep the ids the adapter before this one gave
            return
        if method == QUESTION:
            questions, texts = [], set()
            for q in params.get("questions") or []:
                if isinstance(q, dict) and isinstance(q.get("id"), str) \
                        and isinstance(q.get("question"), str) and q["question"] not in texts:
                    texts.add(q["question"])
                    questions.append(q)
            if not questions:
                self._reply(key, self._codec.result(message.id, {"answers": {}}), replayed, out)
                return
            self._requests[request_id] = _Request(
                message.id, item_id, {q["id"]: q["question"] for q in questions})
            out.items += self._items.request(item_id, request_id)
            out.events.append(self._event("agent.question", {
                "request_id": request_id,
                "questions": [{
                    "question": q["question"],
                    "header": q.get("header") if isinstance(q.get("header"), str) else None,
                    "options": [o["label"] for o in q.get("options") or []
                                if isinstance(o, dict) and isinstance(o.get("label"), str)],
                    "multi": False,
                } for q in questions]}))
            return
        kind, tool_name = APPROVALS[method]
        request = _Request(message.id, item_id, None,
                           _offered(params.get("availableDecisions")))
        self._requests[request_id] = request
        out.items += self._items.request(item_id, request_id)
        out.events.append(self._event("agent.approval", {
            "request_id": request_id,
            "kind": kind,
            "tool_name": tool_name,
            "call_key": call_key(None, tool_name, {"turn": turn_id, "item": item_id}),
            "options": request.options(),
        }))

    def _reply(self, key: str, line: str, replayed: bool, out: Outgoing) -> None:
        """An answer the adapter gives itself; for a replayed request, at `settle`."""
        if replayed:
            self._deferred[key] = line
        else:
            out.lines.append(line)
            self._answered.add(key)

    def _rate_limits(self, snapshot: object, out: Outgoing) -> None:
        if not isinstance(snapshot, dict):
            return
        # an update names only what changed
        snapshot = {**(self._snapshot or {}),
                    **{k: v for k, v in snapshot.items() if v is not None}}
        self._snapshot = snapshot
        usage = dict(self._usage)
        for slot in ("primary", "secondary"):
            window = snapshot.get(slot)
            if not isinstance(window, dict):
                continue
            kind = WINDOWS.get(window.get("windowDurationMins"))
            used = window.get("usedPercent")
            if kind is None or not isinstance(used, int | float) or isinstance(used, bool):
                continue
            resets = window.get("resetsAt") if isinstance(window.get("resetsAt"), int) else None
            usage[kind] = (min(100, max(0, round(used))), resets)
        if usage == self._usage:
            return
        self._usage = usage
        out.events.append(self._event("agent.usage", {"windows": [
            {"kind": kind, "used_percent": usage[kind][0], "resets_at": usage[kind][1]}
            for kind in WINDOW_ORDER if kind in usage]}))

    def _reached_reset(self) -> int | None:
        """The latest reset of the windows the last snapshot shows used up."""
        snapshot = self._snapshot or {}
        resets = [w["resetsAt"] for w in (snapshot.get("primary"), snapshot.get("secondary"))
                  if isinstance(w, dict) and isinstance(w.get("usedPercent"), int | float)
                  and w["usedPercent"] >= 100 and isinstance(w.get("resetsAt"), int)]
        return max(resets) if resets else None

    # ---- Helpers ----

    def _initialize(self) -> str:
        return _line({"id": INITIALIZE_ID, "method": "initialize", "params": {
            "clientInfo": {"name": "tether", "version": CLIENT_VERSION},
            "capabilities": {"experimentalApi": True}}})

    def _turn_params(self, text: str) -> dict:
        """A `turn/start`'s params: the approval policy and the sandbox only where the mode
        changed them since Codex last took them, and always the collaboration mode, which
        carries the model and the effort since it takes precedence over both."""
        approval, sandbox = CODEX_MODE[self.mode]
        sent_approval, sent_sandbox = self._sent_mode
        self._sent_mode = (approval, sandbox)
        params = {"threadId": self.agent_session_id, "input": _input(text), "model": self.model,
                  "effort": self.effort,
                  "approvalPolicy": approval if approval != sent_approval else None,
                  "sandboxPolicy": SANDBOX_POLICY[sandbox] if sandbox != sent_sandbox else None,
                  "collaborationMode": self._collaboration()}
        return {k: v for k, v in params.items() if v is not None}

    def _collaboration(self) -> dict | None:
        """Codex's collaboration mode for the session's mode, or None while the model is not
        known (its settings need one)."""
        if self.model is None:
            return None
        return {"mode": "plan" if self.mode == "plan" else "default",
                "settings": {"model": self.model, "reasoning_effort": self.effort,
                             "developer_instructions": None}}

    def _turn_start(self, text: str, ack: str, **fields) -> Outgoing:
        self._open_turn()
        return Outgoing(lines=[self._request("turn/start", self._turn_params(text), None, text)],
                        events=[self._event("agent.turn_started", {"turn_id": self._turn})],
                        acks=[_ack(ack, **fields)])

    @staticmethod
    def _merge(part: Outgoing, out: Outgoing) -> None:
        out.lines += part.lines
        out.events += part.events
        out.acks += part.acks

    def _steer(self, text: str, ack: str, codex_turn: str) -> Outgoing:
        return Outgoing(lines=[self._request("turn/steer", {
            "threadId": self.agent_session_id, "input": _input(text),
            "expectedTurnId": codex_turn}, ack, text)])

    def _interrupt_line(self) -> str:
        return self._request("turn/interrupt", {"threadId": self.agent_session_id,
                                                "turnId": self._codex_turn}, None)

    def _request(self, method: str, params: dict | None, ack: str | None,
                 text: str | None = None, after: int = 0) -> str:
        """A request with an id no other adapter of the session uses. `text` is kept only
        until Codex answers, for a steer that has to become a turn; `after`, for a history
        read, the turns whose items it leaves out."""
        self._next_request += 1
        request_id = f"tether-{self._token}-{self._next_request}"
        self._own[request_id] = (method, ack, text)
        if method == "thread/read":
            self._reads[request_id] = after
        body: dict = {"id": request_id, "method": method}
        if params is not None:
            body["params"] = params
        return _line(body)

    def _open_turn(self) -> None:
        self._turn_id += 1
        self._turn = self._turn_id
        self._codex_turn = None
        self._interrupt_owed = False
        self._turn_error = None

    def _resolved(self, request_id: str, decision: str) -> AgentEvent:
        return self._event("agent.resolved", {"request_id": request_id, "decision": decision})

    def _event(self, event_type: str, fields: dict) -> AgentEvent:
        return AgentEvent(event_type, fields, self.agent_session_id)
