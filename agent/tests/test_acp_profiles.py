"""The ACP profiles: one data-only `Profile` per agent, the Mooring modes each maps, the
capabilities a probe's answers give it and the terminal command that resumes one of its
sessions."""
import dataclasses
import json
from collections.abc import Mapping

import pytest

from tests.fakes_acp import FIXTURES, shows_command_gate
from wm_agent import argv
from wm_agent.adapters import acp_profiles
from wm_agent.adapters.acp_profiles import COMMON_STRIP, PROFILES

SID = "00000000-0000-4000-8000-000000000001"


def test_three_profiles():
    assert set(PROFILES) == {"hermes", "agy", "opencode"}
    for name, profile in PROFILES.items():
        assert profile.agent == name and profile.program == name
        assert profile.args == ("acp",) and profile.version_args == ("--version",)
        assert profile.strip == () and dict(profile.set_env) == {}
        assert (profile.mode_files_env is None) == (dict(profile.mode_files) == {})
        assert profile.modes_by == "config"
        assert profile.label
    assert COMMON_STRIP == ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_HOME")
    assert PROFILES["hermes"].min_version == "0.23.4"
    assert PROFILES["agy"].min_version == "1.5.0"
    assert PROFILES["opencode"].min_version is None
    assert PROFILES["hermes"].slash_commands is True
    assert PROFILES["opencode"].slash_commands is True
    assert PROFILES["agy"].slash_commands is False
    assert acp_profiles.unset_env(PROFILES["hermes"]) == COMMON_STRIP


def test_gates_commands_only_from_a_recorded_shell_turn():
    # A profile may say its agent asks before a shell command only when a recorded turn-shell
    # fixture shows the agent asking; a hand-written fixture is never evidence.
    for name, profile in PROFILES.items():
        shells = sorted((FIXTURES / name).glob("*/turn-shell.jsonl"))
        if profile.gates_commands:
            assert any(shows_command_gate(path) for path in shells), name
    assert PROFILES["hermes"].gates_commands is False
    assert PROFILES["agy"].gates_commands is True
    assert PROFILES["opencode"].gates_commands is True


def test_hermes_modes():
    hermes = PROFILES["hermes"]
    assert dict(hermes.modes) == {"ask": ("edit_approval_policy", "ask"),
                                  "auto_edit": ("edit_approval_policy", "workspace_session"),
                                  "full": ("edit_approval_policy", "session")}
    assert acp_profiles.offered_modes(hermes) == ("ask", "auto_edit", "full")
    for mode in ("plan", "auto", "allowed_only"):
        assert mode not in acp_profiles.offered_modes(hermes)


def test_agy_modes_are_its_mode_option():
    # the values of agy 1.5.25's `mode` option (category mode): default asks before an edit
    # and a shell command (recorded turn-edit-approved, turn-shell)
    agy = PROFILES["agy"]
    assert dict(agy.modes) == {"ask": ("mode", "default"), "auto_edit": ("mode", "accept-edits"),
                               "plan": ("mode", "plan"), "auto": ("mode", "auto")}
    assert acp_profiles.offered_modes(agy) == ("ask", "auto_edit", "plan", "auto")
    assert agy.mode_files_env is None


def test_opencode_modes_are_permission_files():
    # OpenCode asks only through its permission config, read at start (OPENCODE_CONFIG)
    opencode = PROFILES["opencode"]
    assert dict(opencode.modes) == {"ask": ("mode", "build"), "auto_edit": ("mode", "build"),
                                    "plan": ("mode", "plan"), "full": ("mode", "build")}
    assert opencode.mode_files_env == "OPENCODE_CONFIG"
    assert set(opencode.mode_files) == set(opencode.modes)
    assert {mode: json.loads(text) for mode, text in opencode.mode_files.items()} == {
        "ask": {"permission": {"edit": "ask", "bash": "ask"}},
        "auto_edit": {"permission": {"edit": "allow", "bash": "ask"}},
        "plan": {"permission": {"edit": "ask", "bash": "ask"}},
        "full": {"permission": {"edit": "allow", "bash": "allow"}}}


def test_offered_modes_are_mooring_s():
    for profile in PROFILES.values():
        assert set(acp_profiles.offered_modes(profile)) <= set(argv.PERMISSION_MODES)
    bare = dataclasses.replace(PROFILES["agy"], modes={})
    assert acp_profiles.offered_modes(bare) == ("ask",)


def test_resume_argv_takes_only_an_id():
    templated = PROFILES["opencode"]
    assert acp_profiles.resume_command(templated, SID) == ["opencode", "--session", SID]
    untemplated = dataclasses.replace(templated, resume_argv=None)
    assert acp_profiles.resume_command(untemplated, SID) is None
    for bad in ("-x", "--help", "", "a b", "a/b", "{id}", None, 7, "a" * 129):
        with pytest.raises(argv.Refused):
            acp_profiles.resume_command(templated, bad)
    # the id is put in whole, never formatted: a template's other braces stay as they are
    odd = dataclasses.replace(templated, resume_argv=("x", "{0}", "--id={id}"))
    assert acp_profiles.resume_command(odd, "ses_1") == ["x", "{0}", "--id={id}"]


def _plain(value) -> bool:
    if value is None or isinstance(value, (str, bool)):
        return True
    if isinstance(value, tuple):
        return all(_plain(item) for item in value)
    if isinstance(value, Mapping):
        return all(isinstance(key, str) and _plain(item) for key, item in value.items())
    return False


def test_no_profile_holds_callables():
    for profile in PROFILES.values():
        for field in dataclasses.fields(profile):
            value = getattr(profile, field.name)
            assert not callable(value) and _plain(value), (profile.agent, field.name)
        with pytest.raises(TypeError):
            profile.modes["plan"] = ("x", "y")  # type: ignore[index]


INIT = {
    "protocolVersion": 1,
    "agentCapabilities": {"loadSession": True,
                          "sessionCapabilities": {"fork": {}, "list": {}, "resume": {}}},
    "configOptions": [
        {"id": "edit_approval_policy", "category": "mode", "type": "select",
         "currentValue": "ask", "options": [{"value": "ask", "name": "Ask"}]},
        {"id": "model", "category": "model", "type": "select", "currentValue": "m1",
         "options": [{"value": "m1", "name": "M1"}]},
        {"id": "reasoning_effort", "category": "thought_level", "type": "select",
         "currentValue": "low", "options": [{"value": "low", "name": "Low"}]},
    ],
}


def test_capabilities_from_what_the_probe_saw():
    hermes = PROFILES["hermes"]
    caps = acp_profiles.capabilities(hermes, INIT)
    assert caps == {"live_mode": True, "live_model": True, "live_effort": True,
                    "questions": False, "plan_mode": False, "resume": True, "fork": True,
                    "fork_at": False, "chosen_session_id": False, "gates_commands": False,
                    "usage_windows": False, "slash_commands": True, "continue_on_mac": True}
    # nothing seen yet: nothing live, no resume or fork
    none = acp_profiles.capabilities(hermes, None)
    assert not any(none[flag] for flag in ("live_mode", "live_model", "live_effort", "resume",
                                           "fork"))
    # `session/resume` alone resumes; no `fork` capability, no fork
    resumes = {"agentCapabilities": {"sessionCapabilities": {"resume": {}}}}
    caps = acp_profiles.capabilities(hermes, resumes)
    assert caps["resume"] is True and caps["fork"] is False and caps["live_model"] is False
    # a mode option is live only for a profile that maps Mooring's modes onto it
    bare = dataclasses.replace(PROFILES["agy"], modes={})
    assert acp_profiles.capabilities(bare, INIT)["live_mode"] is False
    agy_init = {**INIT, "configOptions": [{"id": "mode", "category": "mode", "type": "select",
                                           "currentValue": "default", "options": []}]}
    agy = acp_profiles.capabilities(PROFILES["agy"], agy_init)
    assert agy["live_mode"] is True and agy["plan_mode"] is True and agy["gates_commands"]
    # OpenCode's permissions are read at start: no live mode, but a plan mode
    opencode = acp_profiles.capabilities(PROFILES["opencode"], agy_init)
    assert opencode["live_mode"] is False and opencode["plan_mode"] is True
    untemplated = dataclasses.replace(hermes, resume_argv=None)
    assert acp_profiles.capabilities(untemplated, None)["continue_on_mac"] is False


def test_set_mode_profile_reads_the_session_modes():
    profile = dataclasses.replace(PROFILES["hermes"], modes_by="set_mode",
                                  modes={"ask": ("mode", "default")})
    seen = {"modes": {"currentModeId": "default", "availableModes": [{"id": "default"}]}}
    assert acp_profiles.capabilities(profile, seen)["live_mode"] is True
    assert acp_profiles.capabilities(profile, INIT)["live_mode"] is False
