import json
import sys

from tests import contract
from wm_agent import cliout


def test_ok_envelope_starts_with_v_and_ok(capsys):
    assert cliout.emit_ok({"action": "restart", "detail": "kickstart -k: rc=0"}) == 0
    out = capsys.readouterr().out
    assert out.endswith("\n") and out.count("\n") == 1
    assert list(json.loads(out).items()) == [
        ("v", 1), ("ok", True), ("action", "restart"), ("detail", "kickstart -k: rc=0")]


def test_fail_envelope_has_code_and_exact_message(capsys):
    assert cliout.emit_fail("busy", exit_code=4, action="restart", since="05:01") == 4
    assert json.loads(capsys.readouterr().out) == {
        "v": 1, "ok": False,
        "error": {"code": "busy", "message": "Another wm action is running: restart since 05:01"}}

    assert cliout.emit_fail("launchctl_failed", partial={"action": "start", "detail": "log"},
                            verb="enable", exit=5, output="nope") == 1
    answer = json.loads(capsys.readouterr().out)
    assert list(answer) == ["v", "ok", "error", "action", "detail"]
    assert answer["error"] == {"code": "launchctl_failed",
                               "message": "launchctl enable failed (exit 5): nope"}

    assert cliout.message("root") == "wm must not run as root"
    assert cliout.message("bad_value", key="roots", reason="/ cannot be a root") == (
        "roots: / cannot be a root")
    assert cliout.message("unreachable", server="https://x.test", detail="{no} holes") == (
        "Cannot reach https://x.test: {no} holes")


def test_errors_match_the_contract_codes():
    assert contract.load("wm-errors-v1.json") == {"v": 1, "codes": cliout.ERRORS}
    assert set(cliout.ERRORS) == {
        "root", "busy", "not_loaded", "launchctl_failed", "background_disabled", "bad_tag",
        "no_install_source", "install_failed", "not_paired", "bad_key", "bad_value",
        "config_unreadable", "config_unknown_key", "unknown_tool", "no_action",
        "sessions_live", "timeout", "cancelled", "not_console", "cswap_failed", "bad_server",
        "unreachable", "refused", "bad_answer"}


def test_emit_line_is_one_flushed_json_line(monkeypatch):
    written = []

    class Out:
        def write(self, text):
            written.append(("write", text))

        def flush(self):
            written.append(("flush", None))

    monkeypatch.setattr(sys, "stdout", Out())
    cliout.emit_line({"t": "line", "text": "Setting up\nClaude Code"})
    text = "".join(chunk for kind, chunk in written if kind == "write")
    assert text.endswith("\n") and text.count("\n") == 1
    assert json.loads(text) == {"t": "line", "text": "Setting up\nClaude Code"}
    assert written[-1] == ("flush", None)


def test_json_mode():
    assert cliout.json_mode(["--json"])
    assert cliout.json_mode(["restart", "--json"])
    assert not cliout.json_mode(["restart"])
    assert not cliout.json_mode([])
