"""The Codex fixtures beside the pinned schema: every line matches the schema, no line holds a
value the redactor would change, and the read fixtures replay through the one-shot helper."""
import json
from functools import cache
from pathlib import Path

import pytest

from tests.fakes_codex import FIXTURES, FakeCodex
from tests.fixture_leaks import home_and_login, unredacted
from tests.jsonschema_lite import Schema
from wm_agent import devrecord, oneshot
from wm_agent.devrecord import Redactor

# The one schema file kept per version: it holds every definition.
SCHEMA_FILE = FIXTURES / "schema" / "codex_app_server_protocol.schemas.json"
FILES = sorted(FIXTURES.glob("*.jsonl"))
# What is recorded, one fixture each.
EXPECTED = {
    "turn-command-approvals", "turn-file-change", "turn-question", "turn-interrupt",
    "turn-steer", "turn-failed-model", "model-list", "account-read", "rate-limits-read",
    "thread-read", "thread-list",
}
# Methods whose answer is not named after their params.
RESPONSES = {"account/rateLimits/read": "v2/GetAccountRateLimitsResponse"}


@cache
def _schema() -> Schema:
    return Schema(SCHEMA_FILE)


@cache
def _responses() -> dict[str, str]:
    """Method to the definition of its answer, for the client's and the server's requests."""
    schema = _schema()
    found = dict(RESPONSES)
    for requests in ("ClientRequest", "ServerRequest"):
        for variant in schema.root["definitions"][requests]["oneOf"]:
            method = variant["properties"]["method"]["enum"][0]
            ref = variant["properties"].get("params", {}).get("$ref")
            if ref and method not in found:
                name = ref.rsplit("/", 1)[1].replace("Params", "Response")
                for definition in (name, f"v2/{name}"):
                    if schema.has(definition):
                        found[method] = definition
                        break
    return found


def _answer_errors(method: str | None, body: dict) -> list[str]:
    if "error" in body:
        return _schema().errors(body, "JSONRPCError")
    if method not in _responses():
        return [f"no schema for the answer to {method}"]
    return _schema().errors(body["result"], _responses()[method])


def _line_errors(direction: str, body: dict, pending: dict) -> list[str]:
    """`pending` maps each side's open request ids to their methods."""
    if not isinstance(body, dict) or "jsonrpc" in body:
        return ["not a Codex message"]
    mine, theirs = ("client", "server") if direction == "in" else ("server", "client")
    if "method" in body:
        if "id" in body:
            pending[mine][json.dumps(body["id"])] = body["method"]
            kind = "ClientRequest" if direction == "in" else "ServerRequest"
        else:
            kind = "ClientNotification" if direction == "in" else "ServerNotification"
        return _schema().errors(body, kind)
    return _answer_errors(pending[theirs].pop(json.dumps(body.get("id")), None), body)


def _names(paths) -> list[str]:
    return [p.name for p in paths]


def test_every_expected_fixture_is_there():
    assert {p.stem for p in FILES} == EXPECTED
    assert [p.name for p in (FIXTURES / "schema").iterdir()] == [SCHEMA_FILE.name]


def test_each_fixture_has_a_recorder_script():
    scripts = sorted((FIXTURES.parent / "record").glob("*.jsonl"))
    assert {p.stem for p in scripts} == EXPECTED
    for path in scripts:
        text = path.read_text(encoding="utf-8")
        steps = [json.loads(line) for line in text.splitlines() if not line.startswith("#")]
        assert steps[0]["method"] == "initialize" and all(isinstance(s, dict) for s in steps)
        assert unredacted(text) == []


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_every_fixture_line_matches_the_schema(path):
    header, records = devrecord.load(path)
    assert header["agent"] == "codex" and header["cli_version"] == FIXTURES.name
    pending: dict[str, dict] = {"client": {}, "server": {}}
    errors = []
    for number, record in enumerate(records, 1):
        if "line" in record:
            found = _line_errors(record["dir"], json.loads(record["line"]), pending)
            errors += [f"record {number}: {e}" for e in found]
    assert errors == []
    assert pending == {"client": {}, "server": {}}, "requests without an answer"


def test_the_schema_check_catches_a_bad_line():
    pending: dict[str, dict] = {"client": {}, "server": {}}
    assert _line_errors("in", {"id": 1, "method": "turn/start", "params": {"input": []}},
                        pending)
    assert _line_errors("out", {"id": 1, "result": {"turn": {"id": "x"}}}, pending)
    assert _line_errors("out", {"method": "turn/completed", "params": {}}, pending)
    assert _line_errors("in", {"jsonrpc": "2.0", "method": "initialized"}, pending)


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
    raw = json.dumps({"account": {"email": "someone@example.com"}, "cwd": f"{home}/proj",
                      "who": login, "jwt": "eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl",
                      "accessToken": "opaque-value", "h": "Authorization: Basic dXNlcjpwYXNz",
                      "threadId": "019a1b2c-3d4e-7f60-8a9b-0c1d2e3f4a5b", "author": "Quill"})
    assert len(unredacted(raw, [devrecord.marker("quill")])) >= 6
    redacted = Redactor(home=home, login=login, names=["Quill"]).redact(raw)
    assert unredacted(redacted, [devrecord.marker("quill")]) == []


@pytest.mark.parametrize("path", FILES, ids=_names(FILES))
def test_every_fixture_is_a_recording(path):
    header, _ = devrecord.load(path)
    assert "recorded_at" in header
    assert not path.read_text(encoding="utf-8").startswith("# Hand-written")


def _expected_in(path: Path) -> list[tuple[str, dict | None]]:
    """The requests a read fixture expects, its handshake first."""
    _, records = devrecord.load(path)
    calls = [json.loads(r["line"]) for r in records if r.get("dir") == "in" and "line" in r]
    return [(c["method"], c.get("params")) for c in calls]


@pytest.mark.parametrize("name", ["model-list", "account-read", "rate-limits-read",
                                  "thread-list", "thread-read"])
def test_reads_replay_through_the_oneshot(tmp_path, name):
    path = FIXTURES / f"{name}.jsonl"
    fake = FakeCodex(tmp_path / "fake", path)
    calls = _expected_in(path)
    # the handshake the recording made: with the experimental API or without
    handshake = [(m, p) for m, p in calls if m in ("initialize", "initialized")]
    requests = [(m, p) for m, p in calls if m not in ("initialize", "initialized")]
    got = oneshot.run(fake.argv, env={}, cwd=tmp_path, handshake=handshake, requests=requests)
    assert fake.mismatches() == []
    _, records = devrecord.load(path)
    out = [json.loads(r["line"]) for r in records if r.get("dir") == "out"]
    answers = [o for o in out if "id" in o and "method" not in o][1:]  # notifications aside
    assert got == [a["result"] for a in answers]
