"""The `claude` argv a session starts or resumes with, and the validation of the
command that asks for it.

Owner text (prompt, resume message, title) becomes ONE argv item each and is
never parsed by a shell or by tmux (see `wm_agent.launch`). What remains is
`claude`'s own parser: a prompt that starts with `-` or IS a subcommand name
would be read as an option or run that subcommand, so such text is refused.
"""
import json
import os
import re
import uuid
from collections.abc import Sequence
from pathlib import Path

from wm_agent.config import AgentConfig

EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Exactly the names `claude --permission-mode` accepts (2.1.329); there is no
# `default`. Hook payloads report the CLI's `manual` as `permission_mode`
# `default`. Bypass also needs `--allow-dangerously-skip-permissions`.
PERMISSION_MODES = ("acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan")

CLAUDE_SUBCOMMANDS = ("agents", "attach", "auth", "config", "daemon", "doctor", "install", "logs",
                      "mcp", "migrate-installer", "plugin", "rm", "setup-token", "stop", "update",
                      "upgrade")

# Measured on 2.1.329: `claude -- "-x"` starts a session with the prompt `-x`,
# but `claude -- "doctor"` runs the `doctor` subcommand. `--` protects a leading
# dash, not a subcommand name, so it is not used and both are refused.
DASH_DASH_ENDS_OPTIONS = False

TITLE_MAX = 120

SETTINGS_FLAG = "--settings"

# One argv item may not hold a NUL or a lone surrogate (`execvp` refuses both), and the
# whole argv must fit `ARG_MAX` (1 MiB on macOS, environment included), so owner text is
# capped well below it.
TEXT_MAX_BYTES = 256 * 1024


class Refused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def resolve_cwd(raw: str, roots: Sequence[Path]) -> Path:
    """The realpath of `raw` (with `~` expanded) when it is an existing directory
    equal to or under the realpath of a root. A symlink or `..` that leads out of
    every root is judged by where it leads."""
    if not isinstance(raw, str) or not raw:
        raise Refused("cwd is not a path")
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded):
        raise Refused("cwd is not absolute")
    real = Path(os.path.realpath(expanded))
    if not real.is_dir():
        raise Refused("cwd is not a directory")
    for root in roots:
        if real.is_relative_to(os.path.realpath(os.path.expanduser(root))):
            return real
    raise Refused("cwd is outside the roots")


def check_text(text: str | None) -> None:
    if text is None:
        return
    if "\x00" in text:
        raise Refused("contains a NUL byte")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise Refused("is not valid text") from None
    if size > TEXT_MAX_BYTES:
        raise Refused("is too long")
    if not DASH_DASH_ENDS_OPTIONS and text.startswith("-"):
        raise Refused("starts with -")
    if text.strip() in CLAUDE_SUBCOMMANDS:
        raise Refused("is a claude subcommand")


# `/model` and `/effort` as the first word of a prompt: Claude Code runs them and saves the Mac's
# default model or effort. The platform never sends either; the model chip restarts.
_SAVES_DEFAULT = re.compile(r"/(model|effort)(\s|$)", re.IGNORECASE)


def check_prompt(text: str | None) -> None:
    """`check_text` plus the `/model` and `/effort` rule, for a start, resume or fork prompt and
    a resume message (not a title). `str.strip` and the regex whitespace class cover any Unicode whitespace."""
    check_text(text)
    if text is not None and _SAVES_DEFAULT.match(text.strip()):
        raise Refused("must not start with /model or /effort")


def _options(model: str, effort: str, permission_mode: str,
             add_dirs: Sequence[str] = ()) -> list[str]:
    """The model, effort and mode, then the folders Claude may read (`_add_dirs`)."""
    options = ["--model", model, "--effort", effort, "--permission-mode", permission_mode]
    if permission_mode == "bypassPermissions":
        options.append("--allow-dangerously-skip-permissions")
    return options + _add_dirs(add_dirs)


def _add_dirs(add_dirs: Sequence[str]) -> list[str]:
    """`--settings {"permissions": {"additionalDirectories": [...]}}`, not `--add-dir`: since
    Claude Code 2.1.330 an `--add-dir` folder that no trusted folder holds stops the start at
    an "Adding a new directory" dialog; the settings key asks nothing."""
    if not add_dirs:
        return []
    granted = {"permissions": {"additionalDirectories": [str(folder) for folder in add_dirs]}}
    return [SETTINGS_FLAG, json.dumps(granted, separators=(",", ":"))]


def _names_settings(args: Sequence[str]) -> bool:
    return any(arg == SETTINGS_FLAG or arg.startswith(SETTINGS_FLAG + "=") for arg in args)


def _positional(text: str | None, rest: list[str]) -> list[str]:
    """`claude <text> <rest>` - the prompt first; after `--` at the end only if
    `--` ends option parsing."""
    if not text:
        return ["claude", *rest]
    if DASH_DASH_ENDS_OPTIONS:
        return ["claude", *rest, "--", text]
    return ["claude", text, *rest]


def start_argv(*, prompt: str | None, title: str | None, claude_session_id: str, model: str,
               effort: str, permission_mode: str, add_dirs: Sequence[str] = ()) -> list[str]:
    named = ["-n", title] if title else []
    return _positional(prompt, [*named, "--session-id", claude_session_id,
                                *_options(model, effort, permission_mode, add_dirs)])


def resume_argv(*, message: str | None, claude_session_id: str, model: str, effort: str,
                permission_mode: str, title: str | None = None,
                add_dirs: Sequence[str] = ()) -> list[str]:
    """`claude [message] --resume <id> ...`: keeps `<id>`. No `--session-id` (with
    `--resume` it exits 1 unless `--fork-session` is also given, which would
    start a new id) and no `--fork-session`."""
    named = ["-n", title] if title else []
    return _positional(message, ["--resume", claude_session_id, *named,
                                 *_options(model, effort, permission_mode, add_dirs)])


def fork_argv(*, prompt: str | None, source_id: str, claude_session_id: str, title: str | None,
              model: str, effort: str, permission_mode: str,
              add_dirs: Sequence[str] = ()) -> list[str]:
    """`claude [prompt] --resume <source> --fork-session --session-id <new> ...`: a copy of
    the source conversation under the new id; the source's file is not touched, so it may be
    running."""
    named = ["-n", title] if title else []
    return _positional(prompt, ["--resume", source_id, "--fork-session",
                                "--session-id", claude_session_id, *named,
                                *_options(model, effort, permission_mode, add_dirs)])


def local_argv(extra_args: Sequence[str], add_dirs: Sequence[str] = ()) -> list[str]:
    """`wm run`'s argv: the owner typed these args at the Mac. The folders go at the end,
    or before a `--` the owner typed, after which every item is a prompt. Of two
    `--settings` claude keeps only the last, so when the owner typed one the folders are
    left out: a Read of an attachment then asks, the owner's settings stay whole."""
    extra = list(extra_args)
    cut = extra.index("--") if "--" in extra else len(extra)
    if _names_settings(extra[:cut]):
        add_dirs = ()
    return ["claude", *extra[:cut], *_add_dirs(add_dirs), *extra[cut:]]


def _int(args: dict, key: str, *, minimum: int | None = None) -> int:
    value = args.get(key)
    if type(value) is not int or (minimum is not None and value < minimum):
        raise Refused(f"{key} is not a valid int")
    return value


def _uuid(args: dict, key: str) -> str:
    value = args.get(key)
    try:
        return str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError):
        raise Refused(f"{key} is not a UUID") from None


def _choice(args: dict, key: str, allowed: Sequence[str]) -> str:
    value = args.get(key)
    if not isinstance(value, str) or value not in allowed:
        raise Refused(f"{key} {value!r} is not allowed")
    return value


def _text(args: dict, key: str) -> str | None:
    value = args.get(key)
    if value is not None and not isinstance(value, str):
        raise Refused(f"{key} is not text")
    try:
        (check_prompt if key in ("prompt", "message") else check_text)(value)
    except Refused as refused:
        raise Refused(f"{key} {refused.reason}") from None
    return value


def validate(args: dict, config: AgentConfig) -> dict:
    """A `start` or `resume` command's args, normalized, or `Refused`. A local start's
    `extra_args` go to `claude` unchecked: a mode they name is not judged against
    `forbidden_modes`."""
    out = dict(args)
    out["session_id"] = _int(args, "session_id")
    out["generation"] = _int(args, "generation", minimum=0)
    out["cwd"] = resolve_cwd(args.get("cwd"), config.roots)
    out["claude_session_id"] = _uuid(args, "claude_session_id")
    if args.get("resume_from") is not None:
        out["resume_from"] = _uuid(args, "resume_from")
    if args.get("fork_from") is not None:
        if args.get("resume_from") is not None:
            raise Refused("fork_from cannot be combined with resume_from")
        out["fork_from"] = _uuid(args, "fork_from")
    if args.get("fork_at") is not None:
        if args.get("fork_from") is None:
            raise Refused("fork_at needs fork_from")
        out["fork_at"] = _uuid(args, "fork_at")
    if "worktree" in args and type(args["worktree"]) is not bool:
        raise Refused("worktree is not true or false")
    if "switch_to" in args and args["switch_to"] is not None:
        out["switch_to"] = _int(args, "switch_to")
    for key in ("prompt", "message", "title"):
        if key in args:
            out[key] = _text(args, key)
    if out.get("title") is not None and len(out["title"]) > TITLE_MAX:
        raise Refused(f"title is longer than {TITLE_MAX} characters")
    local = "extra_args" in args
    if local:
        extra = args["extra_args"]
        if args.get("origin") != "local":
            raise Refused("extra_args are only for a local session")
        if not isinstance(extra, list) or not all(isinstance(item, str) for item in extra):
            raise Refused("extra_args is not a list of strings")
    if not local or "model" in args:
        out["model"] = _choice(args, "model", config.models)
    if not local or "effort" in args:
        out["effort"] = _choice(args, "effort", EFFORTS)
    if not local or "permission_mode" in args:
        modes = [m for m in PERMISSION_MODES if m not in config.forbidden_modes]
        out["permission_mode"] = _choice(args, "permission_mode", modes)
    return out
