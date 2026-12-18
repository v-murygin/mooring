"""The agents this Mac runs, one `AgentKind` each: its adapter, how a session of it is
launched, its capabilities, the Mooring modes it keeps, how the catalog asks it for its models,
and how the chat reads its history. The runtime, the commands, the catalog and the chat look an
agent up here and name none themselves.
"""
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import psutil

from wm_agent import acp_history, agents_probe, argv, codex_history, paths, procs, statefile
from wm_agent.acp_history import AcpReader
from wm_agent.adapters import Adapter, acp_profiles, codex_launch
from wm_agent.adapters.acp import AcpAdapter
from wm_agent.adapters.acp_profiles import Profile
from wm_agent.adapters.claude import CAPABILITIES as CLAUDE_CAPABILITIES
from wm_agent.adapters.claude import UNSET_ENV as CLAUDE_UNSET_ENV
from wm_agent.adapters.claude import ClaudeAdapter
from wm_agent.adapters.codex import CAPABILITIES as CODEX_CAPABILITIES
from wm_agent.adapters.codex import MODES as CODEX_MODES
from wm_agent.adapters.codex import CodexAdapter
from wm_agent.chat_claude import ClaudeReader
from wm_agent.chat_frames import History, ReaderDeps
from wm_agent.claude_paths import project_dir_for, transcript_for
from wm_agent.codex_history import CodexReader
from wm_agent.cswap import run_prefix
from wm_agent.install import launchd_path_env

if TYPE_CHECKING:
    from wm_agent.chat_frames import HistoryReader
    from wm_agent.config import AgentConfig

AGENT_RX = re.compile(r"[a-z][a-z0-9-]{0,31}")
# A session id an agent picks itself (core's rule): no leading dash, so a resume id never reads
# as a flag. The ids Mooring picks are UUIDs.
AGENT_SESSION_ID_RX = re.compile(r"[A-Za-z0-9_.:][A-Za-z0-9_.:-]{0,127}")


@dataclass(frozen=True)
class Launch:
    """What a session's pane runs: the argv, the environment the launch spec sets, and the
    names it removes from the agent's environment."""
    argv: list[str]
    env: dict[str, str]
    unset: tuple[str, ...]


@dataclass(frozen=True)
class Conversations:
    """Where an agent keeps its conversations on this Mac, for the checks a start or resume
    makes before it opens a pane."""
    # `(cwd, id)`: the conversation is kept for that folder (a start's source).
    exists: Callable[[Path, str], bool]
    # `(cwd, id)`: the conversation was written, for that folder or another (a resume's).
    written: Callable[[Path, str], bool]
    # `(id)`: a process of the agent outside Mooring runs it.
    running: Callable[[str], bool]


@dataclass(frozen=True)
class AgentKind:
    name: str
    # The adapter's static table, as `agent.identified` carries it.
    capabilities: Mapping[str, bool]
    # The Mooring modes a session of this agent may run in (`argv.PERMISSION_MODES`' names).
    modes: tuple[str, ...]
    # `(session_id, mode, *, effort, model, agent_session_id, models)`, one per session, and
    # for an agent that `opens` its conversation itself also `start`, `source` and `cwd`.
    adapter: Callable[..., Adapter]
    # `(spec, config)`: `spec` is the validated command's `session_id`, `permission_mode`,
    # `model`, `effort` (None for a model without levels), `agent_session_id`, `account`, and
    # what the start decided: `resume_from`, `fork`, `add_dirs`, `spool_dir` and `cswap` (the
    # cswap binary).
    launch: Callable[[dict, "AgentConfig"], Launch]
    # `(*, env, cwd, config, version)`, `version` what `version` just read: the catalog entry
    # `{agent, version, signed_in, models, default_model}`, or None.
    probe: Callable[..., dict | None]
    # `(env)`: the installed version, which tells the catalog when to probe again.
    version: Callable[[dict[str, str]], str | None]
    # `(deps)`: one chat attachment's history reader (`chat_frames.HistoryReader`).
    history: Callable[[ReaderDeps], "HistoryReader"]
    # The conversation files a start or resume looks up, or None for an agent that finds a
    # conversation by its id itself (Codex's threads): a resume of one goes ahead on the id.
    conversations: Conversations | None = None
    # Whether the adapter opens the conversation with its first requests (a new thread, a
    # resume or a fork of `source` in `cwd`) instead of the launch's argv: a fresh process's
    # adapter is then made with `start`, `source` and `cwd`.
    opens: bool = False
    # `(account, conversation, after, folder, *, config, env, cwd)`: the history of a
    # conversation no process runs, from the agent itself, or None for an agent whose reader
    # needs none; `folder` is the session's working folder, `cwd` the agent's state folder.
    read: Callable[..., History] | None = None


def _claude_launch(spec: dict, config: "AgentConfig") -> Launch:
    """`claude -p ...`, behind `cswap run` for a session on a chosen account. An API key in
    `claude -p` overrides the subscription and bills the API, so it goes unless the Mac's
    `claude_api_key` is on. The todo tools are off on the 5.x models unless
    `CLAUDE_CODE_ENABLE_TODO_TOOLS=1`; the panel's todo bar reads them."""
    command = argv.claude_argv(mode=spec["permission_mode"], model=spec["model"],
                               effort=spec["effort"], agent_session_id=spec["agent_session_id"],
                               resume_from=spec["resume_from"], fork=spec["fork"],
                               add_dirs=spec["add_dirs"],
                               allow_full="full" not in config.forbidden_modes)
    if spec["account"] is not None:
        command = [*run_prefix(spec["cswap"], spec["account"]), *command]
    env = {"WM_SESSION_ID": str(spec["session_id"]), "WM_SPOOL": str(spec["spool_dir"]),
           "PATH": launchd_path_env(), "CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"}
    return Launch(argv=command, env=env,
                  unset=() if config.claude_api_key else CLAUDE_UNSET_ENV)


def _claude_probe(*, env: dict[str, str], cwd: Path, config: "AgentConfig",
                  version: str | None) -> dict | None:
    return agents_probe.probe_claude(env=env, cwd=cwd, api_key=config.claude_api_key)


def _claude_exists(cwd: Path, agent_session_id: str) -> bool:
    return (project_dir_for(str(cwd)) / f"{agent_session_id}.jsonl").exists()


def _claude_written(cwd: Path, agent_session_id: str) -> bool:
    return transcript_for(str(cwd), agent_session_id).exists()


def _claude_running(agent_session_id: str) -> bool:
    """A live `claude` has the id in its argv."""
    for proc in psutil.process_iter():
        try:
            if procs.is_claude(proc) and agent_session_id in proc.cmdline():
                return True
        except (psutil.Error, OSError):
            continue
    return False


def _codex_launch(spec: dict, config: "AgentConfig") -> Launch:
    """`codex app-server` in the account's `CODEX_HOME` (the first for a session without one),
    without the API keys; `Refused("unknown_account")` for an account past `codex_homes`. A new
    thread, a resume and a fork are the adapter's first requests, so the argv is always the
    same."""
    return Launch(argv=list(codex_launch.APP_SERVER),
                  env=codex_launch.launch_env(spec, config, launchd_path_env()),
                  unset=codex_launch.UNSET_ENV)


def _codex_probe(*, env: dict[str, str], cwd: Path, config: "AgentConfig",
                 version: str | None) -> dict | None:
    return codex_launch.probe(env=env, cwd=cwd, config=config, version_of=lambda _: version)


def _codex_read(account: int | None, conversation: str, after: int, folder: str | None = None,
                *, config: "AgentConfig", env: Mapping[str, str], cwd: Path) -> History:
    """The thread through a one-shot app-server in the account's home (the first for none)."""
    try:
        home = codex_launch.home_for(config.codex_homes, account)
    except argv.Refused as refused:
        return History(reason=refused.reason)
    return codex_history.read(home, conversation, after=after, env=env, cwd=cwd)


def _acp_launch(profile: Profile, spec: dict, config: "AgentConfig") -> Launch:
    """`<program> acp` with the bridge marker, the session's id and spool, `PATH` and the
    profile's own variables, without `COMMON_STRIP` and the profile's `strip`. A new session, a
    resume and a fork are the adapter's first requests, so the argv is always the same. A
    profile with `mode_files` (OpenCode) starts with its mode's permission file, written owner-only
    and whole to `<state dir>/<agent>/permission-<mode>.json` and named in `mode_files_env`."""
    env = {"WM_BRIDGED": "1", "WM_SESSION_ID": str(spec["session_id"]),
           "WM_SPOOL": str(spec["spool_dir"]), "PATH": launchd_path_env(), **profile.set_env}
    if profile.mode_files_env is not None:
        mode = spec["permission_mode"] or "ask"
        path = paths.state_dir() / profile.agent / f"permission-{mode}.json"
        statefile.write_text(path, profile.mode_files[mode], dir_mode=0o700)
        env[profile.mode_files_env] = str(path)
    return Launch(argv=[profile.program, *profile.args], env=env,
                  unset=acp_profiles.unset_env(profile))


def _acp_probe(profile: Profile, *, env: dict[str, str], cwd: Path, config: "AgentConfig",
               version: str | None) -> dict | None:
    """The probe runs in a folder of its own under `cwd`, the agent's state folder."""
    return agents_probe.probe_acp(profile, env=env, state_dir=cwd,
                                  version_of=lambda _: version)


def _acp_read(profile: Profile, account: int | None, conversation: str, after: int,
              folder: str | None = None, *, config: "AgentConfig", env: Mapping[str, str],
              cwd: Path) -> History:
    """The conversation through a one-shot `session/load` in the session's folder. An ACP
    agent has no accounts."""
    if folder is None:
        return History(reason="no folder")
    return acp_history.read(profile, conversation, folder, after=after, env=env, cwd=cwd)


def _acp_kind(profile: Profile) -> AgentKind:
    """An ACP agent's kind from its profile. Its static capabilities are those of an agent not
    yet probed; the heartbeat carries what the probe saw."""
    return AgentKind(name=profile.agent,
                     capabilities=acp_profiles.capabilities(profile, None),
                     modes=acp_profiles.offered_modes(profile),
                     adapter=partial(AcpAdapter, profile=profile),
                     launch=partial(_acp_launch, profile), probe=partial(_acp_probe, profile),
                     version=partial(agents_probe.acp_version, profile), history=AcpReader,
                     opens=True, read=partial(_acp_read, profile))


AGENTS: dict[str, AgentKind] = {
    "claude": AgentKind(name="claude", capabilities=CLAUDE_CAPABILITIES,
                        modes=argv.PERMISSION_MODES, adapter=ClaudeAdapter,
                        launch=_claude_launch, probe=_claude_probe,
                        version=agents_probe.claude_version, history=ClaudeReader,
                        conversations=Conversations(exists=_claude_exists,
                                                    written=_claude_written,
                                                    running=_claude_running)),
    "codex": AgentKind(name="codex", capabilities=CODEX_CAPABILITIES, modes=CODEX_MODES,
                       adapter=CodexAdapter, launch=_codex_launch, probe=_codex_probe,
                       version=codex_launch.version, history=CodexReader, opens=True,
                       read=_codex_read),
    **{name: _acp_kind(profile) for name, profile in acp_profiles.PROFILES.items()},
}

# The agents the owner added in `config.toml` (`custom_agents`), once installed.
CUSTOM: set[str] = set()


def install_custom(agents) -> None:
    """Add each custom ACP agent of the config to the profiles and to `AGENTS`, at agent start,
    so every reader that looks an agent up finds it."""
    for agent in agents:
        profile = acp_profiles.custom_profile(agent)
        acp_profiles.PROFILES[agent.name] = profile
        AGENTS[agent.name] = _acp_kind(profile)
        CUSTOM.add(agent.name)


def label(name: str) -> str:
    """How an agent is called to its user: Claude, Codex, a profile's label, else its name."""
    profile = acp_profiles.PROFILES.get(name)
    return profile.label if profile else {"claude": "Claude", "codex": "Codex"}.get(name, name)


def is_custom(name: str) -> bool:
    return name in CUSTOM


# The agent of a session Mooring watches through hooks (`external`): only Claude's are.
HOOKED_AGENT = "claude"


def catalog_entry(kind: AgentKind, *, env: dict[str, str], cwd: Path,
                  config: "AgentConfig", version: str | None) -> dict | None:
    """The agent's probe answer with its modes and capabilities, as the heartbeat's `agents`
    carries them, or None when the probe failed. A probe that reports modes and capabilities
    (an ACP agent's, from what the agent offered) keeps its own."""
    entry = kind.probe(env=env, cwd=cwd, config=config, version=version)
    if entry is None:
        return None
    return {"modes": list(kind.modes), "capabilities": dict(kind.capabilities), **entry}


def read_history(agent: str, account: int | None, conversation: str, after: int,
                 folder: str | None = None, *, config: "AgentConfig", env: Mapping[str, str],
                 cwd: Path) -> History:
    """The history of a conversation no process runs, from its agent (`AgentKind.read`)."""
    found = AGENTS.get(agent)
    if found is None or found.read is None:
        return History(reason="unknown_agent")
    return found.read(account, conversation, after, folder, config=config, env=env, cwd=cwd)


def kind(name: object) -> AgentKind:
    """The agent named `name`, or `argv.Refused("unknown_agent")`."""
    found = AGENTS.get(name) if isinstance(name, str) else None
    if found is None:
        raise argv.Refused("unknown_agent")
    return found
