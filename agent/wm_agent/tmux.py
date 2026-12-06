"""The tmux surface the agent uses, and nothing else.

Every call is an argv list on the agent's PRIVATE socket (`tmux -L <socket>`, read per call from
`WM_TMUX_SOCKET`): the owner's default-socket sessions are never touched from here.
"""
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from wm_agent.adapters.registry import AGENT_RX
from wm_agent.bridge import SESSION_SCOPED
from wm_agent.paths import state_dir

SOCKET = "wm"


def socket_name():
    """The private socket this process talks to, read on every call."""
    return os.environ.get("WM_TMUX_SOCKET") or SOCKET


def tmux_argv(*args):
    """`tmux -L <socket> <args>`: the one place an argv starts."""
    return ["tmux", "-L", socket_name(), *args]


class TmuxUnreadable(RuntimeError):
    """tmux answered something that is neither sessions nor "no server". A reconcile that meets
    this must change no row: only an empty list says there are none."""


# What tmux says when there is no server (tmux 3.7b): "error connecting to <path> (No such file
# or directory)" when the socket was never used, "no server running on <path>" when a server
# exited; both exit 1 and both mean zero sessions. The ENOENT text is matched in full because
# "error connecting to <path> (Permission denied)" means a tmux this process cannot read.
_NO_SERVER = "no server running on "
_NO_SOCKET = ("error connecting to ", "(No such file or directory)")


def _says_there_is_no_server(stderr):
    text = (stderr or "").strip()
    return (text.startswith(_NO_SERVER)
            or (text.startswith(_NO_SOCKET[0]) and text.endswith(_NO_SOCKET[1])))


def _target(name):
    """The `-t` argument that means this session and no other. A bare `-t cs-1` PREFIX-matches
    `cs-12` (tmux 3.7c); the leading `=` forces the exact name. `new-session -s` needs none."""
    return "=" + name


def has_session(name):
    """Whether tmux has this exact session. Output is discarded: with no server tmux complains
    on stderr, which is the answer, not a thing to log."""
    return _ok(tmux_argv("has-session", "-t", _target(name)))


def _ok(argv):
    """Run a tmux command whose only answer is its exit code; output is discarded."""
    return subprocess.run(argv, check=False, capture_output=True).returncode == 0


def kill_session(name):
    """End a session. Did tmux have it?"""
    return _ok(tmux_argv("kill-session", "-t", _target(name)))


# Platform sessions: `cs-<session_id>` on the private socket, one pane each. tmux sees only the
# socket, `cs-<digits>`, format strings, digits and the launch spec's path: owner text, the cwd
# and env values go through `write_launch_spec`, because tmux's command lexer eats a
# trailing `;`.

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
    """`=cs-<id>:` - the exact session and its current window/pane. Without the trailing `:`,
    `set-option -t =cs-1` fails and aborts the rest of a chained command list (tmux 3.7c)."""
    return "=" + session_name(session_id) + ":"


class TmuxRefused(RuntimeError):
    """tmux exited non-zero for a start or respawn; the message is its stderr.
    `printed_pid` is the pane pid tmux printed before a later chained command failed,
    else None."""

    def __init__(self, message: str, printed_pid: int | None = None):
        super().__init__(message)
        self.printed_pid = printed_pid


def write_launch_spec(session_id: int, generation: int, argv: list[str], cwd: Path,
                      env: dict[str, str], unset: Sequence[str] = ()) -> Path:
    """`state_dir()/launch/cs-<id>-g<gen>.json` `{argv, cwd, env, session_id, unset}`, file
    0600, directory 0700, moved into place whole. `wm_agent.bridge` removes it before it starts
    the agent process, without the `unset` names in its environment."""
    directory = state_dir() / "launch"
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    path = directory / f"{session_name(session_id)}-g{_number(generation)}.json"
    temp = path.with_name(path.name + ".tmp")
    payload = json.dumps({"argv": list(argv), "cwd": str(cwd), "env": dict(env),
                          "session_id": session_id, "unset": list(unset)})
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
    return [sys.executable, "-I", "-m", "wm_agent.bridge", str(spec)]


def client_env() -> dict[str, str]:
    """This process's environment without the session-scoped names: a `new-session` that starts
    the server hands it this, so a server the agent starts begins clean. The bridge drops the
    same names again, for a server something else started."""
    return {k: v for k, v in os.environ.items() if k not in SESSION_SCOPED}


def _run_launch(session_id: int, generation: int, argv: list[str], cwd: Path,
                env: dict[str, str], build, unset: Sequence[str]) -> int:
    """Write the spec, run the ONE tmux invocation `build(launcher)` returns, and read the pane
    pid it prints. A refused invocation never runs the launcher, so its spec is removed here."""
    spec = write_launch_spec(session_id, generation, argv, cwd, env, unset)
    result = subprocess.run(tmux_argv(*build(launcher_argv(spec))), check=False,
                            capture_output=True, text=True, env=client_env())
    printed = (result.stdout or "").strip()
    if result.returncode != 0:
        spec.unlink(missing_ok=True)
        raise TmuxRefused((result.stderr or "").strip() or f"tmux exited {result.returncode}",
                          int(printed) if printed.isdigit() else None)
    return int(printed)


def _agent_option(t: str, agent: str) -> list[str]:
    """The chained `set-option` that names the pane's agent (`@wm_agent`). tmux reads a
    trailing `;` as a command separator, so only a registry-shaped name is let through."""
    if not AGENT_RX.fullmatch(agent):
        raise TmuxRefused(f"not an agent name: {agent!r}")
    return [";", "set-option", "-t", t, "@wm_agent", agent]


def new_session(session_id: int, cwd: Path, argv: list[str], env: dict[str, str],
                generation: int, unset: Sequence[str] = (), *, agent: str) -> int:
    """Open `cs-<id>` running `argv` in `cwd`; the pane pid. One invocation, so the session never
    exists without `remain-on-exit`, its generation or its `agent`; a session whose chained
    `set-option` failed is killed before the refusal is raised."""
    t = target(session_id)
    agent_option = _agent_option(t, agent)
    try:
        return _run_launch(session_id, generation, argv, cwd, env, lambda launcher: [
            "new-session", "-d", "-P", "-F", "#{pane_pid}", "-s", session_name(session_id),
            "--", *launcher,
            ";", "set-option", "-w", "-t", t, "remain-on-exit", "on",
            ";", "set-option", "-t", t, "@wm_generation", _number(generation),
            *agent_option], unset)
    except TmuxRefused as refused:
        if refused.printed_pid is not None and has_session(session_name(session_id)):
            kill_session(session_name(session_id))
        raise


def respawn(session_id: int, argv: list[str], env: dict[str, str], generation: int,
            cwd: Path, unset: Sequence[str] = (), *, agent: str) -> int:
    """Run `argv` again in the DEAD pane of `cs-<id>` as `generation` (and `agent`); the new
    pid. One invocation, so no reader sees the new process under the old generation. No `-k`:
    tmux refuses a live pane, which is the refusal a resume of a running session needs."""
    t = target(session_id)
    agent_option = _agent_option(t, agent)
    return _run_launch(session_id, generation, argv, cwd, env, lambda launcher: [
        "respawn-pane", "-t", t, "--", *launcher,
        ";", "set-option", "-t", t, "@wm_generation", _number(generation),
        *agent_option,
        ";", "display-message", "-p", "-t", t, "#{pane_pid}"], unset)


@dataclass(frozen=True)
class PaneInfo:
    session_id: int
    dead: bool
    dead_status: int | None
    dead_signal: str | None
    # None for a dead pane on tmux 3.8, which no longer prints the pid that died.
    pane_pid: int | None
    generation: int | None
    # The owner's stop was asked of THIS generation (`mark_stopped`).
    stopped: bool = False
    # When tmux opened the session, in epoch seconds.
    created_at: int | None = None
    # The folder of the pane's foreground process (`claude`); None when tmux prints none.
    cwd: str | None = None
    # THIS generation's start or resume wrote a first prompt (`mark_prompted`).
    prompted: bool = False
    # The agent the pane runs (`@wm_agent`); empty when the pane names none.
    agent: str = ""


_PANE_FORMAT = ("#{session_name}\t#{pane_dead}\t#{pane_dead_status}\t#{pane_dead_signal}"
                "\t#{pane_pid}\t#{@wm_generation}\t#{@wm_stopped}\t#{@wm_prompted}"
                "\t#{@wm_agent}\t#{session_created}\t#{pane_current_path}")


def _signal_number(name: str) -> int | None:
    """tmux reports a signal by name (`kill`), or by number where the platform has no names."""
    if name.isdigit():
        return int(name)
    try:
        return signal.Signals["SIG" + name.upper()].value
    except KeyError:
        return None


def _pane_info(session_id: int, fields: list[str]) -> PaneInfo:
    dead_flag, status, sig, pid, generation, stopped, prompted, agent, created, cwd = fields
    dead = dead_flag == "1"
    dead_status = int(status) if status else None
    if dead and dead_status is None and sig:
        # a signal death reports no status (SIGKILL -> status empty, signal `kill`); the
        # shell's 128 + signum gives every dead pane one
        number = _signal_number(sig)
        dead_status = 128 + number if number is not None else None
    return PaneInfo(session_id, dead, dead_status, sig or None, int(pid) if pid else None,
                    int(generation) if generation else None,
                    stopped=bool(stopped) and stopped == generation,
                    prompted=bool(prompted) and prompted == generation,
                    created_at=int(created) if created else None, cwd=cwd or None,
                    agent=agent)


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
            # the folder is the last field and the only free text: a tab in it stays in it
            name, *fields = line.split("\t", 10)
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


def mark_prompted(session_id: int, generation: int) -> bool:
    """Note on `cs-<id>` that the start or resume of `generation` wrote a first prompt (a flag,
    never its text): an agent restart before the runtime saw Claude's answer to `initialize`
    still spools that prompt's `agent.turn_started`."""
    return _ok(tmux_argv("set-option", "-t", target(session_id), "@wm_prompted",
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


# Machine shell: one `machine-shell` session on the private socket, never a `cs-<digits>` name, so
# `list_panes` never reports it. tmux sees only constants, the checked shell path and home, and
# digits: the owner's keys reach the shell as pty bytes (`wm_agent.shell`), never as arguments.

SHELL_SESSION = "machine-shell"


def shell_target() -> str:
    """`=machine-shell:` - the exact session and its current window/pane."""
    return _target(SHELL_SESSION) + ":"


def new_shell(argv: list[str], cwd: Path, cols: int, rows: int) -> None:
    """Open `machine-shell` running `argv` in `cwd` at `cols` x `rows`, without a status line.
    One invocation; a session whose chained `set-option` failed is killed before the refusal
    is raised."""
    result = subprocess.run(tmux_argv(
        "new-session", "-d", "-s", SHELL_SESSION, "-c", str(cwd), "-x", _number(cols),
        "-y", _number(rows), "--", *argv,
        ";", "set-option", "-t", shell_target(), "status", "off"),
        check=False, capture_output=True, text=True, env=client_env())
    if result.returncode != 0:
        if has_shell():
            kill_shell()
        raise TmuxRefused((result.stderr or "").strip() or f"tmux exited {result.returncode}")


def shell_attach_argv() -> list[str]:
    """The tmux client the agent runs on its own pty."""
    return tmux_argv("attach-session", "-t", _target(SHELL_SESSION))


def has_shell() -> bool:
    return has_session(SHELL_SESSION)


def kill_shell() -> bool:
    return kill_session(SHELL_SESSION)
