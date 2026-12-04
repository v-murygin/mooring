"""The agent's credentials and its operator-editable configuration."""
import json
import logging
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from wm_agent.paths import config_dir, config_path, credentials_path

log = logging.getLogger("wm.config")

DEFAULT_MODELS = ("opus", "fable", "sonnet", "haiku")
# Each `[keep_awake]` key and the values it takes.
KEEP_AWAKE_CHOICES = {"when": ("off", "sessions", "always"), "power": ("ac", "any"),
                      "display": ("allow", "on"), "lid": ("off", "sessions", "always"),
                      "battery_floor": ("10", "20", "30", "40", "50")}
ROOTS_PROTECTED_NOTE = (
    "Folders inside Desktop, Documents, Downloads, iCloud Drive or external disks are protected "
    "by macOS. The agent may be refused there, or macOS asks once whether {who} may access the "
    "folder; prefer folders outside them, such as ~/Development.")


def roots_protected_note(program: str | None) -> str:
    """The note for the identity macOS asks about: Tether when the jobs start through its
    launcher, else Python."""
    return ROOTS_PROTECTED_NOTE.format(who="Tether" if program == "launcher" else "Python")


@dataclass(frozen=True)
class Credentials:
    server: str
    machine_id: int
    token: str


@dataclass(frozen=True)
class KeepAwakeConfig:
    when: str = "sessions"
    power: str = "ac"
    display: str = "allow"
    # Remote access: when the Mac stays awake with its lid closed (`lidguard`), and the battery
    # percent under which it may sleep again.
    lid: str = "off"
    battery_floor: str = "20"


@dataclass(frozen=True)
class AgentConfig:
    roots: tuple[Path, ...]
    models: tuple[str, ...]
    forbidden_modes: tuple[str, ...]
    keep_awake: KeepAwakeConfig = KeepAwakeConfig()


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


def choices_text(choices: tuple[str, ...]) -> str:
    """`off, sessions or always`."""
    return ", ".join(choices[:-1]) + " or " + choices[-1]


def keep_awake_from(data: dict) -> KeepAwakeConfig:
    """The `[keep_awake]` table; a bad value is logged and its key keeps the default, so a
    hand edit never stops the agent."""
    table = data.get("keep_awake", {})
    if not isinstance(table, dict):
        log.warning("config.toml: keep_awake is not a table; keep awake uses its defaults")
        return KeepAwakeConfig()
    values = {}
    for key, choices in KEEP_AWAKE_CHOICES.items():
        if key not in table:
            continue
        if isinstance(table[key], str) and table[key] in choices:
            values[key] = table[key]
        else:
            log.warning("config.toml: keep_awake.%s must be %s; using %s", key,
                        choices_text(choices), getattr(KeepAwakeConfig(), key))
    return KeepAwakeConfig(**values)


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
        keep_awake=keep_awake_from(data),
    )


def load_keep_awake() -> KeepAwakeConfig:
    """The `[keep_awake]` table as the file holds it now; a file that does not read or parse
    gives the defaults."""
    try:
        data = tomllib.loads(config_path().read_text())
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as error:
        log.warning("config.toml does not read (%s); keep awake uses its defaults",
                    type(error).__name__)
        return KeepAwakeConfig()
    return keep_awake_from(data)


def is_protected(path: Path) -> bool:
    """A folder macOS guards with a privacy prompt: inside Desktop, Documents, Downloads,
    iCloud Drive or an external disk."""
    home = Path.home()
    guarded = (home / "Desktop", home / "Documents", home / "Downloads",
               home / "Library" / "Mobile Documents", Path("/Volumes"))
    return any(path == folder or folder in path.parents for folder in guarded)


def _toml_value(value) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if not isinstance(value, str):
        raise TypeError(f"no TOML form for {type(value).__name__}")
    # A JSON string is a TOML basic string, except that TOML also escapes DEL.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def dump_toml(data: dict) -> str:
    """Strings and lists of strings at the top, then one table per dict, in the dict's order."""
    lines = [f"{key} = {_toml_value(value)}" for key, value in data.items()
             if not isinstance(value, dict)]
    for name, table in data.items():
        if isinstance(table, dict):
            lines += [*([""] if lines else []), f"[{name}]",
                      *(f"{key} = {_toml_value(value)}" for key, value in table.items())]
    return "".join(line + "\n" for line in lines)
