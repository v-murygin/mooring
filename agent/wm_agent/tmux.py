"""The tmux surface the agent uses, and nothing else.

Every call goes through subprocess with an argv LIST and no shell, and every
call names the agent's PRIVATE socket (`tmux -L <socket>`): the owner's own
tmux sessions on the default socket are never listed, targeted or killed from
here. The socket name is read per call so a test or a second tenant can point
the same code at another server through `WM_TMUX_SOCKET`.
"""
import json
import os
import re
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from wm_agent.paths import state_dir

SOCKET = "wm"


def socket_name():
    """The private socket this process talks to, read on every call."""
    return os.environ.get("WM_TMUX_SOCKET") or SOCKET


def tmux_argv(*args):
    """`tmux -L <socket> <args>`: the one place an argv starts."""
    return ["tmux", "-L", socket_name(), *args]


class TmuxUnreadable(RuntimeError):
    """tmux answered something that is neither sessions nor "no server".

    Its own sentence, because the caller has to be able to tell it from an
    empty list. Core's session rows are corrected FROM tmux, so a tmux
    this process cannot read is not evidence about anything: a reconcile that
    meets this must change no row, and an empty list is a positive statement
    that there are none.
    """


# What tmux says when there is genuinely no server. MEASURED on tmux 3.7b
# (2026-08-16), not guessed, because the whole distinction below rests on the
# exact text:
#
#   $ tmux -L never-started list-sessions
#   error connecting to /private/tmp/tmux-501/never-started (No such file or directory)
#   $ tmux -L probe kill-server && tmux -L probe list-sessions
#   no server running on /private/tmp/s-probe-tmp/tmux-501/probe
#
# Both exit 1, and which one comes out depends only on whether the socket file
# is there: absent when nothing has ever run on it, left behind by a server
# that has exited. Both mean zero sessions, and both are the NORMAL case here -
# the agent asks on every heartbeat and starts before any session exists.
#
# The ENOENT text is matched in full rather than by its `error connecting to`
# prefix alone, because a third message shares that prefix and means the
# opposite: `error connecting to <path> (Permission denied)` (measured the same
# way) is a tmux this process cannot read, and reading it as "no sessions" is
# exactly the confusion this function exists to end.
_NO_SERVER = "no server running on "
_NO_SOCKET = ("error connecting to ", "(No such file or directory)")


def _says_there_is_no_server(stderr):
    text = (stderr or "").strip()
    return (text.startswith(_NO_SERVER)
            or (text.startswith(_NO_SOCKET[0]) and text.endswith(_NO_SOCKET[1])))


def _target(name):
    """The `-t` argument that means this session and no other.

    A bare `-t <name>` is NOT an exact match. tmux resolves a target session by
    trying the exact name, then a PREFIX match, then fnmatch - so with only
    `cs-12` open, `tmux has-session -t cs-1` exits 0 (measured, tmux 3.7c).
    `cs-<id>` is a prefix of `cs-<id><digit>` for every session id, so the
    wrong answer is not a corner case here: it is what happens as soon as a
    machine has had ten sessions. The leading `=` forces the exact-name lookup.

    Only lookups need this. `new-session -s` takes a literal name and creates
    it, so there is nothing there to match against.
    """
    return "=" + name


def has_session(name):
    """Whether tmux has this exact session. Output is discarded: with no server
    running, `has-session` writes its complaint to stderr and exits non-zero,
    which is the answer we want and not a thing to log every time."""
    return _ok(tmux_argv("has-session", "-t", _target(name)))


def _ok(argv):
    """Run a tmux command whose only answer is its exit code. Output is
    discarded for the reason `has_session` discards it: the complaint tmux
    writes when a session is gone is the answer, not a thing to log."""
    return subprocess.run(argv, check=False, capture_output=True).returncode == 0


def send_keys_argv(session, text):
    """`tmux send-keys`, LITERALLY, into this session's active pane.

    `-l` IS THE WHOLE POINT AND IT IS NOT COSMETIC. Without it every argument
    is looked up as a tmux KEY NAME, so the three characters `C-c` that a
    viewer typed arrive at the pane as one 0x03. Measured: `send-keys -- 'C-c'`
    put `03` into the pane's stdin, `send-keys -l -- 'C-c'` put `43 2d 63`.
    Wired without `-l`, this panel would turn a person spelling something out
    into somebody interrupting an unattended agent.

    `-l` is literal all the way down, which is what makes it safe to hand the
    browser's bytes to: a backslash passes through (`a\\nb` arrived as
    `61 5c 6e 62`, not as a newline), UTF-8 stays byte-exact (`65 c3 a9 1b 5b
    41` round-tripped whole), CR arrives as `0d`, and control bytes (`09`,
    `7f`) arrive as themselves. There is exactly ONE exception, and it is
    tmux's command lexer rather than `-l` - see SEMICOLON.

    `--` because a viewer may type text that begins with a hyphen (measured:
    `-l -- '-x'` arrived as `-x`), and `=<session>:` because `-t` here takes a
    target-PANE and a bare name PREFIX-matches - the same trap `_target` and
    `pane.capture_argv` each exist for. The trailing `:` is what makes it a
    pane target at all.
    """
    return tmux_argv("send-keys", "-t", f"={session}:", "-l", "--", text)


# The one byte `-l` cannot carry, and the hex escape that carries it.
#
# tmux's own command lexer eats a SINGLE trailing `;` before `-l` ever sees the
# argument, because `;` is its command separator. Measured: `-l -- 'ab;'` wrote
# `ab`, `-l -- 'a;;'` wrote `a;`, and `-l -- ';'` wrote NOTHING AT ALL, while
# `a;b` and `a;;b` came through whole. So a viewer whose keystroke is a
# semicolon - the end of a shell command, every second line of C - types into a
# void, and nothing tells them.
#
# The escape tmux documents (`\;`) is not usable here: it also consumes a
# backslash the viewer typed, so `a\;` and `a;` would become the same keystroke.
# `-H` takes hex and writes the byte (measured: `-H 3b 3b` wrote `3b 3b`), which
# is exact for this one ASCII byte. It is deliberately NOT used for the whole
# string: what `-H` does above 0x7f depends on whether the pane is in UTF-8 mode
# (`-H e9` wrote the raw byte `e9` on this server, where a UTF-8 pane would have
# written `c3 a9`), and a keyboard that mangles accented text in some sessions
# and not others is worse than the one measured behaviour `-l` already gives.
SEMICOLON = ";"
SEMICOLON_HEX = "3b"


def send_semicolons_argv(session, count):
    """`count` literal `;` bytes, the one thing `send_keys_argv` cannot say."""
    return tmux_argv("send-keys", "-t", f"={session}:", "-H",
                     *[SEMICOLON_HEX] * count)


def send_keys(session, text):
    """Type `text` into this session's pane. Did tmux take it?

    One call, or two when the text ends in a semicolon (see SEMICOLON). The
    trailing run is stripped and re-sent as bytes, which also happens to get
    right the case an escape would break: `a\\;` strips to `a\\`, which `-l`
    sends verbatim (measured: a trailing backslash survives on its own), and the
    `;` lands after it.

    ANSWERED, NOT RAISED, and the agent drops the answer. A keystroke is a
    window and never a control path: a viewer who typed into a session that
    ended a moment ago has nothing useful to be told, and this must not be able
    to fail a pass.
    """
    body = text.rstrip(SEMICOLON)
    trailing = len(text) - len(body)
    if body and not _ok(send_keys_argv(session, body)):
        # The semicolons are NOT sent anyway: half a keystroke sequence is worse
        # input than none, and whatever refused the first call - a session that
        # has gone - refuses the second.
        return False
    return not trailing or _ok(send_semicolons_argv(session, trailing))


def resize_window_argv(session, cols, rows):
    """`tmux resize-window` for the session's CURRENT window.

    WHICH WINDOW, since a session may have more than one. `-t` here takes a
    target-WINDOW, and `=<name>:` is the exact session and then its current
    window - measured with two windows open, where only the active one changed
    size and the other kept 80x24. Every session this system opens has exactly
    one: the agent creates window 0 and nothing in this repo opens a second,
    so "the current window" and "the session's window" name the same window in
    every session the agent ever creates. A second window is
    something the owner opened by hand, and following the one they are looking
    at is the only reading of a geometry frame that is ever right; resizing
    every window in the session would reshape panes nobody is watching to fit a
    phone.

    WHAT IT COSTS, also measured: `-x/-y` moves that window's `window-size`
    option from `latest` to `manual`, so a locally attached tmux client stops
    resizing it afterwards. That is the honest price of letting a browser drive
    the geometry - it is per window, and `tmux setw -t <name> -u window-size`
    puts it back.
    """
    return tmux_argv("resize-window", "-t", f"={session}:",
                     "-x", str(cols), "-y", str(rows))


def resize_window(session, cols, rows):
    """Give this session's window the viewer's geometry. Did tmux take it?

    The BOUNDS ARE THE CALLER'S. the agent's command handler is where a frame off
    the wire is judged, and it refuses anything that is not a plain int in range
    before a number from a browser is formatted into an argv here.
    """
    return _ok(resize_window_argv(session, cols, rows))


def kill_session(name):
    """End a session. Did tmux have it? Callers that only want it gone ignore the
    answer: killing a session that is already gone is the outcome they wanted."""
    return _ok(tmux_argv("kill-session", "-t", _target(name)))


# Platform sessions: `cs-<session_id>` on the private socket, one pane each.
#
# What tmux ever sees from here: the socket, `cs-<digits>`, format strings,
# digits and the launch spec's path. Owner text (prompt, title), the cwd and env
# values go through `write_launch_spec` instead, because tmux's argument lexer
# eats a trailing `;` from any argv item and its `\\;` escape is lossy (see
# SEMICOLON), for `new-session` and `respawn-pane` as much as for `send-keys`.

SESSION_PREFIX = "cs-"
_SESSION_NAME = re.compile(r"cs-(\d+)")


def _number(value) -> str:
    """A session id or generation as tmux sees it: digits, or nothing at all."""
    if type(value) is not int or value < 0:
        raise ValueError(f"not a non-negative int: {value!r}")
    return str(value)


def session_name(session_id: int) -> str:
    return SESSION_PREFIX + _number(session_id)


def target(session_id: int) -> str:
    """`=cs-<id>:` - the exact session and its current window/pane.

    The trailing `:` matters (measured, tmux 3.7c): `set-option -t =cs-1` fails
    with "no such session: =cs-1" and aborts the rest of a chained command list,
    while `-t =cs-1:` works, and with `cs-1` and `cs-12` both open it touches
    only `cs-1`."""
    return "=" + session_name(session_id) + ":"


class TmuxRefused(RuntimeError):
    """tmux exited non-zero for a start or respawn; the message is its stderr.
    `printed_pid` is the pane pid tmux printed before a later chained command failed,
    else None."""

    def __init__(self, message: str, printed_pid: int | None = None):
        super().__init__(message)
        self.printed_pid = printed_pid


def write_launch_spec(session_id: int, generation: int, argv: list[str], cwd: Path,
                      env: dict[str, str]) -> Path:
    """`state_dir()/launch/cs-<id>-g<gen>.json`, file 0600, directory 0700, moved
    into place whole. `wm_agent.launch` removes it before it execs."""
    directory = state_dir() / "launch"
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    path = directory / f"{session_name(session_id)}-g{_number(generation)}.json"
    temp = path.with_name(path.name + ".tmp")
    payload = json.dumps({"argv": list(argv), "cwd": str(cwd), "env": dict(env)})
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(payload)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return path


def launcher_argv(spec: Path) -> list[str]:
    """Isolated mode (`-I`): the pane's cwd, `PYTHONPATH` and the user site never reach
    `sys.path`, so a `json.py` in the folder a session starts from is never imported."""
    return [sys.executable, "-I", "-m", "wm_agent.launch", str(spec)]


def _run_launch(session_id: int, generation: int, argv: list[str], cwd: Path,
                env: dict[str, str], build) -> int:
    """Write the spec, run the ONE tmux invocation `build(launcher)` returns, and
    read the pane pid it prints. A refused invocation never runs the launcher,
    so its spec is removed here."""
    spec = write_launch_spec(session_id, generation, argv, cwd, env)
    result = subprocess.run(tmux_argv(*build(launcher_argv(spec))), check=False,
                            capture_output=True, text=True)
    printed = (result.stdout or "").strip()
    if result.returncode != 0:
        spec.unlink(missing_ok=True)
        raise TmuxRefused((result.stderr or "").strip() or f"tmux exited {result.returncode}",
                          int(printed) if printed.isdigit() else None)
    return int(printed)


def new_session(session_id: int, cwd: Path, argv: list[str], env: dict[str, str],
                generation: int) -> int:
    """Open `cs-<id>` running `argv` in `cwd`; the pane pid.

    One invocation, so the session never exists without `remain-on-exit` (a
    command that exits at once still leaves a dead pane with its status) or
    without its generation. When `new-session` printed a pid but a chained
    `set-option` failed, the session this call opened is killed before the refusal
    is raised, so a refused start never leaves a claude running."""
    t = target(session_id)
    try:
        return _run_launch(session_id, generation, argv, cwd, env, lambda launcher: [
            "new-session", "-d", "-P", "-F", "#{pane_pid}", "-s", session_name(session_id),
            "--", *launcher,
            ";", "set-option", "-w", "-t", t, "remain-on-exit", "on",
            ";", "set-option", "-t", t, "@wm_generation", _number(generation)])
    except TmuxRefused as refused:
        if refused.printed_pid is not None and has_session(session_name(session_id)):
            kill_session(session_name(session_id))
        raise


def respawn(session_id: int, argv: list[str], env: dict[str, str], generation: int,
            cwd: Path) -> int:
    """Run `argv` again in the DEAD pane of `cs-<id>` as `generation`; the new pid.

    One invocation: the respawn, the generation and the pid read together, so no
    reader sees the new process under the old generation. `respawn-pane` has no
    `-P/-F`, so the pid comes from a chained `display-message -p`. No `-k`: tmux
    itself refuses a live pane ("respawn pane failed: pane cs-5:0.0 still
    active", rc 1), which is the refusal a resume of a running session needs."""
    t = target(session_id)
    return _run_launch(session_id, generation, argv, cwd, env, lambda launcher: [
        "respawn-pane", "-t", t, "--", *launcher,
        ";", "set-option", "-t", t, "@wm_generation", _number(generation),
        ";", "display-message", "-p", "-t", t, "#{pane_pid}"])


@dataclass(frozen=True)
class PaneInfo:
    session_id: int
    dead: bool
    dead_status: int | None
    dead_signal: str | None
    pane_pid: int
    generation: int | None
    # The owner's stop was asked of THIS generation (`mark_stopped`).
    stopped: bool = False


_PANE_FORMAT = ("#{session_name}\t#{pane_dead}\t#{pane_dead_status}\t#{pane_dead_signal}"
                "\t#{pane_pid}\t#{@wm_generation}\t#{@wm_stopped}")


def _signal_number(name: str) -> int | None:
    """tmux reports a signal by name (`kill`, measured), or by number where the
    platform has no names."""
    if name.isdigit():
        return int(name)
    try:
        return signal.Signals["SIG" + name.upper()].value
    except KeyError:
        return None


def _pane_info(session_id: int, fields: list[str]) -> PaneInfo:
    dead_flag, status, sig, pid, generation, stopped = fields
    dead = dead_flag == "1"
    dead_status = int(status) if status else None
    if dead and dead_status is None and sig:
        # A signal death reports no status (measured: SIGKILL -> status empty,
        # signal `kill`); the shell's 128 + signum gives every dead pane one.
        number = _signal_number(sig)
        dead_status = 128 + number if number is not None else None
    return PaneInfo(session_id, dead, dead_status, sig or None, int(pid),
                    int(generation) if generation else None,
                    stopped=bool(stopped) and stopped == generation)


def list_panes() -> list[PaneInfo] | None:
    """The first pane of every `cs-<digits>` session; `[]` when there is no
    server, None when tmux cannot be read (see TmuxUnreadable)."""
    result = subprocess.run(tmux_argv("list-panes", "-a", "-F", _PANE_FORMAT), check=False,
                            capture_output=True, text=True)
    if result.returncode != 0:
        return [] if _says_there_is_no_server(result.stderr) else None
    panes: dict[int, PaneInfo] = {}
    try:
        for line in result.stdout.splitlines():
            name, *fields = line.split("\t")
            match = _SESSION_NAME.fullmatch(name)
            if match is None:
                continue
            session_id = int(match.group(1))
            if session_id not in panes:
                panes[session_id] = _pane_info(session_id, fields)
    except ValueError:
        return None
    return list(panes.values())


def mark_stopped(session_id: int, generation: int) -> bool:
    """Note on `cs-<id>` that the owner stopped `generation`: the pane monitor kills its dead
    pane as soon as core has the end, not after the linger. Kept by tmux, so an agent
    restart still knows; a resume's next generation is not marked."""
    return _ok(tmux_argv("set-option", "-t", target(session_id), "@wm_stopped",
                         _number(generation)))


def kill_dead(session_id: int, generation: int) -> bool:
    """Kill `cs-<id>` only if its pane is still dead AND still `generation`. Did
    it kill? A resume in between makes the pane live or another generation, and
    either leaves it alone. Callers hold `SessionMap.lock_for(session_id)`, so no
    respawn lands between this read and the kill."""
    pane = next((p for p in list_panes() or () if p.session_id == session_id), None)
    if pane is None or not pane.dead or pane.generation != generation:
        return False
    return kill_session(session_name(session_id))


def interrupt(session_id: int) -> bool:
    """Ctrl-C into the pane: `C-c` as a key NAME, so no `-l` here (see
    send_keys_argv for what `-l` would do to it)."""
    return _ok(tmux_argv("send-keys", "-t", target(session_id), "C-c"))
