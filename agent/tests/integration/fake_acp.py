"""A stand-in for an ACP agent, installed as an executable named `hermes`, built on the unit tests'
ACP fixtures (`tests/fakes_acp.py`): its `initialize` answer, its config options, its commands,
its permission options and its prompt answer are the Hermes 0.23.4 fixture's, with the session
ids filled in. Where `fakes_acp.FakeAcp` replays one fixture in order, this one answers whatever
comes, so one executable serves every process the agent starts: a session's `hermes acp` in its
pane, the catalog's probe and a history read's one-shot `session/load`.

- `--version` prints the pinned version.
- `acp` speaks JSON-RPC 2.0 on stdin and stdout, one message per line. Sessions live in
  `$WM_FAKE_ACP_HOME/<id>.json`, each with its config values and the `session/update`s a
  `session/load` replays. `session/new`, `session/load` (the replay, then the answer),
  `session/resume`, `session/fork` and `session/list` open or list them;
  `session/set_config_option` sets a value and answers every option. `session/prompt` runs the
  steps `$WM_FAKE_ACP_SCENARIO` (a JSON object) holds for the prompt's text, else
  `DEFAULT_STEPS`: `{"say": text}` an agent message, `{"edit": path, "content": text}` an edit
  tool call that asks with `session/request_permission` and runs when allowed, `{"wait_for":
  path}` waits for a file, `{"wait": "cancel"}` until `session/cancel`. A `session/cancel`
  ends the running turn `cancelled`, with the open tool call `failed`.
- Each process logs JSON lines to `$WM_FAKE_ACP_LOG`: its start (argv, which API keys its
  environment holds), each request's method with its session id, config id, value and cwd, each
  answer to a permission request, each cancel and its end. Never a prompt or a reply.
"""
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import ClassVar

from tests.fakes_acp import FIXTURES
from wm_agent import devrecord

VERSION = "0.23.4"
FIXTURE = FIXTURES / "hermes" / VERSION / "turn-edit-approved.jsonl"
HOME_ENV = "WM_FAKE_ACP_HOME"
SCENARIO_ENV = "WM_FAKE_ACP_SCENARIO"
LOG_ENV = "WM_FAKE_ACP_LOG"
API_KEYS = ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY")
DEFAULT_STEPS = [{"say": "Done."}]
LOGGED = ("sessionId", "configId", "value", "cwd")
POLL_SECONDS = 0.05
NOT_FOUND = -32002


class Recorded:
    """The fixture's templates, read once per process."""

    def __init__(self) -> None:
        _, records = devrecord.load(FIXTURE)
        lines = [(r["dir"], json.loads(r["line"])) for r in records if "line" in r]
        answers = {b["id"]: b for d, b in lines if d == "out" and "method" not in b}
        self.initialize = answers[1]["result"]
        self.config_options = answers[2]["result"]["configOptions"]
        self.prompt_answer = answers[4]["result"]
        updates = [b["params"]["update"] for d, b in lines
                   if d == "out" and b.get("method") == "session/update"]
        self.commands = next(u for u in updates
                             if u["sessionUpdate"] == "available_commands_update")
        self.permission_options = next(
            b["params"]["options"] for d, b in lines
            if d == "out" and b.get("method") == "session/request_permission")


def _copy(value):
    return json.loads(json.dumps(value))


def _log(entry: dict) -> None:
    target = os.environ.get(LOG_ENV)
    if target:
        with open(target, "a") as handle:
            handle.write(json.dumps({"pid": os.getpid(), "ppid": os.getppid(), **entry}) + "\n")


class Store:
    """The sessions, one JSON file each, written whole."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def save(self, session: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / f".{session['id']}.{os.getpid()}"
        part.write_text(json.dumps(session))
        part.replace(self.folder / f"{session['id']}.json")

    def load(self, session_id: str) -> dict | None:
        path = self.folder / f"{session_id}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def all(self) -> list[dict]:
        return [json.loads(p.read_text()) for p in sorted(self.folder.glob("*.json"))] \
            if self.folder.is_dir() else []


class Cancelled(Exception):
    pass


class Turn:
    def __init__(self, rpc_id) -> None:
        self.rpc_id = rpc_id
        self.cancelled = threading.Event()


class Server:
    def __init__(self, store: Store, recorded: Recorded, scenario: dict) -> None:
        self.store = store
        self.recorded = recorded
        self.scenario = scenario
        self.lock = threading.RLock()
        self.session: dict | None = None
        self.turn: Turn | None = None
        self.server_ids = iter(range(1_000_000))
        self.answers: dict = {}

    # writing

    def write(self, body: dict) -> None:
        with self.lock:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", **body}, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    def result(self, rpc_id, value: dict) -> None:
        self.write({"id": rpc_id, "result": value})

    def error(self, rpc_id, code: int, message: str) -> None:
        self.write({"id": rpc_id, "error": {"code": code, "message": message}})

    def update(self, update: dict, *, keep: bool = True) -> None:
        """A `session/update` of the open session; `keep` stores it for a `session/load`."""
        with self.lock:
            self.write({"method": "session/update",
                        "params": {"sessionId": self.session["id"], "update": update}})
            if keep:
                self.session["updates"].append(update)
                self.store.save(self.session)

    # sessions

    def _options(self, session: dict) -> list[dict]:
        options = _copy(self.recorded.config_options)
        for option in options:
            if option["id"] in session["config"]:
                option["currentValue"] = session["config"][option["id"]]
        return options

    def _new(self, cwd: str, **extra) -> dict:
        return {"id": str(uuid.uuid4()), "cwd": cwd, "title": None, "config": {},
                "updates": [], "updated": time.time(), **extra}

    def _opened(self, rpc_id, session: dict, *, replay: bool, with_id: bool) -> None:
        with self.lock:
            self.session = session
            self.store.save(session)
            if replay:
                for update in session["updates"]:
                    self.update(update, keep=False)
            answer = {"configOptions": self._options(session)}
            self.result(rpc_id, {"sessionId": session["id"], **answer} if with_id else answer)
            self.update(_copy(self.recorded.commands), keep=False)
            self.update({"sessionUpdate": "usage_update", "used": 0, "size": 128000},
                        keep=False)

    def session_new(self, rpc_id, params: dict) -> None:
        self._opened(rpc_id, self._new(params.get("cwd") or os.getcwd()), replay=False,
                     with_id=True)

    def _found(self, rpc_id, params: dict) -> dict | None:
        session = self.store.load(params.get("sessionId", ""))
        if session is None:
            self.error(rpc_id, NOT_FOUND, "session not found")
        return session

    def session_load(self, rpc_id, params: dict) -> None:
        if (session := self._found(rpc_id, params)) is not None:
            self._opened(rpc_id, session, replay=True, with_id=False)

    def session_resume(self, rpc_id, params: dict) -> None:
        if (session := self._found(rpc_id, params)) is not None:
            self._opened(rpc_id, session, replay=False, with_id=False)

    def session_fork(self, rpc_id, params: dict) -> None:
        if (source := self._found(rpc_id, params)) is not None:
            session = self._new(params.get("cwd") or source["cwd"],
                                config=dict(source["config"]),
                                updates=_copy(source["updates"]))
            self._opened(rpc_id, session, replay=False, with_id=True)

    def session_list(self, rpc_id, params: dict) -> None:
        found = [s for s in self.store.all() if not params.get("cwd") or s["cwd"] == params["cwd"]]
        self.result(rpc_id, {"sessions": [{"sessionId": s["id"], "cwd": s["cwd"],
                                           "title": s["title"]} for s in found]})

    def set_config_option(self, rpc_id, params: dict) -> None:
        with self.lock:
            session = self.session
            if session is None or params.get("sessionId") != session["id"]:
                self.error(rpc_id, NOT_FOUND, "session not found")
                return
            known = {o["id"]: [c["value"] for c in o["options"]]
                     for o in self.recorded.config_options}
            if params.get("value") not in known.get(params.get("configId"), []):
                self.error(rpc_id, -32602, "Invalid params")
                return
            session["config"][params["configId"]] = params["value"]
            self.store.save(session)
            self.result(rpc_id, {"configOptions": self._options(session)})

    # turns

    def _wait(self, turn: Turn, done) -> None:
        while not done():
            if turn.cancelled.is_set():
                raise Cancelled
            time.sleep(POLL_SECONDS)

    def _edit(self, turn: Turn, step: dict) -> None:
        call_id = f"tc-{uuid.uuid4().hex[:8]}"
        name = Path(step["edit"]).name
        call = {"toolCallId": call_id, "title": f"Edit {name}", "kind": "edit",
                "status": "pending", "locations": [{"path": step["edit"]}],
                "rawInput": {"path": step["edit"], "content": step["content"]},
                "content": [{"type": "diff", "path": step["edit"], "oldText": None,
                             "newText": step["content"]}]}
        self.update({"sessionUpdate": "tool_call", **call})
        server_id = next(self.server_ids)
        self.write({"id": server_id, "method": "session/request_permission",
                    "params": {"sessionId": self.session["id"], "toolCall": call,
                               "options": _copy(self.recorded.permission_options)}})
        try:
            self._wait(turn, lambda: server_id in self.answers)
        except Cancelled:
            self.update({"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                         "status": "failed"})
            raise
        outcome = (self.answers.pop(server_id) or {}).get("outcome") or {}
        allowed = outcome.get("optionId") == "allow_once"
        if allowed:
            Path(step["edit"]).write_text(step["content"])
        self.update({"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                     "status": "completed" if allowed else "failed"})

    def _run(self, turn: Turn, text: str) -> None:
        stop = "end_turn"
        try:
            for step in self.scenario.get(text, DEFAULT_STEPS):
                if turn.cancelled.is_set():
                    raise Cancelled
                if "say" in step:
                    self.update({"sessionUpdate": "agent_message_chunk",
                                 "content": {"type": "text", "text": step["say"]}})
                elif "edit" in step:
                    self._edit(turn, step)
                elif "wait_for" in step:
                    self._wait(turn, lambda path=step["wait_for"]: os.path.exists(path))
                elif step.get("wait") == "cancel":
                    self._wait(turn, lambda: False)
        except Cancelled:
            stop = "cancelled"
        with self.lock:
            self.turn = None
            self.session["updated"] = time.time()
            self.store.save(self.session)
            answer = _copy(self.recorded.prompt_answer) if stop == "end_turn" else {}
            self.result(turn.rpc_id, {**answer, "stopReason": stop})

    def prompt(self, rpc_id, params: dict) -> None:
        with self.lock:
            if self.session is None or self.turn is not None:
                self.error(rpc_id, -32600, "a prompt is already running")
                return
            turn = self.turn = Turn(rpc_id)
            text = "".join(part.get("text", "") for part in params.get("prompt") or [])
            # the agent keeps the prompt for a load; it does not echo it live
            self.session["updates"].append({"sessionUpdate": "user_message_chunk",
                                            "content": {"type": "text", "text": text}})
            self.store.save(self.session)
        threading.Thread(target=self._run, args=(turn, text), daemon=True).start()

    def cancel(self, params: dict) -> None:
        _log({"kind": "cancel"})
        with self.lock:
            if self.turn is not None:
                self.turn.cancelled.set()

    def initialize(self, rpc_id, params: dict) -> None:
        self.result(rpc_id, _copy(self.recorded.initialize))

    # the loop

    HANDLERS: ClassVar[dict] = {
        "initialize": initialize, "session/new": session_new, "session/load": session_load,
        "session/resume": session_resume, "session/fork": session_fork,
        "session/list": session_list, "session/set_config_option": set_config_option,
        "session/prompt": prompt}

    def handle(self, message: dict) -> None:
        method = message.get("method")
        if method is None:
            if "id" in message:
                outcome = ((message.get("result") or {}).get("outcome") or {})
                _log({"kind": "decision", "outcome": outcome.get("outcome"),
                      "option": outcome.get("optionId")})
                self.answers[message["id"]] = message.get("result")
            return
        params = message.get("params") or {}
        _log({"kind": "request", "method": method,
              **{key: params[key] for key in LOGGED if key in params}})
        if method == "session/cancel":
            self.cancel(params)
            return
        if "id" not in message:
            return
        handler = self.HANDLERS.get(method)
        if handler is None:
            self.error(message["id"], -32601, f"unknown method {method}")
            return
        handler(self, message["id"], params)

    def serve(self) -> int:
        for raw in sys.stdin:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if isinstance(message, dict):
                self.handle(message)
        _log({"kind": "eof"})
        return 0


def _scenario() -> dict:
    source = os.environ.get(SCENARIO_ENV)
    return json.loads(Path(source).read_text()) if source and os.path.exists(source) else {}


def main() -> int:
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print(f"Hermes Agent v{VERSION}")
        return 0
    _log({"kind": "start", "argv": argv, "cwd": os.getcwd(),
          "api_keys": sorted(name for name in API_KEYS if name in os.environ)})
    if argv != ["acp"]:
        return 2
    home = Path(os.environ.get(HOME_ENV) or Path.cwd() / ".fake-acp")
    return Server(Store(home), Recorded(), _scenario()).serve()
