"""`wm config`: read or change config.toml one key at a time.

A write keeps every key the file holds, refuses a file with a key wm does not manage, and
backs up a file whose text wm would not have written itself (comments, order) first."""
import argparse
import dataclasses
import json
import os
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import cliout, install, launcher, statefile
from wm_agent.config import (
    KEEP_AWAKE_CHOICES,
    MANAGED_KEYS,
    choices_text,
    default_codex_homes,
    dump_toml,
    is_protected,
    keep_awake_from,
    roots_protected_note,
)
from wm_agent.paths import config_path

KEYS = ("roots", "codex_homes", "claude_api_key", *(f"keep_awake.{key}" for key in KEEP_AWAKE_CHOICES))
MANAGED = MANAGED_KEYS
LISTS = ("roots", "forbidden_modes", "codex_homes")
MAX_ROOTS = 20
_NOT_JSON = object()


def _agent_program() -> str | None:
    """How the agent's job starts: `launcher`, `wm`, or None with no plist."""
    return launcher.shape_of(install.plist_path(install.AGENT_LABEL))[0]


class _Refused(Exception):
    def __init__(self, code: str, **fields) -> None:
        super().__init__(code)
        self.code = code
        self.fields = fields


def _read() -> tuple[str | None, dict]:
    """The file's text (None when there is none) and its table."""
    try:
        text = config_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, {}
    except (OSError, UnicodeDecodeError) as error:
        raise _Refused("config_unreadable", detail=type(error).__name__) from None
    try:
        return text, tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise _Refused("config_unreadable", detail=str(error)) from None


def _check_lists(data: dict) -> None:
    for key in LISTS:
        value = data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise _Refused("bad_value", key=key, reason="must be a list of strings")


def _check_writable(data: dict) -> None:
    """Every key wm would write back, in a form it can write."""
    for key in data:
        if key not in MANAGED:
            raise _Refused("config_unknown_key", key=key)
    _check_lists(data)
    for key in ("machine_shell", "claude_api_key"):
        if not isinstance(data.get(key, False), bool):
            raise _Refused("bad_value", key=key, reason="must be true or false")
    table = data.get("keep_awake", {})
    if not isinstance(table, dict):
        raise _Refused("bad_value", key="keep_awake", reason="must be a table")
    for key, value in table.items():
        if key not in KEEP_AWAKE_CHOICES:
            raise _Refused("config_unknown_key", key=f"keep_awake.{key}")
        if not isinstance(value, str):
            raise _Refused("bad_value", key=f"keep_awake.{key}",
                           reason=f"must be {choices_text(KEEP_AWAKE_CHOICES[key])}")


def _roots(value) -> list[str]:
    def bad(reason: str) -> _Refused:
        return _Refused("bad_value", key="roots", reason=reason)

    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise bad("must be a list of absolute paths")
    if len(value) > MAX_ROOTS:
        raise bad(f"more than {MAX_ROOTS} roots")
    roots = []
    for text in value:
        path = Path(text).expanduser()
        if not path.is_absolute():
            raise bad(f"{text} is not an absolute path")
        if path.resolve() == Path("/"):
            raise bad("/ cannot be a root")
        if not path.is_dir():
            raise bad(f"{text} is not a folder")
        if not os.access(path, os.R_OK | os.X_OK):
            raise bad(f"{text} is not readable")
        roots.append(str(path))
    return roots


def _codex_homes(value) -> list[str]:
    def bad(reason: str) -> _Refused:
        return _Refused("bad_value", key="codex_homes", reason=reason)

    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise bad("must be a list of absolute paths")
    if not value:
        raise bad("must list at least one folder")
    homes, seen = [], set()
    for text in value:
        path = Path(text).expanduser()
        if not path.is_absolute():
            raise bad(f"{text} is not an absolute path")
        # a folder is the same one through a symlink, so the resolved path is compared; a folder
        # that is not there yet is allowed, as `doctor` and the sign-in say what it still needs
        if path.resolve() in seen:
            raise bad(f"{text} is listed twice")
        seen.add(path.resolve())
        homes.append(str(path))
    return homes


def _ordered(data: dict) -> dict:
    """The managed keys in the order wm writes them."""
    out = {key: data[key] for key in MANAGED if key in data and key != "keep_awake"}
    if "keep_awake" in data:
        table = data["keep_awake"]
        out["keep_awake"] = {key: table[key] for key in KEEP_AWAKE_CHOICES if key in table}
    return out


def _backup_path(now: float) -> Path:
    """A name no earlier backup has: a second one in the same second gets `-2`, then `-3`."""
    stamp = datetime.fromtimestamp(now, UTC).strftime("%Y%m%dT%H%M%SZ")
    base = config_path().with_name(f"config.toml.wm-backup-{stamp}")
    path, n = base, 1
    while path.exists():
        n += 1
        path = base.with_name(f"{base.name}-{n}")
    return path


def get() -> dict:
    text, data = _read()
    _check_lists(data)
    roots = [str(Path(root).expanduser()) for root in data.get("roots", [])]
    homes = [str(Path(home).expanduser()) for home in data["codex_homes"]] \
        if "codex_homes" in data else [str(home) for home in default_codex_homes()]
    keep_awake = keep_awake_from(data)
    return {"path": str(config_path()), "exists": text is not None,
            "config": {"roots": roots, "roots_effective": roots or [str(Path.home())],
                       "forbidden_modes": list(data.get("forbidden_modes", [])),
                       "claude_api_key": data.get("claude_api_key", False) is True,
                       "codex_homes": homes,
                       "keep_awake": dataclasses.asdict(keep_awake)}}


def set_key(key: str, raw: str) -> dict:
    if key not in KEYS:
        raise _Refused("bad_key", key=key)
    try:
        value = json.loads(raw)
    except ValueError:
        # `keep_awake.when off` typed in Terminal means the word, as `"off"` does
        value = raw if key.startswith("keep_awake.") else _NOT_JSON
    text, data = _read()
    _check_writable(data)
    current = dump_toml(_ordered(data))
    if key == "roots":
        value = _roots(value)
        data["roots"] = value
        applies = "restart"
        warnings = ([roots_protected_note(_agent_program())]
                    if any(is_protected(Path(r)) for r in value) else [])
    elif key == "codex_homes":
        value = _codex_homes(value)
        data["codex_homes"] = value
        applies, warnings = "restart", []
    elif key == "claude_api_key":
        if not isinstance(value, bool):
            raise _Refused("bad_value", key=key, reason="must be true or false")
        data[key] = value
        applies, warnings = "restart", []
    else:
        name = key.split(".", 1)[1]
        choices = KEEP_AWAKE_CHOICES[name]
        if not isinstance(value, str) or value not in choices:
            raise _Refused("bad_value", key=key, reason=f"must be {choices_text(choices)}")
        data["keep_awake"] = {**data.get("keep_awake", {}), name: value}
        applies, warnings = "live", []
    if text is not None and text != current:
        statefile.write_text(_backup_path(time.time()), text, dir_mode=0o700)
    statefile.write_text(config_path(), dump_toml(_ordered(data)), dir_mode=0o700)
    return {"key": key, "value": value, "applies": applies, "warnings": warnings}


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tether config")
    parser.add_argument("action", choices=("get", "set"))
    parser.add_argument("key", nargs="?")
    parser.add_argument("value", nargs="?")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.action == "get" and args.key is not None:
        parser.error("get takes no key")
    if args.action == "set" and args.value is None:
        parser.error("set takes a key and a JSON value")
    return args


def _print_get(answer: dict) -> None:
    config = answer["config"]
    state = "" if answer["exists"] else " (not there yet: the defaults)"
    roots = ", ".join(config["roots"]) or (
        f"none set, so your home folder ({config['roots_effective'][0]})")
    keep = config["keep_awake"]
    print(f"config: {answer['path']}{state}\n"
          f"roots: {roots}\n"
          f"forbidden modes: {', '.join(config['forbidden_modes']) or 'none'}\n"
          f"Claude API key: {'used' if config['claude_api_key'] else 'not used'}\n"
          f"Codex homes: {', '.join(config['codex_homes'])}\n"
          f"keep awake: when {keep['when']}, power {keep['power']}, display {keep['display']}\n"
          f"remote access: {keep['lid']}, battery floor {keep['battery_floor']}%")


def _print_set(answer: dict) -> None:
    if answer["applies"] != "restart":
        then = "the agent uses it within 5 s"
    elif answer["key"] == "roots":
        then = "Restart the agent to use the new folders"
    else:
        then = "Restart the agent to use it"
    print(f"{answer['key']} = {json.dumps(answer['value'])}: {then}")
    for warning in answer["warnings"]:
        print(warning)


def main(argv: list[str]) -> int:
    args = _parse(argv)
    try:
        answer = get() if args.action == "get" else set_key(args.key, args.value)
    except _Refused as refused:
        if args.json:
            return cliout.emit_fail(refused.code, **refused.fields)
        print(cliout.message(refused.code, **refused.fields), file=sys.stderr)
        return 1
    if args.json:
        return cliout.emit_ok(answer)
    (_print_get if args.action == "get" else _print_set)(answer)
    return 0
