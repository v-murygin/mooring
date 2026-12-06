"""The tmux surface: the argv each call produces, and one pass against a real tmux on the
run's own socket (`real_tmux`)."""
import os
import subprocess
import time

import pytest

from tests import fakes
from wm_agent import tmux


class _Recorder:
    """A stand-in for subprocess.run that keeps the calls and answers them."""

    def __init__(self, returncode=0, stdout="", stderr=""):
        self.calls = []
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, self.returncode,
                                           stdout=self.stdout, stderr=self.stderr)


@pytest.fixture
def run(monkeypatch):
    def _install(returncode=0, stdout="", stderr=""):
        recorder = _Recorder(returncode, stdout, stderr)
        monkeypatch.setattr(tmux.subprocess, "run", recorder)
        return recorder
    return _install


# -- how tmux says there is no server ----------------------------------------
# Pinned verbatim: two of the three texts mean zero sessions and the third means
# "I cannot see", and reading the third as the first is what closed every
# projection row as lost with no way back.

def test_a_server_that_has_exited_says_there_is_no_server():
    assert tmux._says_there_is_no_server(
        "no server running on /private/tmp/tmux-501/default\n") is True


def test_a_socket_nothing_has_ever_run_on_says_there_is_no_server_too():
    assert tmux._says_there_is_no_server(
        "error connecting to /private/tmp/tmux-501/default "
        "(No such file or directory)\n") is True


def test_a_tmux_it_cannot_read_is_not_a_missing_server():
    """Shares the `error connecting to` prefix and means the opposite, so a
    prefix match would fold it in."""
    assert tmux._says_there_is_no_server(
        "error connecting to /private/tmp/tmux-501/default (Permission denied)\n") is False


def test_empty_stderr_is_not_a_missing_server():
    assert tmux._says_there_is_no_server("") is False
    assert tmux._says_there_is_no_server(None) is False


# -- the private socket --------------------------------------------------------

def test_every_tmux_call_uses_the_private_socket(agent_env):
    tmux.has_session("cs-1")
    tmux.kill_session("cs-1")
    recorded = fakes.calls(agent_env.fake_log, "tmux")
    assert len(recorded) == 2
    assert all(argv[:2] == ["-L", "wm"] for argv in recorded)


def test_the_socket_follows_the_environment_at_call_time(agent_env, monkeypatch):
    monkeypatch.setenv("WM_TMUX_SOCKET", "wm-other")
    tmux.has_session("cs-1")
    assert fakes.calls(agent_env.fake_log, "tmux")[0][:2] == ["-L", "wm-other"]


# -- exact targets ---------------------------------------------------------------

def test_has_session_asks_for_an_exact_name(run):
    """A bare `-t cs-1` prefix-matches `cs-12` and answers yes (measured on
    tmux 3.7b). The `=` forces the exact lookup."""
    recorder = run()
    assert tmux.has_session("cs-1") is True
    assert recorder.calls[0][0] == ["tmux", "-L", "wm", "has-session", "-t", "=cs-1"]


def test_has_session_is_false_on_a_non_zero_exit(run):
    run(returncode=1)
    assert tmux.has_session("cs-1") is False


def test_kill_session_also_targets_an_exact_name(run):
    """Prefix matching here would kill a different session."""
    recorder = run()
    tmux.kill_session("cs-1")
    assert recorder.calls[0][0] == ["tmux", "-L", "wm", "kill-session", "-t", "=cs-1"]


# -- against a real tmux -----------------------------------------------------

def test_list_panes_reads_session_created(real_tmux, tmp_path):
    before = int(time.time())
    subprocess.run(tmux.tmux_argv("new-session", "-d", "-s", "cs-77", "-c", str(tmp_path),
                                  "--", "sleep", "30"), check=True)
    after = int(time.time())
    try:
        panes = tmux.list_panes()
    finally:
        tmux.kill_session("cs-77")
    assert [p.session_id for p in panes] == [77]
    assert isinstance(panes[0].created_at, int)
    assert before - 1 <= panes[0].created_at <= after + 1


def test_list_panes_reads_the_pane_folder(real_tmux, tmp_path):
    subprocess.run(tmux.tmux_argv("new-session", "-d", "-s", "cs-78", "-c", str(tmp_path),
                                  "--", "sleep", "30"), check=True)
    try:
        panes = tmux.list_panes()
    finally:
        tmux.kill_session("cs-78")
    assert os.path.realpath(panes[0].cwd) == os.path.realpath(tmp_path)


# tmux 3.8 prints an empty `#{pane_pid}` for a dead pane; 3.7 printed the pid that died.
_DEAD_38 = "cs-3\t1\t\tkill\t\t1\t\t\t\t1795383644\t"
_LIVE_38 = "cs-2\t0\t\t\t254\t2\t\t2\t\t1795383644\t/Users/x/work/repo"
_DEAD_37 = "cs-4\t1\t3\t\t4321\t5\t5\t4\t\t1795383644\t"


def test_a_dead_pane_with_no_pid_hides_no_other_pane(run):
    run(stdout=f"{_DEAD_38}\n{_LIVE_38}\n{_DEAD_37}\n")
    assert tmux.list_panes() == [
        tmux.PaneInfo(3, True, 137, "kill", None, 1, created_at=1795383644),
        tmux.PaneInfo(2, False, None, None, 254, 2, created_at=1795383644,
                      cwd="/Users/x/work/repo", prompted=True),
        tmux.PaneInfo(4, True, 3, None, 4321, 5, stopped=True, created_at=1795383644),
    ]


def test_a_tab_in_a_pane_folder_keeps_every_pane(run):
    run(stdout=f"cs-2\t0\t\t\t254\t2\t\t\t\t1795383644\t/Users/x/a\tb\n{_DEAD_37}\n")
    panes = tmux.list_panes()
    assert panes is not None and [p.session_id for p in panes] == [2, 4]
    assert panes[0].cwd == "/Users/x/a\tb"


# Names no server runs on: with the guard reverted, teardown kills the named server.
@pytest.mark.parametrize("name", ["wm-guard-probe", "wm-testx"])
def test_real_tmux_refuses_a_socket_outside_the_test_names(name, request, monkeypatch):
    monkeypatch.setenv("WM_TEST_TMUX_SOCKET", name)
    with pytest.raises(pytest.fail.Exception, match="must start with wm-test-"):
        request.getfixturevalue("real_tmux")
