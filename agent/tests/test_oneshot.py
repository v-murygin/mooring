import logging
import os
import subprocess
import sys
import time

import pytest

from tests.fakes_codex import FakeCodex, expect, out
from wm_agent import oneshot
from wm_agent.adapters.jsonrpc import JsonRpcError

INIT = {"clientInfo": {"name": "mooring", "version": "0.12.0"}}
HANDSHAKE = [("initialize", INIT), ("initialized", None)]
SECRET = "a thread title nobody may log"


def _start() -> list[dict]:
    return [expect({"id": 0, "method": "initialize", "params": INIT}),
            out({"id": 0, "result": {"codexHome": "/home/user/.codex", "platformFamily": "unix",
                                     "platformOs": "macos", "userAgent": "codex/0.151.0"}}),
            expect({"method": "initialized"})]


class _Spy:
    def __init__(self):
        self.calls: list[dict] = []
        self.procs: list[subprocess.Popen] = []

    def __call__(self, argv, **kwargs):
        self.calls.append({"argv": argv, **kwargs})
        proc = subprocess.Popen(argv, **kwargs)
        self.procs.append(proc)
        return proc


def test_handshake_then_requests(tmp_path):
    fake = FakeCodex(tmp_path / "fake", [
        {"header": {"agent": "codex", "ignore_keys": []}},
        *_start(),
        expect({"id": 0, "method": "model/list", "params": {}}),
        out({"id": 0, "result": {"data": [], "nextCursor": None}}),
        expect({"id": 1, "method": "account/read", "params": {"refreshToken": False}}),
        out({"id": 1, "result": {"account": None, "requiresOpenaiAuth": True}}),
        {"dir": "in", "eof": True},
        {"exit": 0},
    ])
    got = oneshot.run(fake.argv, env={}, cwd=tmp_path, handshake=HANDSHAKE,
                      requests=[("model/list", {}), ("account/read", {"refreshToken": False})])
    assert got == [{"data": [], "nextCursor": None},
                   {"account": None, "requiresOpenaiAuth": True}]
    assert fake.mismatches() == []
    assert fake.started_with() == ["app-server"]


def test_server_request_gets_error(tmp_path):
    fake = FakeCodex(tmp_path / "fake", [
        *_start(),
        expect({"id": 0, "method": "thread/list", "params": {"limit": 5}}),
        out({"id": 0, "method": "account/chatgptAuthTokens/refresh",
             "params": {"reason": "unauthorized"}}),
        out({"method": "thread/status/changed",
             "params": {"threadId": "t", "status": {"type": "idle"}}}),
        expect({"id": 0, "error": {"code": oneshot.NOT_SUPPORTED,
                                   "message": "not supported by this client"}}),
        out({"id": 0, "error": {"code": -32600, "message": "no threads"}}),
        {"dir": "in", "eof": True},
        {"exit": 0},
    ])
    got = oneshot.run(fake.argv, env={}, cwd=tmp_path, handshake=HANDSHAKE,
                      requests=[("thread/list", {"limit": 5})])
    # The client's ids: 1 for initialize, 2 for thread/list.
    assert got == [JsonRpcError(2, -32600, "no threads")]
    assert fake.mismatches() == []


def test_failed_handshake_fills_every_slot(tmp_path):
    fake = FakeCodex(tmp_path / "fake", [
        expect({"id": 0, "method": "initialize", "params": INIT}),
        out({"id": 0, "error": {"code": -32603, "message": "bad home"}}),
        {"dir": "in", "eof": True},
        {"exit": 1},
    ])
    got = oneshot.run(fake.argv, env={}, cwd=tmp_path, handshake=HANDSHAKE,
                      requests=[("model/list", {}), ("account/read", {})])
    assert [(e.code, e.message) for e in got] == [(-32603, "bad home")] * 2


def test_child_that_exits_early(tmp_path):
    fake = FakeCodex(tmp_path / "fake", [{"exit": 2}])
    got = oneshot.run(fake.argv, env={}, cwd=tmp_path, handshake=HANDSHAKE,
                      requests=[("model/list", {})])
    assert got == [oneshot.EXITED]


def test_missing_program(tmp_path):
    got = oneshot.run([str(tmp_path / "nope")], env={}, cwd=tmp_path, handshake=HANDSHAKE,
                      requests=[("model/list", {})])
    assert got == [oneshot.NOT_STARTED]


def test_hung_child_killed_at_timeout(tmp_path):
    script = tmp_path / "hang.py"
    script.write_text("import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                      "time.sleep(60)\n", encoding="utf-8")
    spy = _Spy()
    started = time.monotonic()
    got = oneshot.run([sys.executable, "-I", str(script)], env={}, cwd=tmp_path,
                      handshake=HANDSHAKE, requests=[("model/list", {}), ("account/read", {})],
                      timeout=1.0, popen=spy)
    assert time.monotonic() - started < 1.5
    assert got == [oneshot.TIMED_OUT, oneshot.TIMED_OUT]
    assert spy.procs[0].poll() is not None


def test_a_grandchild_is_killed_after_the_child_exits(tmp_path):
    pid_file = tmp_path / "grandchild.pid"
    script = tmp_path / "parent.py"
    script.write_text(
        "import subprocess, sys\n"
        "g = subprocess.Popen([sys.executable, '-I', '-c', 'import signal, time; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(g.pid))\n"
        "print('{\"id\":1,\"result\":{}}', flush=True)\n"
        "sys.stdin.read()\n", encoding="utf-8")
    got = oneshot.run([sys.executable, "-I", str(script)], env={}, cwd=tmp_path,
                      handshake=[("initialize", INIT)], requests=[], timeout=5.0)
    assert got == []
    grandchild = int(pid_file.read_text())
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the grandchild outlived the one-shot")


def test_a_line_past_the_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(oneshot, "LINE_MAX_BYTES", 1000)
    fake = FakeCodex(tmp_path / "fake", [
        *_start(),
        expect({"id": 0, "method": "thread/read", "params": {"threadId": "t1"}}),
        out({"id": 0, "result": {"text": "x" * 5000}}),
        {"dir": "in", "eof": True},
        {"exit": 0},
    ])
    got = oneshot.run(fake.argv, env={}, cwd=tmp_path, handshake=HANDSHAKE,
                      requests=[("thread/read", {"threadId": "t1"}), ("model/list", {})])
    assert got == [oneshot.LINE_TOO_LONG, oneshot.LINE_TOO_LONG]


def test_env_passed_exactly(tmp_path):
    fake = FakeCodex(tmp_path / "fake", [*_start(), {"dir": "in", "eof": True}, {"exit": 0}])
    spy = _Spy()
    env = {"CODEX_HOME": str(tmp_path / "home"), "WM_BRIDGED": "1"}
    assert oneshot.run(fake.argv, env=env, cwd=tmp_path, handshake=HANDSHAKE, requests=[],
                       popen=spy) == []
    call = spy.calls[0]
    assert call["env"] == env and call["env"] is not env
    assert call["cwd"] == tmp_path
    assert call["start_new_session"] is True
    assert call["stderr"] == subprocess.DEVNULL
    assert fake.mismatches() == []


def test_one_runs_at_a_time(tmp_path):
    spy = _Spy()
    with oneshot.ONESHOT_LOCK:
        started = time.monotonic()
        got = oneshot.run(["codex"], env={}, cwd=tmp_path, handshake=HANDSHAKE,
                          requests=[("model/list", {})], timeout=0.3, popen=spy)
    assert time.monotonic() - started < 1.0
    assert got == [oneshot.TIMED_OUT]
    assert spy.calls == []


@pytest.mark.parametrize("level", [logging.DEBUG])
def test_nothing_logged_but_ops(tmp_path, caplog, level):
    caplog.set_level(level)
    fake = FakeCodex(tmp_path / "fake", [
        *_start(),
        expect({"id": 0, "method": "thread/read", "params": {"threadId": "t1"}}),
        out({"id": 7, "method": "item/tool/requestUserInput", "params": {"q": SECRET}}),
        expect({"id": 7, "error": {"code": oneshot.NOT_SUPPORTED,
                                   "message": "not supported by this client"}}),
        out({"id": 0, "result": {"thread": {"preview": SECRET}}}),
        {"dir": "in", "eof": True},
        {"exit": 0},
    ])
    got = oneshot.run(fake.argv, env={}, cwd=tmp_path, handshake=HANDSHAKE,
                      requests=[("thread/read", {"threadId": "t1"})])
    assert got == [{"thread": {"preview": SECRET}}]
    assert caplog.records
    for record in caplog.records:
        text = record.getMessage()
        assert SECRET not in text and "{" not in text and "t1" not in text
    assert any("thread/read" in r.getMessage() and "ok" in r.getMessage()
               for r in caplog.records)


def test_notifications_go_to_notified_and_linger_reads_past_the_answer(tmp_path):
    fake = FakeCodex(tmp_path / "fake", [
        *_start(),
        expect({"id": 0, "method": "session/load", "params": {}}),
        out({"method": "session/update", "params": {"n": 1}}),
        out({"id": 0, "result": {}}),
        out({"method": "session/update", "params": {"n": 2}}),
        {"dir": "in", "eof": True},
        {"exit": 0},
    ])
    seen = []
    got = oneshot.run(fake.argv, env={}, cwd=tmp_path, handshake=HANDSHAKE,
                      requests=[("session/load", {})],
                      notified=lambda method, params: seen.append((method, params)),
                      linger=0.5)
    assert got == [{}] and fake.mismatches() == []
    assert seen == [("session/update", {"n": 1}), ("session/update", {"n": 2})]
