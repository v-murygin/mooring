"""Pane capture: the file that is the record, and the ring that is the replay.

No tmux server starts here: what breaks in this module is the SHAPING - a flag that
turns the capture off, a target that prefix-matches another session, a path the
shell never sees whole. Every string these pin was MEASURED against tmux 3.7b;
`pane.capture_argv`'s docstring records what each measurement said.
"""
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


# There is deliberately no test for the ring's lock. The obvious one - a thread
# appending while this one snapshots - passes with the lock AND without it: the
# join that would have to be interrupted runs in C and never releases the GIL,
# measured at a 1us switch interval over 2000 snapshots. A test that cannot fail
# is not evidence, and `Ring`'s docstring records the measurement instead.


# -- the capture command --------------------------------------------------

def test_the_capture_command_appends_and_does_not_truncate(tmp_path):
    argv = pane.capture_argv("cs-1", tmp_path / "pane.log")
    joined = " ".join(argv)
    assert "pipe-pane" in joined
    # `>` instead of `>>` would erase the log on every reattach, and the log is
    # the session's record, not a scratch buffer
    assert ">>" in joined


def test_the_capture_command_does_not_pass_dash_o():
    """MEASURED: `-o` is a TOGGLE, not "open only if not already open".

    On a pane that is already piped, `tmux pipe-pane -o` closes the pipe and
    opens nothing - `#{pane_pipe}` goes 1 -> 0 and the log stops growing. Used
    to make a reattach idempotent it does the exact opposite: the second call
    would freeze the session's record mid-session. Plain `pipe-pane` is what does not
    stack writers - tmux closes any existing pipe before running the new
    command (measured: one `cat` process, and `uniq -d` over the log empty).
    """
    assert "-o" not in pane.capture_argv("cs-1", Path("/tmp/pane.log"))


def test_the_capture_targets_this_session_exactly_and_no_other():
    """MEASURED: a bare `-t <name>` prefix-matches.

    With only `cs-12` open, `tmux pipe-pane -t cs-1` pipes cs-12's
    pane - one session's output written into another session's log. `=` forces the exact
    session (the trap `tmux._target` exists for), and the trailing `:` is what
    makes it a target-PANE at all: `-t =cs-12` is refused with "can't find
    pane", `-t =cs-12:` resolves to the session's active pane.
    """
    argv = pane.capture_argv("cs-1", Path("/tmp/pane.log"))
    assert "=cs-1:" in argv


def test_the_path_is_quoted_for_the_shell_that_runs_the_redirect(tmp_path):
    """tmux runs the piped command through a shell - that is how `>>` works at
    all - so a path with a space would arrive as two arguments to `cat`."""
    path = tmp_path / "a dir" / "pane.log"
    command = pane.capture_argv("cs-1", path)[-1]
    assert command == f"cat >> '{path}'"


def test_a_hash_in_the_path_is_doubled_for_tmuxs_own_expansion(tmp_path):
    """MEASURED: tmux expands `#{...}` in the piped command BEFORE the shell
    sees it, and the shell's quotes do not stop it.

    A path holding `#{weird}` piped to `cat >> '<path>'` had the `#{weird}`
    eaten, so the log went to a directory that does not exist - and `pipe-pane`
    still exited 0, so nothing said a word. Doubling the `#` is what tmux reads
    as a literal one, and the log landed where it was addressed.
    """
    path = tmp_path / "a#{weird} dir" / "pane.log"
    command = pane.capture_argv("cs-1", path)[-1]
    assert command == "cat >> '{}'".format(str(path).replace("#", "##"))


def test_start_capture_makes_the_directory_the_shell_cannot(run, tmp_path):
    """MEASURED: `pipe-pane` exits 0 even when the piped command fails.

    `cat >> <missing dir>/pane.log` dies inside the pipe, tmux reports nothing,
    and `#{pane_pipe}` is left at 0. So the parent has to exist before the pipe
    opens, and the exit code below is evidence about the TARGET only.
    """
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
    """Its callers are the two places a session is OPENED, which start the
    record with the session. They are past the point of no return by the time they reach here - tmux has
    the session, core has the row - so a raise would abort a start that
    already happened, trading a missing log for a lost session."""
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
    """MEASURED: `pipe-pane` attaches to the pane that is active AT THAT MOMENT,
    and the active pane moves.

    Open a second window in a captured session and tmux reports the session's pane
    as `act=01 pipe=1` and the new one as `act=11 pipe=0`. Asking only about
    the active pane would read that as "not capturing" and re-pipe onto the
    owner's new window - moving the record off the pane it is a record of.
    """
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
