"""Pane capture: the live bytes of a tmux session, on their way to two places.

The FILE is the record: `tmux pipe-pane` appends the pane's bytes to the session's log whether or
not anybody watches. The RING is the replay: a bounded tail in memory for a viewer that attaches
mid-session. A file and not a FIFO: a FIFO with no reader blocks its writer, which sits inside
tmux's output path.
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

# The log's ceiling and what survives a rotation: one flooding session must not fill the disk.
LOG_MAX_BYTES = 8 * 1024 * 1024
LOG_KEEP_BYTES = 2 * 1024 * 1024


def log_path(session_id):
    """`<state dir>/panes/cs-<id>.log` - one log per claude session."""
    return state_dir() / "panes" / f"cs-{session_id}.log"


def _shell_word(path):
    """The path as ONE word to the shell tmux runs, and a literal to tmux: `shlex.quote` for the
    shell, then `#` doubled, because tmux expands `#{...}` in the piped command before the shell
    sees it (and `pipe-pane` still exits 0). shlex's output contains no `#`."""
    return shlex.quote(str(path)).replace("#", "##")


def capture_argv(session, path):
    """`tmux pipe-pane` for this session's pane, appending to `path` (tmux 3.7b).

    No `-o`: it is a TOGGLE that closes an existing pipe. Plain `pipe-pane` replaces any pipe, so
    a second call never stacks two writers. `>>`, so a reattach never erases the record.
    `=<session>:`, so `cs-1` never prefix-matches `cs-12`'s pane.
    """
    return tmux_argv("pipe-pane", "-t", f"={session}:",
                     f"cat >> {_shell_word(path)}")


def start_capture(session, path):
    """Point this session's pane at `path`; answer whether tmux took the target.

    The parent directory is created here: `cat >>` into a missing directory dies while
    `pipe-pane` still exits 0, so the answer says nothing about bytes flowing (`pipe_state` reads
    that, and the next pass retries). NEVER RAISES: its callers are past the point of no return
    of a start, and a missing log must not cost the session.
    """
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return subprocess.run(capture_argv(session, path),
                          check=False, capture_output=True).returncode == 0


def pipe_state():
    """Which sessions tmux has, and whether each already has ANY pane capturing.

    Any pane, not the active one: a second window the owner opens becomes active, and asking
    about it would re-pipe the record onto that window. None means tmux did not answer (or has no
    server), which is not "no sessions".
    """
    proc = subprocess.run(
        tmux_argv("list-panes", "-a", "-F", "#{session_name} #{pane_pipe}"),
        check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    state = {}
    for line in proc.stdout.splitlines():
        # rpartition: the flag is the last field, and the owner's session names may hold spaces
        name, _, piped = line.rpartition(" ")
        if name:
            state[name] = state.get(name, False) or piped == "1"
    return state


def truncate_if_large(path, limit=LOG_MAX_BYTES, keep=LOG_KEEP_BYTES):
    """Drop the head of an oversized log, keeping its tail. Did it rotate?

    Safe under the live writer because tmux's `cat >>` holds the fd O_APPEND. Bytes appended
    between the read and the rewrite are lost. Every OSError is a False; the next pass measures
    again.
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

    A deque of chunks, so an append costs the chunk and not a copy of the buffer. Locked: the
    pane pump appends while the channel thread reads it whole. CPython's join never releases the
    GIL mid-join, but a free-threaded build has no such guarantee.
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
            # one write bigger than the whole window: drop everything before it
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
