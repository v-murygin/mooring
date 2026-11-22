"""Pane capture: the file that is the record, and the ring that is the replay. No tmux server
starts here: these pin the argv shaping (tmux 3.7b)."""
import subprocess
from pathlib import Path

import pytest

from wm_agent import pane
from wm_agent.paths import state_dir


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
        monkeypatch.setattr(pane.subprocess, "run", recorder)
        return recorder
    return _install


# -- the ring -------------------------------------------------------------

def test_the_ring_keeps_the_tail_not_the_head():
    r = pane.Ring(limit=10)
    r.append(b"0123456789")
    r.append(b"abc")
    assert r.snapshot() == b"3456789abc"


def test_a_single_write_larger_than_the_ring_is_truncated_to_its_tail():
    r = pane.Ring(limit=4)
    r.append(b"abcdefgh")
    assert r.snapshot() == b"efgh"


def test_an_empty_ring_snapshots_to_nothing():
    assert pane.Ring(limit=8).snapshot() == b""


def test_the_ring_holds_the_chunks_it_was_given():
    """The appends are what this sees. A growing bytearray with a slice per
    append would copy the whole buffer on every frame of a build that floods,
    which is the one case the ring exists for."""
    r = pane.Ring(limit=1024)
    for _ in range(50):
        r.append(b"x" * 8)
    assert len(r._buf) == 50
    assert r.snapshot() == b"x" * 400


def test_a_full_ring_stays_at_its_limit():
    r = pane.Ring(limit=16)
    for i in range(100):
        r.append(bytes([i % 256]) * 5)
    assert len(r.snapshot()) == 16


# No test for the ring's lock: CPython's join never releases the GIL, so a racing appender
# passes with the lock and without it.


# -- the capture command --------------------------------------------------

def test_the_capture_command_appends_and_does_not_truncate(tmp_path):
    argv = pane.capture_argv("cs-1", tmp_path / "pane.log")
    joined = " ".join(argv)
    assert "pipe-pane" in joined
    # `>` instead of `>>` would erase the log on every reattach, and the log is
    # the session's record, not a scratch buffer
    assert ">>" in joined


def test_the_capture_command_does_not_pass_dash_o():
    """`-o` is a TOGGLE: on a piped pane it closes the pipe. Plain `pipe-pane` never stacks
    writers."""
    assert "-o" not in pane.capture_argv("cs-1", Path("/tmp/pane.log"))


def test_the_capture_targets_this_session_exactly_and_no_other():
    """A bare `-t cs-1` prefix-matches `cs-12`; `=` makes it exact and the trailing `:` a pane
    target (`-t =cs-12` is refused with "can't find pane")."""
    argv = pane.capture_argv("cs-1", Path("/tmp/pane.log"))
    assert "=cs-1:" in argv


def test_the_path_is_quoted_for_the_shell_that_runs_the_redirect(tmp_path):
    """tmux runs the piped command through a shell - that is how `>>` works at
    all - so a path with a space would arrive as two arguments to `cat`."""
    path = tmp_path / "a dir" / "pane.log"
    command = pane.capture_argv("cs-1", path)[-1]
    assert command == f"cat >> '{path}'"


def test_a_hash_in_the_path_is_doubled_for_tmuxs_own_expansion(tmp_path):
    """tmux expands `#{...}` in the piped command before the shell sees it, and `pipe-pane`
    still exits 0; a doubled `#` is a literal one."""
    path = tmp_path / "a#{weird} dir" / "pane.log"
    command = pane.capture_argv("cs-1", path)[-1]
    assert command == "cat >> '{}'".format(str(path).replace("#", "##"))


def test_start_capture_makes_the_directory_the_shell_cannot(run, tmp_path):
    """`pipe-pane` exits 0 even when `cat >>` into a missing directory dies, so the parent
    must exist first."""
    recorder = run(returncode=0)
    path = tmp_path / "state" / "sessions" / "7" / "pane.log"
    assert pane.start_capture("cs-7", path) is True
    assert path.parent.is_dir()
    assert recorder.calls[0][0] == pane.capture_argv("cs-7", path)


def test_start_capture_answers_false_for_a_session_tmux_does_not_have(run, tmp_path):
    """An ordinary race - the session ended between the projection and this
    call - and capture is observation: nothing about a session may fail because its
    log did not start."""
    run(returncode=1, stderr="can't find session: cs-9")
    assert pane.start_capture("cs-9", tmp_path / "pane.log") is False


def test_a_directory_it_cannot_make_is_false_and_never_a_raise(run, tmp_path):
    """Its callers are past the point of no return of a start: a raise would trade a missing
    log for a lost session."""
    run(returncode=0)
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("a file where the log's parent would go")
    assert pane.start_capture("cs-7", blocked / "7" / "pane.log") is False


# -- where the log lives --------------------------------------------------

def test_the_log_lives_under_the_state_dir_per_session():
    assert pane.log_path(42) == state_dir() / "panes" / "cs-42.log"


def test_two_sessions_never_share_a_log():
    assert pane.log_path(1) != pane.log_path(2)


def test_the_capture_names_the_private_socket():
    argv = pane.capture_argv("cs-1", Path("/tmp/pane.log"))
    assert argv[:4] == ["tmux", "-L", "wm", "pipe-pane"]


def test_pipe_state_asks_the_private_socket(run):
    recorder = run(stdout="")
    pane.pipe_state()
    assert recorder.calls[0][0][:4] == ["tmux", "-L", "wm", "list-panes"]


# -- what is already capturing --------------------------------------------

def test_pipe_state_reports_a_session_with_any_piped_pane(run):
    run(stdout="cs-1 1\ncs-2 0\n")
    assert pane.pipe_state() == {"cs-1": True, "cs-2": False}


def test_a_pane_piped_in_a_background_window_still_counts(run):
    """`pipe-pane` attaches to the pane active at that moment; a second window becomes active
    (`act=11 pipe=0`), and re-piping onto it would move the record."""
    run(stdout="cs-1 1\ncs-1 0\ncs-1 0\n")
    assert pane.pipe_state() == {"cs-1": True}


def test_a_tmux_that_does_not_answer_is_not_read_as_an_empty_server(run):
    """None, not {}: the same distinction `tmux.list_sessions` raises for. An
    empty map would say every projected session is gone, and "none are piped"
    would re-pipe them all on a tmux that is already unwell."""
    run(returncode=1, stderr="error connecting to /tmp/tmux-501/default")
    assert pane.pipe_state() is None


# -- the log's one problem ------------------------------------------------

def test_an_oversized_log_keeps_its_tail(tmp_path):
    """The head goes, for the same reason the ring keeps its tail: the last
    screens are what a reader wants. Rewriting under the live writer is safe
    because tmux's `cat >>` holds the fd O_APPEND - measured: after the file was
    emptied the same `cat` kept appending from the new end."""
    path = tmp_path / "pane.log"
    path.write_bytes(b"head" + b"x" * 100 + b"tail")
    assert pane.truncate_if_large(path, limit=64, keep=16) is True
    assert path.read_bytes() == b"x" * 12 + b"tail"


def test_a_log_under_the_limit_is_left_alone(tmp_path):
    path = tmp_path / "pane.log"
    path.write_bytes(b"small")
    assert pane.truncate_if_large(path, limit=64, keep=16) is False
    assert path.read_bytes() == b"small"


def test_a_log_that_is_not_there_yet_is_not_an_error(tmp_path):
    """`cat >>` creates the file when the pane first writes, so a session that
    has said nothing yet has no file at all."""
    assert pane.truncate_if_large(tmp_path / "pane.log") is False
