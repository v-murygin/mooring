"""The owner's own ACP agents (`custom_agents`) and agents turned off (`disabled_agents`): the
profile, the registry, the heartbeat entry, the probe's default model and the start refusal."""
import pytest

from tests.test_argv import CATALOG, SID, Models, _config, _start, refused
from tests.test_daemon import HEARTBEAT, FakeClient, make_daemon
from wm_agent import agents_probe
from wm_agent import argv as argv_mod
from wm_agent.adapters import acp_profiles, registry
from wm_agent.config import CustomAgent, load_config
from wm_agent.paths import config_dir, config_path

GOOSE = CustomAgent(name="goose", label="Goose", command="/opt/homebrew/bin/goose",
                    args=("acp",), env=(("GOOSE_PROVIDER", "anthropic"),))


def write_config(text):
    config_dir().mkdir(parents=True, exist_ok=True)
    config_path().write_text(text)


@pytest.fixture
def installed(monkeypatch):
    """`install_custom` with the module tables restored after the test."""
    monkeypatch.setattr(registry, "AGENTS", dict(registry.AGENTS))
    monkeypatch.setattr(registry, "CUSTOM", set())
    monkeypatch.setattr(acp_profiles, "PROFILES", dict(acp_profiles.PROFILES))
    registry.install_custom((GOOSE,))


def test_a_custom_profile_claims_nothing_mooring_cannot_prove():
    profile = acp_profiles.custom_profile(GOOSE)
    assert (profile.agent, profile.label, profile.program, profile.args) == (
        "goose", "Goose", "/opt/homebrew/bin/goose", ("acp",))
    assert dict(profile.set_env) == {"GOOSE_PROVIDER": "anthropic"}
    assert acp_profiles.offered_modes(profile) == ("ask",)
    caps = acp_profiles.capabilities(profile, None)
    assert caps["gates_commands"] is False and caps["continue_on_mac"] is False
    assert caps["slash_commands"] is True and profile.min_version is None


def test_install_adds_the_agent_to_the_registry(installed):
    kind = registry.kind("goose")
    assert kind.name == "goose" and kind.modes == ("ask",)
    assert registry.is_custom("goose") and not registry.is_custom("hermes")
    assert acp_profiles.PROFILES["goose"].label == "Goose"
    # a built-in stays built-in, so a later config cannot take its name
    assert "goose" not in acp_profiles.BUILT_IN


def test_a_probe_with_no_model_option_offers_the_agents_default():
    assert agents_probe._acp_models({}) == (
        [{"value": "default", "label": "Agent's default", "efforts": []}], "default")
    seen = {"configOptions": [{"id": "m", "category": "model", "currentValue": "b",
                               "options": [{"value": "a"}, {"value": "b", "name": "B"}]}]}
    models, default = agents_probe._acp_models(seen)
    assert [m["value"] for m in models] == ["a", "b"] and default == "b"


def test_the_heartbeat_marks_off_and_custom_agents(installed):
    write_config('disabled_agents = ["hermes", "goose"]\n')
    client = FakeClient()
    d = make_daemon(client=client, agents=lambda: [{"agent": "claude", "models": []},
                                                   {"agent": "hermes", "models": []},
                                                   {"agent": "goose", "models": []}])
    d.heartbeat_once()
    sent = {a["agent"]: a for a in client.posted(HEARTBEAT)[-1]["agents"]}
    assert sent["claude"]["enabled"] is True and "custom" not in sent["claude"]
    assert sent["hermes"]["enabled"] is False
    assert sent["goose"]["enabled"] is False
    assert sent["goose"]["custom"] is True and sent["goose"]["label"] == "Goose"
    # nothing of the agent's env reaches the heartbeat
    assert "anthropic" not in repr(client.posted(HEARTBEAT))


def test_a_start_of_an_off_agent_is_refused_and_a_resume_goes_on(tmp_path, installed):
    config = _config(tmp_path)
    catalog = Models({"claude": {"opus": ()}, "goose": {"default": ()}})
    start = _start(tmp_path, agent="goose", model="default", permission_mode="ask",
                   agent_session_id=None)
    assert argv_mod.validate(start, config, catalog)["agent"] == "goose"
    write_config('disabled_agents = ["goose"]\n')
    assert refused(argv_mod.validate, start, config, catalog) == "agent_off"
    assert refused(argv_mod.validate, {**start, "resume_from": "abc"}, config,
                   catalog) == "agent_off"
    resume = {"session_id": 5, "generation": 2, "agent": "goose", "cwd": str(tmp_path),
              "model": "default", "effort": "high", "permission_mode": "ask",
              "agent_session_id": "abc"}
    assert argv_mod.validate(resume, config, catalog, resume=True)["agent"] == "goose"
    # Claude is never off, whatever a hand edit says
    write_config('disabled_agents = ["claude"]\n')
    assert argv_mod.validate(_start(tmp_path, agent_session_id=SID), config, CATALOG)


def test_load_config_reads_both_keys():
    write_config('disabled_agents = ["hermes"]\ncustom_agents = [\n'
                 '  {name = "goose", label = "Goose", command = "/opt/homebrew/bin/goose", '
                 'args = ["acp"], env = {GOOSE_PROVIDER = "anthropic"}},\n]\n')
    config = load_config()
    assert config.disabled_agents == ("hermes",)
    assert config.custom_agents == (GOOSE,)


def test_agents_check_probes_a_command_and_answers_its_models(monkeypatch, tmp_path, capsys):
    import json

    from tests.fakes_acp import FakeAcp, result
    from tests.test_agents_probe import ACP_OPTIONS, ACP_SID, _acp_script
    from wm_agent import agents_cli, paths

    monkeypatch.setattr(agents_probe, "acp_version", lambda profile, env, run=None: "1.2.0")
    fake = FakeAcp(tmp_path / "fake", _acp_script(paths.state_dir() / "probe" / "check", result(
        2, {"sessionId": ACP_SID, "configOptions": ACP_OPTIONS})), program="goose")
    code = agents_cli.main(["check", "--json", "--env", "GOOSE_KEY=secret-value", "--",
                            str(fake.executable), "acp"])
    answer = json.loads(capsys.readouterr().out)
    assert code == 0 and fake.mismatches() == []
    assert answer["ok"] is True and answer["works"] is True and answer["version"] == "1.2.0" and answer["signed_in"] is True
    assert answer["models"] == ["Model A", "openrouter:b"] and answer["modes"] == ["ask"]
    assert "secret-value" not in json.dumps(answer)


def test_agents_check_says_why_a_command_does_not_work(capsys):
    import json

    from wm_agent import agents_cli

    assert agents_cli.main(["check", "--json", "--", "no-such-agent-here"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["works"] is False and "not found" in answer["error"]
    assert agents_cli.main(["check", "--json", "--env", "1BAD=x", "--", "goose"]) == 1


def test_a_carried_conversation_is_a_file_and_the_first_prompt(tmp_path):
    import os
    import stat

    from wm_agent import carry
    from wm_agent.chat_frames import History

    items = [{"id": "1", "kind": "user", "text": "Fix the login"},
             {"id": "2", "kind": "tool", "title": "Read  src/login.ts", "output": {"text": "SECRET"}},
             {"id": "3", "kind": "message", "text": "Done: the redirect loops."},
             {"id": "4", "kind": "thinking", "text": "hidden"}]
    path = carry.write(tmp_path, "Hermes", lambda: History(items=items))
    text = path.read_text()
    assert path.name == "previous-conversation.md"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert "## You\n\nFix the login" in text and "## Hermes\n\nDone: the redirect loops." in text
    assert "- Tool: Read src/login.ts" in text
    assert "SECRET" not in text and "hidden" not in text
    assert carry.prompt("Hermes", path, "go on") == (
        f"This continues an earlier Hermes conversation in this folder. It is in {path}; "
        "read it first.\n\ngo on")
    # a failed read starts without the file
    assert carry.write(tmp_path / "x", "Hermes", lambda: History(reason="gone")) is None
    assert carry.prompt("Hermes", None, None).endswith("but it could not be read.")


def test_a_long_conversation_keeps_its_end(tmp_path):
    from wm_agent import carry
    from wm_agent.chat_frames import History

    items = [{"id": str(n), "kind": "user", "text": f"line {n} " + "x" * 1000} for n in range(400)]
    text = carry.write(tmp_path, "Codex", lambda: History(items=items)).read_text()
    assert len(text.encode()) <= carry.MAX_BYTES + 100
    assert text.startswith("_The start of the conversation is left out._")
    assert "line 399" in text and "line 0 " not in text


def test_carry_from_is_validated(tmp_path, installed):
    config = _config(tmp_path)
    catalog = Models({"claude": {"opus": ()}, "goose": {"default": ()}})
    start = _start(tmp_path, agent="goose", model="default", permission_mode="ask",
                   agent_session_id=None)
    ok = argv_mod.validate({**start, "carry_from": {"agent": "hermes", "conversation": "abc",
                                                    "account": None}}, config, catalog)
    assert ok["carry_from"] == {"agent": "hermes", "conversation": "abc", "account": None}
    for bad in ({"agent": "goose", "conversation": "abc"}, {"agent": "nope", "conversation": "a"},
                {"agent": "hermes", "conversation": "bad id!"},
                {"agent": "hermes", "conversation": "abc", "account": 0}, "hermes"):
        refused(argv_mod.validate, {**start, "carry_from": bad}, config, catalog)
    refused(argv_mod.validate, {**start, "resume_from": "x",
                                "carry_from": {"agent": "hermes", "conversation": "abc"}},
            config, catalog)
