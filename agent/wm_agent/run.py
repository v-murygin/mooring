"""`wm run`: start claude through the agent when it is up, directly when it is not."""
import os
import sys
import time

from wm_agent import cli, config, paths, tmux
from wm_agent.http import CoreClient, CoreUnreachable

ALIVE_FRESH_SECONDS = 60
ATTACH_WAIT_SECONDS = 20
POLL_SECONDS = 0.25
REGISTER_TIMEOUT_SECONDS = 10

sleep = time.sleep
monotonic = time.monotonic


def real_claude() -> str | None:
    """The first `claude` on PATH that is not this `wm` executable."""
    own = os.path.realpath(sys.argv[0]) if sys.argv and sys.argv[0] else None
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        candidate = os.path.join(directory, "claude")
        if (os.path.isfile(candidate) and os.access(candidate, os.X_OK)
                and os.path.realpath(candidate) != own):
            return candidate
    return None


def _agent_is_up() -> str | None:
    """None when the agent looks up, else the reason it does not."""
    try:
        age = time.time() - paths.alive_path().stat().st_mtime
    except OSError:
        return "workflow-murygin agent is not running"
    if age >= ALIVE_FRESH_SECONDS:
        return "workflow-murygin agent is not running"
    return None


def _exec_claude(argv: list[str], reason: str) -> int:
    print(f"{reason} - starting claude directly", file=sys.stderr)
    real = real_claude()
    if real is None:
        print("claude was not found on PATH", file=sys.stderr)
        return 127
    os.execv(real, [real, *argv])
    return 0


def main(argv: list[str]) -> int:
    if cli.asks_for_help(argv):
        # Nothing registered and no claude started. With `alias claude='wm run'`,
        # `claude --help` lands here too; `command claude --help` is claude's own.
        return cli.print_usage("run", "Every argument goes to claude. For claude's own help: "
                                      "command claude --help")
    reason = _agent_is_up()
    creds = config.load_credentials() if reason is None else None
    if reason is None and creds is None:
        reason = "workflow-murygin is not paired"
    if reason is not None:
        return _exec_claude(argv, reason)
    client = CoreClient(creds.server, creds.token)
    try:
        status, payload = client.request(
            "POST", "/api/machine/sessions",
            {"origin": "local", "cwd": os.getcwd(), "extra_args": argv},
            retry=False, timeout=REGISTER_TIMEOUT_SECONDS)
    except CoreUnreachable as error:
        if error.maybe_sent:
            # core may have queued the start: a direct claude would be a second one
            print("workflow-murygin core did not answer in time; the agent may still open "
                  f"the session: tmux -L {tmux.socket_name()} ls", file=sys.stderr)
            return 1
        return _exec_claude(argv, "workflow-murygin core is unreachable")
    session_id = payload.get("session_id")
    if not 200 <= status < 300 or type(session_id) is not int:
        return _exec_claude(argv, f"workflow-murygin core refused the session (HTTP {status})")
    name = tmux.session_name(session_id)
    deadline = monotonic() + ATTACH_WAIT_SECONDS
    while True:
        if tmux.has_session(name):
            # tmux refuses to attach from inside a tmux client unless TMUX is unset
            env = {k: v for k, v in os.environ.items() if k != "TMUX"}
            os.execvpe("tmux", tmux.tmux_argv("attach-session", "-t", "=" + name), env)
            return 0
        if monotonic() >= deadline:
            break
        sleep(POLL_SECONDS)
    print(f"The agent has not opened {name} yet; it may still open: "
          f"tmux -L {tmux.socket_name()} attach -t {name}", file=sys.stderr)
    return 1
