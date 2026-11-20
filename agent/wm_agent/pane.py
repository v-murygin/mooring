"""Pane capture: the live bytes of a tmux session, on their way to two places.

THE FILE IS THE RECORD: `tmux pipe-pane` writes the pane's bytes as they are
produced, into the session's own log under the state dir, whether or not anybody
is watching. THE RING IS THE REPLAY: a bounded tail in memory, handed to a
viewer that attaches mid-run. Losing the ring costs a scrollback; losing the file
costs the run's diagnosis.

A file and not a FIFO: a FIFO with no reader blocks its writer, and the writer is
inside tmux's own output path, so observation could stop the work. A file has no
reader requirement, and its one problem - growth - is solved by `truncate_if_large`
(safe because tmux's `cat >>` holds the fd O_APPEND).

Same discipline as `tmux.py`: argv lists, no shell, the private socket, and every
string below measured against tmux 3.7b rather than read off the man page.
"""
import collections
import os
import shlex
import subprocess
import threading
from pathlib import Path

from wm_agent.paths import state_dir
from wm_agent.tmux import tmux_argv

# 256 KiB: a few screens of a verbose pytest run, which is what a viewer wants
# to see the moment it attaches.
RING_BYTES = 262144

# The log's ceiling and what survives a rotation. A single `swift build` floods,
# and this agent runs unattended for weeks - unbounded, one flooding task would
# fill the disk that every other session's worktree is on. Sized so the kept
# tail is still a long read: the last 2 MiB of a pane is far more than the diagnosis
# needs.
LOG_MAX_BYTES = 8 * 1024 * 1024
LOG_KEEP_BYTES = 2 * 1024 * 1024


def log_path(session_id):
    """`<state dir>/panes/cs-<id>.log` - one log per claude session.

    Per session id, not per task or per run: a session's pane is one stream that
    outlives the runs inside it, and two sessions writing one file would show
    both terminals the same interleaved bytes.
    """
    return state_dir() / "panes" / f"cs-{session_id}.log"


def _shell_word(path):
    """The path as ONE word to the shell tmux runs, and a literal to tmux.

    Two readers, two escapes, in this order and only this order. `shlex.quote`
    is the shell layer (tmux pipes through a shell - that is how `>>` works at
    all - so a space or a `$` in the path would otherwise split or expand), and
    doubling `#` is tmux's own layer: it expands `#{...}` in the piped command
    BEFORE the shell ever sees it, and the shell's quotes do not stop it.
    Measured - a path holding `#{weird}` had it eaten, so `cat` wrote into a
    directory that did not exist, and `pipe-pane` still exited 0. Quoting first
    is what makes the pair safe: shlex's own output contains no `#`.
    """
    return shlex.quote(str(path)).replace("#", "##")


def capture_argv(session, path):
    """`tmux pipe-pane` for this session's pane, appending to `path`.

    MEASURED on tmux 3.7b (2026-08-16), because two of these read the opposite
    way in the man page:

    - NO `-o`. It reads as "only open a new pipe if no previous pipe exists",
      which sounds exactly like the idempotence a re-attaching agent wants. It
      is a TOGGLE: on a pane that is already piped, `pipe-pane -o` CLOSES the
      pipe and opens nothing - `#{pane_pipe}` goes 1 -> 0 and the log stops
      growing. Reached for as a safety it would freeze a running session's record
      at the moment the agent re-checked it.
    - PLAIN `pipe-pane` is the one that does not stack two writers, which is
      the property `-o` was reached for. tmux closes any existing pipe before
      running the new command, so a second call leaves exactly one `cat` and
      no duplicated bytes (measured: one writer process, `uniq -d` empty).
    - `>>`, not `>`: this file is the run's record, and `>` would erase it on
      every reattach.
    - `=<session>:`, not `<session>`. `-t` here takes a target-PANE, and a bare
      name PREFIX-matches: with only `s-12-foo` open, `pipe-pane -t s-1`
      pipes s-12-foo's pane, writing one session's run into another session's log.
      The `=` forces the exact session (the trap `tmux._target` exists for),
      and the trailing `:` is what makes it a pane target at all - `=s-12-foo`
      on its own is refused with "can't find pane", while `=s-12-foo:`
      resolves to the session's active pane.
    """
    return tmux_argv("pipe-pane", "-t", f"={session}:",
                     f"cat >> {_shell_word(path)}")


def start_capture(session, path):
    """Point this session's pane at `path`; answer whether tmux took the target.

    The parent directory is created HERE because nothing else will: the
    redirection belongs to the shell inside the pipe, and `cat >>` into a
    missing directory dies there while `pipe-pane` still exits 0 (measured).
    So the answer below is evidence about the TARGET and nothing more - whether
    bytes are actually flowing is `#{pane_pipe}`, which `pipe_state` reads and
    which is what makes the next pass retry a start that failed quietly.

    False rather than a raise for a session tmux does not have: that is an
    ordinary race - the session ended between the projection and this call -
    and capture is observation. Nothing about a run may fail because its log
    did not start.

    THIS FUNCTION DOES NOT RAISE, and that is structural rather than tidy. Its
    callers are the places a session is opened, which start the record with the
    session so that a run whose claude dies in its first two seconds still has
    one. They are past
    the point of no return when they reach here: tmux has the session and
    core has the row. A mkdir that failed (a full disk, a state/ the owner
    chmod'ed) raising out of here would abort a dispatch that had already
    happened, which trades a missing log for a lost run - exactly the wrong way
    round. False, and the next pass retries it.
    """
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return subprocess.run(capture_argv(session, path),
                          check=False, capture_output=True).returncode == 0


def pipe_state():
    """Which sessions tmux has, and whether each already has a pane capturing.

    One `list-panes -a` answers both, and both are needed: a session this map
    does not name is one tmux does not have (nothing to capture, and a
    `pipe-pane` at it would fail every heartbeat), while a `False` is a session
    whose bytes are going nowhere.

    ANY pane counts, not the session's active one, and the difference is
    whether the record stays put. `pipe-pane` attaches to the pane that is
    active AT THAT MOMENT; open a second window in a captured session and tmux
    reports the run's pane as `act=01 pipe=1` and the new one as `act=11
    pipe=0` (measured). Asking about the active pane would read that as "not
    capturing" and re-pipe onto the owner's new window - moving the record off
    the run it is a record of, and leaving the run's own pane writing nowhere.

    None means tmux did not answer, which is not "there are no sessions" - the
    same distinction `tmux.list_sessions` raises for. An empty map would say
    every projected session is gone; "none are piped" would re-pipe them all on
    a tmux that is already unwell. A no-server exit lands here too and wants
    the same treatment: there is nothing to capture on a server that is not
    running, so a pass that does nothing is the correct pass.
    """
    proc = subprocess.run(
        tmux_argv("list-panes", "-a", "-F", "#{session_name} #{pane_pipe}"),
        check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    state = {}
    for line in proc.stdout.splitlines():
        # rpartition, not split: the flag is the last field, and a session name
        # is not guaranteed to be one word - ours are (`tmux.session_name`
        # whitelists), the owner's own sessions on this Mac are not.
        name, _, piped = line.rpartition(" ")
        if name:
            state[name] = state.get(name, False) or piped == "1"
    return state


def truncate_if_large(path, limit=LOG_MAX_BYTES, keep=LOG_KEEP_BYTES):
    """Drop the head of an oversized log, keeping its tail. Did it rotate?

    This is what makes a file viable where a FIFO is not (see the module
    docstring): growth is the file's only problem, and rewriting it under the
    live writer is safe because tmux's `cat >>` holds the fd O_APPEND - the next
    write lands at the file's new end rather than at the offset it held before
    (measured: after the file was emptied, the same `cat` kept appending from
    zero).

    THE HEAD IS WHAT GOES, for the same reason the ring keeps its tail: the
    last screens are what a reader wants from a pane. Bytes appended between
    the read and the rewrite are lost with it - a few frames of scrollback, at
    the one moment the log rotates - and the alternative, holding the pane
    still, is not available to a process that does not own the writer.

    Every OSError is a False: a log that is not there yet (the pane has said
    nothing, so `cat` has not created it), a file being written under us, a
    permission the owner changed. None of them is worth failing a pass over,
    and the next pass measures again.
    """
    path = Path(path)
    try:
        if path.stat().st_size <= limit:
            return False
        with open(path, "r+b") as handle:
            handle.seek(-keep, os.SEEK_END)
            tail = handle.read()
            handle.seek(0)
            handle.write(tail)
            handle.truncate()
    except OSError:
        return False
    return True


class Ring:
    """The last `limit` bytes of a pane, in order.

    A deque of the chunks as they arrived, NOT a growing bytearray with a slice
    per append. The appends are what this sees - one per frame of whatever the
    pane is printing - and `buf = (buf + chunk)[-limit:]` copies the entire
    buffer on every one of them, so a build that floods would spend its output
    rate copying 256 KiB per frame. Here an append costs the chunk, and only a
    chunk that has fallen out of the window is ever touched again.

    LOCKED, because this is the one object in the agent that TWO threads touch:
    the pane pump appends to it as it reads the log, and the channel thread
    reads it whole when a viewer attaches.

    WHAT WAS MEASURED, since the obvious justification turns out to be wrong.
    `b"".join(deque)` iterates, and a deque mutated during iteration raises
    RuntimeError - but it does not happen here: on CPython 3.14 the join builds
    its sequence in C without executing bytecode, so the GIL is never released
    mid-join and the writer cannot run inside it. 2000 snapshots against a
    thread appending as fast as it could, at a 1us switch interval, raised
    nothing. So the lock is not fixing a fault anybody has seen.

    It stays because what that measurement establishes is a property of the
    INTERPRETER rather than of this class - a free-threaded build has no such
    guarantee, and neither would a second appender if the agent ever grew one.
    The cost is a lock held across a join over at most `limit` bytes, ten times
    a second, and none at all in the CLI, which has no threads.
    """

    def __init__(self, limit=RING_BYTES):
        self.limit = limit
        self._buf = collections.deque()
        self._size = 0
        self._lock = threading.Lock()

    def append(self, chunk):
        if not chunk:
            return
        with self._lock:
            self._append_locked(chunk)

    def _append_locked(self, chunk):
        if len(chunk) >= self.limit:
            # One write bigger than the whole window: everything before it is
            # already out of the window, so drop it all rather than trimming
            # chunk by chunk down to nothing.
            self._buf.clear()
            self._size = 0
            chunk = chunk[-self.limit:]
        self._buf.append(chunk)
        self._size += len(chunk)
        while self._size > self.limit:
            head = self._buf.popleft()
            over = self._size - self.limit
            if len(head) > over:
                # The oldest chunk straddles the window's edge: keep its tail.
                self._buf.appendleft(head[over:])
                self._size = self.limit
            else:
                self._size -= len(head)

    def snapshot(self):
        with self._lock:
            return b"".join(self._buf)
