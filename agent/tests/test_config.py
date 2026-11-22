import dataclasses
import logging
import stat
from pathlib import Path

import pytest

from wm_agent.config import (
    DEFAULT_MODELS,
    Credentials,
    KeepAwakeConfig,
    load_config,
    load_credentials,
    load_keep_awake,
    save_credentials,
)
from wm_agent.paths import (
    alive_path,
    config_dir,
    config_path,
    credentials_path,
    offsets_path,
    spool_dir,
    state_dir,
)


def test_credentials_are_written_0600_in_a_0700_dir(agent_env):
    save_credentials(Credentials("https://h", 3, "secret"))
    assert stat.S_IMODE(credentials_path().stat().st_mode) == 0o600
    assert stat.S_IMODE(config_dir().stat().st_mode) == 0o700
    assert load_credentials() == Credentials("https://h", 3, "secret")


def test_saving_leaves_no_temp_file_behind(agent_env):
    save_credentials(Credentials("https://h", 3, "secret"))
    assert [p.name for p in config_dir().iterdir()] == ["credentials.json"]


def test_a_leftover_temp_file_never_widens_the_mode(agent_env):
    config_dir().mkdir(parents=True)
    leftover = credentials_path().with_name("credentials.json.tmp")
    leftover.write_text("{}")
    leftover.chmod(0o644)
    save_credentials(Credentials("https://h", 3, "secret"))
    assert stat.S_IMODE(credentials_path().stat().st_mode) == 0o600
    assert [p.name for p in config_dir().iterdir()] == ["credentials.json"]


def test_missing_credentials_read_as_none(agent_env):
    assert load_credentials() is None


@pytest.mark.parametrize("text", ["not json", "[]", '{"server": "h"}',
                                  '{"server": "h", "machine_id": "3", "token": "t"}'])
def test_a_malformed_credentials_file_reads_as_none(agent_env, text):
    config_dir().mkdir(parents=True)
    credentials_path().write_text(text)
    assert load_credentials() is None


def test_default_roots_are_home(agent_env):
    assert load_config().roots == (agent_env.home,)


def test_defaults_without_a_config_file(agent_env):
    config = load_config()
    assert config.models == DEFAULT_MODELS == ("opus", "fable", "sonnet", "haiku")
    assert config.forbidden_modes == ()


def test_a_config_file_overrides_the_defaults(agent_env):
    config_dir().mkdir(parents=True)
    config_path().write_text('roots = ["~/code", "/srv"]\nmodels = ["opus"]\n'
                             'forbidden_modes = ["bypassPermissions"]\n')
    config = load_config()
    assert config.roots == (agent_env.home / "code", Path("/srv"))
    assert config.models == ("opus",)
    assert config.forbidden_modes == ("bypassPermissions",)


def test_a_wrong_type_in_config_names_the_key(agent_env):
    config_dir().mkdir(parents=True)
    config_path().write_text('roots = "x"\n')
    with pytest.raises(ValueError, match="roots"):
        load_config()


def test_paths_follow_the_environment_at_call_time(agent_env, monkeypatch):
    assert spool_dir() == agent_env.state_dir / "spool"
    assert alive_path() == agent_env.state_dir / "agent.alive"
    assert offsets_path() == agent_env.state_dir / "offsets.json"
    monkeypatch.setenv("WM_STATE_DIR", "/elsewhere")
    assert state_dir() == Path("/elsewhere")


def test_paths_default_under_home(agent_env, monkeypatch):
    monkeypatch.delenv("WM_STATE_DIR")
    monkeypatch.delenv("WM_CONFIG_DIR")
    assert state_dir() == agent_env.home / ".local" / "state" / "workflow-murygin"
    assert config_dir() == agent_env.home / ".config" / "workflow-murygin"


def test_keep_awake_defaults(agent_env):
    assert KeepAwakeConfig() == KeepAwakeConfig(when="sessions", power="ac", display="allow")
    assert load_config().keep_awake == KeepAwakeConfig()
    assert load_keep_awake() == KeepAwakeConfig()
    config_dir().mkdir(parents=True)
    config_path().write_text('[keep_awake]\nwhen = "always"\ndisplay = "on"\n')
    assert load_config().keep_awake == KeepAwakeConfig(when="always", display="on")
    assert load_keep_awake() == KeepAwakeConfig(when="always", display="on")
    with pytest.raises(dataclasses.FrozenInstanceError):
        KeepAwakeConfig().when = "off"


@pytest.mark.parametrize(("text", "bad_keys"), [
    ('[keep_awake]\nwhen = "sometimes"\npower = 1\n', ("keep_awake.when", "keep_awake.power")),
    ('keep_awake = "on"\n', ("keep_awake",)),
])
def test_bad_keep_awake_value_logged_once_and_defaulted(agent_env, caplog, text, bad_keys):
    config_dir().mkdir(parents=True)
    config_path().write_text(text)
    with caplog.at_level(logging.WARNING, logger="wm.config"):
        assert load_config().keep_awake == KeepAwakeConfig()
    lines = [r.message for r in caplog.records]
    assert len(lines) == len(bad_keys)
    assert all(key in line for key, line in zip(bad_keys, lines, strict=True))
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="wm.config"):
        assert load_keep_awake() == KeepAwakeConfig()
    assert len(caplog.records) == len(bad_keys)


def test_a_bad_keep_awake_value_defaults_only_that_key(agent_env):
    config_dir().mkdir(parents=True)
    config_path().write_text('[keep_awake]\nwhen = "always"\npower = "mains"\n')
    assert load_keep_awake() == KeepAwakeConfig(when="always")


def test_an_unreadable_file_gives_the_keep_awake_defaults(agent_env):
    config_dir().mkdir(parents=True)
    config_path().write_text("[keep_awake\n")
    assert load_keep_awake() == KeepAwakeConfig()
