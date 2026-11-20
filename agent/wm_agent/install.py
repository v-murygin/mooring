"""`wm install [--watchdog] [--alias]`: the global hook in `~/.claude/settings.json`, the
fast-path hook script, and the LaunchAgents in the GUI domain."""
import argparse
import copy
import importlib.resources
import importlib.resources.abc
import json
import os
import plistlib
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from xml.sax.saxutils import escape

from wm_agent import paths
from wm_agent.config import load_credentials
from wm_agent.http import CoreClient, CoreUnreachable

AGENT_LABEL = "com.murygin.workflow-murygin.agent"
WATCHDOG_LABEL = "com.murygin.workflow-murygin.watchdog"

HOOK_EVENTS: tuple[tuple[str, str | None], ...] = (
    ("SessionStart", None),
    ("UserPromptSubmit", None),
    ("PermissionRequest", None),
    ("PermissionDenied", None),
    ("PostToolUse", None),
    ("PostToolUseFailure", None),
    ("Elicitation", None),
    ("ElicitationResult", None),
    ("Notification", None),
    ("Stop", None),
    ("StopFailure", None),
    ("SessionEnd", None),
    ("PreToolUse", "AskUserQuestion"),
)
FAST_EVENTS = ("PostToolUse", "PostToolUseFailure")
HOOK_TIMEOUT_SECONDS = 10

ALIAS_LINE = "alias claude='wm run'"
GONE_POLL_SECONDS = 0.2
GONE_WAIT_SECONDS = 10.0

_TEMPLATES = {AGENT_LABEL: "agent.plist", WATCHDOG_LABEL: "watchdog.plist"}
_SUBCOMMANDS = {AGENT_LABEL: "agent", WATCHDOG_LABEL: "watchdog"}
_PLACEHOLDER = re.compile(r"__(LABEL|PROGRAM_ARGUMENTS|PATH|HOME)__")

_sleep = time.sleep
_monotonic = time.monotonic


class SettingsError(ValueError):
    """`~/.claude/settings.json` cannot be merged into; nothing is written."""


def launchd_path_env() -> str:
    home = str(Path.home())
    return ":".join([f"{home}/.local/bin", "/opt/homebrew/bin", "/usr/local/bin",
                     f"{home}/.docker/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"])


def render_plist(label: str, argv: list[str], path_env: str) -> bytes:
    """The LaunchAgent plist for one of our two labels; parsed back before it is returned."""
    if label not in _TEMPLATES:
        raise ValueError(f"unknown launchd label {label!r}")
    template = (importlib.resources.files("wm_agent") / "templates" / _TEMPLATES[label]).read_text()
    values = {
        "LABEL": escape(label),
        "PROGRAM_ARGUMENTS": "\n".join(f"    <string>{escape(item)}</string>" for item in argv),
        "PATH": escape(path_env),
        "HOME": escape(str(Path.home())),
    }
    rendered = _PLACEHOLDER.sub(lambda match: values[match.group(1)], template).encode()
    plistlib.loads(rendered)
    return rendered


def fast_hook_source() -> importlib.resources.abc.Traversable:
    return importlib.resources.files("wm_agent") / "templates" / "hook_fast.sh"


def _is_ours(entry: object) -> bool:
    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
        return False
    for hook in entry["hooks"]:
        command = hook.get("command") if isinstance(hook, dict) else None
        if not isinstance(command, str):
            continue
        try:
            words = shlex.split(command)
        except ValueError:
            continue
        if not words:
            continue
        name = os.path.basename(words[0])
        if (name == "wm" and words[1:2] == ["hook"]) or name == "wm-hook-fast":
            return True
    return False


def _our_entry(event: str, matcher: str | None, command: str) -> dict:
    entry: dict = {"matcher": matcher} if matcher else {}
    entry["hooks"] = [{"type": "command", "command": f"{command} {event}",
                       "timeout": HOOK_TIMEOUT_SECONDS}]
    return entry


def merge_hooks(settings: dict, hook_command: str, fast_command: str) -> dict:
    """A new settings dict with our entry for every `HOOK_EVENTS` event. Our existing
    entry is replaced at its own index when it differs (any further copy of ours in that
    event is dropped); with none, ours goes last. Every other entry, event and key is
    left as it was, in order. Raises SettingsError when `hooks` is not an object of lists."""
    merged = copy.deepcopy(settings)
    hooks = merged.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise SettingsError("settings.json: \"hooks\" is not an object")
    for event, entries in hooks.items():
        if not isinstance(entries, list):
            raise SettingsError(f"settings.json: \"hooks\".{event} is not a list")
    for event, matcher in HOOK_EVENTS:
        command = fast_command if event in FAST_EVENTS else hook_command
        ours = _our_entry(event, matcher, command)
        entries = hooks.setdefault(event, [])
        positions = [index for index, entry in enumerate(entries) if _is_ours(entry)]
        if not positions:
            entries.append(ours)
            continue
        entries[positions[0]] = ours
        for index in reversed(positions[1:]):
            del entries[index]
    return merged


def _write_atomic(target: Path, data: bytes, mode: int) -> None:
    """Temp file in the target's directory, then `os.replace`."""
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def _read_settings(path: Path) -> tuple[dict, bytes | None]:
    """The parsed settings and their raw bytes (None when the file is missing)."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, None
    try:
        settings = json.loads(raw)
    except ValueError as error:
        raise SettingsError(f"{path} is not valid JSON ({error})") from None
    if not isinstance(settings, dict):
        raise SettingsError(f"{path} is not a JSON object")
    return settings, raw


def _backup(path: Path, raw: bytes) -> Path:
    """`settings.json.wm-backup-<UTC>`, never overwriting an earlier backup."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    mode = stat.S_IMODE(path.stat().st_mode)
    for suffix in ["", *(f"-{n}" for n in range(1, 100))]:
        backup = path.with_name(f"{path.name}.wm-backup-{stamp}{suffix}")
        try:
            descriptor = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        except FileExistsError:
            continue
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)
        return backup
    raise FileExistsError(f"too many backups of {path} this second")


def _write_fast_hook(wm: str, target: Path) -> None:
    text = fast_hook_source().read_text()
    text = text.replace("__WM__", wm).replace("__SPOOL__", str(paths.spool_dir()))
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(target, text.encode(), 0o755)


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], check=False, capture_output=True, text=True)


def _wait_gone(service: str) -> bool:
    deadline = _monotonic() + GONE_WAIT_SECONDS
    while _launchctl("print", service).returncode == 0:
        if _monotonic() >= deadline:
            return False
        _sleep(GONE_POLL_SECONDS)
    return True


def _is_disabled(domain: str, label: str) -> bool:
    listing = _launchctl("print-disabled", domain).stdout
    return f'"{label}" => disabled' in listing or f'"{label}" => true' in listing


def _load(label: str, wm: str) -> bool:
    """Write the plist, stop the old job, and bootstrap the new one unless the owner
    disabled it. False (with launchctl's output printed) when the bootstrap fails."""
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{label}"
    plist = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
    plist.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(plist, render_plist(label, [wm, _SUBCOMMANDS[label]], launchd_path_env()),
                  0o644)
    _launchctl("bootout", service)
    if not _wait_gone(service):
        print(f"WARNING: the old {label} job has not exited after {GONE_WAIT_SECONDS:g} s; "
              f"if the panel shows no agent, run: launchctl kill SIGTERM {service}",
              file=sys.stderr)
    if _is_disabled(domain, label):
        print(f"{label}: stopped by the owner - left stopped; Start brings it back")
        return True
    _launchctl("enable", service)
    result = _launchctl("bootstrap", domain, str(plist))
    if result.returncode != 0:
        print(f"launchctl bootstrap {domain} {plist} failed (exit {result.returncode}): "
              f"{(result.stdout + result.stderr).strip()}", file=sys.stderr)
        return False
    print(f"{label}: loaded from {plist}")
    return True


def _add_alias() -> None:
    zshrc = Path.home() / ".zshrc"
    try:
        text = zshrc.read_text()
    except FileNotFoundError:
        text = ""
    if ALIAS_LINE in text.splitlines():
        print(f"{zshrc}: alias already present")
        return
    with zshrc.open("a") as handle:
        handle.write(("\n" if text and not text.endswith("\n") else "") + ALIAS_LINE + "\n")
    print(f"{zshrc}: added {ALIAS_LINE}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="wm install")
    parser.add_argument("--watchdog", action="store_true",
                        help="also install the watchdog LaunchAgent")
    parser.add_argument("--alias", action="store_true",
                        help=f"add {ALIAS_LINE} to ~/.zshrc")
    args = parser.parse_args(argv)

    creds = load_credentials()
    if creds is None:
        print("Run wm pair first", file=sys.stderr)
        return 1
    found = shutil.which("wm")
    if found is None:
        print("wm is not on PATH; install it with uv tool install first", file=sys.stderr)
        return 1
    wm = os.path.abspath(found)

    fast = paths.state_dir() / "bin" / "wm-hook-fast"
    settings_path = _settings_path()
    try:
        settings, raw = _read_settings(settings_path)
        merged = merge_hooks(settings, shlex.quote(wm) + " hook", shlex.quote(str(fast)))
    except SettingsError as error:
        print(f"{error}; nothing was changed", file=sys.stderr)
        return 1

    _write_fast_hook(wm, fast)
    print(f"Fast hook written to {fast}")
    target = settings_path.resolve()
    if raw is None:
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = 0o644
    else:
        print(f"Backed up {settings_path} to {_backup(settings_path, raw)}")
        mode = stat.S_IMODE(target.stat().st_mode)
    _write_atomic(target, (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode(),
                  mode)
    print(f"Hooks merged into {settings_path}")

    labels = [AGENT_LABEL, WATCHDOG_LABEL] if args.watchdog else [AGENT_LABEL]
    for label in labels:
        if not _load(label, wm):
            return 1

    if args.watchdog:
        client = CoreClient(creds.server, creds.token)
        try:
            status, answer = client.request("POST", "/api/machine/watchdog-installed",
                                            {"installed": True})
        except CoreUnreachable as error:
            print(f"Cannot reach {creds.server}: {error}; re-run wm install --watchdog",
                  file=sys.stderr)
            return 1
        if not 200 <= status < 300:
            print(f"{creds.server} refused the watchdog flag (HTTP {status}): "
                  f"{answer.get('detail', '')}; re-run wm install --watchdog", file=sys.stderr)
            return 1
        print(f"Watchdog recorded with {creds.server}")

    if args.alias:
        _add_alias()
    return 0
