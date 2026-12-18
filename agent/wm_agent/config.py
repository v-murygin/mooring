"""The agent's credentials and its operator-editable configuration."""
import json
import logging
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from wm_agent.argv import PERMISSION_MODES
from wm_agent.paths import config_dir, config_path, credentials_path

log = logging.getLogger("wm.config")

# Every top-level key config.toml may hold, in the order `mooring config` writes them.
MANAGED_KEYS = ("roots", "forbidden_modes", "machine_shell", "claude_api_key", "codex_homes",
                "disabled_agents", "custom_agents", "keep_awake")
# An agent's id, as the registry and core take it.
AGENT_ID_RX = re.compile(r"[a-z][a-z0-9-]{0,31}")
ENV_NAME_RX = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# The agent that cannot be turned off.
ALWAYS_ON = "claude"
CUSTOM_KEYS = ("name", "label", "command", "args", "env")
LABEL_MAX = 40
# Each `[keep_awake]` key and the values it takes.
KEEP_AWAKE_CHOICES = {"when": ("off", "sessions", "always"), "power": ("ac", "any"),
                      "display": ("allow", "on"), "lid": ("off", "sessions", "always"),
                      "battery_floor": ("10", "20", "30", "40", "50")}
ROOTS_PROTECTED_NOTE = (
    "Folders inside Desktop, Documents, Downloads, iCloud Drive or external disks are protected "
    "by macOS. The agent may be refused there, or macOS asks once whether {who} may access the "
    "folder; prefer folders outside them, such as ~/Development.")


def roots_protected_note(program: str | None) -> str:
    """The note for the identity macOS asks about: Mooring when the jobs start through its
    launcher, else Python."""
    return ROOTS_PROTECTED_NOTE.format(who="Mooring" if program == "launcher" else "Python")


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
class CustomAgent:
    """An ACP agent the owner added on this Mac: its id, the label shown for it, and how it
    starts. `env` may hold keys, so it never leaves the Mac."""
    name: str
    label: str
    command: str
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class AgentConfig:
    roots: tuple[Path, ...]
    forbidden_modes: tuple[str, ...]
    keep_awake: KeepAwakeConfig = KeepAwakeConfig()
    # Whether the panel may open this Mac's machine shell (`wm_agent.shell`).
    machine_shell: bool = True
    # Whether a Claude child keeps `ANTHROPIC_API_KEY` from the agent's environment and bills
    # the API; the key itself is never in the config.
    claude_api_key: bool = False
    # The Codex accounts, one `CODEX_HOME` folder each, absolute; account `n` is the `n`-th, and
    # the first is the one a session without an account runs on.
    codex_homes: tuple[Path, ...] = field(default_factory=lambda: default_codex_homes())
    # The agents turned off on this Mac: no new session of them starts (`claude` never).
    disabled_agents: tuple[str, ...] = ()
    custom_agents: tuple[CustomAgent, ...] = ()
    # A `custom_agents` entry that does not read, as (its name or `#<n>`, the reason): skipped,
    # so a hand edit never stops the agent.
    skipped_agents: tuple[tuple[str, str], ...] = ()


def default_codex_homes() -> tuple[Path, ...]:
    return (Path("~/.codex").expanduser(),)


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


def _bool(data: dict, key: str, default: bool) -> bool:
    if key not in data:
        return default
    value = data[key]
    if value is True or value is False:
        return value
    raise ValueError(f"{key} must be true or false")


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


def _modes(data: dict) -> tuple[str, ...]:
    """`forbidden_modes`, every one of them a Mooring mode name."""
    modes = _strings(data, "forbidden_modes", ())
    for mode in modes:
        if mode not in PERMISSION_MODES:
            raise ValueError(f"forbidden_modes: unknown mode {mode!r}; "
                             f"known: {', '.join(PERMISSION_MODES)}")
    return modes


def _codex_homes(data: dict) -> tuple[Path, ...]:
    """`codex_homes`, each an absolute folder once `~` is expanded; at least one."""
    if "codex_homes" not in data:
        return default_codex_homes()
    homes = tuple(Path(text).expanduser() for text in _strings(data, "codex_homes", ()))
    if not homes:
        raise ValueError("codex_homes must list at least one folder")
    for home in homes:
        if not home.is_absolute():
            raise ValueError(f"codex_homes: {home} is not an absolute path")
        if homes.count(home) > 1:
            raise ValueError(f"codex_homes: {home} is listed twice")
    return homes


def built_in_agents() -> tuple[str, ...]:
    """The agents Mooring ships: Claude, Codex and the ACP profiles."""
    from wm_agent.adapters.acp_profiles import BUILT_IN
    return ("claude", "codex", *BUILT_IN)


def disabled_from(data: dict) -> tuple[str, ...]:
    """`disabled_agents`: agent ids; `claude` and a malformed id are dropped with a warning."""
    try:
        names = _strings(data, "disabled_agents", ())
    except ValueError:
        log.warning("config.toml: disabled_agents must be a list of strings; none is off")
        return ()
    kept = []
    for name in names:
        if name == ALWAYS_ON or not AGENT_ID_RX.fullmatch(name):
            log.warning("config.toml: disabled_agents: %r cannot be turned off", name)
        elif name not in kept:
            kept.append(name)
    return tuple(kept)


def custom_agent_from(item, taken: set[str]) -> CustomAgent:
    """One `custom_agents` entry, or ValueError saying what is wrong with it. `taken` holds the
    names already used (the built-in agents and the entries before it)."""
    if not isinstance(item, dict):
        raise ValueError("must be a table")  # noqa: TRY004 - every refusal is a ValueError
    for key in item:
        if key not in CUSTOM_KEYS:
            raise ValueError(f"unknown key {key}")
    name = item.get("name")
    if not isinstance(name, str) or not AGENT_ID_RX.fullmatch(name):
        raise ValueError("name must be lowercase letters, digits and dashes, starting with a "
                         "letter, at most 32 characters")
    if name in taken:
        raise ValueError(f"the name {name} is taken")
    label = item.get("label", name)
    if not isinstance(label, str) or not label.strip() or len(label) > LABEL_MAX:
        raise ValueError(f"label must be text of at most {LABEL_MAX} characters")
    command = item.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command is required")
    args = item.get("args", [])
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        raise ValueError("args must be a list of strings")
    env = item.get("env", {})
    if not isinstance(env, dict):
        raise ValueError("env must be a table of strings")  # noqa: TRY004 - as above
    for key, value in env.items():
        if not ENV_NAME_RX.fullmatch(key) or not isinstance(value, str):
            raise ValueError(f"env {key} must be a variable name with a string value")
    return CustomAgent(name=name, label=" ".join(label.split()), command=command.strip(),
                       args=tuple(args), env=tuple(env.items()))


def custom_agents_from(data: dict) -> tuple[tuple[CustomAgent, ...], tuple[tuple[str, str], ...]]:
    """`custom_agents`, and the entries skipped with their reason."""
    items = data.get("custom_agents", [])
    if not isinstance(items, list):
        log.warning("config.toml: custom_agents must be a list of tables; none is added")
        return (), (("custom_agents", "must be a list of tables"),)
    taken = set(built_in_agents())
    agents, skipped = [], []
    for n, item in enumerate(items, 1):
        try:
            agent = custom_agent_from(item, taken)
        except ValueError as error:
            name = item.get("name") if isinstance(item, dict) else None
            label = name if isinstance(name, str) and name else f"#{n}"
            log.warning("config.toml: custom agent %s skipped: %s", label, error)
            skipped.append((label, str(error)))
            continue
        taken.add(agent.name)
        agents.append(agent)
    return tuple(agents), tuple(skipped)


def load_disabled_agents() -> tuple[str, ...]:
    """`disabled_agents` as the file holds it now, so a switch applies without a restart; a
    file that does not read turns nothing off."""
    try:
        data = tomllib.loads(config_path().read_text())
    except FileNotFoundError:
        return ()
    except (OSError, ValueError) as error:
        log.warning("config.toml does not read (%s); no agent is off", type(error).__name__)
        return ()
    return disabled_from(data)


def load_config() -> AgentConfig:
    """`config.toml` with defaults for anything missing; an unknown key, a wrong type or an
    unknown mode names its key."""
    try:
        data = tomllib.loads(config_path().read_text())
    except FileNotFoundError:
        data = {}
    for key in data:
        if key not in MANAGED_KEYS:
            raise ValueError(f"config.toml: unknown key {key}; known: {', '.join(MANAGED_KEYS)}")
    roots = _strings(data, "roots", ())
    custom, skipped = custom_agents_from(data)
    return AgentConfig(
        roots=tuple(Path(root).expanduser() for root in roots) or (Path("~").expanduser(),),
        forbidden_modes=_modes(data),
        keep_awake=keep_awake_from(data),
        machine_shell=_bool(data, "machine_shell", True),
        claude_api_key=_bool(data, "claude_api_key", False),
        codex_homes=_codex_homes(data),
        disabled_agents=disabled_from(data),
        custom_agents=custom,
        skipped_agents=skipped,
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
    if isinstance(value, dict):
        # an inline table: a custom agent, its env
        return "{" + ", ".join(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if not isinstance(value, str):
        raise TypeError(f"no TOML form for {type(value).__name__}")
    # A JSON string is a TOML basic string, except that TOML also escapes DEL.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else _toml_value(key)


def dump_toml(data: dict) -> str:
    """Strings, booleans and lists of strings at the top, then one table per dict, in the
    dict's order."""
    lines = [f"{key} = {_toml_value(value)}" for key, value in data.items()
             if not isinstance(value, dict)]
    # a list of inline tables reads better one per line
    lines = [line if not line.startswith("custom_agents = [{") else
             "custom_agents = [\n" + "".join(f"  {_toml_value(item)},\n"
                                              for item in data["custom_agents"]) + "]"
             for line in lines]
    for name, table in data.items():
        if isinstance(table, dict):
            lines += [*([""] if lines else []), f"[{name}]",
                      *(f"{key} = {_toml_value(value)}" for key, value in table.items())]
    return "".join(line + "\n" for line in lines)
