"""`wm install [--watchdog] [--alias] [--launcher <path> | --no-launcher]`: the global hook and
the guard rules in `~/.claude/settings.json`, the fast-path hook script, and the LaunchAgents
in the GUI domain."""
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

from wm_agent import bundle, cliout, control_lock, paths
from wm_agent.config import load_credentials
from wm_agent.http import CoreClient, CoreUnreachable

AGENT_LABEL = "com.murygin.workflow-murygin.agent"
WATCHDOG_LABEL = "com.murygin.workflow-murygin.watchdog"
APP_BUNDLE_ID = "com.murygin.workflow-murygin.app"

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

ALIAS_LINE = "alias claude='tether run'"
LEGACY_ALIAS_LINE = "alias claude='wm run'"
GONE_POLL_SECONDS = 0.2
GONE_WAIT_SECONDS = 10.0

_TEMPLATES = {AGENT_LABEL: "agent.plist", WATCHDOG_LABEL: "watchdog.plist"}
_SUBCOMMANDS = {AGENT_LABEL: "agent", WATCHDOG_LABEL: "watchdog"}
_PLACEHOLDER = re.compile(r"__(LABEL|APP_BUNDLE_ID|PROGRAM_ARGUMENTS|PATH|HOME)__")

_sleep = time.sleep
_monotonic = time.monotonic


class SettingsError(ValueError):
    """`~/.claude/settings.json` cannot be merged into; nothing is written."""


def launchd_path_env() -> str:
    home = str(Path.home())
    return ":".join([f"{home}/.local/bin", "/opt/homebrew/bin", "/usr/local/bin",
                     "/usr/bin", "/bin", "/usr/sbin", "/sbin"])


def current_wm() -> str | None:
    """The CLI the plists and hooks name, as an absolute path: `tether` anywhere on PATH,
    else `wm`."""
    found = shutil.which("tether") or shutil.which("wm")
    return None if found is None else os.path.abspath(found)


def plist_path(label: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"


def job_argv(label: str, wm: str, launcher: Path | None) -> list[str]:
    """ProgramArguments of one job: `tether` directly, or through the launcher."""
    argv = [wm, _SUBCOMMANDS[label]]
    return argv if launcher is None else [str(launcher), *argv]


def write_plist(label: str, wm: str, launcher: Path | None) -> Path:
    plist = plist_path(label)
    plist.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(plist, render_plist(label, job_argv(label, wm, launcher), launchd_path_env()),
                  0o644)
    return plist


def starts_line(label: str, launcher: Path | None) -> str:
    how = "starts tether directly" if launcher is None else f"starts through {launcher}"
    return f"{_SUBCOMMANDS[label]}: {how}"


def render_plist(label: str, argv: list[str], path_env: str) -> bytes:
    """The LaunchAgent plist for one of our two labels; parsed back before it is returned."""
    if label not in _TEMPLATES:
        raise ValueError(f"unknown launchd label {label!r}")
    template = (importlib.resources.files("wm_agent") / "templates" / _TEMPLATES[label]).read_text()
    values = {
        "LABEL": escape(label),
        "APP_BUNDLE_ID": escape(APP_BUNDLE_ID),
        "PROGRAM_ARGUMENTS": "\n".join(f"    <string>{escape(item)}</string>" for item in argv),
        "PATH": escape(path_env),
        "HOME": escape(str(Path.home())),
    }
    rendered = _PLACEHOLDER.sub(lambda match: values[match.group(1)], template).encode()
    plistlib.loads(rendered)
    return rendered


def fast_hook_source() -> importlib.resources.abc.Traversable:
    return importlib.resources.files("wm_agent") / "templates" / "hook_fast.sh"


def _is_our_hook(hook: object) -> bool:
    """A `tether hook <event>`, `wm hook <event>` or fast-hook command object; never an
    owner's."""
    command = hook.get("command") if isinstance(hook, dict) else None
    if not isinstance(command, str):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words:
        return False
    name = os.path.basename(words[0])
    return (name in ("tether", "wm") and words[1:2] == ["hook"]) or name == "wm-hook-fast"


def _our_positions(entry: object) -> list[int]:
    """The indexes of our hook objects inside one matcher group."""
    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
        return []
    return [index for index, hook in enumerate(entry["hooks"]) if _is_our_hook(hook)]


def _our_hook(event: str, command: str) -> dict:
    return {"type": "command", "command": f"{command} {event}", "timeout": HOOK_TIMEOUT_SECONDS}


def _our_entry(event: str, matcher: str | None, command: str) -> dict:
    entry: dict = {"matcher": matcher} if matcher else {}
    entry["hooks"] = [_our_hook(event, command)]
    return entry


def merge_hooks(settings: dict, hook_command: str, fast_command: str) -> dict:
    """A new settings dict with our hook for every `HOOK_EVENTS` event. It works per hook
    object: only our own objects are replaced or removed, and every owner object stays
    where it was, in order, even inside a matcher group that also holds ours. Our hook
    lands in the first group holding one of ours that is either all ours (replaced whole,
    at its index) or has our matcher (our object replaced in place); every other copy of
    ours is removed, and a group left empty by that goes. With no such group, ours goes
    last as its own group. Every other entry, event and key is left as it was, in order.
    Raises SettingsError when `hooks` is not an object of lists."""
    merged = copy.deepcopy(settings)
    hooks = merged.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise SettingsError("settings.json: \"hooks\" is not an object")
    for event, entries in hooks.items():
        if not isinstance(entries, list):
            raise SettingsError(f"settings.json: \"hooks\".{event} is not a list")
    for event, matcher in HOOK_EVENTS:
        command = fast_command if event in FAST_EVENTS else hook_command
        entries = hooks.setdefault(event, [])
        placed = False
        kept = []
        for entry in entries:
            positions = _our_positions(entry)
            if not positions:
                kept.append(entry)
                continue
            all_ours = len(positions) == len(entry["hooks"])
            if not placed and all_ours:
                kept.append(_our_entry(event, matcher, command))
                placed = True
                continue
            if not placed and (entry.get("matcher") or None) == matcher:
                entry["hooks"][positions[0]] = _our_hook(event, command)
                positions = positions[1:]
                placed = True
            for index in reversed(positions):
                del entry["hooks"][index]
            if entry["hooks"]:
                kept.append(entry)
        if not placed:
            kept.append(_our_entry(event, matcher, command))
        entries[:] = kept
    return merged


def guard_rules() -> list[str]:
    """Claude Code deny rules that keep sessions from reading or overwriting the agent's key
    file and from writing its spool; `//` makes each path absolute. They hold in every
    permission mode and catch the file tools and plain `cat`-like commands, not a script
    that opens the file itself. Our hooks run outside the permission system."""
    key = paths.credentials_path()
    return [f"Read(/{key})", f"Edit(/{key})", f"Edit(/{paths.spool_dir()}/**)"]


def merge_guard(settings: dict) -> dict:
    """A new settings dict whose `permissions.deny` holds every `guard_rules()` rule: each
    missing one goes last, every owner rule and key stays as it was. Raises SettingsError
    when `permissions` is not an object or its `deny` is not a list."""
    merged = copy.deepcopy(settings)
    permissions = merged.setdefault("permissions", {})
    if not isinstance(permissions, dict):
        raise SettingsError("settings.json: \"permissions\" is not an object")
    deny = permissions.setdefault("deny", [])
    if not isinstance(deny, list):
        raise SettingsError("settings.json: \"permissions\".deny is not a list")
    deny.extend(rule for rule in guard_rules() if rule not in deny)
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


def render_fast_hook(template: str, wm: str, spool: str) -> str:
    """The fast-hook template with both paths shell-quoted into its bare placeholders."""
    return template.replace("__WM__", shlex.quote(wm)).replace("__SPOOL__", shlex.quote(spool))


def _write_fast_hook(wm: str, target: Path) -> None:
    text = render_fast_hook(fast_hook_source().read_text(), wm, str(paths.spool_dir()))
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


def _load(label: str, wm: str, launcher: Path | None) -> bool:
    """Write the plist, stop the old job, and bootstrap the new one unless the owner
    disabled it. False (with launchctl's output printed) when the bootstrap fails."""
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{label}"
    plist = write_plist(label, wm, launcher)
    print(starts_line(label, launcher))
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
    lines = text.splitlines(keepends=True)
    ours = [i for i, line in enumerate(lines)
            if line.rstrip("\n") in (ALIAS_LINE, LEGACY_ALIAS_LINE)]
    legacy = [i for i in ours if lines[i].rstrip("\n") == LEGACY_ALIAS_LINE]
    if not ours:
        with zshrc.open("a") as handle:
            handle.write(("\n" if text and not text.endswith("\n") else "") + ALIAS_LINE + "\n")
        print(f"{zshrc}: added {ALIAS_LINE}")
        return
    if not legacy:
        print(f"{zshrc}: alias already present")
        return
    first = ours[0]
    lines[first] = ALIAS_LINE + lines[first][len(lines[first].rstrip("\n")):]
    zshrc.write_text("".join(line for i, line in enumerate(lines)
                             if i == first or i not in legacy))
    print(f"{zshrc}: replaced {LEGACY_ALIAS_LINE} with {ALIAS_LINE}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tether install")
    parser.add_argument("--watchdog", action="store_true",
                        help="also install the watchdog LaunchAgent")
    parser.add_argument("--alias", action="store_true",
                        help=f"add {ALIAS_LINE} to ~/.zshrc")
    shape = parser.add_mutually_exclusive_group()
    shape.add_argument("--launcher", metavar="<path>",
                       help="start both jobs through this Tether's launcher")
    shape.add_argument("--no-launcher", action="store_true",
                       help="start both jobs as tether directly")
    args = parser.parse_args(argv)
    try:
        with control_lock.hold("install", wait=control_lock.CLAIM_WAIT_SECONDS):
            return _install(args)
    except control_lock.Busy as busy:
        print(cliout.message("busy", **cliout.busy_fields(busy.holder)), file=sys.stderr)
        return 4


def _install(args: argparse.Namespace) -> int:
    creds = load_credentials()
    if creds is None:
        print("Run tether pair first", file=sys.stderr)
        return 1
    agent = bundle.agent_dir()
    if agent is not None:
        try:
            links = bundle.link(agent, Path.home() / ".local" / "bin")
        except bundle.NotALink as refused:
            print(f"{refused} is not a link; move it away and run again", file=sys.stderr)
            return 1
        print(f"{', '.join(str(p) for p in links)} -> {agent / 'bin' / 'tether'}")
    wm = current_wm()
    if wm is None:
        print("tether is not on PATH; install it with uv tool install first", file=sys.stderr)
        return 1
    from wm_agent import launcher  # it imports this module
    try:
        chosen = launcher.choose(flag=args.launcher, no_launcher=args.no_launcher,
                                 plist=plist_path(AGENT_LABEL), home=Path.home())
    except launcher.Refused as refused:
        print(cliout.message("bad_launcher", path=refused.path, reason=refused.reason),
              file=sys.stderr)
        return 1

    fast = paths.state_dir() / "bin" / "wm-hook-fast"
    settings_path = _settings_path()
    try:
        settings, raw = _read_settings(settings_path)
        merged = merge_guard(merge_hooks(settings, shlex.quote(wm) + " hook",
                                         shlex.quote(str(fast))))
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
    print(f"Hooks and guard rules merged into {settings_path}")

    if args.no_launcher or args.launcher is not None:
        launcher.save_choice(off=args.no_launcher)
    if not args.watchdog and plist_path(WATCHDOG_LABEL).exists():
        # Both jobs always share one shape; this one takes it at its next load.
        write_plist(WATCHDOG_LABEL, wm, chosen)
        print(starts_line(WATCHDOG_LABEL, chosen))
    labels = [AGENT_LABEL, WATCHDOG_LABEL] if args.watchdog else [AGENT_LABEL]
    for label in labels:
        if not _load(label, wm, chosen):
            return 1

    if args.watchdog:
        client = CoreClient(creds.server, creds.token)
        try:
            status, answer = client.request("POST", "/api/machine/watchdog-installed",
                                            {"installed": True})
        except CoreUnreachable as error:
            print(f"Cannot reach {creds.server}: {error}; re-run tether install --watchdog",
                  file=sys.stderr)
            return 1
        if not 200 <= status < 300:
            print(f"{creds.server} refused the watchdog flag (HTTP {status}): "
                  f"{answer.get('detail', '')}; re-run tether install --watchdog", file=sys.stderr)
            return 1
        print(f"Watchdog recorded with {creds.server}")

    if args.alias:
        _add_alias()
    return 0
