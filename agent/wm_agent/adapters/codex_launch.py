"""How a Codex session is launched and how the catalog asks Codex for its models.

A Codex account is a `CODEX_HOME` folder (`AgentConfig.codex_homes`): account `n` is the `n`-th
folder, and a session without an account runs in the first. Every Codex process Mooring starts,
a session's `codex app-server` and each one-shot, runs without `OPENAI_API_KEY`, `CODEX_API_KEY`
and `ANTHROPIC_API_KEY`, so a signed-out home never bills an API key. Mooring never reads a
Codex auth file: it asks the app-server.
"""
import re
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from wm_agent import cli, oneshot
from wm_agent.adapters.jsonrpc import JsonRpcError
from wm_agent.argv import Refused
from wm_agent.bridge import SESSION_SCOPED
from wm_agent.hook import BRIDGED_ENV

if TYPE_CHECKING:
    from wm_agent.config import AgentConfig

AGENT = "codex"
APP_SERVER = ["codex", "app-server"]
UNSET_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY")
HOME_ENV = "CODEX_HOME"
PROBE_TIMEOUT_SECONDS = 20.0
# `model/list` pages; the schema allows more than any catalog holds.
MODELS_LIMIT = 200
VERSION_TIMEOUT_SECONDS = 10
_VERSION = re.compile(r"\d+\.\d+\.\d+")


def handshake(*, experimental: bool = False) -> list[tuple[str, dict | None]]:
    """`initialize` with Mooring's client info, then the `initialized` notification. With
    `experimental`, `initialize` asks for the experimental API, as the adapter does, so a
    thread read shows the items a session's adapter sees (a `plan` item is experimental)."""
    params: dict = {"clientInfo": {"name": "mooring", "version": cli.agent_version()}}
    if experimental:
        params["capabilities"] = {"experimentalApi": True}
    return [("initialize", params), ("initialized", None)]


def home_for(homes: tuple[Path, ...], account: int | None) -> Path:
    """The `CODEX_HOME` of `account` (from 1), the first for None; `Refused("unknown_account")`
    for a number past the list."""
    if account is None:
        return homes[0]
    if type(account) is not int or not 1 <= account <= len(homes):
        raise Refused("unknown_account")
    return homes[account - 1]


def child_env(env: Mapping[str, str], home: Path) -> dict[str, str]:
    """A one-shot's whole environment: `env` without one session's identity and the API keys,
    with `CODEX_HOME` and `WM_BRIDGED`."""
    out = {key: value for key, value in env.items()
           if key not in SESSION_SCOPED and key not in UNSET_ENV}
    out[HOME_ENV] = str(home)
    out[BRIDGED_ENV] = "1"
    return out


def launch_env(spec: dict, config: "AgentConfig", path: str) -> dict[str, str]:
    """What a session's pane sets: its home, the bridge marker, its id, its spool and `PATH`."""
    return {HOME_ENV: str(home_for(config.codex_homes, spec["account"])), BRIDGED_ENV: "1",
            "WM_SESSION_ID": str(spec["session_id"]), "WM_SPOOL": str(spec["spool_dir"]),
            "PATH": path}


def version(env: Mapping[str, str], run: Callable = subprocess.run) -> str | None:
    """`codex --version` as `0.151.0`, or None."""
    clean = {key: value for key, value in env.items() if key not in UNSET_ENV}
    try:
        done = run(["codex", "--version"], env=clean, capture_output=True, text=True,
                   timeout=VERSION_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION.search(done.stdout or "") if done.returncode == 0 else None
    return match.group(0) if match else None


def _models(answer: dict) -> tuple[list[dict], str | None]:
    models, default = [], None
    for item in answer.get("data") or []:
        if not isinstance(item, dict) or item.get("hidden") is True:
            continue
        value = item.get("model") if isinstance(item.get("model"), str) else item.get("id")
        if not isinstance(value, str) or not value:
            continue
        label = item.get("displayName")
        efforts = [level["reasoningEffort"] for level in item.get("supportedReasoningEfforts") or []
                   if isinstance(level, dict) and isinstance(level.get("reasoningEffort"), str)]
        models.append({"value": value, "label": label if isinstance(label, str) else value,
                       "efforts": efforts})
        if item.get("isDefault") is True and default is None:
            default = value
    if default is None and models:
        default = models[0]["value"]
    return models, default


def probe(*, env: Mapping[str, str], cwd: Path, config: "AgentConfig",
          run: Callable = oneshot.run, version_of: Callable | None = None) -> dict | None:
    """`{agent, version, signed_in, models, default_model}` from `model/list` and
    `account/read` in the first home, or None when Codex lists no models."""
    answers = run(APP_SERVER, env=child_env(env, config.codex_homes[0]), cwd=cwd,
                  handshake=handshake(),
                  requests=[("model/list", {"limit": MODELS_LIMIT}),
                            ("account/read", {"refreshToken": False})],
                  timeout=PROBE_TIMEOUT_SECONDS)
    listed, account = answers
    if isinstance(listed, JsonRpcError) or not isinstance(listed, dict):
        return None
    models, default = _models(listed)
    if not models:
        return None
    signed_in = isinstance(account, dict) and isinstance(account.get("account"), dict)
    return {"agent": AGENT, "version": (version_of or version)(env), "signed_in": signed_in,
            "models": models, "default_model": default}
