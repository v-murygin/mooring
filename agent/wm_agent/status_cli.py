"""`wm status`: this Mac's agent, watchdog and power, from local facts only.

No network call: credentials, launchd, the state files and pmset. Always exit 0; a fact that
cannot be read is null."""
import argparse
import os
import time
from pathlib import Path

from wm_agent import (
    cli,
    cliout,
    control_lock,
    fuse,
    install,
    launcher,
    paths,
    power,
    statefile,
    watchdog,
)
from wm_agent.config import load_config, load_credentials

NOTE_CHARS = 500
# The app waits 10 s for `wm status`: every launchctl and pmset call of one answer shares this.
BUDGET_SECONDS = 8.0
_LABELS = {"agent": install.AGENT_LABEL, "watchdog": install.WATCHDOG_LABEL}


plist_path = install.plist_path


def plist_current(label: str, wm: str | None, chosen: Path | None) -> bool | None:
    """The plist on disk is what `wm install` would write for this `wm` and the launcher it
    would choose; None when there is no plist or no `wm` to compare with."""
    try:
        on_disk = plist_path(label).read_bytes()
    except OSError:
        return None
    if wm is None:
        return None
    wanted = install.render_plist(label, install.job_argv(label, wm, chosen),
                                  install.launchd_path_env())
    return on_disk == wanted


def chosen_launcher(wm: str | None, run) -> Path | None:
    """The launcher `wm install` would choose now; not looked for (no signature check) when
    there is no plist or no `wm` to compare with."""
    if wm is None or not any(plist_path(label).exists() for label in _LABELS.values()):
        return None
    return launcher.choose(flag=None, no_launcher=False, plist=plist_path(install.AGENT_LABEL),
                           home=Path.home(), run=run)


def within(run, seconds: float, mono=time.monotonic):
    """`run` with each call's timeout cut to what is left of `seconds` from now; once they are
    spent a call does not start and reads as timed out."""
    deadline = mono() + seconds

    def bounded(argv: list[str], timeout: float = watchdog.COMMAND_TIMEOUT_SECONDS,
                env: dict | None = None) -> tuple[int, str]:
        left = deadline - mono()
        if left <= 0:
            return watchdog.TIMED_OUT, "timed out: no time left for this answer"
        return run(argv, timeout=min(timeout, left), env=env)

    return bounded


def _job(label: str, wm: str | None, chosen: Path | None, state: dict) -> dict:
    program, path = launcher.shape_of(plist_path(label))
    return {"label": label, "plist": plist_path(label).exists(),
            "plist_current": plist_current(label, wm, chosen), **state,
            "program": program, "launcher": path,
            "launcher_ok": None if path is None else (os.path.isfile(path)
                                                      and os.access(path, os.X_OK))}


def _fuse() -> dict:
    path = fuse.crashloop_path()
    try:
        since = path.stat().st_mtime
        note = path.read_text(errors="replace")[:NOTE_CHARS]
    except OSError:
        return {"tripped": False, "since": None, "note": None}
    return {"tripped": True, "since": statefile.utc(since), "note": note}


def config_roots() -> list[str] | None:
    """The roots `config.toml` names now, as the agent writes them; None when it is broken."""
    try:
        return [str(root.expanduser()) for root in load_config().roots]
    except (OSError, ValueError):
        return None


def _restart_needed(wm_version: str, agent: dict | None, running: bool) -> bool:
    """The agent runs other code than the `wm` on disk, or other roots than config.toml's."""
    if agent is None or not running:
        return False
    if agent.get("agent_version") != wm_version:
        return True
    roots = config_roots()
    return roots is not None and roots != agent.get("roots")


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _ours(agent: dict | None) -> frozenset[int]:
    """The agent and its caffeinate, which `holders` leaves out."""
    if agent is None:
        return frozenset()
    keep_awake = agent.get("keep_awake")
    pids = {_int(agent.get("pid")),
            _int(keep_awake.get("pid")) if isinstance(keep_awake, dict) else None}
    return frozenset(pid for pid in pids if pid is not None)


def local_facts(*, run=watchdog.run, now=time.time) -> dict:
    """Everything of `wm status` except power."""
    at = now()
    wm_version = cli.agent_version()
    creds = load_credentials()
    wm = install.current_wm()
    states = {name: watchdog.job_state(label, run=run) for name, label in _LABELS.items()}
    # After launchd's reads, and at most one signature check's time: a hung codesign must not
    # leave the jobs unknown.
    chosen = chosen_launcher(wm, within(run, launcher.VERIFY_TIMEOUT_SECONDS))
    jobs = {name: _job(label, wm, chosen, states[name]) for name, label in _LABELS.items()}
    agent = statefile.read_json(paths.status_path())
    return {
        "wm_version": wm_version,
        "commands": list(cli.ADDED_COMMANDS),
        "paired": creds is not None,
        "server": creds.server if creds else None,
        "machine_id": creds.machine_id if creds else None,
        "jobs": jobs,
        "launcher_off": launcher.turned_off(),
        "fuse": _fuse(),
        "alive_age_seconds": statefile.age_seconds(paths.alive_path(), at),
        "agent": agent,
        "agent_age_seconds": statefile.age_seconds(paths.status_path(), at),
        "watchdog": statefile.read_json(paths.watchdog_status_path()),
        "watchdog_age_seconds": statefile.age_seconds(paths.watchdog_status_path(), at),
        "restart_needed": _restart_needed(wm_version, agent, jobs["agent"]["running"]),
        "busy": control_lock.holder(),
    }


def collect(*, run=watchdog.run, battery=None, now=time.time) -> dict:
    """The `wm status` answer, without the envelope."""
    run = within(run, BUDGET_SECONDS)
    status = local_facts(run=run, now=now)
    status["power"] = power.facts(run=run, battery=battery, exclude_pids=_ours(status["agent"]))
    return status


def _header(status: dict) -> str:
    head = f"mooring {status['wm_version']}"
    if not status["paired"]:
        return head + " - not paired (mooring pair)"
    name = (status["agent"] or {}).get("machine_name")
    return (head + f" - paired with {status['server']} as machine {status['machine_id']}"
            + (f" ({name})" if name else ""))


def _core(agent: dict, at: float) -> str:
    core = agent.get("core") or {}
    if core.get("reason"):
        return f"core failing since {cliout.clock(core.get('failing_since'))} ({core['reason']})"
    age = cliout.ago(core.get("last_ok_at"), at)
    return "core not answered yet" if age is None else f"core ok (last beat {age} s ago)"


def _agent_line(status: dict, at: float) -> str:
    job, agent, fuse_state = status["jobs"]["agent"], status["agent"], status["fuse"]
    if fuse_state["tripped"]:
        return f"stopped by the crash-loop fuse at {cliout.clock(fuse_state['since'])}"
    if not job["plist"]:
        return "not installed (mooring install)"
    if job["loaded"] is None:
        return f"unknown: {watchdog.NO_ANSWER}"
    if not job["loaded"]:
        return "stopped by you" if job["enabled"] is False else "not loaded"
    if not job["running"]:
        return "loaded, no process"
    alive = status["alive_age_seconds"]
    parts = [f"running, pid {job['pid']}",
             "no alive file" if alive is None else f"alive {alive} s ago"]
    if agent is None:
        parts.append("no status.json")
    else:
        parts.append(_core(agent, at))
        panel = agent.get("panel") or {}
        parts.append("panel link open" if panel.get("open") else "panel link closed")
    return ", ".join(parts)


def _watchdog_line(status: dict) -> str:
    job, file = status["jobs"]["watchdog"], status["watchdog"]
    if not job["plist"]:
        return "not installed (mooring install --watchdog)"
    if job["loaded"] is None:
        return f"unknown: {watchdog.NO_ANSWER}"
    if not job["running"]:
        return "loaded, no process" if job["loaded"] else "not loaded"
    line = f"running, pid {job['pid']}"
    if file is not None:
        line += f", {file.get('restarts_last_hour')} restarts in the last hour"
        if file.get("gave_up"):
            line += ", gave up restarting the agent"
    return line


def _power_line(facts: dict) -> str:
    source = {"ac": "on power", "battery": "on battery"}.get(facts["source"], "power unknown")
    if facts["is_laptop"] is False:
        source += " (no battery)"
    elif facts["battery_percent"] is not None:
        source += f", battery {facts['battery_percent']}%"
    return source + (", sleep disabled" if facts["sleep_disabled"] else "")


def human(status: dict, now=time.time) -> str:
    at = now()
    lines = [_header(status),
             f"agent     {_agent_line(status, at)}",
             f"watchdog  {_watchdog_line(status)}"]
    agent = status["agent"]
    if agent is not None:
        lines.append(f"sessions  {agent.get('sessions_live')} live, "
                     f"{agent.get('sessions_waiting')} waiting")
        keep_awake = agent.get("keep_awake")
        if isinstance(keep_awake, dict):
            if keep_awake.get("active"):
                lines.append(f"keep awake on: {keep_awake.get('reason')} "
                             f"(caffeinate pid {keep_awake.get('pid')})")
            else:
                lines.append(f"keep awake {keep_awake.get('reason')}")
    if status.get("power") is not None:
        lines.append(f"power     {_power_line(status['power'])}")
    if status["restart_needed"]:
        lines.append("restart   needed: the agent runs other code or roots than mooring on disk")
    if status["busy"] is not None:
        busy = cliout.busy_fields(status["busy"])
        lines.append(f"busy      {busy['action']} since {busy['since']}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="mooring status")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    status = collect()
    if args.json:
        return cliout.emit_ok(status)
    print(human(status))
    return 0
