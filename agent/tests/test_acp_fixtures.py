"""The ACP fixtures, one folder per agent and version: every line is JSON-RPC 2.0 with the methods
and values the ACP schema names, no line holds a value the redactor would change, every recorder
script drives the requests its fixture holds, and the fake replays each fixture."""
import json
import re
from pathlib import Path

import pytest

from tests.fakes_acp import (
    FIXTURES,
    RECORD_SCRIPTS,
    FakeAcp,
    replay_as_client,
    shows_command_gate,
)
from tests.fixture_leaks import home_and_login, unredacted
from wm_agent import devrecord
from wm_agent.adapters import acp_items
from wm_agent.devrecord import Redactor

# The agents Mooring runs over ACP and the version each one's fixtures are for.
AGENTS = {"hermes": "0.23.4", "agy": "1.5.25", "opencode": "2.4.5"}
FILES = sorted(p for agent in AGENTS for p in (FIXTURES / agent).glob("*/*.jsonl"))
# What is recorded, one fixture each, for every agent.
EXPECTED = {
    "turn-edit-approved", "turn-edit-denied", "turn-cancel", "turn-failed", "turn-shell",
    "session-load", "set-config", "set-mode",
}
# What the ACP adapter makes of each `sessionUpdate` kind, and the kinds it ignores.
HANDLED_UPDATES = set(acp_items.HANDLED_UPDATES)
IGNORED_UPDATES = set(acp_items.IGNORED_UPDATES)
# Client to agent: requests and the one notification; agent to client: what Mooring leaves open
# (it advertises no file system and no terminal).
CLIENT_REQUESTS = {
    "initialize", "authenticate", "session/new", "session/load", "session/list",
    "session/resume", "session/fork", "session/prompt", "session/set_config_option",
    "session/set_mode",
}
# `$/cancel_request` is ACP's protocol-level cancel of a request, which either side may send
# (OpenCode 2.4.5 sends it for its own permission request once the client answered it).
CANCEL_REQUEST = "$/cancel_request"
CLIENT_NOTIFICATIONS = {"session/cancel", CANCEL_REQUEST}
AGENT_REQUESTS = {"session/request_permission"}
AGENT_NOTIFICATIONS = {"session/update", CANCEL_REQUEST}
TOOL_KINDS = {"read", "edit", "delete", "move", "search", "execute", "think", "fetch",
              "switch_mode", "other"}
TOOL_STATUSES = {"pending", "in_progress", "completed", "failed"}
OPTION_KINDS = {"allow_once", "allow_always", "reject_once", "reject_always"}
STOP_REASONS = {"end_turn", "max_tokens", "max_turn_requests", "refusal", "cancelled"}
# The ACP schema's categories; a custom one starts with an underscore.
CONFIG_CATEGORIES = {"mode", "model", "thought_level"}


def _names(paths) -> list[str]:
    return [f"{p.parent.parent.name}-{p.stem}" for p in paths]


def _lines(path: Path) -> list[tuple[str, dict]]:
    """The direction and JSON body of each line a fixture holds."""
    _, records = devrecord.load(path)
    return [(r["dir"], json.loads(r["line"])) for r in records if "line" in r]


def _shape_errors(direction: str, body, pending: dict) -> list[str]:
    """`pending` maps each side's open request ids to their methods."""
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
        return ["not a JSON-RPC 2.0 message"]
    mine, theirs = ("client", "agent") if direction == "in" else ("agent", "client")
    if "method" in body:
        requests, notifications = (CLIENT_REQUESTS, CLIENT_NOTIFICATIONS) if direction == "in" \
            else (AGENT_REQUESTS, AGENT_NOTIFICATIONS)
        errors = []
        if "id" in body:
            if body["method"] not in requests:
                errors.append(f"request {body['method']} is not one of this side's")
            if not isinstance(body["id"], (int, str)) or isinstance(body["id"], bool):
                errors.append("a request id is an integer or a string")
            pending[mine][json.dumps(body["id"])] = body["method"]
        elif body["method"] not in notifications:
            errors.append(f"notification {body['method']} is not one of this side's")
        if "params" in body and not isinstance(body["params"], dict):
            errors.append("params is an object")
        return errors
    if "id" not in body or ("result" in body) == ("error" in body):
        return ["an answer has an id and one of result and error"]
    if json.dumps(body["id"]) not in pending[theirs]:
        return [f"an answer to no open request {body['id']}"]
    del pending[theirs][json.dumps(body["id"])]
    error = body.get("error")
    if error is not None and not (isinstance(error.get("code"), int)
                                  and isinstance(error.get("message"), str)):
        return ["an error has an integer code and a message"]
    return []


def test_every_expected_fixture_is_there():
    for agent, version in AGENTS.items():
        folder = FIXTURES / agent
        assert [p.name for p in folder.iterdir()] == [version]
        assert {p.stem for p in (folder / version).glob("*.jsonl")} == EXPECTED
    assert sorted(p.name for p in FIXTURES.iterdir()) == sorted([*AGENTS, "record"])


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_every_line_is_jsonrpc_2(path):
    header, records = devrecord.load(path)
    assert header["agent"] == path.parent.parent.name and header["cli_version"] == AGENTS[
        header["agent"]]
    pending: dict[str, dict] = {"client": {}, "agent": {}}
    errors = []
    for number, (direction, body) in enumerate(_lines(path), 1):
        errors += [f"line {number}: {e}" for e in _shape_errors(direction, body, pending)]
    assert errors == []
    assert pending == {"client": {}, "agent": {}}, "requests without an answer"
    assert records[-1] == {"t": records[-1]["t"], "exit": 0}


def test_the_shape_check_catches_a_bad_line():
    pending: dict[str, dict] = {"client": {}, "agent": {}}
    assert _shape_errors("in", {"id": 1, "method": "initialize"}, pending)
    assert _shape_errors("in", {"jsonrpc": "2.0", "id": 1, "method": "thread/start"}, pending)
    assert _shape_errors("out", {"jsonrpc": "2.0", "id": 9, "result": {}}, pending)
    assert _shape_errors("out", {"jsonrpc": "2.0", "method": "turn/completed"}, pending)
    assert _shape_errors("out", {"jsonrpc": "2.0", "id": 1, "result": {}, "error": {}}, pending)


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_every_session_update_kind_is_known(path):
    kinds = {body["params"]["update"]["sessionUpdate"] for direction, body in _lines(path)
             if direction == "out" and body.get("method") == "session/update"}
    assert kinds <= HANDLED_UPDATES | IGNORED_UPDATES, kinds - HANDLED_UPDATES - IGNORED_UPDATES


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_values_are_the_acp_schema_s(path):
    """Tool kinds and statuses, option kinds, stop reasons and config categories are the schema's
    own, and every message is about one session."""
    sessions, found = set(), []
    for direction, body in _lines(path):
        params = body.get("params") or {}
        if "sessionId" in params:
            sessions.add(params["sessionId"])
        update = params.get("update", {})
        tool = update if update.get("sessionUpdate", "").startswith("tool_call") \
            else params.get("toolCall", {})
        found += [("kind", tool["kind"], TOOL_KINDS)] if "kind" in tool else []
        found += [("status", tool["status"], TOOL_STATUSES)] if "status" in tool else []
        found += [("option kind", o["kind"], OPTION_KINDS) for o in params.get("options", [])]
        result = body.get("result") or {}
        found += [("stop reason", result["stopReason"], STOP_REASONS)] \
            if "stopReason" in result else []
        found += [("category", o["category"], CONFIG_CATEGORIES)
                  for o in result.get("configOptions", [])]
        found += [("category", o["category"], CONFIG_CATEGORIES)
                  for o in update.get("configOptions", [])]
    assert [(what, value) for what, value, allowed in found if value not in allowed
            and not (what == "category" and value.startswith("_"))] == []
    assert len(sessions) == 1


def test_scripts_hold_a_recorder_script_each():
    for agent in AGENTS:
        scripts = sorted((RECORD_SCRIPTS / agent).glob("*.jsonl"))
        assert {p.stem for p in scripts} == EXPECTED
    assert sorted(p.name for p in RECORD_SCRIPTS.iterdir()) == sorted(AGENTS)


def _script(path: Path) -> tuple[list[str], list[dict]]:
    """The names a script's `# Set:` line asks for and its steps."""
    text = path.read_text(encoding="utf-8")
    comments = [line for line in text.splitlines() if line.startswith("#")]
    names = re.match(r"# Set: ([a-z_, ]+?)(?: \(|\.$)", next(c for c in comments
                                                              if c.startswith("# Set:")))
    steps = [json.loads(line) for line in text.splitlines() if not line.startswith("#")]
    return [n.strip() for n in names.group(1).split(",")], steps


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_each_recorder_script_drives_its_fixture(path):
    script = RECORD_SCRIPTS / path.parent.parent.name / path.name
    text = script.read_text(encoding="utf-8")
    names, steps = _script(script)
    assert all(isinstance(s, dict) for s in steps)
    assert steps[0]["method"] == "initialize" and steps[0]["jsonrpc"] == "2.0"
    assert unredacted(text) == []
    # The requests, notifications and answers the script sends are those the fixture's client
    # sends, in order; the answers an `$auto` step gives are the recorder's, not the script's.
    # An agent's modes are `session/set_config_option` or `session/set_mode`: either steps in.
    def same(method):
        return "session/set_config_option" if method == "session/set_mode" else method

    sent = [same(s.get("method", "answer")) for s in steps if "method" in s or "result" in s]
    held = [same(b.get("method", "answer")) for d, b in _lines(path) if d == "in"]
    if any("$auto" in s for s in steps):
        # the script's own answers, and any number more the `$auto` steps gave
        assert held.count("answer") >= sent.count("answer")
        sent, held = [s for s in sent if s != "answer"], [h for h in held if h != "answer"]
    assert sent == held
    # Every `${name}` is a `--set` value the script names or a value it saves.
    saved = {name for s in steps for name in s.get("$save", {})}
    used = set(re.findall(r"\$\{([a-z_0-9]+)\}", text))
    assert used - saved == set(names)
    # A session or thread list is limited to the throwaway folder.
    for s in steps:
        if s.get("method") == "session/list":
            assert s["params"] == {"cwd": "${cwd}"}


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_fixtures_hold_no_unredacted_values(path):
    text = path.read_text(encoding="utf-8")
    header, records = devrecord.load(path)
    assert unredacted(text, header.get("redacted_sha256", [])) == []
    home, login = home_and_login()
    redactor = Redactor(home=home, login=login)
    for record in records:
        if "line" in record:
            assert redactor.redact(record["line"]) == record["line"]


def test_the_leak_check_catches_what_the_redactor_must_remove():
    home, login = home_and_login()
    raw = json.dumps({"cwd": f"{home}/proj", "who": login, "title": "mail me: someone@example.com",
                      "mcpServers": [{"name": "m", "env": [{"name": "X", "value": "v"}],
                                      "headers": [{"name": "Authorization",
                                                   "value": "Bearer abcdef123456"}]}],
                      "_meta": {"apiKey": "opaque-value"}})
    assert len(unredacted(raw)) >= 4
    assert unredacted(Redactor(home=home, login=login).redact(raw)) == []


def _hand_written(path: Path) -> bool:
    return path.read_text(encoding="utf-8").startswith("# Hand-written")


# Hermes is not recorded yet: its fixtures are hand-written (docs/development.md).
HAND_WRITTEN_AGENTS = {"hermes"}


def _recording_param(path: Path, name: str):
    if path.parent.parent.name not in HAND_WRITTEN_AGENTS or not _hand_written(path):
        return pytest.param(path, id=name)
    reason = (f"{path.parent.parent.name}/{path.parent.name}/{path.name} is hand-written until the "
              "owner records it on a Mac with `mooring dev record` (docs/development.md)")
    return pytest.param(path, id=name, marks=pytest.mark.skip(reason=reason))


@pytest.mark.parametrize("path", [_recording_param(p, n) for p, n in zip(FILES, _names(FILES))])
def test_every_fixture_is_a_recording(path):
    header, _ = devrecord.load(path)
    assert "recorded_at" in header
    assert not _hand_written(path)


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_a_fixture_without_a_recording_says_so(path):
    header, _ = devrecord.load(path)
    if "recorded_at" not in header:
        assert path.read_text(encoding="utf-8").startswith("# Hand-written")


SHELL_FILES = [p for p in FILES if p.stem == "turn-shell"]


@pytest.mark.parametrize("path", SHELL_FILES, ids=_names(SHELL_FILES))
def test_a_hand_written_shell_fixture_raises_no_command_request(path):
    """A guess must not show an agent that asks before a shell command: a profile's
    `gates_commands: true` turns the warning off, so it needs a recording."""
    header, _ = devrecord.load(path)
    asks = [b for d, b in _lines(path) if d == "out" and b.get("method") == "session/request_permission"
            and b["params"]["toolCall"]["kind"] == "execute"]
    assert "recorded_at" in header or asks == []


def _shell_fixture(path: Path, *, recorded: bool, kind: str | None) -> Path:
    header = {"agent": "agy", "cli_version": "1.5.25"}
    if recorded:
        header["recorded_at"] = "2026-12-05T00:00:00Z"
    lines = [json.dumps({"header": header})]
    if kind:
        ask = {"jsonrpc": "2.0", "id": 0, "method": "session/request_permission",
               "params": {"sessionId": "s", "toolCall": {"toolCallId": "t", "kind": kind},
                          "options": []}}
        lines.append(json.dumps({"t": 0.1, "dir": "out", "line": json.dumps(ask)}))
    lines.append(json.dumps({"t": 0.2, "exit": 0}))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_only_a_recorded_execute_request_shows_a_command_gate(tmp_path):
    """The rule a profile follows: `gates_commands: true` needs `shows_command_gate(<its
    turn-shell fixture>)`."""
    assert shows_command_gate(_shell_fixture(tmp_path / "a", recorded=True, kind="execute"))
    assert not shows_command_gate(_shell_fixture(tmp_path / "b", recorded=False, kind="execute"))
    assert not shows_command_gate(_shell_fixture(tmp_path / "c", recorded=True, kind="edit"))
    assert not shows_command_gate(_shell_fixture(tmp_path / "d", recorded=True, kind=None))
    # the recordings: agy and OpenCode ask before a shell command
    assert {p.parent.parent.name: shows_command_gate(p) for p in SHELL_FILES} == {
        "hermes": False, "agy": True, "opencode": True}


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_the_fake_replays_each_fixture(tmp_path, path):
    fake = FakeAcp(tmp_path / "fake", path, program=path.parent.parent.name)
    _, records = devrecord.load(path)
    assert replay_as_client(fake, records) == 0
    assert fake.mismatches() == []
    assert fake.started_with() == ["acp"]
