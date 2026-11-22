import os
import time

import pytest

from wm_agent import config, paths, run
from wm_agent.http import CoreUnreachable


class FakeClient:
    posts: list = []  # noqa: RUF012
    result = (200, {"session_id": 12})

    def __init__(self, server, token, timeout=30.0):
        pass

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        FakeClient.posts.append((method, path, body, retry, timeout))
        if isinstance(FakeClient.result, Exception):
            raise FakeClient.result
        return FakeClient.result


@pytest.fixture
def execs(monkeypatch, agent_env):
    calls = []
    monkeypatch.setattr(os, "execvpe", lambda f, a, env: calls.append(("execvpe", f, a, env)))
    monkeypatch.setattr(os, "execv", lambda f, a: calls.append(("execv", f, a)))
    monkeypatch.setattr(run, "CoreClient", FakeClient)
    monkeypatch.setattr(run, "sleep", lambda s: None)
    FakeClient.posts = []
    FakeClient.result = (200, {"session_id": 12})
    return calls


def _alive(age):
    path = paths.alive_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("1")
    os.utime(path, (time.time() - age, time.time() - age))


def _paired():
    config.save_credentials(config.Credentials("http://core.test", 1, "tok"))


def test_wm_run_online_registers_waits_and_attaches(execs, monkeypatch):
    _alive(1)
    _paired()
    answers = iter([False, False, True])
    monkeypatch.setattr(run.tmux, "has_session", lambda name: next(answers))
    monkeypatch.setenv("TMUX", "/private/tmp/tmux-501/default,1,0")   # inside a tmux client
    assert run.main(["--model", "sonnet"]) == 0
    assert FakeClient.posts[0][:3] == (
        "POST", "/api/machine/sessions",
        {"origin": "local", "cwd": os.getcwd(), "extra_args": ["--model", "sonnet"]})
    assert FakeClient.posts[0][3:] == (False, 10)
    [(kind, file, argv, env)] = execs
    assert (kind, file, argv) == ("execvpe", "tmux",
                                  ["tmux", "-L", "wm", "attach-session", "-t", "=cs-12"])
    assert "TMUX" not in env and env["PATH"] == os.environ["PATH"]


def test_wm_run_offline_execs_claude_with_the_args(execs, capsys):
    _alive(1)
    _paired()
    FakeClient.result = CoreUnreachable("down")
    assert run.main(["-c"]) == 0
    [(kind, path, argv)] = execs
    assert kind == "execv" and argv == [path, "-c"] and path.endswith("/claude")
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_wm_run_with_no_answer_to_a_sent_registration_starts_no_claude(execs, capsys):
    # core may have committed the row and queued its start: a direct claude would be a second
    _alive(1)
    _paired()
    FakeClient.result = CoreUnreachable("TimeoutError", maybe_sent=True)
    assert run.main(["-c"]) == 1
    assert execs == []
    assert "tmux -L wm ls" in capsys.readouterr().err


def test_wm_run_with_a_stale_alive_file_execs_claude(execs):
    _alive(120)
    _paired()
    assert run.main([]) == 0
    assert FakeClient.posts == []
    assert [e[0] for e in execs] == ["execv"]


def test_wm_run_without_credentials_execs_claude(execs):
    _alive(1)
    assert run.main([]) == 0
    assert FakeClient.posts == [] and [e[0] for e in execs] == ["execv"]


def test_wm_run_timeout_does_not_start_a_second_claude(execs, monkeypatch, capsys):
    _alive(1)
    _paired()
    clock = iter(range(0, 1000, 5))
    monkeypatch.setattr(run, "monotonic", lambda: next(clock))
    monkeypatch.setattr(run.tmux, "has_session", lambda name: False)
    assert run.main([]) == 1
    assert execs == []
    assert "cs-12" in capsys.readouterr().err


def test_wm_run_refused_registration_execs_claude(execs):
    _alive(1)
    _paired()
    FakeClient.result = (403, {})
    assert run.main([]) == 0
    assert [e[0] for e in execs] == ["execv"]


def test_wm_run_without_a_claude_returns_127(execs, monkeypatch, agent_env):
    monkeypatch.setenv("PATH", str(agent_env.home))
    assert run.main([]) == 127


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_wm_run_help_prints_wm_usage_and_starts_nothing(flag, execs, capsys):
    _alive(1)
    _paired()
    assert run.main([flag]) == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: tether run [claude arguments...]")
    assert "command claude --help" in out
    assert execs == [] and FakeClient.posts == []
