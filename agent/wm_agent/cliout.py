"""The `--json` answers of `wm`: one envelope, one list of error codes and their texts.

Success is `{"v": 1, "ok": true, ...}`; failure is `{"v": 1, "ok": false, "error": {"code",
"message"}, ...}`. The app shows `message` verbatim and keys its buttons on `code`."""
import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from wm_agent import paths

ERRORS: dict[str, str] = {
    "root": "mooring must not run as root",
    "busy": "Another mooring action is running: {action} since {since}",
    "not_loaded": "The agent is not loaded - use Start",
    "launchd_unanswered": "launchctl did not answer in time; nothing more was done",
    "launchctl_failed": "launchctl {verb} failed (exit {exit}): {output}",
    "background_disabled": "macOS blocks this background item: turn on Mooring in "
                           "System Settings > General > Login Items & Extensions",
    "bad_tag": "Not a release tag: {tag} (expected vX.Y.Z)",
    "no_install_source": "Cannot find the install source: {detail}",
    "install_failed": "uv tool install failed (exit {exit})",
    "bundled": "This agent ships inside Mooring.app: update the app instead",
    "not_paired": "This Mac is not paired - pair it first",
    "bad_key": "Unknown setting {key}; known: roots, codex_homes, claude_api_key, disabled_agents, "
               "custom_agents, keep_awake.when, keep_awake.power, keep_awake.display, keep_awake.lid, "
               "keep_awake.battery_floor",
    "bad_value": "{key}: {reason}",
    "config_unreadable": "config.toml is not valid TOML ({detail}); nothing was changed",
    "config_unknown_key": "config.toml has a key mooring does not manage: {key}; edit the file by hand",
    "unknown_tool": "No tool named {tool}; known: claude, codex, hermes, agy, opencode, cswap, tmux, uv, git, gh, brew",
    "no_action": "{tool}: {action} is not available here - {why}",
    "sessions_live": "Update tmux when no session runs: the running tmux server keeps its old "
                     "version, and a newer client may not reach it",
    "timeout": "{command} did not finish in {seconds} s and was stopped",
    "cancelled": "Stopped by you",
    "not_console": "Run this from the Mac's own screen: the Keychain prompt never appears over "
                   "SSH or from a background job",
    "cswap_failed": "{detail}",
    "bad_server": "The server must be https://..., or http://127.0.0.1:<port> or "
                  "http://localhost:<port>",
    "unreachable": "Cannot reach {server}: {detail}",
    "refused": "{server} refused the {action} (HTTP {status}): {detail}",
    "bad_answer": "{server} gave an unexpected answer to the {action}: {outcome}",
    "bad_launcher": "Not a Mooring launcher: {path} ({reason})",
    "cswap_missing": "cswap is not installed",
    "bad_account": "No cswap account {n}; known: {known}",
    "switch_failed": "cswap could not switch: {message}",
    "bad_name": "{detail}",
    "name_taken": "Another machine already has this name",
    "join_unsupported": "{server} does not take connect requests - pair with a code",
    "join_busy": "Too many Macs are waiting to connect. Approve or deny them in the panel, "
                 "or pair with a code.",
    "join_denied": "The request was denied in the panel",
    "join_expired": "Nobody approved the request in time - ask again",
    "latest_failed": "Could not check {tool}: {detail}",
}


def message(code: str, **fields) -> str:
    return ERRORS[code].format(**fields)


def clock(text: str | None) -> str:
    """A contract time as the Mac's local HH:MM; `--:--` when it does not parse."""
    try:
        return datetime.fromisoformat(text).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return "--:--"


def ago(text: str | None, at: float) -> int | None:
    """Whole seconds from a contract time to `at`; None when it does not parse."""
    try:
        return max(0, int(at - datetime.fromisoformat(text).timestamp()))
    except (TypeError, ValueError):
        return None


def busy_fields(holder: dict | None) -> dict:
    """The fields of the `busy` message for whoever holds `control.lock`."""
    holder = holder or {}
    return {"action": holder.get("action") or "unknown", "since": clock(holder.get("since"))}


def _print(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def emit_ok(payload: dict) -> int:
    _print({"v": 1, "ok": True, **payload})
    return 0


def emit_fail(code: str, *, exit_code: int = 1, partial: dict | None = None, **fields) -> int:
    _print({"v": 1, "ok": False, "error": {"code": code, "message": message(code, **fields)},
            **(partial or {})})
    return exit_code


def emit_line(obj: dict) -> None:
    """One JSON Line of a streaming answer, flushed so the reader sees it now."""
    _print(obj)


def json_mode(argv: list[str]) -> bool:
    return "--json" in argv


@contextmanager
def agent_log(log: logging.Logger) -> Iterator[None]:
    """A command's own log lines go to the agent's log file, beside the agent's own lines."""
    try:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(paths.state_dir() / "agent.log")
    except OSError:
        yield
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    level = log.level
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        yield
    finally:
        log.removeHandler(handler)
        log.setLevel(level)
        handler.close()
