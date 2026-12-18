import json
import sys
from datetime import datetime

import pytest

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
        "error": {"code": "busy", "message": "Another mooring action is running: restart since 05:01"}}

    assert cliout.emit_fail("launchctl_failed", partial={"action": "start", "detail": "log"},
                            verb="enable", exit=5, output="nope") == 1
    answer = json.loads(capsys.readouterr().out)
    assert list(answer) == ["v", "ok", "error", "action", "detail"]
    assert answer["error"] == {"code": "launchctl_failed",
                               "message": "launchctl enable failed (exit 5): nope"}

    assert cliout.message("root") == "mooring must not run as root"
    assert cliout.message("bad_value", key="roots", reason="/ cannot be a root") == (
        "roots: / cannot be a root")
    assert cliout.message("unreachable", server="https://x.test", detail="{no} holes") == (
        "Cannot reach https://x.test: {no} holes")


def test_errors_match_the_contract_codes():
    assert contract.load("wm-errors-v1.json") == {"v": 1, "codes": cliout.ERRORS}
    assert set(cliout.ERRORS) == {
        "root", "busy", "not_loaded", "launchctl_failed", "background_disabled", "bad_tag",
        "no_install_source", "install_failed", "bundled", "not_paired", "bad_key", "bad_value",
        "config_unreadable", "config_unknown_key", "unknown_tool", "no_action",
        "sessions_live", "timeout", "cancelled", "not_console", "cswap_failed", "bad_server",
        "unreachable", "refused", "bad_answer", "launchd_unanswered", "bad_launcher",
        "cswap_missing", "bad_account", "switch_failed", "bad_name", "name_taken",
        "join_unsupported", "join_busy", "join_denied", "join_expired", "latest_failed"}


NEW_MESSAGES = [
    ("bad_launcher", {"path": "/tmp/x/agent-launcher", "reason": "not found"},
     "Not a Mooring launcher: /tmp/x/agent-launcher (not found)"),
    ("cswap_missing", {}, "cswap is not installed"),
    ("bad_account", {"n": 4, "known": "1, 2"}, "No cswap account 4; known: 1, 2"),
    ("switch_failed", {"message": "account 2 has no login"},
     "cswap could not switch: account 2 has no login"),
    ("bad_name", {"detail": "name must be at most 100 characters"},
     "name must be at most 100 characters"),
    ("name_taken", {}, "Another machine already has this name"),
    ("join_unsupported", {"server": "https://agents.example.com"},
     "https://agents.example.com does not take connect requests - pair with a code"),
    ("join_busy", {}, ("Too many Macs are waiting to connect. Approve or deny them in the panel, "
                       "or pair with a code.")),
    ("join_denied", {}, "The request was denied in the panel"),
    ("join_expired", {}, "Nobody approved the request in time - ask again"),
    ("latest_failed", {"tool": "uv", "detail": "unexpected answer"},
     "Could not check uv: unexpected answer"),
]


@pytest.mark.parametrize(("code", "fields", "text"), NEW_MESSAGES, ids=[m[0] for m in NEW_MESSAGES])
def test_new_error_messages_exact(code, fields, text):
    assert cliout.message(code, **fields) == text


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


def test_clock_is_local_hh_mm_of_a_contract_time():
    text = "2026-11-22T05:01:12Z"
    wanted = datetime.fromisoformat(text).astimezone().strftime("%H:%M")
    assert cliout.clock(text) == wanted
    assert cliout.clock(None) == cliout.clock("yesterday") == "--:--"


def test_ago_is_whole_seconds_or_none():
    at = datetime.fromisoformat("2026-11-22T05:01:12Z").timestamp()
    assert cliout.ago("2026-11-22T05:00:02Z", at) == 70
    assert cliout.ago("2026-11-22T05:01:20Z", at) == 0
    assert cliout.ago(None, at) is None and cliout.ago("soon", at) is None


def test_busy_fields_name_the_holder_or_unknown():
    since = "2026-11-22T05:01:12Z"
    assert cliout.busy_fields({"action": "watchdog", "pid": 811, "since": since}) == {
        "action": "watchdog", "since": cliout.clock(since)}
    unnamed = {"action": None, "pid": None, "since": None}
    for holder in (None, unnamed, {}):
        assert cliout.busy_fields(holder) == {"action": "unknown", "since": "--:--"}
    assert cliout.message("busy", **cliout.busy_fields(None)) == \
        "Another mooring action is running: unknown since --:--"
