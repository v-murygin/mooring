"""The model catalog: one `initialize` exchange with a fake `claude` the test writes, and the
cached `agents.json` it keeps."""
import json
import logging
import os
import sys
import time

import pytest

from wm_agent import agents_probe
from wm_agent.agents_probe import Catalog

INIT = {
    "commands": [{"name": "compact", "description": "Compact the conversation"}],
    "models": [
        {"value": "default", "resolvedModel": "claude-opus-5-5",
         "displayName": "Default (recommended)", "description": "Opus for everything",
         "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high"]},
        {"value": "haiku", "resolvedModel": "claude-haiku-4-5", "displayName": "Haiku",
         "supportsEffort": False, "supportedEffortLevels": ["low"]},
    ],
    "account": {"email": "user@example.com", "organization": "Example Org",
                "subscriptionType": "max"},
    "pid": 4242, "claude_code_version": "2.1.337",
}

ANSWERING = """
import json, os, sys
with open(os.environ["PROBE_RECORD"], "w") as out:
    json.dump({"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd()}, out)
line = sys.stdin.readline()
request = json.loads(line)
print(json.dumps({"type": "system", "subtype": "hook_started"}), flush=True)
print(json.dumps({"type": "control_response", "response": {
    "subtype": "success", "request_id": request["request_id"],
    "response": json.loads(os.environ["PROBE_INIT"])}}), flush=True)
sys.stdin.read()
"""

HANGING = """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
while True:
    time.sleep(1)
"""


@pytest.fixture(autouse=True)
def fresh_failure_log(monkeypatch):
    monkeypatch.setattr(agents_probe, "FAILURES", agents_probe.FailureLog())


def fake_claude(tmp_path, body):
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    script = folder / "claude"
    script.write_text(f"#!{sys.executable}\n{body}")
    script.chmod(0o755)
    return {"PATH": f"{folder}:/usr/bin:/bin", "PROBE_RECORD": str(tmp_path / "record.json"),
            "PROBE_INIT": json.dumps(INIT)}


def test_probe_reads_initialize(tmp_path):
    env = fake_claude(tmp_path, ANSWERING)
    result = agents_probe.probe_claude(env=env, cwd=tmp_path)
    assert result == {
        "agent": "claude", "version": "2.1.337", "signed_in": True,
        "models": [{"value": "default", "label": "Default (recommended)",
                    "efforts": ["low", "medium", "high"]},
                   {"value": "haiku", "label": "Haiku", "efforts": []}],
        "default_model": "default",
        "resolved": {"default": "claude-opus-5-5", "haiku": "claude-haiku-4-5"}}
    assert "example" not in json.dumps(result).lower()
    record = json.loads((tmp_path / "record.json").read_text())
    assert record["argv"] == ["-p", "--input-format", "stream-json", "--output-format",
                              "stream-json", "--verbose"]
    assert os.path.realpath(record["cwd"]) == os.path.realpath(tmp_path)


def test_probe_keeps_only_well_formed_models(tmp_path):
    # core refuses a whole heartbeat over one bad label or effort list
    env = fake_claude(tmp_path, ANSWERING)
    env["PROBE_INIT"] = json.dumps({**INIT, "models": [
        {"value": "", "displayName": "Empty"}, {"value": 7}, {"displayName": "No value"},
        "opus",
        {"value": "sonnet", "displayName": 3, "supportsEffort": True,
         "supportedEffortLevels": ["low", 2, None, "high"]},
        {"value": "haiku", "supportsEffort": True},
        {"value": "fable", "supportsEffort": True, "supportedEffortLevels": "high"}]})
    result = agents_probe.probe_claude(env=env, cwd=tmp_path)
    assert result["models"] == [{"value": "sonnet", "label": "sonnet", "efforts": ["low", "high"]},
                                {"value": "haiku", "label": "haiku", "efforts": []},
                                {"value": "fable", "label": "fable", "efforts": []}]
    assert result["default_model"] == "sonnet"


def test_the_default_alias_points_at_the_model_it_resolves_to(tmp_path):
    # the fronts show "Opus 5.5" picked instead of a second entry for the same model
    env = fake_claude(tmp_path, ANSWERING)
    env["PROBE_INIT"] = json.dumps({**INIT, "models": [
        {**INIT["models"][0], "isDefault": True},
        {"value": "opus", "displayName": "Opus 5.5", "resolvedModel": "claude-opus-5-5"},
        {**INIT["models"][1]}]})
    result = agents_probe.probe_claude(env=env, cwd=tmp_path)
    assert result["default_model"] == "opus"
    # the alias stays listed: a row that started on it still resumes
    assert [model["value"] for model in result["models"]] == ["default", "opus", "haiku"]


def test_probe_without_account_is_signed_out(tmp_path):
    env = fake_claude(tmp_path, ANSWERING)
    env["PROBE_INIT"] = json.dumps({**INIT, "account": {}, "models": [
        {**INIT["models"][1]}, {**INIT["models"][0], "isDefault": True}]})
    result = agents_probe.probe_claude(env=env, cwd=tmp_path)
    assert result["signed_in"] is False
    assert result["default_model"] == "default"


def test_probe_strips_key_and_times_out(tmp_path, monkeypatch):
    env = fake_claude(tmp_path, ANSWERING)
    env["ANTHROPIC_API_KEY"] = "sk-test-not-a-key"
    env["CLAUDECODE"] = "1"
    assert agents_probe.probe_claude(env=env, cwd=tmp_path) is not None
    seen = json.loads((tmp_path / "record.json").read_text())["env"]
    assert "ANTHROPIC_API_KEY" not in seen and "CLAUDECODE" not in seen
    assert seen["WM_BRIDGED"] == "1"
    assert agents_probe.probe_claude(env=env, cwd=tmp_path, api_key=True) is not None
    seen = json.loads((tmp_path / "record.json").read_text())["env"]
    assert seen["ANTHROPIC_API_KEY"] == "sk-test-not-a-key"

    monkeypatch.setattr(agents_probe, "TERM_GRACE_SECONDS", 0.2)
    hanging = fake_claude(tmp_path, HANGING)
    started = []

    def popen(*args, **kwargs):
        started.append(agents_probe.subprocess.Popen(*args, **kwargs))
        return started[-1]

    began = time.monotonic()
    assert agents_probe.probe_claude(env=hanging, cwd=tmp_path, popen=popen,
                                     timeout=0.5) is None
    assert time.monotonic() - began < 5
    assert started[0].poll() is not None


def test_probe_of_a_missing_claude_is_none(tmp_path):
    assert agents_probe.probe_claude(env={"PATH": str(tmp_path)}, cwd=tmp_path) is None


ENTRY = {"agent": "claude", "version": "2.1.337", "signed_in": True,
         "models": [{"value": "opus", "label": "Opus", "efforts": ["low", "high"]},
                    {"value": "haiku", "label": "Haiku", "efforts": []}],
         "default_model": "opus"}


def test_failed_probe_keeps_catalog(tmp_path):
    path = tmp_path / "agents.json"
    path.write_text(json.dumps([ENTRY]))
    catalog = Catalog(path, {"claude": (lambda _: None, lambda: "2.1.338")})
    assert catalog.current() == [ENTRY]
    assert catalog.refresh_if_due(0.0) is False
    assert catalog.current() == [ENTRY]
    assert json.loads(path.read_text()) == [ENTRY]
    assert catalog.models("claude") == ("opus", "haiku")
    assert catalog.efforts("claude", "opus") == ("low", "high")
    assert catalog.efforts("claude", "haiku") == ()
    assert catalog.models("codex") == ()


def test_catalog_before_any_probe_is_empty(tmp_path):
    catalog = Catalog(tmp_path / "agents.json", {"claude": (lambda _: None, lambda: None)})
    assert catalog.current() == [] and catalog.models("claude") == ()
    (tmp_path / "agents.json").write_text("not json")
    assert Catalog(tmp_path / "agents.json",
                   {"claude": (lambda _: None, lambda: None)}).current() == []


def test_probe_again_when_version_changes(tmp_path):
    path = tmp_path / "agents.json"
    versions = ["2.1.337"]
    probes = []

    def probe(version):
        probes.append(version)
        return {**ENTRY, "version": versions[0]}

    catalog = Catalog(path, {"claude": (probe, lambda: versions[0])})
    assert catalog.refresh_if_due(0.0) is True
    assert json.loads(path.read_text()) == [ENTRY]
    assert catalog.refresh_if_due(10.0) is False
    assert catalog.refresh_if_due(agents_probe.VERSION_CHECK_SECONDS) is False
    versions[0] = "2.1.338"
    assert catalog.refresh_if_due(agents_probe.VERSION_CHECK_SECONDS + 10) is False
    assert catalog.refresh_if_due(2 * agents_probe.VERSION_CHECK_SECONDS) is True
    assert probes == ["2.1.337", "2.1.338"]
    assert catalog.current()[0]["version"] == "2.1.338"


def test_a_failed_probe_is_tried_again_at_the_next_check(tmp_path):
    # with nothing to offer, every minute; with a cached list, at the hourly check
    answers = [None, None, ENTRY]
    empty = Catalog(tmp_path / "empty.json",
                    {"claude": (lambda _: answers.pop(0), lambda: "2.1.337")})
    assert empty.refresh_if_due(0.0) is False
    assert empty.refresh_if_due(agents_probe.RETRY_SECONDS - 1) is False
    assert answers == [None, ENTRY]
    assert empty.refresh_if_due(agents_probe.RETRY_SECONDS) is False
    assert empty.refresh_if_due(2 * agents_probe.RETRY_SECONDS) is True
    assert empty.current() == [ENTRY]
    assert empty.refresh_if_due(3 * agents_probe.RETRY_SECONDS) is False

    path = tmp_path / "cached.json"
    path.write_text(json.dumps([ENTRY]))
    probes = []
    cached = Catalog(path, {"claude": (lambda _: probes.append(1), lambda: "2.1.337")})
    assert cached.refresh_if_due(0.0) is False
    assert cached.refresh_if_due(agents_probe.RETRY_SECONDS) is False
    assert cached.refresh_if_due(agents_probe.VERSION_CHECK_SECONDS) is False
    assert probes == [1, 1]


def test_an_answer_without_models_logs_why_without_content(tmp_path, caplog):
    env = fake_claude(tmp_path, ANSWERING)
    env["PROBE_INIT"] = json.dumps({**INIT, "models": []})
    with caplog.at_level(logging.WARNING, logger="wm.agents"):
        assert agents_probe.probe_claude(env=env, cwd=tmp_path) is None
    assert "no models in the answer" in caplog.text
    assert "example" not in caplog.text.lower()


ERRORING = """
import json, sys
request = json.loads(sys.stdin.readline())
print(json.dumps({"type": "control_response", "response": {
    "subtype": "error", "request_id": request["request_id"],
    "error": "not signed in as user@example.com"}}), flush=True)
sys.stdin.read()
"""


def test_an_error_answer_logs_why_without_content(tmp_path, caplog):
    env = fake_claude(tmp_path, ERRORING)
    with caplog.at_level(logging.WARNING, logger="wm.agents"):
        assert agents_probe.probe_claude(env=env, cwd=tmp_path) is None
    assert "initialize answered with an error" in caplog.text
    assert "no models" not in caplog.text
    assert "example" not in caplog.text.lower() and "signed in" not in caplog.text


def test_a_failure_is_logged_once_until_it_changes_or_ends(tmp_path, caplog):
    erroring = fake_claude(tmp_path, ERRORING)
    with caplog.at_level(logging.INFO, logger="wm.agents"):
        for _ in range(3):
            assert agents_probe.probe_claude(env=erroring, cwd=tmp_path) is None
        assert agents_probe.probe_claude(env={"PATH": str(tmp_path / "none")},
                                         cwd=tmp_path) is None
        assert agents_probe.probe_claude(env=erroring, cwd=tmp_path) is None
        (tmp_path / "ok").mkdir()
        answering = fake_claude(tmp_path / "ok", ANSWERING)
        assert agents_probe.probe_claude(env=answering, cwd=tmp_path) is not None
        assert agents_probe.probe_claude(env=answering, cwd=tmp_path) is not None
        assert agents_probe.probe_claude(env=erroring, cwd=tmp_path) is None
    messages = [record.getMessage() for record in caplog.records]
    assert messages == ["model probe: initialize answered with an error",
                        "model probe: claude did not start (FileNotFoundError)",
                        "model probe: initialize answered with an error",
                        "model probe: answered again",
                        "model probe: initialize answered with an error"]


GRANDCHILD = """
import os, signal, subprocess, sys, time
if os.environ.get("PROBE_IGNORE_TERM") == "all":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
grandchild = ("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
              "time.sleep(60)") if os.environ.get("PROBE_IGNORE_TERM") else "import time; time.sleep(60)"
child = subprocess.Popen([sys.executable, "-c", grandchild])
with open(os.environ["PROBE_RECORD"], "w") as out:
    out.write(str(child.pid))
time.sleep(60)
"""


@pytest.mark.parametrize("ignore", [None, "grandchild", "all"])
def test_a_timed_out_probe_kills_its_group(tmp_path, monkeypatch, ignore):
    # None: SIGTERM ends both; "grandchild": the grandchild outlives SIGTERM and the last
    # SIGKILL to the group ends it; "all": the whole group ignores SIGTERM, so SIGKILL ends it
    monkeypatch.setattr(agents_probe, "TERM_GRACE_SECONDS", 0.2)
    env = fake_claude(tmp_path, GRANDCHILD)
    if ignore:
        env["PROBE_IGNORE_TERM"] = ignore
    started = []

    def popen(*args, **kwargs):
        started.append(agents_probe.subprocess.Popen(*args, **kwargs))
        return started[-1]

    began = time.monotonic()
    assert agents_probe.probe_claude(env=env, cwd=tmp_path, popen=popen, timeout=1.0) is None
    assert time.monotonic() - began < 5
    assert started[0].returncode == (-9 if ignore == "all" else -15)
    grandchild = int((tmp_path / "record.json").read_text())
    for _ in range(50):
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.kill(grandchild, 9)
        raise AssertionError("the grandchild outlived the probe")


@pytest.mark.parametrize(("out", "version"), [("2.1.337 (Claude Code)\n", "2.1.337"),
                                              ("garbage\n", None)])
def test_claude_version(tmp_path, out, version):
    env = fake_claude(tmp_path, f"print({out!r}, end='')")
    assert agents_probe.claude_version(env) == version


def test_the_heartbeat_entry_leaves_out_the_resolved_ids_the_adapter_maps(tmp_path):
    path = tmp_path / "agents.json"
    resolved = {"opus": "claude-opus-5-5"}
    catalog = Catalog(path, {"claude": (lambda _: {**ENTRY, "resolved": resolved},
                                        lambda: "2.1.337")})
    assert catalog.table("claude") == ()
    assert catalog.refresh_if_due(0.0) is True
    assert catalog.current() == [ENTRY]
    assert catalog.table("claude") == ({"value": "opus", "resolvedModel": "claude-opus-5-5"},
                                       {"value": "haiku"})
    assert catalog.table("codex") == ()
    again = Catalog(path, {"claude": (lambda _: None, lambda: None)})
    assert again.current() == [ENTRY] and again.table("claude")[0]["resolvedModel"] == \
        "claude-opus-5-5"


def test_each_agent_probes_on_its_own(tmp_path):
    """A failed or unchanged probe of one agent keeps its entry; the other's answer lands."""
    path = tmp_path / "agents.json"
    other = {**ENTRY, "agent": "other", "version": "1.0.0"}
    gone = {**ENTRY, "agent": "gone"}
    path.write_text(json.dumps([gone, ENTRY]))
    answers = {"claude": [None], "other": [other]}
    catalog = Catalog(path, {"claude": (lambda _: answers["claude"].pop(0), lambda: "2.1.337"),
                             "other": (lambda _: answers["other"].pop(0), lambda: "1.0.0")})
    # an agent the registry no longer has is dropped from the cache
    assert catalog.current() == [ENTRY]
    assert catalog.refresh_if_due(0.0) is True
    assert catalog.current() == [ENTRY, other]
    assert json.loads(path.read_text()) == [ENTRY, other]
    assert catalog.models("other") == ("opus", "haiku")
    # Claude has not answered yet, so it is asked again at the next check; `other` is not
    answers["claude"].append({**ENTRY, "version": "2.1.338"})
    assert catalog.refresh_if_due(agents_probe.VERSION_CHECK_SECONDS) is True
    assert catalog.current()[0]["version"] == "2.1.338" and answers["other"] == []


def test_an_agent_that_never_answers_keeps_its_own_clock(tmp_path):
    """Codex without models is asked every minute; Claude's version stays an hourly check."""
    checks = {"claude": [], "codex": []}
    catalog = Catalog(tmp_path / "agents.json", {
        "claude": (lambda _: ENTRY, lambda: checks["claude"].append(1) or "2.1.337"),
        "codex": (lambda _: None, lambda: checks["codex"].append(1) or "0.151.0")})
    progress = []
    assert catalog.refresh_if_due(0.0, lambda: progress.append(1)) is True
    assert progress == [1, 1, 1, 1]  # after each version check and each probe
    for minute in range(1, 6):
        catalog.refresh_if_due(minute * agents_probe.RETRY_SECONDS)
    assert len(checks["claude"]) == 1 and len(checks["codex"]) == 6
    catalog.refresh_if_due(agents_probe.VERSION_CHECK_SECONDS)
    assert len(checks["claude"]) == 2


CODEX_MODELS = {"data": [
    {"id": "gpt-5.6-luna", "model": "gpt-5.6-luna", "displayName": "GPT-5.6-Luna",
     "hidden": False, "isDefault": False,
     "supportedReasoningEfforts": [{"reasoningEffort": "low", "description": "fast"},
                                   {"reasoningEffort": "high", "description": "deep"}]},
    {"id": "gpt-5.5-codex", "model": "gpt-5.5-codex", "displayName": "GPT-5.5 Codex",
     "hidden": False, "isDefault": True, "supportedReasoningEfforts": []},
    {"id": "secret", "model": "secret", "displayName": "Hidden", "hidden": True,
     "supportedReasoningEfforts": []}], "nextCursor": None}


def test_codex_probe_reads_models(tmp_path, monkeypatch):
    from tests.fakes_codex import FIXTURES, FakeCodex
    from wm_agent import devrecord
    from wm_agent.adapters import codex_launch, registry
    from wm_agent.config import AgentConfig

    # the recorded model list, then the recorded account read, from one app-server
    header, models = devrecord.load(FIXTURES / "model-list.jsonl")
    _, account = devrecord.load(FIXTURES / "account-read.jsonl")
    cut = next(i for i, r in enumerate(models) if r.get("eof"))
    asked = [r for r in account if '"method":"account/read"' in r.get("line", "")
             or r.get("line", "").startswith('{"id":2,"result"')]
    for record in asked:  # the account read is this run's request 3
        record["line"] = record["line"].replace('{"id":2,', '{"id":3,', 1)
    for record in models:  # the probe asks for a page of 200 models
        if "line" in record:
            record["line"] = record["line"].replace(
                '"method":"model/list","params":{}', '"method":"model/list","params":{"limit":200}')
    fake = FakeCodex(tmp_path / "fake", [{"header": header}, *models[:cut], *asked,
                                         *models[cut:]])
    home = tmp_path / "codex-home"
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=(), codex_homes=(home,))
    env = {"PATH": str(fake.directory), "OPENAI_API_KEY": "sk-1", "CODEX_API_KEY": "sk-2"}
    monkeypatch.setattr(codex_launch, "version", lambda env: None)  # the fake has no --version
    entry = registry.catalog_entry(registry.AGENTS["codex"], env=env, cwd=tmp_path,
                                   config=config, version=None)
    assert fake.mismatches() == []
    kind = registry.AGENTS["codex"]
    assert entry == {"agent": "codex", "version": None, "signed_in": True,
                     "models": [{"value": "gpt-5.6-luna", "label": "GPT-5.6-Luna",
                                 "efforts": ["low", "medium", "high", "xhigh", "max"]}],
                     "default_model": "gpt-5.6-luna", "modes": list(kind.modes),
                     "capabilities": dict(kind.capabilities)}

    calls = []

    def run(argv, **kwargs):
        calls.append({"argv": argv, **kwargs})
        return [CODEX_MODELS, {"account": None, "requiresOpenaiAuth": True}]

    entry = codex_launch.probe(env=env, cwd=tmp_path, config=config, run=run,
                               version_of=lambda env: "0.151.0")
    assert entry == {"agent": "codex", "version": "0.151.0", "signed_in": False,
                     "models": [{"value": "gpt-5.6-luna", "label": "GPT-5.6-Luna",
                                 "efforts": ["low", "high"]},
                                {"value": "gpt-5.5-codex", "label": "GPT-5.5 Codex",
                                 "efforts": []}],
                     "default_model": "gpt-5.5-codex"}
    (call,) = calls
    assert call["argv"] == ["codex", "app-server"] and call["env"]["CODEX_HOME"] == str(home)
    assert "OPENAI_API_KEY" not in call["env"] and "CODEX_API_KEY" not in call["env"]


def test_codex_probe_failure_keeps_catalog(tmp_path):
    from wm_agent.adapters import codex_launch
    from wm_agent.adapters.jsonrpc import JsonRpcError
    from wm_agent.config import AgentConfig

    config = AgentConfig(roots=(tmp_path,), forbidden_modes=(), codex_homes=(tmp_path,))
    for answers in ([JsonRpcError(None, -32001, "timeout")] * 2,
                    [{"data": [], "nextCursor": None}, {"account": None}]):
        assert codex_launch.probe(env={}, cwd=tmp_path, config=config,
                                  run=lambda argv, answers=answers, **kw: answers,
                                  version_of=lambda env: None) is None
    path = tmp_path / "agents.json"
    cached = {"agent": "codex", "version": "0.151.0", "signed_in": True,
              "models": [{"value": "gpt-5.5-codex", "label": "GPT-5.5 Codex", "efforts": []}],
              "default_model": "gpt-5.5-codex"}
    path.write_text(json.dumps([cached]))
    catalog = Catalog(path, {"codex": (lambda _: None, lambda: "0.152.0")})
    assert catalog.refresh_if_due(0.0) is False
    assert catalog.current() == [cached] and catalog.models("codex") == ("gpt-5.5-codex",)


@pytest.mark.parametrize(("out", "version"), [("codex-cli 0.151.0\n", "0.151.0"),
                                              ("garbage\n", None)])
def test_codex_version(tmp_path, out, version):
    from wm_agent.adapters import codex_launch
    folder = tmp_path / "codex-bin"
    folder.mkdir()
    script = folder / "codex"
    script.write_text(f"#!{sys.executable}\nprint({out!r}, end='')")
    script.chmod(0o755)
    assert codex_launch.version({"PATH": str(folder)}) == version


# --- ACP agents ---------------------------------------------------------------------------------

ACP_SID = "00000000-0000-4000-8000-000000000001"
ACP_INIT_RESULT = {
    "protocolVersion": 1,
    "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"fork": {}, "resume": {}}},
    "authMethods": [{"id": "api_key", "name": "Provider API key"}],
}
ACP_OPTIONS = [
    {"id": "edit_approval_policy", "name": "Edit approval", "category": "mode", "type": "select",
     "currentValue": "ask", "options": [{"value": "ask", "name": "Ask"},
                                        {"value": "session", "name": "Session"}]},
    {"id": "model", "name": "Model", "category": "model", "type": "select",
     "currentValue": "openrouter:b", "options": [
         {"value": "openrouter:a", "name": "Model A"},
         {"group": "more", "name": "More", "options": [{"value": "openrouter:b"}]},
         {"value": "", "name": "Empty"}]},
    {"id": "reasoning_effort", "name": "Reasoning effort", "category": "thought_level",
     "type": "select", "currentValue": "medium",
     "options": [{"value": "low", "name": "Low"}, {"value": "medium", "name": "Medium"}]},
]


def _acp_script(probe_dir, new_answer: dict | None):
    """`initialize`, then `session/new` in the probe's folder answered with `new_answer` (none
    when None), then the end of the client's input, as a fake ACP agent plays them."""
    from tests.fakes_acp import expect, out, request, result, update
    from wm_agent import cli

    initialize = {"protocolVersion": 1,
                  "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                         "terminal": False},
                  "clientInfo": {"name": "mooring", "version": cli.agent_version()}}
    records = [{"header": {"agent": "hermes", "cli_version": "0.23.4",
                           "ignore_keys": ["clientInfo"]}},
               expect(request(1, "initialize", initialize)), out(result(1, ACP_INIT_RESULT)),
               expect(request(2, "session/new", {"cwd": str(probe_dir), "mcpServers": []}))]
    if new_answer is not None:
        records += [out(new_answer),
                    out(update(ACP_SID, sessionUpdate="available_commands_update",
                               availableCommands=[]))]
    return [*records, {"dir": "in", "eof": True}, {"exit": 0}]


def _acp_profile(fake):
    import dataclasses

    from wm_agent.adapters.acp_profiles import PROFILES
    return dataclasses.replace(PROFILES["hermes"], program=str(fake.executable))


def test_acp_probe_reads_config_options(tmp_path):
    from tests.fakes_acp import FakeAcp, result
    from wm_agent.adapters import acp_profiles

    state = tmp_path / "state"
    probe_dir = state / "probe" / "hermes"
    fake = FakeAcp(tmp_path / "fake", _acp_script(probe_dir, result(
        2, {"sessionId": ACP_SID, "configOptions": ACP_OPTIONS})), program="hermes")
    profile = _acp_profile(fake)
    entry = agents_probe.probe_acp(profile, env={"PATH": os.environ["PATH"]}, state_dir=state,
                                   version_of=lambda env: "0.23.4")
    assert fake.mismatches() == []
    assert fake.started_with() == ["acp"]
    assert [json.loads(line)["method"] for line in fake.received()] == ["initialize",
                                                                        "session/new"]
    assert probe_dir.is_dir() and (probe_dir.stat().st_mode & 0o777) == 0o700
    efforts = ["low", "medium"]
    seen = {**ACP_INIT_RESULT, "configOptions": ACP_OPTIONS}
    assert entry == {"agent": "hermes", "version": "0.23.4", "signed_in": True,
                     "models": [{"value": "openrouter:a", "label": "Model A", "efforts": efforts},
                                {"value": "openrouter:b", "label": "openrouter:b",
                                 "efforts": efforts}],
                     "default_model": "openrouter:b", "modes": ["ask", "auto_edit", "full"],
                     "capabilities": acp_profiles.capabilities(profile, seen)}
    assert entry["capabilities"]["live_model"] and entry["capabilities"]["resume"]


def test_acp_probe_env_strips_keys_and_session_identity(tmp_path):
    import dataclasses

    from wm_agent.adapters.acp_profiles import PROFILES
    from wm_agent.bridge import SESSION_SCOPED

    calls = []

    def run(argv, **kwargs):
        calls.append({"argv": argv, **kwargs})
        return [ACP_INIT_RESULT, {"sessionId": ACP_SID, "configOptions": ACP_OPTIONS}]

    profile = dataclasses.replace(PROFILES["opencode"], strip=("GEMINI_API_KEY",),
                                  set_env={"OPENCODE_X": "1"})
    env = {"PATH": "/bin", "OPENAI_API_KEY": "sk-1", "ANTHROPIC_API_KEY": "sk-2",
           "CODEX_API_KEY": "sk-3", "CODEX_HOME": "/c", "GEMINI_API_KEY": "g",
           **{name: "outer" for name in SESSION_SCOPED}}
    entry = agents_probe.probe_acp(profile, env=env, state_dir=tmp_path, run=run,
                                   version_of=lambda env: None)
    assert entry["signed_in"] is True and entry["modes"] == ["ask", "auto_edit", "plan", "full"]
    (call,) = calls
    assert call["argv"] == ["opencode", "acp"] and call["cwd"] == tmp_path / "probe" / "opencode"
    assert call["env"] == {"PATH": "/bin", "OPENCODE_X": "1", "WM_BRIDGED": "1"}
    assert call["with_version"] is True and call["handshake"] == []
    assert [method for method, _ in call["requests"]] == ["initialize", "session/new"]


def test_probe_sends_no_prompt_and_times_out(tmp_path):
    from tests.fakes_acp import FakeAcp

    state = tmp_path / "state"
    fake = FakeAcp(tmp_path / "fake", _acp_script(state / "probe" / "hermes", None),
                   program="hermes")
    started = time.monotonic()
    entry = agents_probe.probe_acp(_acp_profile(fake), env={"PATH": os.environ["PATH"]},
                                   state_dir=state, version_of=lambda env: "0.23.4", timeout=1.0)
    assert entry is None and time.monotonic() - started < 5
    assert all(json.loads(line)["method"] != "session/prompt" for line in fake.received())
    # a failed probe keeps the last catalog
    path = tmp_path / "agents.json"
    cached = {"agent": "hermes", "version": "0.23.4", "signed_in": True,
              "models": [{"value": "m", "label": "M", "efforts": []}], "default_model": "m"}
    path.write_text(json.dumps([cached]))
    catalog = Catalog(path, {"hermes": (lambda _: entry, lambda: "0.23.5")})
    assert catalog.refresh_if_due(0.0) is False and catalog.current() == [cached]


def test_auth_required_is_signed_out(tmp_path):
    from tests.fakes_acp import FakeAcp, failure

    state = tmp_path / "state"
    fake = FakeAcp(tmp_path / "fake", _acp_script(
        state / "probe" / "hermes", failure(2, -32000, "Authentication required")),
        program="hermes")
    entry = agents_probe.probe_acp(_acp_profile(fake), env={"PATH": os.environ["PATH"]},
                                   state_dir=state, version_of=lambda env: "0.23.4")
    assert fake.mismatches() == []
    assert entry["signed_in"] is False and entry["models"] == []
    assert entry["default_model"] is None and entry["version"] == "0.23.4"
    # any other refusal of session/new is no answer
    other = FakeAcp(tmp_path / "other", _acp_script(
        state / "probe" / "hermes", failure(2, -32603, "Internal error")), program="hermes")
    assert agents_probe.probe_acp(_acp_profile(other), env={"PATH": os.environ["PATH"]},
                                  state_dir=state, version_of=lambda env: "0.23.4") is None


def test_old_version_is_signed_out(tmp_path):
    from wm_agent.adapters import acp_profiles
    from wm_agent.adapters.acp_profiles import PROFILES

    def run(argv, **kwargs):
        raise AssertionError("an agent below its minimum version is not started")

    hermes = PROFILES["hermes"]
    entry = agents_probe.probe_acp(hermes, env={}, state_dir=tmp_path, run=run,
                                   version_of=lambda env: "0.22.9")
    assert entry == {"agent": "hermes", "version": "0.22.9", "signed_in": False, "models": [],
                     "default_model": None, "modes": ["ask", "auto_edit", "full"],
                     "capabilities": acp_profiles.capabilities(hermes, None)}
    for version, below in (("0.23.4", False), ("0.23.10", False), ("1.0.0", False),
                           ("0.9.99", True), (None, False)):
        assert agents_probe.below_min_version(hermes, version) is below, version


@pytest.mark.parametrize(("out", "version"), [("hermes-agent 0.23.4 (build 7)\n", "0.23.4"),
                                              ("garbage\n", None)])
def test_acp_version(tmp_path, out, version):
    import dataclasses

    from wm_agent.adapters.acp_profiles import PROFILES
    folder = tmp_path / "acp-bin"
    folder.mkdir()
    script = folder / "hermes"
    script.write_text(f"#!{sys.executable}\nimport sys\nassert sys.argv[1:] == ['--version']\n"
                      f"print({out!r}, end='')")
    script.chmod(0o755)
    profile = dataclasses.replace(PROFILES["hermes"], program=str(script))
    assert agents_probe.acp_version(profile, {"PATH": str(folder)}) == version


def test_a_signed_out_agent_is_probed_again_at_each_retry(tmp_path):
    """Installed first and signed in later: the entry follows at the next signed-out check,
    though the version did not change; a signed-in entry waits for the hourly check."""
    signed_out = {**ENTRY, "signed_in": False, "models": [], "default_model": None}
    answers = [signed_out, signed_out, ENTRY]
    probes = []

    def probe(version):
        probes.append(version)
        return answers.pop(0)

    catalog = Catalog(tmp_path / "agents.json", {"claude": (probe, lambda: "2.1.337")})
    out_period = agents_probe.SIGNED_OUT_SECONDS
    assert agents_probe.RETRY_SECONDS < out_period < agents_probe.VERSION_CHECK_SECONDS
    assert catalog.refresh_if_due(0.0) is True
    # not started again each minute while it stays signed out
    assert catalog.refresh_if_due(agents_probe.RETRY_SECONDS) is False
    assert catalog.refresh_if_due(out_period) is True
    assert catalog.current() == [signed_out]
    assert catalog.refresh_if_due(2 * out_period) is True
    assert catalog.current() == [ENTRY]
    assert catalog.refresh_if_due(3 * out_period) is False
    assert probes == ["2.1.337"] * 3
    # a cached signed-out entry counts as none, so it is not left for an hour
    path = tmp_path / "cached.json"
    path.write_text(json.dumps([signed_out]))
    again = Catalog(path, {"claude": (lambda version: ENTRY, lambda: "2.1.337")})
    assert again.refresh_if_due(0.0) is True and again.current() == [ENTRY]


def test_the_version_runs_once_per_probe(tmp_path, monkeypatch):
    """The catalog's version check is the probe's version: no second `--version`."""
    import dataclasses

    from wm_agent.adapters import registry
    from wm_agent.config import AgentConfig
    calls = []

    def version(env):
        calls.append(1)
        return "0.22.0"

    def second(profile, env):
        raise AssertionError("the probe ran --version again")

    monkeypatch.setattr(agents_probe, "acp_version", second)
    kind = dataclasses.replace(registry.kind("hermes"), version=version)
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=())
    catalog = Catalog(tmp_path / "agents.json", {"hermes": (
        lambda version: registry.catalog_entry(kind, env={}, cwd=tmp_path, config=config,
                                               version=version),
        lambda: kind.version({}))})
    assert catalog.refresh_if_due(0.0) is True
    assert calls == [1]
    assert catalog.current()[0]["version"] == "0.22.0"


def test_a_probe_folder_that_cannot_be_made_is_no_answer(tmp_path):
    from wm_agent.adapters.acp_profiles import PROFILES

    def run(argv, **kwargs):
        raise AssertionError("no folder, no probe")

    blocked = tmp_path / "state"
    blocked.mkdir()
    (blocked / "probe").write_text("a file where the folder goes")
    assert agents_probe.probe_acp(PROFILES["hermes"], env={}, state_dir=blocked, run=run,
                                  version_of=lambda env: "0.23.4") is None
