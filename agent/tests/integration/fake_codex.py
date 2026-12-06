"""A stand-in for `codex`, installed as an executable named `codex`, built on the unit tests'
Codex fake (`tests/fakes_codex.py`): every message it writes is one of the 0.151.0 recordings
there, with its ids, folders, model and texts filled in. Where that fake replays one fixture in
order, this one answers whatever comes, so one executable serves every Codex process the agent
starts: a session's `codex app-server` in its pane, the catalog's probe and each one-shot (the
accounts, a history read, the history list).

- `--version` prints the pinned version.
- `app-server` speaks JSON-RPC on stdin and stdout, one message per line without `jsonrpc`.
  `initialize`, `model/list` (the recorded model and `SECOND_MODEL`), `account/read` and
  `account/rateLimits/read` answer from `$CODEX_HOME/fake-account.json`
  (`{"email", "five_hour", "seven_day"}`; no file: signed out). Threads live in
  `$CODEX_HOME/fake-threads/<id>.json`: `thread/start`, `thread/resume` and `thread/fork` open
  one, `thread/read` and `thread/list` read them. `turn/start` runs the steps
  `$WM_FAKE_CODEX_SCENARIO` (a JSON object) holds for the prompt's text, else `DEFAULT_STEPS`:
  `{"say": text}` an agent message, `{"command": text, "output": text}` a command that asks for
  approval and runs when accepted, `{"edit": path, "diff": text}` a file change that asks,
  `{"limits": {"five_hour": pct}}` an `account/rateLimits/updated`, `{"wait_for": path}` waits
  for a file, `{"wait": "interrupt"}` until `turn/interrupt`. `turn/steer` goes into the running
  turn as a user message, and is refused as the recording shows when none runs.
- Each process logs JSON lines to `$WM_FAKE_CODEX_LOG`: its start (argv, `CODEX_HOME`, which API
  keys its environment holds), each request's method with its model, effort, mode and thread
  fields, each decision it got and its end. Never a prompt, a command or a reply.
"""
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import ClassVar

from tests.fakes_codex import FIXTURES, SCHEMA_VERSION
from wm_agent import devrecord

VERSION = SCHEMA_VERSION
ACCOUNT_FILE = "fake-account.json"
THREADS_DIR = "fake-threads"
SCENARIO_ENV = "WM_FAKE_CODEX_SCENARIO"
LOG_ENV = "WM_FAKE_CODEX_LOG"
API_KEYS = ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY")
SECOND_MODEL = "gpt-5.6-terra"
DEFAULT_STEPS = [{"say": "Done."}]
# The request fields the log keeps: never `input`.
LOGGED = ("threadId", "expectedTurnId", "turnId", "model", "effort", "approvalPolicy",
          "sandbox", "sandboxPolicy", "cwd")
POLL_SECONDS = 0.05


# --- the recordings ---------------------------------------------------------------------------

def _recorded(name: str, wanted) -> dict:
    """The first recorded message of fixture `name` for which `wanted(direction, body)` holds."""
    _, records = devrecord.load(FIXTURES / f"{name}.jsonl")
    for record in records:
        if "line" in record:
            body = json.loads(record["line"])
            if wanted(record["dir"], body):
                return body
    raise LookupError(f"{name} holds no such message")


def _answer(name: str, rpc_id: int) -> dict:
    return _recorded(name, lambda d, b: d == "out" and b.get("id") == rpc_id
                     and "method" not in b)["result"]


def _notice(name: str, method: str, item_type: str | None = None) -> dict:
    def wanted(direction: str, body: dict) -> bool:
        if direction != "out" or body.get("method") != method:
            return False
        item = (body.get("params") or {}).get("item")
        return item_type is None or (isinstance(item, dict) and item.get("type") == item_type)
    return _recorded(name, wanted)


class Recorded:
    """The templates, read once per process."""

    def __init__(self) -> None:
        approvals, edits = "turn-command-approvals", "turn-file-change"
        self.initialize = _answer("account-read", 1)
        self.models = _answer("model-list", 2)
        second = json.loads(json.dumps(self.models["data"][0]))
        second.update(id=SECOND_MODEL, model=SECOND_MODEL, displayName="GPT-5.6-Terra",
                      isDefault=False)
        self.models["data"].append(second)
        self.account = _answer("account-read", 2)
        self.limits = _answer("rate-limits-read", 2)
        self.thread_answer = _answer(approvals, 2)
        self.turn_answer = _answer(approvals, 3)
        self.read_answer = _answer("thread-read", 2)
        self.list_answer = _answer("thread-list", 2)
        self.thread_started = _notice(approvals, "thread/started")
        self.turn_started = _notice(approvals, "turn/started")
        self.turn_completed = _notice(approvals, "turn/completed")
        self.limits_updated = _notice(approvals, "account/rateLimits/updated")
        self.delta = _notice(approvals, "item/agentMessage/delta")
        self.items = {(method, kind): _notice(name, method, kind)
                      for name, kind in ((approvals, "userMessage"), (approvals, "agentMessage"),
                                         (approvals, "commandExecution"), (edits, "fileChange"))
                      for method in ("item/started", "item/completed")}
        self.command_ask = _notice(approvals, "item/commandExecution/requestApproval")
        self.edit_ask = _notice(edits, "item/fileChange/requestApproval")
        self.resolved = _notice(approvals, "serverRequest/resolved")
        self.steer_refused = _recorded("turn-steer", lambda d, b: "error" in b)["error"]


def _copy(value):
    return json.loads(json.dumps(value))


# --- the log and the store --------------------------------------------------------------------

def _log(entry: dict) -> None:
    target = os.environ.get(LOG_ENV)
    if target:
        with open(target, "a") as handle:
            handle.write(json.dumps({"pid": os.getpid(), "ppid": os.getppid(), **entry}) + "\n")


def _home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _account_file(home: Path) -> dict | None:
    path = home / ACCOUNT_FILE
    return json.loads(path.read_text()) if path.exists() else None


class Store:
    """The threads of one home, one JSON file each, written whole."""

    def __init__(self, home: Path) -> None:
        self.folder = home / THREADS_DIR

    def save(self, thread: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / f".{thread['id']}.{os.getpid()}"
        part.write_text(json.dumps(thread))
        part.replace(self.folder / f"{thread['id']}.json")

    def load(self, thread_id: str) -> dict | None:
        path = self.folder / f"{thread_id}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def all(self) -> list[dict]:
        return [json.loads(p.read_text()) for p in sorted(self.folder.glob("*.json"))] \
            if self.folder.is_dir() else []


# --- the server -------------------------------------------------------------------------------

class Interrupted(Exception):
    pass


class Turn:
    def __init__(self, turn_id: str) -> None:
        self.id = turn_id
        self.interrupted = threading.Event()
        self.items: list[dict] = []


class Server:
    def __init__(self, home: Path, recorded: Recorded, scenario: dict) -> None:
        self.home = home
        self.recorded = recorded
        self.scenario = scenario
        self.store = Store(home)
        self.lock = threading.RLock()
        self.thread: dict | None = None
        self.turn: Turn | None = None
        self.runner: threading.Thread | None = None
        self.server_ids = iter(range(1_000_000))
        self.answers: dict[int, dict] = {}

    # writing

    def write(self, body: dict) -> None:
        with self.lock:
            sys.stdout.write(json.dumps(body, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    def result(self, rpc_id, value: dict) -> None:
        self.write({"id": rpc_id, "result": value})

    def error(self, rpc_id, code: int, message: str) -> None:
        self.write({"error": {"code": code, "message": message}, "id": rpc_id})

    def notify(self, template: dict, **params) -> None:
        body = _copy(template)
        body["params"].update(params)
        body["emittedAtMs"] = int(time.time() * 1000)
        self.write(body)

    # threads

    def _thread_view(self, thread: dict, *, turns: bool) -> dict:
        view = _copy(self.recorded.thread_answer["thread"])
        view.update(id=thread["id"], sessionId=thread["id"], cwd=thread["cwd"],
                    preview=thread["preview"], createdAt=thread["created"],
                    updatedAt=thread["updated"], recencyAt=thread["updated"],
                    forkedFromId=thread.get("forked_from"),
                    path=str(self.home / "sessions" / f"rollout-{thread['id']}.jsonl"),
                    turns=thread["turns"] if turns else [])
        return view

    def _opened(self, rpc_id, thread: dict, params: dict) -> None:
        thread["model"] = params.get("model") or thread.get("model")
        self.thread = thread
        self.store.save(thread)
        answer = _copy(self.recorded.thread_answer)
        answer.update(thread=self._thread_view(thread, turns=False), model=thread["model"],
                      cwd=thread["cwd"], runtimeWorkspaceRoots=[thread["cwd"]],
                      approvalPolicy=params.get("approvalPolicy") or answer["approvalPolicy"],
                      instructionSources=[])
        self.result(rpc_id, answer)
        self.notify(self.recorded.thread_started, thread=self._thread_view(thread, turns=False))

    def _new_thread(self, params: dict, **extra) -> dict:
        now = int(time.time())
        return {"id": str(uuid.uuid4()), "cwd": params.get("cwd") or os.getcwd(), "preview": "",
                "created": now, "updated": now, "model": params.get("model"), "turns": [],
                **extra}

    def thread_start(self, rpc_id, params: dict) -> None:
        self._opened(rpc_id, self._new_thread(params), params)

    def thread_resume(self, rpc_id, params: dict) -> None:
        thread = self.store.load(params.get("threadId", ""))
        if thread is None:
            self.error(rpc_id, -32600, "no rollout found for thread id")
            return
        if params.get("cwd"):
            thread["cwd"] = params["cwd"]
        self._opened(rpc_id, thread, params)

    def thread_fork(self, rpc_id, params: dict) -> None:
        source = self.store.load(params.get("threadId", ""))
        if source is None:
            self.error(rpc_id, -32600, "no rollout found for thread id")
            return
        thread = self._new_thread({"cwd": params.get("cwd") or source["cwd"]},
                                  forked_from=source["id"], preview=source["preview"],
                                  turns=_copy(source["turns"]))
        self._opened(rpc_id, thread, params)

    def thread_read(self, rpc_id, params: dict) -> None:
        with self.lock:
            thread = self.thread if self.thread and self.thread["id"] == params.get("threadId") \
                else self.store.load(params.get("threadId", ""))
            if thread is None:
                self.error(rpc_id, -32600, "thread not found")
                return
            answer = _copy(self.recorded.read_answer)
            view = self._thread_view(thread, turns=bool(params.get("includeTurns")))
            view["status"] = {"type": "notLoaded"}
            answer["thread"] = view
        self.result(rpc_id, answer)

    def thread_list(self, rpc_id, params: dict) -> None:
        threads = [t for t in self.store.all()
                   if not params.get("cwd") or t["cwd"] == params["cwd"]]
        threads.sort(key=lambda t: t["updated"], reverse=True)
        answer = _copy(self.recorded.list_answer)
        answer["data"] = [self._thread_view(t, turns=False)
                          for t in threads[:params.get("limit") or 50]]
        answer["nextCursor"] = None
        self.result(rpc_id, answer)

    # turns

    def _item(self, turn: Turn, kind: str, item: dict, *, done: bool) -> None:
        method = "item/completed" if done else "item/started"
        template = self.recorded.items[(method, kind)]
        body = _copy(template)
        full = {**body["params"]["item"], **item}
        stamp = "completedAtMs" if done else "startedAtMs"
        self.notify(template, item=full, threadId=self.thread["id"], turnId=turn.id,
                    **{stamp: int(time.time() * 1000)})
        if done:
            with self.lock:
                turn.items.append(full)
                self._save_turn(turn, "inProgress")

    def _user(self, turn: Turn, text: str) -> None:
        item = {"id": str(uuid.uuid4()),
                "content": [{"type": "text", "text": text, "text_elements": []}]}
        self._item(turn, "userMessage", item, done=False)
        self._item(turn, "userMessage", item, done=True)
        with self.lock:
            if not self.thread["preview"]:
                self.thread["preview"] = text

    def _save_turn(self, turn: Turn, status: str) -> None:
        record = {"id": turn.id, "items": list(turn.items), "itemsView": "full",
                  "status": status, "error": None, "startedAt": self.thread["updated"],
                  "completedAt": None if status == "inProgress" else int(time.time()),
                  "durationMs": None}
        turns = [t for t in self.thread["turns"] if t["id"] != turn.id]
        self.thread["turns"] = [*turns, record]
        self.thread["updated"] = int(time.time())
        self.store.save(self.thread)

    def _wait(self, turn: Turn, done) -> None:
        while not done():
            if turn.interrupted.is_set():
                raise Interrupted
            time.sleep(POLL_SECONDS)

    def _ask(self, turn: Turn, template: dict, item_id: str, extra: dict) -> str:
        server_id = next(self.server_ids)
        body = _copy(template)
        body["id"] = server_id
        body["params"].update(threadId=self.thread["id"], turnId=turn.id, itemId=item_id,
                              **extra)
        self.write(body)
        self._wait(turn, lambda: server_id in self.answers)
        decision = self.answers.pop(server_id).get("decision")
        _log({"kind": "decision", "decision": decision})
        self.notify(self.recorded.resolved, threadId=self.thread["id"], requestId=server_id)
        return decision

    def _say(self, turn: Turn, text: str) -> None:
        item_id = f"msg_{uuid.uuid4().hex}"
        self._item(turn, "agentMessage", {"id": item_id, "text": ""}, done=False)
        self.notify(self.recorded.delta, threadId=self.thread["id"], turnId=turn.id,
                    itemId=item_id, delta=text)
        self._item(turn, "agentMessage", {"id": item_id, "text": text}, done=True)

    def _command(self, turn: Turn, step: dict) -> None:
        item = {"id": f"exec-{uuid.uuid4()}", "command": step["command"],
                "cwd": self.thread["cwd"], "commandActions": [
                    {"type": "unknown", "command": step["command"]}],
                "status": "inProgress", "aggregatedOutput": None, "exitCode": None}
        self._item(turn, "commandExecution", item, done=False)
        decision = self._ask(turn, self.recorded.command_ask, item["id"],
                             {"command": step["command"], "cwd": self.thread["cwd"],
                              "commandActions": item["commandActions"],
                              "proposedExecpolicyAmendment": None,
                              "availableDecisions": ["accept", "acceptForSession", "decline"]})
        if decision in ("accept", "acceptForSession"):
            item.update(status="completed", aggregatedOutput=step.get("output", ""), exitCode=0,
                        durationMs=1)
        else:
            item.update(status="declined")
        self._item(turn, "commandExecution", item, done=True)

    def _edit(self, turn: Turn, step: dict) -> None:
        item = {"id": f"exec-{uuid.uuid4()}", "status": "inProgress", "changes": [
            {"path": step["edit"], "kind": {"type": "add"}, "diff": step["diff"]}]}
        self._item(turn, "fileChange", item, done=False)
        decision = self._ask(turn, self.recorded.edit_ask, item["id"], {})
        item["status"] = "completed" if decision in ("accept", "acceptForSession") \
            else "declined"
        self._item(turn, "fileChange", item, done=True)

    def _limits(self, step: dict) -> None:
        body = _copy(self.recorded.limits_updated)
        limits = body["params"]["rateLimits"]
        if "five_hour" in step:
            limits["primary"]["usedPercent"] = step["five_hour"]
        if "seven_day" in step:
            limits["secondary"]["usedPercent"] = step["seven_day"]
        self.notify(body, rateLimits=limits)

    def _run(self, turn: Turn, text: str) -> None:
        status = "completed"
        try:
            self._user(turn, text)
            for step in self.scenario.get(text, DEFAULT_STEPS):
                if turn.interrupted.is_set():
                    raise Interrupted
                if "say" in step:
                    self._say(turn, step["say"])
                elif "command" in step:
                    self._command(turn, step)
                elif "edit" in step:
                    self._edit(turn, step)
                elif "limits" in step:
                    self._limits(step["limits"])
                elif "wait_for" in step:
                    self._wait(turn, lambda path=step["wait_for"]: os.path.exists(path))
                elif step.get("wait") == "interrupt":
                    self._wait(turn, lambda: False)
        except Interrupted:
            status = "interrupted"
        with self.lock:
            self._save_turn(turn, status)
            self.turn = None
            done = _copy(self.recorded.turn_completed["params"]["turn"])
            done.update(id=turn.id, status=status, items=[], itemsView="notLoaded",
                        completedAt=int(time.time()))
            self.notify(self.recorded.turn_completed, threadId=self.thread["id"], turn=done)

    def turn_start(self, rpc_id, params: dict) -> None:
        with self.lock:
            if self.thread is None or self.turn is not None:
                self.error(rpc_id, -32600, "a turn is already running")
                return
            turn = self.turn = Turn(str(uuid.uuid4()))
            answer = _copy(self.recorded.turn_answer)
            answer["turn"]["id"] = turn.id
            self.result(rpc_id, answer)
            started = _copy(self.recorded.turn_started["params"]["turn"])
            started.update(id=turn.id, startedAt=int(time.time()))
            self.notify(self.recorded.turn_started, threadId=self.thread["id"], turn=started)
        text = "".join(part.get("text", "") for part in params.get("input") or [])
        self.runner = threading.Thread(target=self._run, args=(turn, text), daemon=True)
        self.runner.start()

    def turn_steer(self, rpc_id, params: dict) -> None:
        with self.lock:
            turn = self.turn
            if turn is None or params.get("expectedTurnId") != turn.id:
                self.write({"error": _copy(self.recorded.steer_refused), "id": rpc_id})
                return
            self.result(rpc_id, {"turnId": turn.id})
            text = "".join(part.get("text", "") for part in params.get("input") or [])
            self._user(turn, text)

    def turn_interrupt(self, rpc_id, params: dict) -> None:
        with self.lock:
            turn = self.turn
        self.result(rpc_id, {})
        if turn is not None and params.get("turnId") == turn.id:
            turn.interrupted.set()

    # accounts and models

    def account_read(self, rpc_id, params: dict) -> None:
        found = _account_file(self.home)
        answer = _copy(self.recorded.account)
        if found is None:
            answer["account"] = None
        else:
            answer["account"]["email"] = found["email"]
        self.result(rpc_id, answer)

    def limits_read(self, rpc_id, params: dict) -> None:
        found = _account_file(self.home)
        if found is None:
            self.error(rpc_id, -32600, "codex account authentication required")
            return
        answer = _copy(self.recorded.limits)
        for snapshot in (answer["rateLimits"], *answer["rateLimitsByLimitId"].values()):
            snapshot["primary"]["usedPercent"] = found.get("five_hour", 0)
            snapshot["secondary"]["usedPercent"] = found.get("seven_day", 0)
            snapshot["rateLimitReachedType"] = None
        self.result(rpc_id, answer)

    def initialize(self, rpc_id, params: dict) -> None:
        answer = _copy(self.recorded.initialize)
        answer["codexHome"] = str(self.home)
        self.result(rpc_id, answer)

    def models(self, rpc_id, params: dict) -> None:
        self.result(rpc_id, _copy(self.recorded.models))

    # the loop

    HANDLERS: ClassVar[dict] = {"initialize": initialize, "model/list": models, "account/read": account_read,
                "account/rateLimits/read": limits_read, "thread/start": thread_start,
                "thread/resume": thread_resume, "thread/fork": thread_fork,
                "thread/read": thread_read, "thread/list": thread_list,
                "turn/start": turn_start, "turn/steer": turn_steer,
                "turn/interrupt": turn_interrupt}

    def handle(self, message: dict) -> None:
        method = message.get("method")
        if method is None:
            if "id" in message and "result" in message:
                self.answers[message["id"]] = message["result"]
            return
        if "id" not in message:
            return
        params = message.get("params") or {}
        logged = {key: params[key] for key in LOGGED if key in params}
        mode = (params.get("collaborationMode") or {}).get("mode")
        if mode is not None:
            logged["collaboration_mode"] = mode
        _log({"kind": "request", "method": method, **logged})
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
        print(f"codex-cli {VERSION}")
        return 0
    home = _home()
    _log({"kind": "start", "argv": argv, "home": str(home), "cwd": os.getcwd(),
          "api_keys": sorted(name for name in API_KEYS if name in os.environ)})
    if argv[:1] != ["app-server"]:
        return 2
    return Server(home, Recorded(), _scenario()).serve()
