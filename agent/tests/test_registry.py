"""The adapter registry: each agent's adapter, launch, capabilities and modes in one place."""
import dataclasses
from pathlib import Path

import pytest

from wm_agent import argv as argv_mod
from wm_agent.acp_history import AcpReader
from wm_agent.adapters import claude, registry
from wm_agent.adapters.acp import AcpAdapter
from wm_agent.chat_claude import ClaudeReader
from wm_agent.codex_history import CodexReader
from wm_agent.config import AgentConfig

SID = "0b0e5d8a-6a43-4a7e-9f31-2f6c2c4b1d10"


def test_claude_kind_matches_its_adapter():
    kind = registry.AGENTS["claude"]
    assert kind.name == "claude"
    assert kind.capabilities is claude.CAPABILITIES
    assert kind.modes == ("ask", "auto_edit", "plan", "auto", "allowed_only", "full")
    assert kind.adapter is claude.ClaudeAdapter
    assert kind.history is ClaudeReader and kind.read is None
    assert registry.kind("claude") is kind


def test_codex_kind_matches_its_adapter(tmp_path):
    from wm_agent.adapters import codex
    kind = registry.AGENTS["codex"]
    assert kind.capabilities is codex.CAPABILITIES
    assert kind.modes == ("ask", "auto_edit", "plan", "allowed_only", "full")
    assert kind.adapter is codex.CodexAdapter
    assert kind.adapter(1, "ask", effort=None, model="m", agent_session_id=None,
                        models=()).mode == "ask"
    assert kind.opens is True and kind.conversations is None
    assert kind.history is CodexReader


def test_codex_read_history_runs_in_the_accounts_home(tmp_path, monkeypatch):
    from wm_agent import codex_history
    from wm_agent.chat_frames import History
    homes = (tmp_path / "codex-1", tmp_path / "codex-2")
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=(), codex_homes=homes)
    reads = []
    monkeypatch.setattr(codex_history, "read", lambda home, thread, **kw: reads.append(
        (home, thread, kw["after"])) or History(turns=0))
    for account in (None, 2):
        registry.read_history("codex", account, "t1", 3, config=config, env={}, cwd=tmp_path)
    assert reads == [(homes[0], "t1", 3), (homes[1], "t1", 3)]
    gone = registry.read_history("codex", 3, "t1", 0, config=config, env={}, cwd=tmp_path)
    assert gone.reason == "unknown_account" and gone.items == []
    for agent in ("claude", "nope"):
        assert registry.read_history(agent, None, "t1", 0, config=config, env={},
                                     cwd=tmp_path).reason == "unknown_agent"


def test_acp_read_history_loads_in_the_sessions_folder(tmp_path, monkeypatch):
    from wm_agent import acp_history
    from wm_agent.adapters import acp_profiles
    from wm_agent.chat_frames import History
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=())
    reads = []
    monkeypatch.setattr(acp_history, "read", lambda profile, sid, folder, **kw: reads.append(
        (profile, sid, folder, kw["after"], kw["cwd"])) or History(turns=0))
    registry.read_history("agy", None, "s1", 2, "/w", config=config, env={}, cwd=tmp_path)
    assert reads == [(acp_profiles.PROFILES["agy"], "s1", "/w", 2, tmp_path)]
    # a read with no folder cannot name one to `session/load`
    assert registry.read_history("agy", None, "s1", 0, config=config, env={},
                                 cwd=tmp_path).reason == "no folder"


def test_codex_launch_runs_in_the_accounts_home(tmp_path):
    homes = (tmp_path / "codex-1", tmp_path / "codex-2")
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=(), codex_homes=homes)
    spec = {"session_id": 5, "spool_dir": tmp_path / "spool", "permission_mode": "ask",
            "model": "gpt-5.5-codex", "effort": None, "agent_session_id": None,
            "resume_from": "thread_01", "fork": False, "add_dirs": (), "account": 2,
            "cswap": "/bin/cswap"}
    launch = registry.AGENTS["codex"].launch(spec, config)
    assert launch.argv == ["codex", "app-server"]
    assert launch.env["CODEX_HOME"] == str(homes[1]) and launch.env["WM_BRIDGED"] == "1"
    assert launch.env["WM_SESSION_ID"] == "5"
    assert launch.env["WM_SPOOL"] == str(tmp_path / "spool")
    assert set(launch.unset) == {"OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY"}
    first = registry.AGENTS["codex"].launch({**spec, "account": None}, config)
    assert first.env["CODEX_HOME"] == str(homes[0])
    with pytest.raises(argv_mod.Refused) as caught:
        registry.AGENTS["codex"].launch({**spec, "account": 3}, config)
    assert caught.value.reason == "unknown_account"


@pytest.mark.parametrize("name", ["gemini", "Claude", "", None, 1, "claude "])
def test_unknown_agent_refused(name):
    with pytest.raises(argv_mod.Refused) as caught:
        registry.kind(name)
    assert caught.value.reason == "unknown_agent"


CAPABILITY_FLAGS = {"live_mode", "live_model", "live_effort", "questions", "plan_mode", "resume",
                    "fork", "fork_at", "chosen_session_id", "gates_commands", "usage_windows",
                    "slash_commands", "continue_on_mac"}


def test_every_kind_carries_every_capability_flag():
    # argv.py indexes `chosen_session_id` and `fork_at` directly, so a missing key would be a
    # KeyError inside `validate`, not a refusal.
    for name, kind in registry.AGENTS.items():
        assert set(kind.capabilities) == CAPABILITY_FLAGS, name
        assert all(isinstance(value, bool) for value in kind.capabilities.values()), name


def test_agent_names_match_the_pattern():
    for name, kind in registry.AGENTS.items():
        assert registry.AGENT_RX.fullmatch(name) and kind.name == name
    for bad in ("Claude", "1claude", "-x", "a" * 33, "claude_code"):
        assert not registry.AGENT_RX.fullmatch(bad)
    assert registry.AGENT_RX.fullmatch("a" * 32)


def test_agent_session_ids_never_look_like_a_flag():
    for good in ("thread_01:ab", "019a.f-2", SID, "a" * 128):
        assert registry.AGENT_SESSION_ID_RX.fullmatch(good)
    for bad in ("-x", "--resume", "", "a" * 129, "a b", "a/b"):
        assert not registry.AGENT_SESSION_ID_RX.fullmatch(bad)


def test_claude_launch_is_the_argv_env_and_unset_of_a_session(tmp_path):
    spec = {"session_id": 5, "spool_dir": tmp_path / "spool", "permission_mode": "auto",
            "model": "opus", "effort": None, "agent_session_id": SID, "resume_from": None,
            "fork": False, "add_dirs": (), "account": 2, "cswap": "/bin/cswap"}
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=("full",))
    launch = registry.AGENTS["claude"].launch(spec, config)
    assert launch.argv == ["/bin/cswap", "run", "2", "--share-history", "--",
                           *argv_mod.claude_argv(mode="auto", model="opus", effort=None,
                                                 agent_session_id=SID, resume_from=None,
                                                 fork=False, add_dirs=(), allow_full=False)]
    assert launch.env["WM_SESSION_ID"] == "5"
    assert launch.env["WM_SPOOL"] == str(Path(tmp_path / "spool"))
    assert launch.env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "1"
    assert launch.unset == ("ANTHROPIC_API_KEY",)
    keyed = registry.AGENTS["claude"].launch(
        {**spec, "account": None},
        AgentConfig(roots=(tmp_path,), forbidden_modes=(), claude_api_key=True))
    assert keyed.argv[0] == "claude" and "--allow-dangerously-skip-permissions" in keyed.argv
    assert keyed.unset == ()


def test_acp_kinds_registered_with_capabilities(tmp_path):
    from wm_agent.adapters import acp_profiles
    for name in ("hermes", "agy", "opencode"):
        kind = registry.kind(name)
        profile = acp_profiles.PROFILES[name]
        assert kind.name == name and kind.opens is True and kind.conversations is None
        assert kind.modes == acp_profiles.offered_modes(profile)
        assert dict(kind.capabilities) == acp_profiles.capabilities(profile, None)
        assert kind.capabilities["chosen_session_id"] is False
        assert kind.capabilities["gates_commands"] is profile.gates_commands
        # every ACP kind has its adapter, made with its profile
        adapter = kind.adapter(1, "ask", effort=None, model="m", agent_session_id=None,
                               models=(), start="new", source=None, cwd=tmp_path)
        assert isinstance(adapter, AcpAdapter) and adapter.profile is profile
        # the chat reads an ACP session's history through its adapter or `session/load`
        assert kind.history is AcpReader and kind.read is not None
    assert registry.kind("hermes").modes == ("ask", "auto_edit", "full")
    # the catalog entry keeps the probe's modes and capabilities, what the agent offered
    probed = {"agent": "hermes", "version": "0.23.4", "signed_in": True, "models": [],
              "default_model": None, "modes": ["ask"], "capabilities": {"resume": True}}
    hermes = dataclasses.replace(registry.kind("hermes"), probe=lambda **kw: probed)
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=())
    assert registry.catalog_entry(hermes, env={}, cwd=tmp_path, config=config,
                                  version="0.23.4") == probed


def test_catalog_entry_gives_claude_its_kind_s_modes_and_capabilities(tmp_path):
    """A probe that reports no modes and capabilities (Claude's) gets the kind's."""
    probed = {"agent": "claude", "version": "2.1.337", "signed_in": True, "models": [],
              "default_model": None}
    seen = []
    kind = dataclasses.replace(registry.kind("claude"),
                               probe=lambda **kw: seen.append(kw["version"]) or probed)
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=())
    entry = registry.catalog_entry(kind, env={}, cwd=tmp_path, config=config,
                                   version="2.1.337")
    assert entry == {**probed, "modes": list(kind.modes),
                     "capabilities": dict(claude.CAPABILITIES)}
    assert seen == ["2.1.337"]


def test_acp_launch_is_the_profile_argv_env_and_unset(tmp_path):
    from wm_agent.adapters.acp_profiles import COMMON_STRIP
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=())
    spec = {"session_id": 5, "spool_dir": tmp_path / "spool", "permission_mode": "ask",
            "model": "m", "effort": None, "agent_session_id": None, "resume_from": None,
            "fork": False, "add_dirs": (), "account": None, "cswap": "/bin/cswap"}
    launch = registry.kind("agy").launch(spec, config)
    assert launch.argv == ["agy", "acp"]
    assert launch.env == {"WM_BRIDGED": "1", "WM_SESSION_ID": "5",
                          "WM_SPOOL": str(tmp_path / "spool"), "PATH": launch.env["PATH"]}
    assert launch.unset == COMMON_STRIP


def test_opencode_starts_with_its_mode_s_permission_file(tmp_path, agent_env):
    import json
    import stat
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=())
    spec = {"session_id": 5, "spool_dir": tmp_path / "spool", "permission_mode": "auto_edit",
            "model": "m", "effort": None, "agent_session_id": None, "resume_from": None,
            "fork": False, "add_dirs": (), "account": None, "cswap": "/bin/cswap"}
    launch = registry.kind("opencode").launch(spec, config)
    assert launch.argv == ["opencode", "acp"]
    path = agent_env.state_dir / "opencode" / "permission-auto_edit.json"
    assert launch.env["OPENCODE_CONFIG"] == str(path)
    assert json.loads(path.read_text()) == {"permission": {"edit": "allow", "bash": "ask"}}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    expected = {"ask": ("ask", "ask"), "plan": ("ask", "ask"), "full": ("allow", "allow")}
    for mode, (edit, bash) in expected.items():
        launch = registry.kind("opencode").launch({**spec, "permission_mode": mode}, config)
        written = json.loads(Path(launch.env["OPENCODE_CONFIG"]).read_text())
        assert written == {"permission": {"edit": edit, "bash": bash}}, mode
    # no mode is ask
    launch = registry.kind("opencode").launch({**spec, "permission_mode": None}, config)
    assert launch.env["OPENCODE_CONFIG"].endswith("permission-ask.json")
    # agy takes its modes over ACP: no file
    assert "OPENCODE_CONFIG" not in registry.kind("agy").launch(spec, config).env


def test_claude_continues_on_the_mac():
    # Core offers Continue on the Mac only for an agent whose capabilities say so.
    assert registry.AGENTS["claude"].capabilities["continue_on_mac"] is True
