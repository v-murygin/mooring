"""The ACP fake: it answers as the script says, gives each answer the id the client used, raises
`session/request_permission` with its own id, and records what the client sent against what the
script expected."""
import json
import subprocess

import pytest

from tests.fakes_acp import (
    MISMATCH,
    FakeAcp,
    expect,
    failure,
    notification,
    out,
    replay_as_client,
    request,
    result,
    update,
)

SESSION = "00000000-0000-4000-8000-000000000001"
HEADER = {"header": {"agent": "hermes", "cli_version": "0.23.4", "ignore_keys": ["clientInfo"]}}
EXIT = {"exit": 0}
EOF_RECORD = {"dir": "in", "eof": True}


def run(fake: FakeAcp, lines: list[str]) -> tuple[int, list[dict]]:
    """Writes `lines` to the fake and returns its exit code and every line it wrote."""
    done = subprocess.run(fake.argv, input="".join(f"{line}\n" for line in lines),
                          capture_output=True, text=True, timeout=20, check=False)
    return done.returncode, [json.loads(line) for line in done.stdout.splitlines()]


def line(body: dict) -> str:
    return json.dumps(body, separators=(",", ":"))


def test_it_answers_with_the_id_the_client_used(tmp_path):
    fake = FakeAcp(tmp_path, [HEADER, expect(request(1, "initialize", {"protocolVersion": 1})),
                              out(result(1, {"protocolVersion": 1})), EOF_RECORD, EXIT])
    code, written = run(fake, [line(request(77, "initialize", {"protocolVersion": 1}))])
    assert code == 0 and written == [result(77, {"protocolVersion": 1})]
    assert fake.mismatches() == [] and len(fake.received()) == 1


def test_a_request_the_script_does_not_expect_is_a_mismatch(tmp_path):
    fake = FakeAcp(tmp_path, [expect(request(1, "session/new", {"cwd": "/x", "mcpServers": []})),
                              EOF_RECORD, EXIT])
    code, written = run(fake, [line(request(1, "session/load", {"sessionId": SESSION}))])
    assert code == MISMATCH and written == []
    [mismatch] = fake.mismatches()
    assert json.loads(mismatch["got"])["method"] == "session/load"


def test_ignored_keys_are_left_out_at_any_depth(tmp_path):
    params = {"cwd": "/a", "mcpServers": [], "_meta": {"clientInfo": {"v": "1"}}}
    fake = FakeAcp(tmp_path, [HEADER, expect(request(1, "session/new", params)),
                              out(result(1, {})), EOF_RECORD, EXIT])
    other = {"cwd": "/a", "mcpServers": [], "_meta": {"clientInfo": {"v": "2"}}}
    assert run(fake, [line(request(5, "session/new", other))])[0] == 0
    assert fake.mismatches() == []


def test_a_session_new_without_cwd_or_with_another_is_a_mismatch(tmp_path):
    new = request(1, "session/new", {"cwd": "/recorded", "mcpServers": []})
    script = [HEADER, expect(new), out(result(1, {})), EOF_RECORD, EXIT]
    missing = request(5, "session/new", {"mcpServers": []})
    assert run(FakeAcp(tmp_path / "missing", script), [line(missing)])[0] == MISMATCH
    other = request(5, "session/new", {"cwd": "/other", "mcpServers": []})
    assert run(FakeAcp(tmp_path / "other", script), [line(other)])[0] == MISMATCH


def test_the_fake_expects_the_cwd_it_is_given_in_place_of_the_recorded_one(tmp_path):
    script = [HEADER, expect(request(1, "session/new", {"cwd": "/recorded", "mcpServers": []})),
              out(result(1, {})), expect(request(2, "session/list", {"cwd": "/recorded"})),
              out(result(2, {"sessions": []})), EOF_RECORD, EXIT]
    mine = FakeAcp(tmp_path / "mine", script, cwd="/work/repo")
    code, written = run(mine, [line(request(5, "session/new", {"cwd": "/work/repo",
                                                               "mcpServers": []})),
                               line(request(6, "session/list", {"cwd": "/work/repo"}))])
    assert code == 0 and len(written) == 2 and mine.mismatches() == []
    recorded = request(5, "session/new", {"cwd": "/recorded", "mcpServers": []})
    assert run(FakeAcp(tmp_path / "old", script, cwd="/work/repo"), [line(recorded)])[0] == MISMATCH


def test_a_prompt_text_is_required_but_its_value_is_not_compared(tmp_path):
    def prompt(text):
        return {"sessionId": SESSION, "prompt": [{"type": "text", **text}]}
    script = [HEADER, expect(request(1, "session/prompt", prompt({"text": "the recorded prompt"}))),
              out(result(1, {"stopReason": "end_turn"})), EOF_RECORD, EXIT]
    assert run(FakeAcp(tmp_path / "other", script),
               [line(request(3, "session/prompt", prompt({"text": "mine"})))])[0] == 0
    assert run(FakeAcp(tmp_path / "none", script),
               [line(request(3, "session/prompt", prompt({})))])[0] == MISMATCH


def test_a_mismatch_is_what_a_replay_reports_not_a_broken_pipe(tmp_path):
    script = [HEADER, expect(request(1, "initialize", {"protocolVersion": 1})),
              out(result(1, {})), expect(request(2, "session/new", {"cwd": "/x"})), EOF_RECORD, EXIT]
    records = [{"dir": "in", "line": line(request(1, "initialize", {"protocolVersion": 2}))},
               *[{"dir": "in", "line": line(request(n, "session/new", {"cwd": "/x"}))}
                 for n in range(2, 4000)]]
    with pytest.raises(AssertionError, match="rejected"):
        replay_as_client(FakeAcp(tmp_path, script), records)


def test_the_agent_asks_with_its_own_id_and_the_answer_must_carry_it(tmp_path):
    ask = request(0, "session/request_permission", {"sessionId": SESSION, "options": []})
    answer = result(0, {"outcome": {"outcome": "selected", "optionId": "allow_once"}})
    script = [out(update(SESSION, sessionUpdate="agent_message_chunk",
                         content={"type": "text", "text": "hi"})), out(ask), expect(answer),
              out(result(4, {"stopReason": "end_turn"})), EOF_RECORD, EXIT]
    code, written = run(FakeAcp(tmp_path / "good", script), [line(answer)])
    assert code == 0 and written[1] == ask and written[2]["result"] == {"stopReason": "end_turn"}
    wrong = result(1, answer["result"])
    assert run(FakeAcp(tmp_path / "bad", script), [line(wrong)])[0] == MISMATCH


def test_a_cancel_notification_and_an_error_answer(tmp_path):
    fake = FakeAcp(tmp_path, [expect(request(3, "session/prompt", {"sessionId": SESSION})),
                              expect(notification("session/cancel", {"sessionId": SESSION})),
                              out(failure(3, -32603, "Internal error",
                                          {"details": "admitted_turn_failed"})), EOF_RECORD,
                              EXIT])
    code, written = run(fake, [line(request(9, "session/prompt", {"sessionId": SESSION})),
                               line(notification("session/cancel", {"sessionId": SESSION}))])
    assert code == 0
    assert written == [failure(9, -32603, "Internal error", {"details": "admitted_turn_failed"})]


def test_a_client_that_goes_on_writing_after_the_script_expects_eof_is_a_mismatch(tmp_path):
    fake = FakeAcp(tmp_path, [EOF_RECORD, EXIT])
    assert run(fake, [line(notification("session/cancel", {"sessionId": SESSION}))])[0] == \
        MISMATCH


def test_it_records_its_argv(tmp_path):
    fake = FakeAcp(tmp_path, [EOF_RECORD, EXIT], program="agy")
    assert fake.executable.name == "agy"
    assert run(fake, [])[0] == 0
    assert fake.started_with() == ["acp"]
