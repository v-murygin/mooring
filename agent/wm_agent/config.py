"""The agent's credentials and its operator-editable configuration."""
import json
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from wm_agent.paths import config_dir, config_path, credentials_path

DEFAULT_MODELS = ("opus", "fable", "sonnet", "haiku")


@dataclass(frozen=True)
class Credentials:
    server: str
    machine_id: int
    token: str


@dataclass(frozen=True)
class AgentConfig:
    roots: tuple[Path, ...]
    models: tuple[str, ...]
    forbidden_modes: tuple[str, ...]


def load_credentials() -> Credentials | None:
    """The stored credentials, or None when the file is missing or malformed."""
    try:
        data = json.loads(credentials_path().read_text())
        server, machine_id, token = data["server"], data["machine_id"], data["token"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if (not isinstance(server, str) or not isinstance(token, str)
            or not isinstance(machine_id, int) or isinstance(machine_id, bool)):
        return None
    return Credentials(server, machine_id, token)


def save_credentials(creds: Credentials) -> None:
    """Directory 0700, file 0600, written to a temp file and moved into place."""
    directory = config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    target = credentials_path()
    temp = target.with_name(target.name + ".tmp")
    payload = json.dumps({"server": creds.server, "machine_id": creds.machine_id,
                          "token": creds.token})
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        # A temp left over by a killed save keeps its own mode through O_CREAT.
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(payload)
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _strings(data: dict, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    if key not in data:
        return default
    value = data[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{key} must be a list of strings")
    return tuple(value)


def load_config() -> AgentConfig:
    """`config.toml` with defaults for anything missing; a wrong type names its key."""
    try:
        data = tomllib.loads(config_path().read_text())
    except FileNotFoundError:
        data = {}
    roots = _strings(data, "roots", ())
    return AgentConfig(
        roots=tuple(Path(root).expanduser() for root in roots) or (Path("~").expanduser(),),
        models=_strings(data, "models", DEFAULT_MODELS),
        forbidden_modes=_strings(data, "forbidden_modes", ()),
    )
