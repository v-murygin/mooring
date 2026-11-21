"""A stand-in for `claude` that fires hooks the way the installed global hook receives
them, from a scenario file, so the agent, the spool and core meet a real process tree.

The conftest installs it as an executable named `claude` (`#!<python>`), so a hook's
`claude_ancestor` resolves to this process: an interpreter running a script named
`claude`. Stdlib only.

Scenario: `$WM_FAKE_SCENARIO` names a JSON list of steps, read once at start (unset: no
steps). Each step is one of
- `{"hook": <event>, "payload": {...}}` - the payload goes to the hook on stdin with
  `session_id` (the `--session-id` or `--resume` argv value), `cwd` and
  `transcript_path` set by this process; `PostToolUse` and `PostToolUseFailure` go
  through the fast-path script, every other event through `wm hook <event>`;
- `{"wait_for": <path>}`, `{"sleep": <seconds>}`, `{"exit": <code>}`;
- `{"transcript": [<line>, ...]}` - lines appended to the transcript file.
After the last step it sleeps until it is killed. Every finished step is one JSON line
in `$WM_FAKE_CLAUDE_LOG` (when set): `{pid, step, kind, ...}`.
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


def _session_id(argv: list[str]) -> str:
    for flag in ("--session-id", "--resume"):
        if flag in argv[:-1]:
            return argv[argv.index(flag) + 1]
    return str(uuid.uuid4())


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
        handle.write(json.dumps({"pid": os.getpid(), **entry}) + "\n")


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


def main(wm: str, fast_hook: str) -> int:
    argv = sys.argv[1:]
    session_id = _session_id(argv)
    cwd = os.getcwd()
    transcript = _transcript(cwd, session_id)
    source = os.environ.get("WM_FAKE_SCENARIO")
    steps = json.loads(Path(source).read_text()) if source else []
    _log({"step": -1, "kind": "start", "argv": argv, "session_id": session_id, "cwd": cwd})
    for index, step in enumerate(steps):
        if "hook" in step:
            payload = dict(step.get("payload") or {})
            payload.setdefault("hook_event_name", step["hook"])
            payload.update(session_id=session_id, cwd=cwd, transcript_path=str(transcript))
            result = _fire(step["hook"], payload, wm, fast_hook)
            _log({"step": index, "kind": "hook", "event": step["hook"], **result})
        elif "wait_for" in step:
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
    while True:
        time.sleep(3600)
