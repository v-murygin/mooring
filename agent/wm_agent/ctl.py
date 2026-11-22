"""`wm ctl`: start, stop, restart or update the agent's launchd job from this Mac.

The same `Watchdog` methods the panel's commands run, on an instance with no core client,
under the control lock. A start, restart or update leaves `watchdog.owner` behind, so the
running watchdog treats it as the owner's fresh start too."""
import argparse
import os
import re
import sys
import time
from datetime import UTC, datetime

from wm_agent import cliout, control_lock, install, paths, watchdog

# What launchctl prints for a job whose item the owner switched off in Login Items & Extensions.
DISABLED_PATTERN = re.compile(r"Service is disabled")
OUTPUT_CHARS = 300
# The launchctl verbs that change a job; `print` and `print-disabled` only look.
_CHANGES = frozenset({"enable", "disable", "kickstart", "bootstrap", "bootout"})


def write_owner_marker(now: float) -> None:
    path = paths.owner_marker_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(now))


class _Steps:
    """`watchdog.run` that keeps every call with its answer, to name the step that failed."""

    def __init__(self, run):
        self._run = run
        self.calls: list[tuple[list[str], int, str]] = []

    def __call__(self, argv: list[str], timeout: float = watchdog.COMMAND_TIMEOUT_SECONDS,
                 env: dict | None = None) -> tuple[int, str]:
        rc, out = self._run(argv, timeout=timeout, env=env)
        self.calls.append((list(argv), rc, out))
        return rc, out

    def failed(self) -> tuple[list[str], int, str] | None:
        for argv, rc, out in self.calls:
            if argv[0] == "launchctl" and argv[1] in _CHANGES and rc != 0:
                return argv, rc, out
        return None

    def exit_of(self, prefix: list[str]) -> int | None:
        return next((rc for argv, rc, _ in self.calls if argv[:len(prefix)] == prefix), None)


def _kick_watchdog(run: _Steps) -> str:
    """A loaded watchdog is kicked onto the new install, or it goes on running the old code."""
    service = f"gui/{os.getuid()}/{install.WATCHDOG_LABEL}"
    if run(["launchctl", "print", service])[0] != 0:
        return "\nthe watchdog is not loaded"
    rc, out = run(["launchctl", "kickstart", "-k", service])
    return f"\nwatchdog kickstart -k: rc={rc} {out.strip()}"


def _act(action: str, tag: str | None) -> tuple[str | None, dict, str]:
    """(error code or None, the message's fields, step log)."""
    steps = _Steps(watchdog.run)
    dog = watchdog.Watchdog(None, install.AGENT_LABEL, paths.state_dir(), run=steps)
    if action == "update":
        ok, log, code = dog.install_release(tag)
        if code == "bad_tag":
            return code, {"tag": tag}, log
        if code == "no_install_source":
            return code, {"detail": log.removeprefix(watchdog.NO_SOURCE)}, log
        if code == "install_failed":
            return code, {"exit": steps.exit_of(["uv", "tool", "install"])}, log
        log += _kick_watchdog(steps)
    else:
        ok, log = {"start": dog.start, "stop": dog.stop, "restart": dog.restart}[action]()
    failed = steps.failed()
    if not ok and failed is None:
        # Restart is the one action that refuses before any step: the job is not loaded.
        return "not_loaded", {}, log
    if action != "stop":
        write_owner_marker(time.time())
    if failed is None:
        return None, {}, log
    argv, rc, out = failed
    if DISABLED_PATTERN.search(out):
        return "background_disabled", {}, log
    verb = argv[1] + (" -k" if "-k" in argv else "")
    return "launchctl_failed", {"verb": verb, "exit": rc,
                                "output": out.strip()[:OUTPUT_CHARS]}, log


def _busy_fields(holder: dict | None) -> dict:
    holder = holder or {}
    try:
        since = datetime.strptime(holder["since"], "%Y-%m-%dT%H:%M:%SZ")
        clock = since.replace(tzinfo=UTC).astimezone().strftime("%H:%M")
    except (KeyError, TypeError, ValueError):
        clock = "--:--"
    return {"action": holder.get("action") or "another action", "since": clock}


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="wm ctl")
    parser.add_argument("action", choices=("start", "stop", "restart", "update"))
    parser.add_argument("tag", nargs="?")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if (args.action == "update") != (args.tag is not None):
        parser.error("update takes a release tag, and only update does")
    return args


def main(argv: list[str]) -> int:
    args = _parse(argv)
    try:
        with control_lock.hold(f"ctl {args.action}"):
            code, fields, log = _act(args.action, args.tag)
    except control_lock.Busy as busy:
        code, fields, log = "busy", _busy_fields(busy.holder), ""
    detail = watchdog._tail(log)
    exit_code = 4 if code == "busy" else 1
    if args.json:
        if code is None:
            return cliout.emit_ok({"action": args.action, "detail": detail})
        return cliout.emit_fail(code, exit_code=exit_code,
                                partial={"action": args.action, "detail": detail}, **fields)
    if code is None:
        print(f"wm ctl {args.action}: done" + (f"\n{detail}" if detail else ""))
        return 0
    print(cliout.message(code, **fields) + (f"\n{detail}" if detail else ""), file=sys.stderr)
    return exit_code
