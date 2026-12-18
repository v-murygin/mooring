"""The `claude -p` argv a session starts, resumes or forks with, Mooring's mode names and their
Claude names, and the validation of the command that asks for a session of any agent
(`adapters.registry`).

Owner text (a prompt, a resume message, a title) is never argv: the prompt and the message go to
Claude as one JSON string on its stream-json input.
"""
import json
import os
import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # config imports this module's mode names
    from wm_agent.config import AgentConfig

EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Mooring's mode names, which the panel, the bot, schedules, core and `forbidden_modes` use.
PERMISSION_MODES = ("ask", "auto_edit", "plan", "auto", "allowed_only", "full")

# Each mode as `claude --permission-mode` names it (2.1.329). `full` also needs a session started
# with `--allow-dangerously-skip-permissions`, live or at the start.
CLAUDE_MODE = {"ask": "manual", "auto_edit": "acceptEdits", "plan": "plan", "auto": "auto",
               "allowed_only": "dontAsk", "full": "bypassPermissions"}

# Claude's names back to Mooring's. Claude's `init` and `status` messages and its hook payloads
# report `manual` as `default`.
MOORING_MODE = {claude: mode for mode, claude in CLAUDE_MODE.items()} | {"default": "ask"}

# A headless session: stream-json in and out, each prompt echoed back with its transcript uuid
# (so a live chat item has the transcript's id), and every permission question asked of the
# client on the protocol instead of on a screen.
HEADLESS = ("claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--replay-user-messages", "--permission-prompt-tool", "stdio")

SETTINGS_FLAG = "--settings"

TEXT_MAX_BYTES = 256 * 1024


class ModelCatalog(Protocol):
    """The models each agent reports (`agents_probe.Catalog`)."""

    def models(self, agent: str) -> tuple[str, ...]: ...
    def efforts(self, agent: str, model: str) -> tuple[str, ...]: ...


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


# `/model` and `/effort` as the first word of a prompt: Claude Code runs them and saves the Mac's
# default model or effort. The platform never sends either; the model chip restarts.
SAVES_DEFAULT = re.compile(r"/(model|effort)(\s|$)", re.IGNORECASE)


def check_text(text: str | None) -> None:
    """A prompt or a resume message: valid text within `TEXT_MAX_BYTES`, not opening with
    `/model` or `/effort`. `str.strip` and the regex whitespace class cover any Unicode
    whitespace."""
    if text is None:
        return
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise Refused("is not valid text") from None
    if size > TEXT_MAX_BYTES:
        raise Refused("is too long")
    if SAVES_DEFAULT.match(text.strip()):
        raise Refused("must not start with /model or /effort")


def _add_dirs(add_dirs: Sequence[Path]) -> list[str]:
    """`--settings {"permissions": {"additionalDirectories": [...]}}`, not `--add-dir`: since
    Claude Code 2.1.330 an `--add-dir` folder that no trusted folder holds stops the start at
    an "Adding a new directory" dialog; the settings key asks nothing."""
    if not add_dirs:
        return []
    granted = {"permissions": {"additionalDirectories": [str(folder) for folder in add_dirs]}}
    return [SETTINGS_FLAG, json.dumps(granted, separators=(",", ":"))]


def claude_argv(*, mode: str, model: str, effort: str | None, agent_session_id: str,
                resume_from: str | None, fork: bool, add_dirs: tuple[Path, ...],
                allow_full: bool) -> list[str]:
    """`claude -p ...` for a new conversation (`--session-id <id>`), a resume (`--resume <from>`,
    which keeps that id; `--session-id` with it exits 1 unless forking) or a fork (`--resume
    <from> --fork-session --session-id <id>`, a copy under the new id that never writes the
    source's file). `allow_full` (the Mac does not forbid `full`) passes
    `--allow-dangerously-skip-permissions`, which only makes `full` available, so a live switch
    to it works; `--effort` only for a model that has effort levels."""
    options = ["--permission-mode", CLAUDE_MODE[mode]]
    if allow_full:
        options.append("--allow-dangerously-skip-permissions")
    options += ["--model", model]
    if effort is not None:
        options += ["--effort", effort]
    if fork:
        session = ["--resume", resume_from, "--fork-session", "--session-id", agent_session_id]
    elif resume_from is not None:
        session = ["--resume", resume_from]
    else:
        session = ["--session-id", agent_session_id]
    return [*HEADLESS, *_add_dirs(add_dirs), *options, *session]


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


def _session_id(args: dict, key: str, kind) -> str:
    """A conversation's id as `kind` names them: a UUID for an agent whose ids Mooring picks,
    else the agent's own id (`AGENT_SESSION_ID_RX`)."""
    if kind.capabilities["chosen_session_id"]:
        return _uuid(args, key)
    from wm_agent.adapters.registry import AGENT_SESSION_ID_RX
    value = args.get(key)
    if not isinstance(value, str) or not AGENT_SESSION_ID_RX.fullmatch(value):
        raise Refused(f"{key} is not a session id")
    return value


def _choice(args: dict, key: str, allowed: Sequence[str]) -> str:
    value = args.get(key)
    if not isinstance(value, str) or value not in allowed:
        raise Refused(f"bad_{key}")
    return value


def _text(args: dict, key: str) -> str | None:
    value = args.get(key)
    if value is not None and not isinstance(value, str):
        raise Refused(f"{key} is not text")
    try:
        check_text(value)
    except Refused as refused:
        raise Refused(f"{key} {refused.reason}") from None
    return value


def _stop_external(value: object) -> dict:
    """Continue in panel: the hand-started claude's pid and its start time, an aware ISO time."""
    if not isinstance(value, dict):
        raise Refused("stop_external is not an object")
    pid = value.get("agent_pid")
    if type(pid) is not int or pid < 1:
        raise Refused("stop_external agent_pid is not a valid int")
    try:
        start = datetime.fromisoformat(value.get("agent_pid_start"))
    except (TypeError, ValueError):
        raise Refused("stop_external agent_pid_start is not a time") from None
    if start.tzinfo is None:
        raise Refused("stop_external agent_pid_start is not a time")
    return {"agent_pid": pid, "agent_pid_start": start.astimezone(UTC)}


def validate_handoff(value: object) -> dict:
    """A `stop`'s `handoff` (Continue on the Mac), or `Refused`: the agent, the conversation's
    id, an absolute folder and an account number of that agent from 1, or None. The folder is never
    argv: `mooring continue` changes into it."""
    from wm_agent.adapters import registry  # the registry's adapters import this module
    if not isinstance(value, dict):
        raise Refused("handoff is not an object")
    try:
        kind = registry.kind(value.get("agent"))
        agent_session_id = _session_id(value, "agent_session_id", kind)
    except Refused as refused:
        raise Refused(f"handoff {refused.reason}") from None
    cwd = value.get("cwd")
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or "\x00" in cwd:
        raise Refused("handoff cwd is not an absolute path")
    account = value.get("account")
    if account is not None and (type(account) is not int or account < 1):
        raise Refused("handoff account is not a valid int")
    return {"agent": value["agent"], "agent_session_id": agent_session_id, "cwd": cwd,
            "account": account}


def _carry_from(args: dict, registry) -> dict:
    """A start's `carry_from`, the conversation of another agent it continues: that agent, the
    conversation's id as that agent names it, and its account number or None. Never with a
    resume or a fork of the start's own agent."""
    value = args["carry_from"]
    if args.get("resume_from") is not None or args.get("fork_from") is not None:
        raise Refused("carry_from goes without resume_from and fork_from")
    if not isinstance(value, dict):
        raise Refused("carry_from is not an object")
    try:
        source = registry.kind(value.get("agent"))
        conversation = _session_id(value, "conversation", source)
    except Refused as refused:
        raise Refused(f"carry_from {refused.reason}") from None
    if value["agent"] == args["agent"]:
        raise Refused("carry_from names the start's own agent")
    account = value.get("account")
    if account is not None and (type(account) is not int or account < 1):
        raise Refused("carry_from account is not a valid int")
    return {"agent": value["agent"], "conversation": conversation, "account": account}


def validate(args: dict, config: "AgentConfig", catalog: ModelCatalog, *,
             resume: bool = False) -> dict:
    """A `start` or `resume` command's args, normalized, or `Refused`; only a `resume` takes
    `stop_external`. A command without `agent`, or for an agent this Mac does not run
    (`adapters.registry`), is refused before anything else. `agent_session_id` is a UUID for an
    agent whose ids Mooring picks (`chosen_session_id`); for any other agent a start carries none,
    and a resume the id the agent named the session with, if it named one; `resume_from` and
    `fork_from` are ids as the agent names them, and `fork_at` only for an agent that forks at a
    message. The mode is one the agent keeps and the Mac does not forbid. The model is one the
    agent reported; the effort is one of the model's levels, or of `EFFORTS` for a model that
    reports none. `account` is an account number of that agent from 1, or None. A start of an
    agent turned off on this Mac (`disabled_agents`) is refused `agent_off`; a resume is not."""
    from wm_agent.adapters import registry  # the registry's adapters import this module
    from wm_agent.config import load_disabled_agents
    if "agent" not in args:
        raise Refused("missing_agent")
    kind = registry.kind(args["agent"])
    if not resume and args["agent"] in load_disabled_agents():
        # a start opens a new session row (new, fork, Continue); a resume of a row goes on
        raise Refused("agent_off")
    out = dict(args)
    out["session_id"] = _int(args, "session_id")
    out["generation"] = _int(args, "generation", minimum=0)
    out["cwd"] = resolve_cwd(args.get("cwd"), config.roots)
    if kind.capabilities["chosen_session_id"]:
        out["agent_session_id"] = _uuid(args, "agent_session_id")
    elif args.get("agent_session_id") is None:
        out["agent_session_id"] = None
    elif resume:
        # the id the agent reported for the session (`agent.identified`), which it resumes
        out["agent_session_id"] = _session_id(args, "agent_session_id", kind)
    else:
        raise Refused("agent_session_id is not taken")
    if args.get("resume_from") is not None:
        out["resume_from"] = _session_id(args, "resume_from", kind)
    if args.get("carry_from") is not None:
        out["carry_from"] = _carry_from(args, registry)
    if args.get("fork_from") is not None:
        if args.get("resume_from") is not None:
            raise Refused("fork_from cannot be combined with resume_from")
        out["fork_from"] = _session_id(args, "fork_from", kind)
    if args.get("fork_at") is not None:
        if not kind.capabilities["fork_at"]:
            raise Refused("fork_at is not taken")
        if args.get("fork_from") is None:
            raise Refused("fork_at needs fork_from")
        out["fork_at"] = _uuid(args, "fork_at")
    if "worktree" in args and type(args["worktree"]) is not bool:
        raise Refused("worktree is not true or false")
    if "switch_to" in args:
        raise Refused("unknown field 'switch_to'")
    out["account"] = None if args.get("account") is None \
        else _int(args, "account", minimum=1)
    if args.get("stop_external") is not None:
        if not resume:
            raise Refused("unknown field 'stop_external'")
        out["stop_external"] = _stop_external(args["stop_external"])
    for key in ("prompt", "message"):
        if key in args:
            out[key] = _text(args, key)
    models = catalog.models(args["agent"])
    if not models:
        raise Refused("models_unknown")
    model = args.get("model")
    if not isinstance(model, str) or model not in models:
        raise Refused("unknown_model")
    out["model"] = model
    out["effort"] = _choice(args, "effort", catalog.efforts(args["agent"], model) or EFFORTS)
    modes = [m for m in kind.modes if m not in config.forbidden_modes]
    out["permission_mode"] = _choice(args, "permission_mode", modes)
    return out
