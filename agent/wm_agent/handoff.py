"""The hand-over of one conversation between the panel and this Mac.

Continue in panel: `stop_external` stops the hand-started `claude` before the headless resume.
Before each signal it checks that the pid still runs a `claude` with the registered start time; a
pid that is gone or reused counts as stopped and is never signalled.

Continue on the Mac: once a handoff `stop` sees the pane dead, the agent stages
`<state>/handoffs/<session id>-<generation>.staged`, and the pane monitor publishes it as
`<session id>.json` once core acknowledged that generation's `wm.ended`, so the next run of the
conversation finds the row ended and attaches to it. Folder 0700, files 0600; ids, a folder and
a time, nothing else. `mooring continue <session>` reads it and execs, in that folder, `claude
--resume <id>` (behind `cswap run <n> --share-history --` for a pinned session), `codex resume
<id>` with `CODEX_HOME` set to the session's account, or an ACP agent's profile's `resume_argv`
with the id in it and its launch's environment changes; no shell runs. An ACP agent whose
profile has no `resume_argv` cannot continue in a terminal: `mooring continue` says so. A record goes
when `mooring continue` execs, when core attaches the next run to the session, when a start or
resume of the session opens its pane (one that fails first keeps it), and `KEEP_DAYS` after it
was written.
"""
import json
import logging
import os
import re
import signal
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from wm_agent import argv, cli, paths, procs, spool, statefile
from wm_agent.adapters import acp_profiles

log = logging.getLogger("wm.handoff")

INT_TERM_AFTER = 5.0
INT_KILL_AFTER = 15.0
INT_GIVE_UP_AFTER = 17.0
STOP_POLL_SECONDS = 0.5

KEEP_DAYS = 7
WAIT_POLL_SECONDS = 1.0
# every this many record checks the wait asks core whether the handoff still goes
CORE_POLL_EVERY = 5
# this many core reads of a `handed_off` end with no record yet, and the wait gives up
HANDED_OFF_READS = 3
REQUEST_TIMEOUT_SECONDS = 20

_SESSION = re.compile(r"[0-9]{1,18}")


# --- Continue in panel ------------------------------------------------------------------------

def stop_external(pid: int, start: datetime, *, kill: Callable[[int, int], None] = os.kill,
                  sleep: Callable[[float], None] = time.sleep,
                  monotonic: Callable[[], float] = time.monotonic, procs_mod=procs,
                  spool_dir: Path | None = None) -> None:
    """SIGINT at once, SIGTERM at `INT_TERM_AFTER`, SIGKILL at `INT_KILL_AFTER`; refused with
    `external_still_running` at `INT_GIVE_UP_AFTER`. Refused with `dialog_open` before any signal
    while the hook's waiting markers show an open request for that pid."""

    def ours() -> bool:
        return procs_mod.is_alive(pid, start) and procs_mod.runs_claude(pid)

    if not ours():
        return
    if spool.has_markers(pid, spool_dir):
        raise argv.Refused("dialog_open")
    steps = [(0.0, signal.SIGINT), (INT_TERM_AFTER, signal.SIGTERM),
             (INT_KILL_AFTER, signal.SIGKILL)]
    began = monotonic()
    while True:
        elapsed = monotonic() - began
        if elapsed >= INT_GIVE_UP_AFTER:
            raise argv.Refused("external_still_running")
        if steps and elapsed >= steps[0][0]:
            _, sig = steps.pop(0)
            try:
                kill(pid, sig)
            except ProcessLookupError:
                return
            except OSError as error:
                log.warning("signal %s to the hand-started claude failed: %s", sig,
                            type(error).__name__)
        sleep(STOP_POLL_SECONDS)
        if not ours():
            return


# --- the record -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Handoff:
    session_id: int
    agent: str
    agent_session_id: str
    cwd: str
    account: int | None
    at: str


def folder() -> Path:
    return paths.state_dir() / "handoffs"


def _path(session_id: int) -> Path:
    return folder() / f"{session_id}.json"


def _staged(session_id: int, generation: int) -> Path:
    return folder() / f"{session_id}-{generation}.staged"


def _body(session_id: int, agent: str, agent_session_id: str, cwd: str, account: int | None,
          now: datetime) -> str:
    return json.dumps({"session_id": session_id, "agent": agent,
                       "agent_session_id": agent_session_id, "cwd": cwd, "account": account,
                       "at": statefile.utc(now.timestamp())}) + "\n"


def write(session_id: int, agent: str, agent_session_id: str, cwd: str, account: int | None,
          now: datetime) -> None:
    """The record itself: for a session whose end core already has."""
    statefile.write_text(_path(session_id),
                         _body(session_id, agent, agent_session_id, cwd, account, now),
                         dir_mode=0o700)


def stage(session_id: int, generation: int, agent: str, agent_session_id: str, cwd: str,
          account: int | None, now: datetime) -> None:
    """The record, kept back until `publish` for that generation."""
    statefile.write_text(_staged(session_id, generation),
                         _body(session_id, agent, agent_session_id, cwd, account, now),
                         dir_mode=0o700)


def publish(session_id: int, generation: int) -> bool:
    """Core has the `wm.ended` of that generation: its staged record becomes the record. True
    when there was one."""
    try:
        os.replace(_staged(session_id, generation), _path(session_id))
    except FileNotFoundError:
        return False
    except OSError as error:
        log.warning("could not publish the handoff of session %s (%s)", session_id,
                    type(error).__name__)
        return False
    return True


def _parse(session_id: int, body: object) -> Handoff | None:
    if not isinstance(body, dict) or body.get("session_id") != session_id:
        return None
    try:
        checked = argv.validate_handoff(body)
        at = body.get("at")
        if not isinstance(at, str) or datetime.fromisoformat(at).tzinfo is None:
            return None
    except (argv.Refused, ValueError):
        return None
    if checked["agent_session_id"] != body["agent_session_id"]:
        return None
    return Handoff(session_id, checked["agent"], checked["agent_session_id"], checked["cwd"],
                   checked["account"], at)


def read(session_id: int) -> Handoff | None:
    """The record of that session, or None when there is none or it is not a valid one."""
    return _parse(session_id, statefile.read_json(_path(session_id)))


def remove(session_id: int) -> None:
    """The record of that session and any staged one."""
    try:
        for path in [_path(session_id), *folder().glob(f"{session_id}-*.staged")]:
            path.unlink(missing_ok=True)
    except OSError as error:
        log.warning("could not remove the handoff of session %s (%s)", session_id,
                    type(error).__name__)


def pending(now: datetime) -> list[dict]:
    """`[{session_id, at}]` of every valid record, by session id; a record older than
    `KEEP_DAYS` is removed."""
    rows = []
    try:
        names = sorted(path.name for path in folder().glob("*.json"))
        staged = list(folder().glob("*.staged"))
    except OSError:
        return []
    for path in staged:  # a pane whose end never came, or an agent that died before publishing
        try:
            if now.timestamp() - path.stat().st_mtime > KEEP_DAYS * 86400:
                path.unlink(missing_ok=True)
        except OSError:
            continue
    for name in names:
        stem = name.removesuffix(".json")
        if not _SESSION.fullmatch(stem):
            continue
        record = read(int(stem))
        if record is None:
            continue
        if now - datetime.fromisoformat(record.at) > timedelta(days=KEEP_DAYS):
            remove(record.session_id)
            continue
        rows.append({"session_id": record.session_id, "at": record.at})
    return sorted(rows, key=lambda row: row["session_id"])


def resume_argv(record: Handoff, cswap: str = "cswap") -> list[str]:
    """The command that reopens the conversation in a terminal, as its agent names it. Claude:
    `claude --resume <uuid>`, behind `cswap run <n> --share-history --` for a pinned session.
    Codex: `codex resume <thread id>`; its account is the `CODEX_HOME` `continue_main` sets.
    An ACP agent: its profile's `resume_argv` with the id in it, or `argv.Refused` for a profile
    without one. Ids only: the id and the account number were checked when the record was read,
    and an id never starts with a dash."""
    if record.agent == "codex":
        return ["codex", "resume", record.agent_session_id]
    profile = acp_profiles.PROFILES.get(record.agent)
    if profile is not None:
        command = acp_profiles.resume_command(profile, record.agent_session_id)
        if command is None:
            raise argv.Refused(f"{profile.label} cannot continue a session in a terminal")
        return command
    claude = ["claude", "--resume", str(uuid.UUID(record.agent_session_id))]
    if record.account is None:
        return claude
    return [cswap, "run", str(int(record.account)), "--share-history", "--", *claude]


# --- mooring continue --------------------------------------------------------------------------

def _say(message: str) -> None:
    print(message, file=sys.stderr)


def _ask_core(session_id: int, client) -> bool | None:
    """Ask core for Continue on the Mac. True when it waits for the turn to end, False when the
    stop went at once, None when nothing was asked (the reason is printed)."""
    from wm_agent.http import CoreUnreachable
    try:
        status, body = client.request("POST", f"/api/machine/sessions/{session_id}/handoff", {},
                                      retry=False)
    except CoreUnreachable as error:
        if error.maybe_sent:
            _say(f"{client.server} did not answer ({error}); the request may have reached the "
                 f"platform: run mooring continue {session_id} to check again")
        else:
            _say(f"{client.server} cannot be reached ({error}); nothing was asked")
        return None
    if status != 200:
        detail = body.get("detail")
        _say(detail if isinstance(detail, str) and detail else f"core answered HTTP {status}")
        return None
    return body.get("pending") is True


_HANDED_OFF = "handed_off"


def _gone_wrong(session_id: int, client) -> str | None:
    """Why the handoff no longer goes, from core's answer; None while it still may (or core
    cannot be read, which changes nothing); `_HANDED_OFF` for a `handed_off` end, whose record
    may still follow."""
    from wm_agent.http import CoreUnreachable
    try:
        status, body = client.request("GET", f"/api/machine/sessions/{session_id}/handoff",
                                      retry=False)
    except CoreUnreachable:
        return None
    if status != 200 or not isinstance(body, dict):
        return None
    if body.get("state") == "ended":
        reason = body.get("end_reason")
        if reason == "handed_off":
            return _HANDED_OFF
        return f"Session {session_id} ended ({reason}) and does not continue on this Mac"
    if body.get("handoff_pending") is True or body.get("stopping") is True:
        return None
    return (f"Session {session_id} was not stopped and still runs in the panel: run mooring "
            f"continue {session_id} to ask again")


def _wait(session_id: int, client, sleep: Callable[[float], None]) -> Handoff | str:
    """The record once it appears, or the reason the handoff no longer goes."""
    checks = handed_off = 0
    while (record := read(session_id)) is None:
        sleep(WAIT_POLL_SECONDS)
        checks += 1
        if checks % CORE_POLL_EVERY == 0 and read(session_id) is None:
            why = _gone_wrong(session_id, client)
            if why == _HANDED_OFF:
                # the record usually follows the end; one that never comes is shown in the panel
                handed_off += 1
                if handed_off < HANDED_OFF_READS:
                    continue
                return (f"Session {session_id} ended on this Mac; the command to continue it "
                        "is shown in the panel")
            if why is not None:
                return why
    return record


def _exec(record: Handoff, command: list[str], env: dict,
          execvpe: Callable[[str, list[str], dict], None]) -> None:
    """Exec `command`, the record removed first: from here the conversation runs in this
    terminal, so the notice goes. A failed exec puts the record back."""
    path = _path(record.session_id)
    try:
        text = path.read_text()
    except OSError:
        text = None
    remove(record.session_id)
    try:
        execvpe(command[0], command, env)
    except OSError:
        if text is not None:
            statefile.write_text(path, text, dir_mode=0o700)
        raise


def continue_main(argv_list: list[str], *, client=None,
                  execvpe: Callable[[str, list[str], dict], None] = os.execvpe,
                  chdir: Callable[[str], None] = os.chdir,
                  sleep: Callable[[float], None] = time.sleep,
                  find_cswap: Callable[[], str | None] | None = None,
                  codex_homes: Callable[[], tuple[Path, ...]] | None = None) -> int:
    if cli.asks_for_help(argv_list):
        return cli.print_usage("continue")
    if len(argv_list) != 1 or not _SESSION.fullmatch(argv_list[0]):
        _say(f"usage: {cli.USAGE['continue']}")
        return 2
    session_id = int(argv_list[0])
    record = read(session_id)
    if record is None:
        if client is None:
            from wm_agent.config import load_credentials
            from wm_agent.http import CoreClient
            creds = load_credentials()
            if creds is None:
                _say("This Mac is not paired (mooring pair)")
                return 1
            client = CoreClient(creds.server, creds.token, timeout=REQUEST_TIMEOUT_SECONDS)
        try:
            waits = _ask_core(session_id, client)
            if waits is None:
                return 1
            print(f"Waiting for session {session_id} to finish its turn" if waits
                  else f"Waiting for session {session_id} to stop", flush=True)
            record = _wait(session_id, client, sleep)
        except KeyboardInterrupt:
            _say(f"Stopped waiting. Session {session_id} still continues on this Mac after its "
                 f"turn: run mooring continue {session_id} then.")
            return 130
        if isinstance(record, str):
            _say(record)
            return 1
    if not os.path.isdir(record.cwd):
        _say(f"The folder of session {session_id} is gone: {record.cwd}")
        return 1
    cswap = "cswap"
    env = {name: value for name, value in os.environ.items() if not name.startswith("WM_")}
    if record.agent == "codex":
        from wm_agent.adapters.codex_launch import HOME_ENV, UNSET_ENV, home_for
        from wm_agent.config import load_config
        try:
            homes = codex_homes() if codex_homes is not None else load_config().codex_homes
        except ValueError as error:
            _say(str(error))
            return 1
        for name in UNSET_ENV:
            env.pop(name, None)
        try:
            env[HOME_ENV] = str(home_for(homes, record.account))
        except argv.Refused:
            _say(f"Session {session_id} runs on Codex account {record.account}, and config.toml "
                 f"lists {len(homes)} codex_homes")
            return 1
    elif record.agent in acp_profiles.PROFILES:
        profile = acp_profiles.PROFILES[record.agent]
        for name in acp_profiles.unset_env(profile):
            env.pop(name, None)
        env.update(profile.set_env)
    elif record.account is not None:
        if find_cswap is None:
            from wm_agent.tools import find_cswap
        found = find_cswap()
        if found is None:
            _say(f"Session {session_id} runs on cswap account {record.account}, and cswap is "
                 "not installed")
            return 1
        cswap = found
    try:
        command = resume_argv(record, cswap)
    except argv.Refused as refused:
        _say(f"Session {session_id}: {refused.reason}")
        return 1
    chdir(record.cwd)
    try:
        _exec(record, command, env, execvpe)
    except OSError as error:
        _say(f"could not run {command[0]}: {error.strerror or type(error).__name__}")
        return 1
    return 0
