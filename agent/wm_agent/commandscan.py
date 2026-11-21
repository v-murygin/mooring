"""The slash commands and skills a session in a folder can call: the user's, the project's
(every folder from the session's cwd up to its git top folder) and those of the enabled
plugins. Names and the frontmatter `description` only - a file's body never leaves here.
"""
import json
import os
from pathlib import Path

from wm_agent.git import toplevel

ITEMS_MAX = 500
DESCRIPTION_MAX_CHARS = 200
HEAD_READ_BYTES = 64 * 1024
JSON_READ_BYTES = 4 * 1024 * 1024
COMMAND_FILES_MAX = 2000


def _read(path: Path, limit: int) -> str | None:
    try:
        with open(path, "rb") as handle:
            return handle.read(limit).decode("utf-8", "replace")
    except OSError:
        return None


def _json(path: Path) -> object:
    text = _read(path, JSON_READ_BYTES)
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def description(text: str) -> str | None:
    """The frontmatter `description:` of a markdown file: its first line (the first line of
    a `|` or `>` block), unquoted, at most DESCRIPTION_MAX_CHARS; None without one."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return None
        if not line.startswith("description:"):
            continue
        value = line[len("description:"):].strip()
        if value[:1] in ("|", ">"):
            following = lines[index + 1] if index + 1 < len(lines) else ""
            value = following.strip() if following[:1] in (" ", "\t") else ""
        value = _unquote(value).strip()
        return value[:DESCRIPTION_MAX_CHARS] or None
    return None


def _item(name: str, kind: str, source: str, plugin: str | None, path: Path) -> dict | None:
    text = _read(path, HEAD_READ_BYTES)
    if text is None:
        return None
    return {"name": f"{plugin}:{name}" if plugin else name, "kind": kind, "source": source,
            "plugin": plugin, "description": description(text)}


def _commands(folder: Path, source: str, plugin: str | None,
              recursive: bool) -> list[dict]:
    found: list[dict] = []
    if not folder.is_dir():
        return found
    paths: list[Path] = []
    for here, dirs, names in os.walk(folder):
        dirs.sort()
        paths.extend(Path(here) / name for name in sorted(names) if name.endswith(".md"))
        if not recursive or len(paths) >= COMMAND_FILES_MAX:
            break
    for path in paths[:COMMAND_FILES_MAX]:
        item = _item(path.stem, "command", source, plugin, path)
        if item is not None:
            found.append(item)
    return found


def _skills(folder: Path, source: str, plugin: str | None) -> list[dict]:
    found: list[dict] = []
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return found
    for entry in entries[:COMMAND_FILES_MAX]:
        skill = entry / "SKILL.md"
        if not skill.is_file():
            continue
        item = _item(entry.name, "skill", source, plugin, skill)
        if item is not None:
            found.append(item)
    return found


def _project_dirs(cwd: Path) -> list[Path]:
    """cwd and every folder above it up to its git top folder (cwd alone outside git)."""
    top = toplevel(cwd)
    dirs = [cwd]
    if top is None or not cwd.is_relative_to(top):
        return dirs
    here = cwd
    while here != top and here.parent != here:
        here = here.parent
        dirs.append(here)
    return dirs


def _enabled_plugins(config_dir: Path) -> list[tuple[str, Path]]:
    """(plugin name, install folder) for each plugin `settings.json` enables that
    `plugins/installed_plugins.json` knows, user-scope installs first."""
    settings = _json(config_dir / "settings.json")
    enabled = settings.get("enabledPlugins") if isinstance(settings, dict) else None
    if isinstance(enabled, dict):
        keys = [key for key, on in enabled.items() if on is True and isinstance(key, str)]
    elif isinstance(enabled, list):
        keys = [key for key in enabled if isinstance(key, str)]
    else:
        return []
    registry = _json(config_dir / "plugins" / "installed_plugins.json")
    installed = registry.get("plugins") if isinstance(registry, dict) else None
    if not isinstance(installed, dict):
        return []
    found: list[tuple[str, Path]] = []
    for key in keys:
        installs = installed.get(key)
        if isinstance(installs, dict):
            installs = [installs]
        if not isinstance(installs, list):
            continue
        ordered = sorted((entry for entry in installs if isinstance(entry, dict)),
                         key=lambda entry: entry.get("scope") != "user")
        for entry in ordered:
            path = entry.get("installPath")
            if isinstance(path, str) and os.path.isdir(path):
                found.append((key.split("@", 1)[0], Path(path)))
                break
    return found


def scan(cwd: Path, config_dir: Path) -> list[dict]:
    """`[{name, kind, source, plugin, description}]`, sorted by name, at most ITEMS_MAX."""
    items = _commands(config_dir / "commands", "user", None, True)
    items += _skills(config_dir / "skills", "user", None)
    user_real = os.path.realpath(config_dir)
    for folder in _project_dirs(cwd):
        claude = folder / ".claude"
        if os.path.realpath(claude) == user_real:
            continue
        items += _commands(claude / "commands", "project", None, True)
        items += _skills(claude / "skills", "project", None)
    for plugin, root in _enabled_plugins(config_dir):
        items += _commands(root / "commands", "plugin", plugin, False)
        items += _skills(root / "skills", "plugin", plugin)
    items.sort(key=lambda item: (item["name"], item["source"], item["kind"]))
    return items[:ITEMS_MAX]
