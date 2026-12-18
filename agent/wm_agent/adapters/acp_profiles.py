"""What differs between the ACP agents Mooring runs: one frozen `Profile` per agent, data only.

The Agent Client Protocol is JSON-RPC 2.0 over stdio, the same for every agent; a profile names
the program and its arguments, the environment to set and to strip, which Mooring mode sets which
config option value, the permission file a mode starts the agent with, whether the agent asks
before a shell command, and the terminal command that reopens one of its sessions by id.
Anything that needs code is the adapter's or the launch's, for every profile alike.

Adapted from herder-sh/herder@9602a7f7c618346313aa25dc5b119a5b098bd442
crates/herder-adapters/src/acp/profile.rs (Apache-2.0).

| Agent    | Command        | Modes (config option: Mooring mode = value)                    | Asks before a command | Reopens in a terminal |
| -------- | -------------- | ------------------------------------------------------------- | --------------------- | --------------------- |
| Hermes   | `hermes acp`   | `edit_approval_policy`: ask = ask, auto_edit = workspace_session, full = session | no | `hermes --resume <id>` |
| agy      | `agy acp`      | `mode`: ask = default, auto_edit = accept-edits, plan = plan, auto = auto | yes (ask) | `agy --conversation <id>` |
| OpenCode | `opencode acp` | `mode`: plan = plan, the others build; the permissions from `OPENCODE_CONFIG` | yes (ask, auto_edit) | `opencode --session <id>` |

agy 1.5.25 asks in its `default` mode before a file edit and before a shell command (`allow` /
`deny`), so its modes are its own `mode` option. Its `auto` approves edits and safe commands
and still asks before irreversible actions, Mooring's `auto`; agy has no mode that never asks,
so it offers no `full`. OpenCode 2.4.5 never asks with its default
permissions: edits and shell commands run unasked whatever its `mode` (`build`, `plan`) is. It
asks only when its config sets `permission.edit` or `permission.bash` to `ask`, and it reads
that config once, at start. So the launch writes the mode's permission block to a file of its
own (`mode_files`) and names it in `OPENCODE_CONFIG` (`mode_files_env`), and a running OpenCode
session keeps its mode: a live change is refused `start_only`.

A profile claims `gates_commands` only from a recorded turn in which its agent asks before a
shell command (agy's and OpenCode's `turn-shell` recordings do). `resume_argv` is the command
each CLI's own help names for reopening a session by id (Hermes 0.23.4, agy 1.5.25, OpenCode
2.4.5). Each agent keeps its own provider login in its own config, so no profile sets a login,
and every launch strips the API keys of the providers Mooring's other agents use.
"""
import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from wm_agent import cli
from wm_agent.argv import Refused

if TYPE_CHECKING:
    from wm_agent.config import CustomAgent

COMMON_STRIP = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_HOME")
# The one placeholder of `resume_argv`: an entry that is exactly this becomes the session's id.
ID_PLACEHOLDER = "{id}"
# ACP's error code for a request that needs the agent signed in first.
AUTH_REQUIRED = -32000


@dataclass(frozen=True)
class Profile:
    agent: str
    label: str
    program: str
    args: tuple[str, ...]
    version_args: tuple[str, ...]
    # The first version that speaks ACP as Mooring does; an older one is offered no models.
    min_version: str | None
    # A Mooring mode to the `(configId, value)` that sets it; a mode not named is not offered.
    modes: Mapping[str, tuple[str, str]]
    modes_by: Literal["config", "set_mode"]
    gates_commands: bool
    slash_commands: bool
    # Variables removed from the agent's environment on top of `COMMON_STRIP`.
    strip: tuple[str, ...]
    set_env: Mapping[str, str]
    # The terminal command that reopens a session, with `ID_PLACEHOLDER` for its id.
    resume_argv: tuple[str, ...] | None
    # The arguments after `program` that sign the agent in to its provider, in a terminal.
    signin_args: tuple[str, ...] = ()
    # An agent that reads its permissions from a config file at start: the variable that names
    # the file, and each Mooring mode's file content (JSON). Its mode is fixed for the session.
    mode_files_env: str | None = None
    mode_files: Mapping[str, str] = MappingProxyType({})


def _profile(agent: str, label: str, *, min_version: str | None,
             modes: dict[str, tuple[str, str]], slash_commands: bool, signin_args: tuple[str, ...],
             resume_argv: tuple[str, ...], gates_commands: bool = False,
             mode_files_env: str | None = None,
             mode_files: dict[str, str] | None = None) -> Profile:
    return Profile(agent=agent, label=label, program=agent, args=("acp",),
                   version_args=("--version",), min_version=min_version,
                   modes=MappingProxyType(modes), modes_by="config",
                   gates_commands=gates_commands, slash_commands=slash_commands, strip=(),
                   set_env=MappingProxyType({}), resume_argv=resume_argv, signin_args=signin_args,
                   mode_files_env=mode_files_env, mode_files=MappingProxyType(mode_files or {}))


def _opencode_permissions(edit: str, bash: str) -> str:
    return json.dumps({"permission": {"edit": edit, "bash": bash}})


PROFILES: dict[str, Profile] = {
    "hermes": _profile("hermes", "Hermes", min_version="0.23.4", slash_commands=True,
                       signin_args=("model",),
                       resume_argv=("hermes", "--resume", ID_PLACEHOLDER),
                       modes={"ask": ("edit_approval_policy", "ask"),
                              "auto_edit": ("edit_approval_policy", "workspace_session"),
                              "full": ("edit_approval_policy", "session")}),
    "agy": _profile("agy", "agy", min_version="1.5.0", slash_commands=False,
                    signin_args=("acp", "--login"),
                    resume_argv=("agy", "--conversation", ID_PLACEHOLDER),
                    gates_commands=True,
                    modes={"ask": ("mode", "default"), "auto_edit": ("mode", "accept-edits"),
                           "plan": ("mode", "plan"), "auto": ("mode", "auto")}),
    "opencode": _profile("opencode", "OpenCode", min_version=None, slash_commands=True,
                         signin_args=("auth", "login"),
                         resume_argv=("opencode", "--session", ID_PLACEHOLDER),
                         gates_commands=True,
                         modes={"ask": ("mode", "build"), "auto_edit": ("mode", "build"),
                                "plan": ("mode", "plan"), "full": ("mode", "build")},
                         mode_files_env="OPENCODE_CONFIG",
                         mode_files={"ask": _opencode_permissions("ask", "ask"),
                                     "auto_edit": _opencode_permissions("allow", "ask"),
                                     "plan": _opencode_permissions("ask", "ask"),
                                     "full": _opencode_permissions("allow", "allow")}),
}


# The ACP agents Mooring ships, before any custom agent is added (`registry.install_custom`).
BUILT_IN = tuple(PROFILES)


def custom_profile(agent: "CustomAgent") -> Profile:
    """The profile of an ACP agent the owner added: its own command, arguments and variables;
    no Mooring mode mapped (so it offers `ask` alone and stays in its own default mode), never
    claimed to ask before a shell command, no terminal resume and no sign-in command."""
    return Profile(agent=agent.name, label=agent.label, program=agent.command,
                   args=agent.args, version_args=("--version",), min_version=None,
                   modes=MappingProxyType({}), modes_by="config", gates_commands=False,
                   slash_commands=True, strip=(), set_env=MappingProxyType(dict(agent.env)),
                   resume_argv=None)


def offered_modes(profile: Profile) -> tuple[str, ...]:
    """The Mooring modes a session of the agent may run in: the mapped ones, else `ask` alone,
    which leaves the agent in its own default."""
    return tuple(profile.modes) or ("ask",)


def unset_env(profile: Profile) -> tuple[str, ...]:
    return COMMON_STRIP + profile.strip


def initialize_params() -> dict:
    """`initialize`'s params: ACP version 1, Mooring's client info, and no client file system
    and no terminal, so the agent uses its own tools."""
    return {"protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "mooring", "version": cli.agent_version()}}


def config_option(seen: Mapping | None, category: str) -> dict | None:
    """The first config option of `category` (`mode`, `model`, `thought_level`) in `seen`."""
    options = (seen or {}).get("configOptions")
    for option in options if isinstance(options, list) else []:
        if isinstance(option, dict) and option.get("category") == category:
            return option
    return None


def capabilities(profile: Profile, init: Mapping | None) -> dict[str, bool]:
    """The capability table of a session of the agent. `init` is the `initialize` answer with
    the `configOptions` and `modes` of a `session/new` answer, as the probe saw them; None
    before any probe, which offers nothing live and no resume or fork."""
    agent = (init or {}).get("agentCapabilities")
    agent = agent if isinstance(agent, dict) else {}
    session = agent.get("sessionCapabilities")
    session = session if isinstance(session, dict) else {}
    if profile.modes_by == "set_mode":
        modes_seen = isinstance((init or {}).get("modes"), dict)
    else:
        modes_seen = config_option(init, "mode") is not None
    return {
        "live_mode": bool(profile.modes) and modes_seen and not profile.mode_files,
        "live_model": config_option(init, "model") is not None,
        "live_effort": config_option(init, "thought_level") is not None,
        "questions": False,
        "plan_mode": "plan" in profile.modes,
        "resume": agent.get("loadSession") is True or session.get("resume") is not None,
        "fork": session.get("fork") is not None,
        "fork_at": False,
        "chosen_session_id": False,
        "gates_commands": profile.gates_commands,
        "usage_windows": False,
        "slash_commands": profile.slash_commands,
        "continue_on_mac": profile.resume_argv is not None,
    }


def resume_command(profile: Profile, agent_session_id: object) -> list[str] | None:
    """The terminal command that reopens the session, None for a profile without one;
    `Refused` for an id that is not an agent's session id."""
    from wm_agent.adapters.registry import AGENT_SESSION_ID_RX
    if profile.resume_argv is None:
        return None
    if not isinstance(agent_session_id, str) or not AGENT_SESSION_ID_RX.fullmatch(
            agent_session_id):
        raise Refused("agent_session_id is not a session id")
    return [agent_session_id if part == ID_PLACEHOLDER else part for part in profile.resume_argv]
