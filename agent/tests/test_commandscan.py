import json
import os
from pathlib import Path

import pytest

from tests.test_gitinfo import make_repo
from wm_agent import commandscan


def _md(path: Path, description: str | None = None, body: str = "body text") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    front = f"---\nname: x\ndescription: {description}\n---\n" if description is not None else ""
    path.write_text(front + body + "\n")
    return path


def _names(items: list[dict]) -> dict[str, dict]:
    return {item["name"]: item for item in items}


def _plugin(config: Path, tmp_path: Path, key: str, enabled: bool) -> Path:
    root = tmp_path / "plugins" / key.split("@")[0]
    settings_path = config / "settings.json"
    settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    settings.setdefault("enabledPlugins", {})[key] = enabled
    config.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings))
    registry_path = config / "plugins" / "installed_plugins.json"
    registry = (json.loads(registry_path.read_text()) if registry_path.exists()
                else {"version": 2, "plugins": {}})
    registry["plugins"][key] = [{"scope": "user", "installPath": str(root)}]
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text(json.dumps(registry))
    return root


def test_user_command_and_skill_with_description(tmp_path):
    config = tmp_path / "claude"
    _md(config / "commands" / "review.md", "Review the diff")
    _md(config / "commands" / "nested" / "deploy.md", "'Ship it'")
    _md(config / "skills" / "tidy" / "SKILL.md", '"Tidy up files"')
    (config / "skills" / "empty").mkdir()
    cwd = tmp_path / "work"
    cwd.mkdir()
    items = _names(commandscan.scan(cwd, config))
    assert items["review"] == {"name": "review", "kind": "command", "source": "user",
                               "plugin": None, "description": "Review the diff"}
    assert items["deploy"]["description"] == "Ship it"
    assert items["tidy"] == {"name": "tidy", "kind": "skill", "source": "user",
                             "plugin": None, "description": "Tidy up files"}
    assert "empty" not in items
    assert "body text" not in json.dumps(list(items.values()))


def test_project_items_from_cwd_up_to_toplevel(tmp_path):
    config = tmp_path / "claude"
    above = tmp_path / "above"
    repo = make_repo(above / "repo")
    cwd = repo / "pkg" / "inner"
    cwd.mkdir(parents=True)
    _md(repo / ".claude" / "commands" / "top.md", "at the top")
    _md(repo / "pkg" / ".claude" / "skills" / "mid" / "SKILL.md", "in the middle")
    _md(cwd / ".claude" / "commands" / "here.md")
    _md(above / ".claude" / "commands" / "outside.md")
    items = _names(commandscan.scan(cwd, config))
    assert {name for name, item in items.items() if item["source"] == "project"} == {
        "top", "mid", "here"}
    assert items["mid"]["kind"] == "skill"
    assert items["here"]["description"] is None

    plain = tmp_path / "plain" / "sub"
    plain.mkdir(parents=True)
    _md(plain / ".claude" / "commands" / "own.md")
    _md(plain.parent / ".claude" / "commands" / "parent.md")
    assert list(_names(commandscan.scan(plain, config))) == ["own"]


def test_enabled_plugin_items_named_plugin_colon_name(tmp_path):
    config = tmp_path / "claude"
    root = _plugin(config, tmp_path, "helper@market", True)
    _md(root / "commands" / "run.md", "Run the helper")
    _md(root / "commands" / "deeper" / "skip.md")
    _md(root / "skills" / "plan" / "SKILL.md", "Plan things")
    cwd = tmp_path / "work"
    cwd.mkdir()
    items = _names(commandscan.scan(cwd, config))
    assert items["helper:run"] == {"name": "helper:run", "kind": "command", "source": "plugin",
                                   "plugin": "helper", "description": "Run the helper"}
    assert items["helper:plan"]["kind"] == "skill"
    assert "helper:skip" not in items


def test_disabled_plugin_absent(tmp_path):
    config = tmp_path / "claude"
    _md(_plugin(config, tmp_path, "off@market", False) / "commands" / "run.md")
    _md(_plugin(config, tmp_path, "on@market", True) / "commands" / "go.md")
    cwd = tmp_path / "work"
    cwd.mkdir()
    assert list(_names(commandscan.scan(cwd, config))) == ["on:go"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_unreadable_file_skipped(tmp_path):
    config = tmp_path / "claude"
    locked = _md(config / "skills" / "locked" / "SKILL.md", "hidden")
    _md(config / "skills" / "open" / "SKILL.md", "shown")
    locked.chmod(0)
    cwd = tmp_path / "work"
    cwd.mkdir()
    try:
        assert list(_names(commandscan.scan(cwd, config))) == ["open"]
    finally:
        locked.chmod(0o644)


def test_description_first_line_200_chars(tmp_path):
    long = "w" * 300
    assert commandscan.description(f"---\ndescription: {long}\n---\n") == "w" * 200
    assert commandscan.description("---\ndescription: |\n  first\n  second\n---\n") == "first"
    assert commandscan.description("---\ndescription: >\n  folded\n---\n") == "folded"
    assert commandscan.description("---\nname: x\n---\ndescription: body\n") is None
    assert commandscan.description("description: no frontmatter\n") is None
    assert commandscan.description("---\ndescription:\n---\n") is None


def test_sorted_and_capped_500(tmp_path):
    config = tmp_path / "claude"
    for index in range(commandscan.ITEMS_MAX + 20):
        _md(config / "commands" / f"c{index:04d}.md")
    _md(config / "skills" / "aaa" / "SKILL.md")
    cwd = tmp_path / "work"
    cwd.mkdir()
    items = commandscan.scan(cwd, config)
    assert len(items) == commandscan.ITEMS_MAX
    names = [item["name"] for item in items]
    assert names == sorted(names)
    assert names[0] == "aaa"


def test_config_dir_honoured_through_claude_paths(tmp_path, monkeypatch):
    from wm_agent import claude_paths

    config = tmp_path / "custom"
    _md(config / "commands" / "mine.md")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    cwd = tmp_path / "work"
    cwd.mkdir()
    assert list(_names(commandscan.scan(cwd, claude_paths.config_dir()))) == ["mine"]
