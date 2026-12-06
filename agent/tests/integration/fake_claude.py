"""A stand-in for `claude`, installed as an executable named `claude`. Stdlib only.

It plays one of two parts, chosen by its argv:

- **Headless** (`-p`, as the bridge starts a platform session): a stream-json peer on stdin and
  stdout. It answers the control requests whenever it reads them: `initialize` (with `COMMANDS`
  and `MODELS`), `get_usage` (`usage()`), `set_permission_mode` and `set_model` (each echoes the
  new value) and `interrupt`. It plays the steps of `$WM_FAKE_SCENARIO`: `{"prompt": true}`
  waits for the next `user` line and, under `--replay-user-messages`, echoes it with a uuid,
  `{"init": true}` writes the `system` `init` line, `{"ask": {request_id, tool_name, input,
  output?}}` writes the `tool_use` and then a `can_use_tool` request for it, `{"decision": true}`
  waits for its answer and writes the tool's result (`output`, or a refusal when denied),
  `{"say": <text>}` writes an assistant message, `{"rate_limit": <info>}` writes a
  `rate_limit_event`, `{"result": <subtype>}` ends the turn, plus `{"wait_for": <path>}`,
  `{"sleep": <s>}`, `{"exit": <code>}` and `{"transcript": [...]}`. After the last step it reads
  until stdin closes, then exits 0. As the real one does, it also writes the prompt, each
  assistant message and each tool result to the transcript, with the ids of its stdout line: a
  message carries `message.id`, and every line a `uuid`.
- **Model probe** (`-p` without `--permission-prompt-tool`, as the agent asks for its models):
  it answers `initialize` with `MODELS` and reads until stdin closes. `--version` prints the
  version. Neither logs anything.
- **By hand** (no `-p`, an external session): it fires hooks from the scenario,
  `{"hook": <event>, "payload": {...}}` (with `session_id`, `cwd` and `transcript_path` filled in;
  PostToolUse events go through the fast-path script), with the same `wait_for`, `sleep`, `exit`
  and `transcript` steps, then sleeps.

Each finished step is a JSON line in `$WM_FAKE_CLAUDE_LOG`, with this process's pid and its
parent's (the bridge, in a pane).
"""
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

FAST_EVENTS = ("PostToolUse", "PostToolUseFailure")
HOOK_TIMEOUT_SECONDS = 10
VERSION = "2.1.337"
MODELS = [{"value": model, "displayName": model.title(), "supportsEffort": True,
           "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]}
          for model in ("opus", "fable", "sonnet", "haiku")]
COMMANDS = [{"name": "ship", "description": "Ship the branch", "argumentHint": "<branch>"},
            {"name": "tidy", "description": "Tidy up", "argumentHint": ""}]
# Set by the suite's fake `cswap run <n>` for the claude it runs.
ACCOUNT_ENV = "WM_FAKE_CSWAP_ACCOUNT"


def usage() -> dict:
    """`get_usage`'s `rate_limits`: five-hour use 30 % on the Mac's active account, 30 + 10 * n
    behind `cswap run <n>`, so a test sees which account a reading landed on."""
    account = int(os.environ.get(ACCOUNT_ENV) or 0)
    return {"five_hour": {"utilization": 30 + 10 * account, "resets_at": "2026-12-05T18:00:00Z"},
            "seven_day": {"utilization": 12, "resets_at": "2026-12-09T08:00:00Z"}}


def _session_id(argv: list[str]) -> str:
    for flag in ("--session-id", "--resume"):
        if flag in argv[:-1]:
            return argv[argv.index(flag) + 1]
    return str(uuid.uuid4())


def _flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv[:-1] else None


def _encode(cwd: str) -> str:
    return "".join(c if c.isascii() and c.isalnum() else "-" for c in os.path.abspath(cwd))


def _transcript(cwd: str, session_id: str) -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    path = Path(base) / "projects" / _encode(cwd) / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path


def _log(entry: dict) -> None:
    target = os.environ.get("WM_FAKE_CLAUDE_LOG")
    if not target:
        return
    with open(target, "a") as handle:
        handle.write(json.dumps({"pid": os.getpid(), "ppid": os.getppid(), **entry}) + "\n")


def _common(index: int, step: dict, transcript: Path) -> int | None:
    """The steps both parts take; an exit code for `exit`, else None."""
    if "wait_for" in step:
        while not os.path.exists(step["wait_for"]):
            time.sleep(0.05)
        _log({"step": index, "kind": "wait_for"})
    elif "sleep" in step:
        time.sleep(step["sleep"])
        _log({"step": index, "kind": "sleep"})
    elif "transcript" in step:
        with open(transcript, "a") as handle:
            handle.writelines(line + "\n" for line in step["transcript"])
        _log({"step": index, "kind": "transcript"})
    elif "exit" in step:
        _log({"step": index, "kind": "exit"})
        return int(step["exit"])
    return None


# --- by hand: hooks -----------------------------------------------------------------------

def _fire(event: str, payload: dict, wm: str, fast_hook: str) -> dict:
    argv = [fast_hook, event] if event in FAST_EVENTS else [wm, "hook", event]
    data = json.dumps(payload).encode()
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    epipe = False
    try:
        proc.stdin.write(data)
        proc.stdin.close()
    except BrokenPipeError:
        epipe = True
    proc.stdin = None  # written by hand above: `communicate` must not touch it again
    try:
        out, err = proc.communicate(timeout=HOOK_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        return {"rc": None, "out": len(out), "err": len(err), "epipe": epipe, "timeout": True}
    return {"rc": proc.returncode, "out": len(out), "err": len(err), "epipe": epipe}


def _hooks(steps: list[dict], session_id: str, cwd: str, transcript: Path, wm: str,
           fast_hook: str) -> int:
    for index, step in enumerate(steps):
        if "hook" in step:
            payload = dict(step.get("payload") or {})
            payload.setdefault("hook_event_name", step["hook"])
            payload.update(session_id=session_id, cwd=cwd, transcript_path=str(transcript))
            result = _fire(step["hook"], payload, wm, fast_hook)
            _log({"step": index, "kind": "hook", "event": step["hook"], **result})
        elif (code := _common(index, step, transcript)) is not None:
            return code
    while True:
        time.sleep(3600)


# --- headless: stream-json ------------------------------------------------------------------

DENIED = "The user doesn't want to proceed with this tool use."


class Peer:
    def __init__(self, session_id: str, argv: list[str], transcript: Path | None = None):
        self.session_id = session_id
        self.model = _flag(argv, "--model") or "opus"
        mode = _flag(argv, "--permission-mode")
        self.mode = "default" if mode in (None, "manual") else mode
        self.turn = False
        self.replay = "--replay-user-messages" in argv
        self.transcript = transcript
        self.asked: dict | None = None

    @staticmethod
    def out(obj: dict) -> None:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    def line(self, obj: dict, *, stdout: bool = True) -> None:
        """A message on stdout (unless `stdout` is false) and as a transcript entry, both with
        the same `uuid` and `message`."""
        obj = {"uuid": str(uuid.uuid4()), **obj}
        if stdout:
            self.out({**obj, "session_id": self.session_id, "parent_tool_use_id": None})
        if self.transcript is not None:
            entry = {key: value for key, value in obj.items() if key != "isReplay"}
            entry.update(sessionId=self.session_id, cwd=os.getcwd(),
                         timestamp=time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()))
            with open(self.transcript, "a") as handle:
                handle.write(json.dumps(entry) + "\n")

    def assistant(self, msg_id: str, block: dict) -> None:
        self.line({"type": "assistant", "message": {
            "id": msg_id, "role": "assistant", "model": self.model, "content": [block]}})

    def prompt(self, message: dict) -> None:
        """The prompt in the transcript, echoed on stdout under `--replay-user-messages`."""
        self.line({"type": "user", "isReplay": True,
                   "message": {"role": "user", "content": message["message"]["content"]}},
                  stdout=self.replay)

    def ask(self, index: int, ask: dict) -> None:
        tool_use_id = f"toolu_{ask['request_id']}"
        self.assistant(f"msg_{index}", {"type": "tool_use", "id": tool_use_id,
                                        "name": ask["tool_name"], "input": ask["input"]})
        self.asked = {"tool_use_id": tool_use_id, "output": ask.get("output", "")}
        self.out({"type": "control_request", "request_id": ask["request_id"], "request": {
            "subtype": "can_use_tool", "tool_name": ask["tool_name"],
            "input": ask["input"], "tool_use_id": tool_use_id}})

    def tool_result(self, allowed: bool) -> None:
        if self.asked is None:
            return
        text = self.asked["output"] if allowed else DENIED
        self.line({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": self.asked["tool_use_id"], "content": text,
             "is_error": not allowed}]}})
        self.asked = None

    def read(self) -> dict | None:
        """The next line that is not a control request this peer answers itself; None at EOF."""
        for raw in sys.stdin:
            message = json.loads(raw)
            if message.get("type") != "control_request":
                return message
            request = message["request"]
            subtype = request.get("subtype")
            _log({"kind": "control", "subtype": subtype,
                  **{k: request[k] for k in ("mode", "model") if k in request}})
            self.out({"type": "control_response", "response": {
                "subtype": "success", "request_id": message["request_id"],
                "response": self.answer(request)}})
            if subtype == "interrupt" and self.turn:
                self.result("error_during_execution")
        return None

    def answer(self, request: dict) -> dict:
        subtype = request.get("subtype")
        if subtype == "initialize":
            return {"claude_code_version": VERSION, "commands": COMMANDS, "models": MODELS}
        if subtype == "get_usage":
            return {"rate_limits": usage()}
        if subtype == "set_permission_mode":
            self.mode = request["mode"]
            return {"mode": self.mode}
        if subtype == "set_model":
            self.model = request["model"]
            return {"model": self.model}
        return {}

    def result(self, subtype: str) -> None:
        self.turn = False
        self.out({"type": "result", "subtype": subtype, "is_error": subtype != "success",
                  "session_id": self.session_id, "result": ""})


def _headless(steps: list[dict], session_id: str, argv: list[str], transcript: Path) -> int:
    peer = Peer(session_id, argv, transcript)
    for index, step in enumerate(steps):
        if "prompt" in step:
            message = peer.read()
            if message is None:
                _log({"step": index, "kind": "eof"})
                return 0
            peer.turn = True
            peer.prompt(message)
            _log({"step": index, "kind": "prompt", "text": message["message"]["content"],
                  "priority": message.get("priority")})
        elif "init" in step:
            peer.out({"type": "system", "subtype": "init", "session_id": session_id,
                      "model": peer.model, "permissionMode": peer.mode,
                      "claude_code_version": VERSION})
            _log({"step": index, "kind": "init"})
        elif "ask" in step:
            peer.ask(index, step["ask"])
            _log({"step": index, "kind": "ask"})
        elif "decision" in step:
            message = peer.read()
            if message is None:
                _log({"step": index, "kind": "eof"})
                return 0
            response = message.get("response", {})
            peer.tool_result((response.get("response") or {}).get("behavior") == "allow")
            _log({"step": index, "kind": "decision", "request_id": response.get("request_id"),
                  "permission": response.get("response")})
        elif "say" in step:
            peer.assistant(f"msg_{index}", {"type": "text", "text": step["say"]})
            _log({"step": index, "kind": "say"})
        elif "rate_limit" in step:
            peer.out({"type": "rate_limit_event", "session_id": session_id,
                      "rate_limit_info": step["rate_limit"]})
            _log({"step": index, "kind": "rate_limit"})
        elif "result" in step:
            peer.result(step["result"])
            _log({"step": index, "kind": "result"})
        elif (code := _common(index, step, transcript)) is not None:
            return code
    while peer.read() is not None:
        pass
    _log({"kind": "eof"})
    return 0


def _probe() -> int:
    for raw in sys.stdin:
        message = json.loads(raw)
        if message.get("type") == "control_request":
            Peer.out({"type": "control_response", "response": {
                "subtype": "success", "request_id": message["request_id"],
                "response": {"claude_code_version": VERSION, "models": MODELS,
                             "account": {"subscriptionType": "max"}}}})
    return 0


def main(wm: str, fast_hook: str) -> int:
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print(f"{VERSION} (Claude Code)")
        return 0
    if "-p" in argv and "--permission-prompt-tool" not in argv:
        return _probe()
    session_id = _session_id(argv)
    cwd = os.getcwd()
    transcript = _transcript(cwd, session_id)
    source = os.environ.get("WM_FAKE_SCENARIO")
    steps = json.loads(Path(source).read_text()) if source and os.path.exists(source) else []
    _log({"step": -1, "kind": "start", "argv": argv, "session_id": session_id, "cwd": cwd})
    if "-p" in argv:
        return _headless(steps, session_id, argv, transcript)
    return _hooks(steps, session_id, cwd, transcript, wm, fast_hook)
