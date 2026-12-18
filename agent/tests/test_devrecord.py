import io
import json
import sys
import time

import pytest

from wm_agent import cli, devrecord
from wm_agent.devrecord import FixtureError, Redactor

HOME = "/Users/jane"
UUID_A = "019a1b2c-3d4e-7f60-8a9b-0c1d2e3f4a5b"
UUID_B = "019a1b2c-3d4e-7f60-8a9b-0c1d2e3f4a5c"

# A JSON-RPC peer without the version field, like `codex app-server`: it answers `thread/start`
# with a thread id, a cwd in the home and the account's email, echoes `turn/start`'s thread id,
# exits on `exit`, and sleeps forever ignoring SIGTERM on `hang`.
CHILD = r"""
import json, signal, sys, time
for line in sys.stdin:
    msg = json.loads(line)
    method = msg.get("method")
    if method == "thread/start":
        print(json.dumps({"id": msg["id"], "result": {"thread": {
            "id": "UUID_A", "cwd": "HOME/proj", "owner": "jane.doe@example.com"}}}), flush=True)
    elif method == "turn/start":
        print(json.dumps({"method": "turn/started",
                          "params": {"threadId": msg["params"]["threadId"]}}), flush=True)
    elif method == "hang":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        time.sleep(60)
    elif method == "both":
        print(json.dumps({"id": msg["id"], "method": "item/tool/call", "params": {}}), flush=True)
        sys.stdout.buffer.write(b"\xff\xfe not utf-8\n")
        sys.stdout.flush()
        print(json.dumps({"id": msg["id"], "result": {"v": 7}}), flush=True)
    elif method == "ask":
        print(json.dumps({"id": 50, "method": "item/commandExecution/requestApproval",
                          "params": {}}), flush=True)
        answer = json.loads(sys.stdin.readline())
        print(json.dumps({"method": "answered", "params": answer}), flush=True)
    elif method == "ask_acp":
        print(json.dumps({"jsonrpc": "2.0", "id": 51, "method": "session/request_permission",
                          "params": {}}), flush=True)
        answer = json.loads(sys.stdin.readline())
        print(json.dumps({"method": "answered", "params": answer}), flush=True)
    elif method == "exit":
        sys.exit(3)
print("bye", file=sys.stderr)
""".replace("UUID_A", UUID_A).replace("HOME", HOME)


def _child(tmp_path) -> list[str]:
    path = tmp_path / "child.py"
    path.write_text(CHILD, encoding="utf-8")
    return [sys.executable, "-I", str(path)]


def _records(path) -> list[dict]:
    header, records = devrecord.load(path)
    return [{"header": header}, *records]


def test_redactor_replaces_consistently():
    redactor = Redactor(home=HOME, login="jane")
    first = redactor.redact(json.dumps({
        "email": "jane.doe@example.com", "cwd": f"{HOME}/proj", "threadId": UUID_A,
        "other": UUID_B, "accountId": "acct_123", "note": "made by jane for jane.doe@example.com",
        "auth": "Bearer abc.DEF-123_xyz", "key": "sk-proj-AbCdEfGhIjKlMnOp1234",
        "path": "/Users/someone/x", "linux": "/home/someone/y", "refreshToken": "r-1"}))
    second = redactor.redact(json.dumps({"thread": {"id": UUID_A}, "by": "jane.doe@example.com",
                                         "account_id": "acct_123", "sessionId": "s-9"}))
    assert json.loads(first) == {
        "email": "user-1@redacted", "cwd": "/home/user/proj",
        "threadId": "00000000-0000-4000-8000-000000000001",
        "other": "00000000-0000-4000-8000-000000000002", "accountId": "account-1",
        "note": "made by user for user-1@redacted", "auth": "[REDACTED]", "key": "[REDACTED]",
        "path": "/home/user/x", "linux": "/home/user/y", "refreshToken": "[REDACTED]"}
    assert json.loads(second) == {"thread": {"id": "00000000-0000-4000-8000-000000000001"},
                                  "by": "user-1@redacted", "account_id": "account-1",
                                  "sessionId": "thread-1"}


def test_redactor_is_idempotent_and_leaves_ordinary_text():
    redactor = Redactor(home=HOME, login="jane")
    line = json.dumps({"id": 3, "method": "turn/start", "params": {
        "threadId": UUID_A, "input": [{"type": "text", "text": "list the files in /tmp"}],
        "tokens": 12}})
    once = redactor.redact(line)
    assert Redactor(home=HOME, login="jane").redact(once) == once
    assert json.loads(once)["params"]["input"][0]["text"] == "list the files in /tmp"
    assert json.loads(once)["params"]["tokens"] == 12
    assert redactor.redact("plain text from jane at /Users/jane/a") == \
        "plain text from user at /home/user/a"


def test_redactor_keeps_acp_keys_that_hold_no_secret():
    redactor = Redactor(home=HOME, login="jane")
    line = json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {
        "sessionId": UUID_A, "update": {"sessionUpdate": "agent_message_chunk"}}})
    answer = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
        "agentCapabilities": {"sessionCapabilities": {"list": {}}},
        "authMethods": [{"id": "login"}],
        "usage": {"thoughtTokens": 12, "cachedReadTokens": 0, "cachedWriteTokens": 0}}})
    assert json.loads(redactor.redact(line))["params"]["update"] == {
        "sessionUpdate": "agent_message_chunk"}
    kept = json.loads(redactor.redact(answer))["result"]
    assert kept["agentCapabilities"] == {"sessionCapabilities": {"list": {}}}
    assert kept["authMethods"] == [{"id": "login"}]
    assert kept["usage"] == {"thoughtTokens": 12, "cachedReadTokens": 0, "cachedWriteTokens": 0}


def test_redactor_extra_patterns():
    redactor = Redactor(home=HOME, login="jane", extra=["corp-[0-9]+"])
    assert redactor.redact('{"org":"corp-42"}') == '{"org":"[REDACTED]"}'
    with pytest.raises(ValueError):
        Redactor(home=HOME, login="jane", extra=["("])


def test_fixture_parse_and_errors(tmp_path):
    good = tmp_path / "good.jsonl"
    good.write_text("# hand-written\n\n"
                    '{"header":{"agent":"codex","cli_version":"0.151.0"}}\n'
                    '{"dir":"in","line":"{}"}\n{"t":0.5,"dir":"out","line":"x"}\n'
                    '{"dir":"in","eof":true}\n{"exit":null}\n', encoding="utf-8")
    header, records = devrecord.load(good)
    assert header == {"agent": "codex", "cli_version": "0.151.0"}
    assert records == [{"dir": "in", "line": "{}"}, {"t": 0.5, "dir": "out", "line": "x"},
                       {"dir": "in", "eof": True}, {"exit": None}]
    for text, why in [
        ('{"dir":"in","line":"x"}\n', "no exit record"),
        ('{"exit":0}\n{"dir":"out","line":"x"}\n', "after the exit"),
        ('{"dir":"out","line":"x"}\n{"header":{}}\n{"exit":0}\n', "first record"),
        ('{"dir":"sideways","line":"x"}\n{"exit":0}\n', "line 1"),
        ('{"dir":"in","line":"x","eof":true}\n{"exit":0}\n', "line 1"),
        ("not json\n", "line 1"),
    ]:
        bad = tmp_path / "bad.jsonl"
        bad.write_text(text, encoding="utf-8")
        with pytest.raises(FixtureError, match=why):
            devrecord.load(bad)


def test_record_a_script_against_the_child(tmp_path):
    out = tmp_path / "rec.jsonl"
    terminal = io.StringIO()
    script = [
        {"id": 1, "method": "thread/start", "params": {"cwd": "${cwd}"}},
        {"$wait": {"id": 1}, "$save": {"thread": "result.thread.id", "n": "id"}},
        {"id": "${n}", "method": "turn/start", "params": {"threadId": "${thread}",
                                                          "by": {"${thread}": "x-${n}"}}},
        {"$wait": {"method": "turn/started", "params.threadId": "${thread}"}},
        {"$sleep": 0.01},
    ]
    redactor = Redactor(home=HOME, login="jane")
    code = devrecord.record(_child(tmp_path), out=out, script=script, terminal_in=io.StringIO(),
                            terminal_out=terminal, header={"agent": "codex"}, redactor=redactor,
                            variables={"cwd": f"{HOME}/proj"})
    assert code == 0
    records = _records(out)
    assert records[0]["header"]["agent"] == "codex"
    assert records[0]["header"]["recorded_at"].endswith("Z")
    body = records[1:]
    assert [r.get("dir") for r in body] == ["in", "out", "in", "out", "in", None]
    assert all(isinstance(r["t"], float) for r in body)
    assert [r["t"] for r in body] == sorted(r["t"] for r in body)
    assert json.loads(body[0]["line"])["params"]["cwd"] == "/home/user/proj"
    assert json.loads(body[1]["line"])["result"]["thread"] == {
        "id": "00000000-0000-4000-8000-000000000001", "cwd": "/home/user/proj",
        "owner": "user-1@redacted"}
    # The saved value is the raw one; the fixture holds its placeholder.
    assert json.loads(body[2]["line"]) == {"id": 1, "method": "turn/start", "params": {
        "threadId": "00000000-0000-4000-8000-000000000001",
        "by": {"00000000-0000-4000-8000-000000000001": "x-1"}}}
    assert body[4] == {"t": body[4]["t"], "dir": "in", "eof": True}
    assert body[5]["exit"] == 0
    # The terminal sees the raw lines.
    assert UUID_A in terminal.getvalue() and "jane.doe@example.com" in terminal.getvalue()
    assert "jane" not in out.read_text(encoding="utf-8")


def test_record_lines_typed_at_the_terminal(tmp_path):
    out = tmp_path / "rec.jsonl"
    typed = io.StringIO('{"id":1,"method":"thread/start","params":{}}\n{"method":"exit"}\n')
    code = devrecord.record(_child(tmp_path), out=out, script=None, terminal_in=typed,
                            terminal_out=io.StringIO(), header={"agent": "codex"},
                            redactor=Redactor(home=HOME, login="jane"))
    assert code == 3
    body = _records(out)[1:]
    lines = [(r["dir"], json.loads(r["line"])) for r in body if "line" in r]
    assert sorted(d for d, _ in lines) == ["in", "in", "out"]
    assert ("in", {"method": "exit"}) in lines
    assert {"dir": "in", "eof": True}.items() <= next(r for r in body if "eof" in r).items()
    assert body[-1]["exit"] == 3


def test_a_wait_that_times_out_stops_the_script(tmp_path, capsys):
    out = tmp_path / "rec.jsonl"
    script = [{"$wait": {"method": "never"}, "$timeout": 0.2},
              {"id": 9, "method": "thread/start", "params": {}}]
    code = devrecord.record(_child(tmp_path), out=out, script=script, terminal_in=io.StringIO(),
                            terminal_out=io.StringIO(), header={"agent": "codex"},
                            redactor=Redactor(home=HOME, login="jane"))
    assert code == 1
    assert "never" in capsys.readouterr().err
    body = _records(out)[1:]
    assert body == [{"t": body[0]["t"], "dir": "in", "eof": True},
                    {"t": body[1]["t"], "exit": 0}]


def test_a_child_that_ignores_eof_and_sigterm_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(devrecord, "EXIT_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(devrecord, "TERM_WAIT_SECONDS", 0.2)
    out = tmp_path / "rec.jsonl"
    started = time.monotonic()
    code = devrecord.record(_child(tmp_path), out=out, script=[{"method": "hang"}],
                            terminal_in=io.StringIO(), terminal_out=io.StringIO(),
                            header={"agent": "codex"}, redactor=Redactor(home=HOME, login="jane"))
    assert time.monotonic() - started < 5
    assert code == 1
    assert _records(out)[-1]["exit"] is None


def test_dev_record_and_redact_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", HOME)
    script = tmp_path / "script.jsonl"
    script.write_text('# a comment\n{"id":1,"method":"thread/start","params":{"c":"${c}"}}\n'
                      '{"$wait":{"id":1}}\n', encoding="utf-8")
    out = tmp_path / "codex" / "rec.jsonl"
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    code = cli.main(["dev", "record", "--out", str(out), "--script", str(script),
                     "--agent", "codex", "--cli-version", "0.151.0", "--ignore-key", "clientInfo",
                     "--redact", "proj", "--set", "c=a=b", "--", *_child(tmp_path)])
    assert code == 0
    first_in = next(r for r in _records(out)[1:] if r.get("dir") == "in")
    assert json.loads(first_in["line"])["params"] == {"c": "a=b"}
    header = _records(out)[0]["header"]
    assert header["cli_version"] == "0.151.0" and header["ignore_keys"] == ["clientInfo"]
    assert "/home/user/[REDACTED]" in out.read_text(encoding="utf-8")

    raw = tmp_path / "raw.jsonl"
    raw.write_text('{"header":{"agent":"codex"}}\n'
                   '{"dir":"out","line":"{\\"email\\":\\"a.b@example.org\\"}"}\n{"exit":0}\n',
                   encoding="utf-8")
    assert cli.main(["dev", "redact", str(raw)]) == 0
    assert _records(raw)[1] == {"dir": "out", "line": '{"email":"user-1@redacted"}'}
    assert cli.main(["dev", "redact", str(tmp_path / "missing.jsonl")]) == 1
    assert cli.main(["dev"]) == 2
    assert cli.main(["dev", "record", "--out", str(out)]) == 2
    assert cli.main(["dev", "record", "--out", str(out), "--set", "novalue", "--", "x"]) == 2
    assert "usage: mooring dev" in capsys.readouterr().err


def test_secret_keys_are_redacted_whatever_their_value():
    redactor = Redactor(home=HOME, login="jane")
    line = json.dumps({
        "X-Api-KEY": 12345, "sessionToken": {"a": 1}, "Cookie": ["c=1"], "client_secret": None,
        "isAuthed": True,
        "credentials": "x", "userAuthorization": "u", "passwd": "p", "MySessionData": "s",
        "requiresOpenaiAuth": True, "inputTokens": 12, "tokenUsage": {"total": 3},
        "sessionId": "s-1", "ignore_keys": ["clientInfo"],
        "note": "Authorization: Basic dXNlcjpwYXNzd29yZA== and bearer abc.def and "
                "basic QWxhZGRpbjpvcGVu"})
    assert json.loads(redactor.redact(line)) == {
        "X-Api-KEY": "[REDACTED]", "sessionToken": "[REDACTED]", "Cookie": "[REDACTED]",
        "client_secret": None, "isAuthed": True, "credentials": "[REDACTED]",
        "userAuthorization": "[REDACTED]", "passwd": "[REDACTED]", "MySessionData": "[REDACTED]",
        "requiresOpenaiAuth": True, "inputTokens": 12, "tokenUsage": {"total": 3},
        "sessionId": "thread-1", "ignore_keys": ["clientInfo"],
        "note": "[REDACTED] and [REDACTED] and [REDACTED]"}


def test_names_and_the_login_in_any_case():
    redactor = Redactor(home=HOME, login="jane", names=["Jane Q Doe", "J.Doe@Corp.Example"])
    got = redactor.redact(json.dumps({
        "author": "Jane Q Doe", "by": "JANE", "who": "doe wrote it",
        "mail": "j.doe@corp.example"}))
    assert json.loads(got) == {"author": "[REDACTED]", "by": "user", "who": "user wrote it",
                               "mail": "user-1@redacted"}
    assert devrecord.marker("Jane") in redactor.markers()
    assert devrecord.marker("doe") in redactor.markers()


def test_git_identity_of_the_repository(tmp_path):
    import subprocess
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Jane Doe"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "jd@example.org"],
                   check=True)
    assert devrecord.git_identity(tmp_path) == ["Jane Doe", "jd@example.org"]
    assert devrecord.git_identity(tmp_path / "missing") == []


def test_a_second_pass_keeps_placeholders_apart(tmp_path):
    path = tmp_path / "f.jsonl"
    path.write_text('{"dir":"out","line":"{\\"a\\":\\"user-1@redacted\\",'
                    '\\"t\\":\\"thread-2\\",\\"b\\":\\"new@example.org\\",'
                    '\\"threadId\\":\\"x\\"}"}\n'
                    '{"exit":0}\n', encoding="utf-8")
    devrecord.redact_file(path, Redactor(home=HOME, login="jane"))
    _, records = devrecord.load(path)
    assert json.loads(records[0]["line"]) == {"a": "user-1@redacted", "t": "thread-2",
                                              "b": "user-2@redacted", "threadId": "thread-3"}


def test_the_fixture_is_private_and_names_its_markers(tmp_path):
    out = tmp_path / "rec.jsonl"
    out.write_text("old", encoding="utf-8")
    out.chmod(0o644)
    devrecord.record(_child(tmp_path), out=out, script=[], terminal_in=io.StringIO(),
                     terminal_out=io.StringIO(), header={"agent": "codex"},
                     redactor=Redactor(home=HOME, login="jane", host=""))
    assert out.stat().st_mode & 0o777 == 0o600
    assert _records(out)[0]["header"]["redacted_sha256"] == [devrecord.marker("jane")]


def test_the_host_name_is_redacted():
    redactor = Redactor(home=HOME, login="jane", host="Janes-MacBook.local")
    line = json.dumps({"serverName": "Janes-MacBook.local", "note": "on janes-macbook today"})
    assert json.loads(redactor.redact(line)) == {"serverName": "host", "note": "on host today"}
    assert devrecord.marker("Janes-MacBook") in redactor.markers()
    assert devrecord.marker("Janes-MacBook.local") in redactor.markers()


def test_ctrl_c_still_writes_the_exit_record(tmp_path):
    class Interrupted(io.StringIO):
        def __iter__(self):
            raise KeyboardInterrupt

    out = tmp_path / "rec.jsonl"
    code = devrecord.record(_child(tmp_path), out=out, script=None, terminal_in=Interrupted(),
                            terminal_out=io.StringIO(), header={"agent": "codex"},
                            redactor=Redactor(home=HOME, login="jane"))
    assert code == 130
    assert _records(out)[-1]["exit"] == 0


def test_a_wait_on_an_id_takes_the_answer_not_a_request(tmp_path):
    out = tmp_path / "rec.jsonl"
    script = [{"id": 1, "method": "both"}, {"$wait": {"id": 1}, "$save": {"v": "result.v"}},
              {"id": 2, "method": "turn/start", "params": {"threadId": "v${v}"}},
              {"$wait": {"method": "turn/started", "params.threadId": "v7"}}]
    code = devrecord.record(_child(tmp_path), out=out, script=script, terminal_in=io.StringIO(),
                            terminal_out=io.StringIO(), header={"agent": "codex"},
                            redactor=Redactor(home=HOME, login="jane"))
    assert code == 0
    lines = [r["line"] for r in _records(out)[1:] if r.get("dir") == "out"]
    assert "�� not utf-8" in lines


def test_nothing_is_written_after_the_exit_record():
    from types import SimpleNamespace
    fixture = io.StringIO()
    child = SimpleNamespace(stdout=io.StringIO('{"late":1}\n'))
    session = devrecord._Session(child, fixture, io.StringIO(), Redactor(home=HOME, login="jane"))
    session.finish(0)
    session.read_child()
    assert [json.loads(line) for line in fixture.getvalue().splitlines()] == [
        {"t": json.loads(fixture.getvalue())["t"], "exit": 0}]


def test_auto_answers_a_request_no_wait_takes(tmp_path):
    out = tmp_path / "rec.jsonl"
    script = [{"$auto": {"item/commandExecution/requestApproval": {"decision": "decline"}}},
              {"method": "ask"},
              {"$wait": {"method": "answered"}, "$save": {"answer": "params"}}]
    code = devrecord.record(_child(tmp_path), out=out, script=script, terminal_in=io.StringIO(),
                            terminal_out=io.StringIO(), header={"agent": "codex"},
                            redactor=Redactor(home=HOME, login="jane"))
    assert code == 0
    sent = [json.loads(r["line"]) for r in _records(out)[1:]
            if r.get("dir") == "in" and "line" in r]
    assert {"id": 50, "result": {"decision": "decline"}} in sent


def test_auto_answers_take_the_set_values(tmp_path):
    out = tmp_path / "rec.jsonl"
    script = [{"$auto": {"item/commandExecution/requestApproval": {"decision": "${choice}"}}},
              {"method": "ask"},
              {"$wait": {"method": "answered"}}]
    code = devrecord.record(_child(tmp_path), out=out, script=script, terminal_in=io.StringIO(),
                            terminal_out=io.StringIO(), header={"agent": "codex"},
                            redactor=Redactor(home=HOME, login="jane"), variables={"choice": "accept"})
    assert code == 0
    sent = [json.loads(r["line"]) for r in _records(out)[1:]
            if r.get("dir") == "in" and "line" in r]
    assert {"id": 50, "result": {"decision": "accept"}} in sent


def test_auto_answers_an_acp_request_as_json_rpc_2(tmp_path):
    out = tmp_path / "rec.jsonl"
    script = [{"$auto": {"session/request_permission": {"outcome": {"outcome": "cancelled"}}}},
              {"method": "ask_acp"},
              {"$wait": {"method": "answered"}}]
    code = devrecord.record(_child(tmp_path), out=out, script=script, terminal_in=io.StringIO(),
                            terminal_out=io.StringIO(), header={"agent": "agy"},
                            redactor=Redactor(home=HOME, login="jane"))
    assert code == 0
    sent = [json.loads(r["line"]) for r in _records(out)[1:]
            if r.get("dir") == "in" and "line" in r]
    assert {"jsonrpc": "2.0", "id": 51, "result": {"outcome": {"outcome": "cancelled"}}} in sent
