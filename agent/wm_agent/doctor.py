"""`wm doctor`: the troubleshooting list as checks, each with its fix.

Every check reads one `DoctorContext`, gathered once; a check that raises is reported as
failed with its exception's class and the run goes on. One network call: the server's public
`/api/health`, with no token."""
import argparse
import dataclasses
import os
import plistlib
import shlex
import shutil
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import psutil

from wm_agent import agents_probe, cliout, install, launcher, paths, status_cli, tools, watchdog
from wm_agent.adapters import registry
from wm_agent.config import (
    AgentConfig,
    KeepAwakeConfig,
    is_protected,
    load_config,
    load_credentials,
    load_keep_awake,
    roots_protected_note,
)
from wm_agent.http import CoreClient, CoreUnreachable

HEALTH_TIMEOUT_SECONDS = 5
ALIVE_MAX_SECONDS = 60
STATUS_MAX_SECONDS = 30
WATCHDOG_MAX_SECONDS = 60
PANEL_GRACE_SECONDS = 60
CSWAP_READ_MAX_SECONDS = 300

CORE_HEALTH_NOTE = "Check the network, then the server in Coolify"
PANEL_LINK_NOTE = "Sessions run; the panel's Chat tab is dead until it reconnects"
CONSOLE_NOTE = "Run over SSH: Keychain checks are unknown here"
SETTINGS_NOTE = "Fix ~/.claude/settings.json by hand, then use Repair install"


@dataclass(frozen=True)
class DoctorContext:
    """What the checks read. A field whose reading raised holds that exception; the check
    that reads it fails with it."""
    now: float
    wm: str | None
    status: dict | BaseException
    health: tuple[int | None, str] | None | BaseException
    tools: list[dict] | BaseException
    settings: tuple[dict, bytes | None] | BaseException
    roots: tuple[Path, ...] | BaseException
    codex_homes: tuple[Path, ...] | BaseException
    config: AgentConfig | BaseException
    keep_awake: KeepAwakeConfig | BaseException
    managername: str | BaseException
    launcher: str | None | BaseException


def _value(field):
    if isinstance(field, BaseException):
        raise field
    return field


def _attempt(read: Callable):
    try:
        return read()
    except Exception as error:  # noqa: BLE001 - the check that reads it reports it
        return error


def public_health(server: str) -> tuple[int | None, str]:
    """One `GET /api/health`, without a token: (HTTP status, what to show)."""
    client = CoreClient(server, None, timeout=HEALTH_TIMEOUT_SECONDS)
    try:
        status, _ = client.request("GET", "/api/health", retry=False,
                                   timeout=HEALTH_TIMEOUT_SECONDS)
    except CoreUnreachable as error:
        return None, f"unreachable ({error})"
    return status, str(status)


def _managername(run) -> str:
    rc, out = run(["launchctl", "managername"], timeout=tools.VERSION_TIMEOUT_SECONDS)
    return out.strip() if rc == 0 else ""


def _launcher_reason(run) -> str | None:
    """Why the launcher the agent plist names does not verify; None when it does, or when the
    plist names none."""
    _, path = launcher.shape_of(status_cli.plist_path(install.AGENT_LABEL))
    return None if path is None else launcher.verify(Path(path), run=run)


def collect_context(*, run=watchdog.run, health=public_health, tools=tools.discover,
                    now=time.time) -> DoctorContext:
    """Every reading at once, so the slowest one, not their sum, is what the app waits for."""
    creds = load_credentials()
    reads = {
        "status": lambda: status_cli.local_facts(
            run=status_cli.within(run, status_cli.BUDGET_SECONDS), now=now),
        "health": lambda: health(creds.server) if creds else None,
        "tools": lambda: tools(run=run),
        "settings": lambda: install._read_settings(install._settings_path()),
        "roots": lambda: load_config().roots,
        "codex_homes": lambda: load_config().codex_homes,
        "config": load_config,
        "keep_awake": load_keep_awake,
        "managername": lambda: _managername(run),
        "launcher": lambda: _launcher_reason(run),
    }
    with ThreadPoolExecutor(max_workers=len(reads)) as pool:
        found = {name: pool.submit(_attempt, read) for name, read in reads.items()}
    return DoctorContext(now=now(), wm=install.current_wm(),
                         **{name: future.result() for name, future in found.items()})


# -- results -------------------------------------------------------------------------------

def action(name: str, label: str) -> dict:
    return {"kind": "action", "action": name, "label": label, "text": None}


def info(text: str) -> dict:
    return {"kind": "info", "action": None, "label": None, "text": text}


REPAIR = action("repair", "Repair Install")
START = action("start", "Start Agent")
RESTART = action("restart", "Restart Agent")
PAIR = action("pair", "Pair This Mac")


@dataclass(frozen=True)
class Check:
    id: str
    severity: str
    title: str
    judge: Callable[[DoctorContext], tuple[bool, str, dict | None]]


def _passed(detail: str, fix: dict | None = None) -> tuple[bool, str, dict | None]:
    return True, detail, fix


def _failed(detail: str, fix: dict | None) -> tuple[bool, str, dict | None]:
    return False, detail, fix


class _Unknown(Exception):
    """A launchd fact the check needs is None: launchctl did not answer in time."""


def _fact(job: dict, key: str) -> bool:
    value = job[key]
    if value is None:
        raise _Unknown
    return value


UNKNOWN = f"Unknown: {watchdog.NO_ANSWER}"


def _status(ctx: DoctorContext) -> dict:
    return _value(ctx.status)


def _agent_job(ctx: DoctorContext) -> dict:
    return _status(ctx)["jobs"]["agent"]


def _running(ctx: DoctorContext) -> bool:
    job = _agent_job(ctx)
    return _fact(job, "loaded") and _fact(job, "running")


def _agent_file(ctx: DoctorContext) -> dict | None:
    return _status(ctx)["agent"]


# -- the checks ----------------------------------------------------------------------------

def _wm_path(ctx):
    plist = status_cli.plist_path(install.AGENT_LABEL)
    try:
        launched = plistlib.loads(plist.read_bytes())["ProgramArguments"][-2]
    except FileNotFoundError:
        return _passed("No agent LaunchAgent to compare with")
    if ctx.wm is None:
        return _failed(f"tether is not on PATH; launchd runs {launched}", REPAIR)
    if os.path.realpath(launched) != os.path.realpath(ctx.wm):
        return _failed(f"launchd runs {launched}, not {ctx.wm}", REPAIR)
    return _passed(ctx.wm)


def _paired(ctx):
    status = _status(ctx)
    if not status["paired"]:
        return _failed("No credentials on this Mac", PAIR)
    return _passed(f"Machine {status['machine_id']} on {status['server']}")


def _agent_plist(ctx):
    plist = status_cli.plist_path(install.AGENT_LABEL)
    if not _agent_job(ctx)["plist"]:
        return _failed(f"Missing: {plist}", REPAIR)
    return _passed(str(plist))


def _launcher(ctx):
    job = _agent_job(ctx)
    if job["program"] != "launcher":
        return _passed("Starts tether directly" if job["program"] else "No agent LaunchAgent")
    reason = _value(ctx.launcher)
    if reason is not None:
        return _failed(cliout.message("bad_launcher", path=job["launcher"], reason=reason),
                       REPAIR)
    return _passed(job["launcher"])


def _agent_loaded(ctx):
    job = _agent_job(ctx)
    if _fact(job, "loaded"):
        return _passed("Loaded in launchd")
    if not _fact(job, "enabled"):
        return _passed("Stopped by you", info("Stopped by you"))
    return _failed("Not loaded in launchd", START)


def _agent_running(ctx):
    job = _agent_job(ctx)
    if not _fact(job, "loaded"):
        return _passed("Not loaded")
    if not _fact(job, "running"):
        if not _fact(job, "enabled"):
            return _passed("Stopped by you")
        return _failed("The job is loaded but has no process", RESTART)
    if not _fact(job, "enabled"):
        return _passed(f"pid {job['pid']} (disabled: it will not start again after a logout)")
    return _passed(f"pid {job['pid']}")


def _agent_alive(ctx):
    if not _running(ctx):
        return _passed("Not running")
    age = _status(ctx)["alive_age_seconds"]
    if age is None:
        return _failed("agent.alive is missing", RESTART)
    if age >= ALIVE_MAX_SECONDS:
        return _failed(f"agent.alive is {age} s old", RESTART)
    return _passed(f"{age} s ago")


def _fuse(ctx):
    state = _status(ctx)["fuse"]
    if state["tripped"]:
        return _failed(state["note"] or "agent.crashloop exists",
                       action("start", "Clear and Start"))
    return _passed("Not tripped")


def _agent_status(ctx):
    if not _running(ctx):
        return _passed("Not running")
    age = _status(ctx)["agent_age_seconds"]
    if age is None:
        return _failed("status.json is missing", RESTART)
    if age >= STATUS_MAX_SECONDS:
        return _failed(f"status.json is {age} s old", RESTART)
    return _passed(f"{age} s ago")


def _stuck_threads(ctx):
    if not _running(ctx):
        return _passed("Not running")
    agent = _agent_file(ctx)
    stuck = agent.get("stuck") if agent else None
    if stuck:
        return _failed("Stuck: " + ", ".join(map(str, stuck)), RESTART)
    return _passed("None stuck")


def _version_match(ctx):
    status = _status(ctx)
    agent = status["agent"]
    running = _running(ctx)
    if agent is None or not running:
        return _passed(f"{status['wm_version']} on disk; the agent is not running")
    if agent.get("agent_version") != status["wm_version"]:
        return _failed(f"The agent runs {agent.get('agent_version')}, tether on disk is "
                       f"{status['wm_version']}", RESTART)
    return _passed(status["wm_version"])


def _plist_current(ctx):
    jobs = _status(ctx)["jobs"]
    stale = [name for name, job in jobs.items() if job["plist_current"] is False]
    if stale:
        return _failed("Out of date: " + ", ".join(stale), REPAIR)
    return _passed("Both current" if all(job["plist"] for job in jobs.values()) else "Current")


def _watchdog(ctx):
    status = _status(ctx)
    job, file, age = (status["jobs"]["watchdog"], status["watchdog"],
                      status["watchdog_age_seconds"])
    install_it = action("install_watchdog", "Install Watchdog")
    if not job["plist"]:
        return _failed("Not installed", install_it)
    if not _fact(job, "loaded"):
        return _failed("Not loaded in launchd", install_it)
    if not _fact(job, "running"):
        return _failed("Loaded but has no process", install_it)
    if file is None or age is None or age >= WATCHDOG_MAX_SECONDS:
        return _failed("watchdog.json is missing" if age is None
                       else f"watchdog.json is {age} s old", install_it)
    restarts = file.get("restarts_last_hour")
    if file.get("gave_up"):
        return _failed(f"Gave up after {restarts} restarts in the last hour",
                       START)
    return _passed(f"pid {job['pid']}, {restarts} restarts in the last hour")


def _core_health(ctx):
    answer = _value(ctx.health)
    status = _status(ctx)
    if answer is None:
        return _passed("Not paired: no server to ask")
    code, shown = answer
    if code != 200:
        return _failed(f"{status['server']}: {shown}", info(CORE_HEALTH_NOTE))
    return _passed(f"{status['server']}: 200")


def _core_token(ctx):
    agent = _agent_file(ctx)
    core = (agent or {}).get("core") or {}
    if core.get("reason") == "refused":
        return _failed(f"The server refuses this Mac's token ({core.get('detail')})",
                       action("pair", "Pair Again"))
    return _passed("Last beat accepted" if core.get("last_ok_at") else "Not refused")


def _panel_link(ctx):
    if not _running(ctx):
        return _passed("Not running")
    panel = (_agent_file(ctx) or {}).get("panel")
    if not panel:
        return _passed("No status.json")
    if panel.get("open"):
        return _passed(f"Open since {cliout.clock(panel.get('since'))}")
    closed = cliout.ago(panel.get("since"), ctx.now)
    if closed is not None and closed < PANEL_GRACE_SECONDS:
        return _passed(f"Closed {closed} s ago, reconnecting")
    error = panel.get("last_error")
    return _failed(f"Closed since {cliout.clock(panel.get('since'))}"
                   + (f" ({error})" if error else ""), info(PANEL_LINK_NOTE))


def _fast_hook_path() -> Path:
    return paths.state_dir() / "bin" / "wm-hook-fast"


def _hooks(ctx):
    """Current when `wm install` would leave every one of our events and guard rules as
    they are."""
    if ctx.wm is None:
        return _failed("tether is not on PATH", REPAIR)
    try:
        settings, _ = _value(ctx.settings)
        merged = install.merge_hooks(settings, shlex.quote(ctx.wm) + " hook",
                                     shlex.quote(str(_fast_hook_path())))
    except install.SettingsError as error:
        return _failed(str(error), info(SETTINGS_NOTE))
    have = settings.get("hooks") or {}
    current = sum(1 for event, _ in install.HOOK_EVENTS
                  if merged["hooks"][event] == have.get(event))
    total = len(install.HOOK_EVENTS)
    if current < total:
        return _failed(f"{current} of {total}", REPAIR)
    deny = settings.get("permissions", {}).get("deny", [])
    rules = install.guard_rules()
    held = sum(1 for rule in rules if isinstance(deny, list) and rule in deny)
    if held < len(rules):
        return _failed(f"{total} of {total}, {held} of {len(rules)} guard rules", REPAIR)
    return _passed(f"{total} of {total}")


def _fast_hook(ctx):
    path = _fast_hook_path()
    if ctx.wm is None:
        return _failed("tether is not on PATH", REPAIR)
    try:
        text = path.read_text()
    except OSError:
        return _failed(f"Missing: {path}", REPAIR)
    if not os.access(path, os.X_OK):
        return _failed(f"Not executable: {path}", REPAIR)
    wanted = install.render_fast_hook(install.fast_hook_source().read_text(), ctx.wm,
                                      str(paths.spool_dir()))
    if text != wanted:
        return _failed(f"Out of date: {path}", REPAIR)
    return _passed(str(path))


def _tool_row(ctx, tool_id: str) -> dict:
    return next(row for row in _value(ctx.tools) if row["id"] == tool_id)


def _tool(tool_id: str):
    def judge(ctx):
        row = _tool_row(ctx, tool_id)
        if not row["found"]:
            return _failed("Not found", action(f"tool:{tool_id}", f"Install {row['name']}"))
        return _passed(row["version"] or row["path"])
    return judge


def _tool_cswap(ctx):
    row = _tool_row(ctx, "cswap")
    if row["found"]:
        return _passed(row["version"] or row["path"])
    agent = _agent_file(ctx) or {}
    if agent.get("cswap_version") or agent.get("cswap"):
        return _failed("The agent reads cswap, but tether cannot find it",
                       action("tool:cswap", "Install cswap"))
    return _passed("Not installed: accounts are not shown")


def _cswap_reads(ctx):
    if not _tool_row(ctx, "cswap")["found"]:
        return _passed("cswap is not installed")
    if not _running(ctx):
        return _passed("Not running")
    read = (_agent_file(ctx) or {}).get("cswap")
    age = cliout.ago(read.get("read_at") if isinstance(read, dict) else None, ctx.now)
    fix = action("tool:cswap", "Check cswap Access")
    if age is None:
        return _failed("The agent has not read cswap yet", fix)
    if age >= CSWAP_READ_MAX_SECONDS:
        return _failed(f"Last read {age // 60} min ago", fix)
    return _passed(f"Last read {age} s ago")


# -- the agents ----------------------------------------------------------------------------

def _label(agent: str) -> str:
    tool = next((tool for tool in tools.TOOLS if tool.id == agent), None)
    return tool.name if tool else agent


def _catalog_entry(ctx, agent: str) -> dict | None:
    """The agent's row in `status.json` `agents`, or None."""
    rows = (_agent_file(ctx) or {}).get("agents")
    return next((row for row in rows if isinstance(row, dict) and row.get("agent") == agent),
                None) if isinstance(rows, list) else None


def _agent_accounts(ctx, agent: str) -> list[dict]:
    rows = (_agent_file(ctx) or {}).get("accounts")
    return [row for row in rows if isinstance(row, dict) and row.get("agent") == agent] \
        if isinstance(rows, list) else []


def _signin_id(ctx, agent: str) -> int:
    """The account a Sign In fix signs in: cswap's active one for Claude, else the first."""
    if agent == "claude":
        active = ((_agent_file(ctx) or {}).get("cswap") or {}).get("active")
        if type(active) is int and active >= 1:
            return active
    return 1


def _signin(agent: str, account: int) -> dict:
    return action(f"signin:{agent}:{account}", "Sign In")


def _agent_tool(agent: str):
    """Claude is required; any other agent not installed is fine, unless the agent runs it."""
    label = _label(agent)

    def judge(ctx):
        row = _tool_row(ctx, agent)
        if row["found"]:
            return _passed(row["version"] or row["path"])
        install_it = action(f"tool:{agent}", f"Install {label}")
        if agent == registry.HOOKED_AGENT:
            return _failed("Not found", install_it)
        if _catalog_entry(ctx, agent) is not None:
            return _failed(f"The agent runs {label}, but tether cannot find it", install_it)
        return _passed(f"Not installed: {label} sessions are not offered")
    return judge


def _agent_version(agent: str):
    label = _label(agent)

    def judge(ctx):
        row = _tool_row(ctx, agent)
        if not row["found"]:
            return _passed("Not installed")
        minimum = agents_probe.min_version(agent)
        version = row["version"]
        if minimum is None:
            return _passed(f"{version or 'Unknown version'}; no minimum")
        if version is None:
            return _passed(f"Unknown version; {minimum} or newer is needed")
        if agents_probe.version_below(version, minimum):
            return _failed(f"{version} is older than {minimum}",
                           action(f"tool:{agent}:update", f"Update {label}"))
        return _passed(f"{version}, {minimum} or newer is needed")
    return judge


def _agent_signed_in(agent: str):
    label = _label(agent)

    def judge(ctx):
        if not _tool_row(ctx, agent)["found"]:
            return _passed("Not installed")
        if not _running(ctx):
            return _passed("Unknown: the agent is not running")
        if agent == "codex" and _agent_accounts(ctx, agent):
            return _passed("The Codex folders check judges each folder")
        entry = _catalog_entry(ctx, agent)
        if entry is None:
            return _passed(f"Unknown: the agent has not asked {label} yet")
        if entry.get("below_min"):
            return _passed(f"Unknown: {label} is older than its minimum version")
        if entry.get("signed_in") is not True:
            return _failed("Not signed in", _signin(agent, _signin_id(ctx, agent)))
        return _passed("Signed in")
    return judge


def _codex_homes(ctx):
    if not _tool_row(ctx, "codex")["found"]:
        return _passed("Codex is not installed")
    homes = _value(ctx.codex_homes)
    bad = [str(home) for home in homes if not (home.is_absolute() and home.is_dir()
                                               and os.access(home, os.R_OK | os.X_OK))]
    if bad:
        return _failed("Not a readable folder: " + ", ".join(bad),
                       action("open_settings:agents:codex", "Open Codex Settings"))
    return _passed(", ".join(map(str, homes)))


def _codex_signed_in(ctx):
    if not _tool_row(ctx, "codex")["found"]:
        return _passed("Codex is not installed")
    if not _running(ctx):
        return _passed("Unknown: the agent is not running")
    accounts = _agent_accounts(ctx, "codex")
    if not accounts:
        return _passed("Unknown: the agent has not read the Codex folders yet")
    out = [row for row in accounts if row.get("signed_in") is not True]
    if out:
        homes = _value(ctx.codex_homes)

        def named(row: dict) -> str:
            number = row.get("id")
            home = homes[number - 1] if type(number) is int and 1 <= number <= len(homes) \
                else None
            return f"{row.get('label')} ({home})" if home else str(row.get("label"))

        return _failed("Not signed in: " + ", ".join(map(named, out)),
                       _signin("codex", out[0].get("id") or 1))
    return _passed(f"{len(accounts)} of {len(accounts)} signed in")


def _custom_agents(ctx):
    """The owner's ACP agents: each entry reads, its command is found on the agent's PATH, and
    the agent's last probe of it answered signed in. One that is off is not judged."""
    config = _value(ctx.config)
    if not config.custom_agents and not config.skipped_agents:
        return _passed("None added")
    problems = [f"{name} is not used: {reason}" for name, reason in config.skipped_agents]
    fine = []
    for agent in config.custom_agents:
        if agent.name in config.disabled_agents:
            fine.append(f"{agent.label}: off")
        elif shutil.which(agent.command, path=install.launchd_path_env()) is None:
            problems.append(f"{agent.label}: {agent.command} is not found on this Mac")
        elif not _running(ctx) or (entry := _catalog_entry(ctx, agent.name)) is None:
            fine.append(f"{agent.label}: unknown, the agent has not asked it yet")
        elif entry.get("signed_in") is not True:
            problems.append(f"{agent.label}: asks to sign in first")
        else:
            fine.append(agent.label)
    if problems:
        return _failed("; ".join(problems), action("open_settings:agents", "Open Agents Settings"))
    return _passed(", ".join(fine))


def _agent_checks() -> tuple[Check, ...]:
    """Per agent of the registry, in its order: installed, new enough, signed in; then each
    Codex folder; then the owner's ACP agents."""
    checks: list[Check] = []
    for agent in registry.AGENTS:
        label = _label(agent)
        checks += [
            Check(f"tool_{agent}", "error" if agent == registry.HOOKED_AGENT else "info",
                  f"{label} is installed", _agent_tool(agent)),
            Check(f"agent_version_{agent}", "warn", f"{label} is new enough",
                  _agent_version(agent)),
            Check(f"signed_in_{agent}", "warn", f"{label} is signed in", _agent_signed_in(agent)),
        ]
    if "codex" in registry.AGENTS:
        checks += [Check("codex_homes", "error", "Every Codex folder is readable", _codex_homes),
                   Check("codex_signed_in", "warn", "Every Codex folder is signed in",
                         _codex_signed_in)]
    checks.append(Check("custom_agents", "warn", "Your ACP agents can start", _custom_agents))
    return tuple(checks)


def _roots(ctx):
    roots = _value(ctx.roots)
    bad = [str(root) for root in roots
           if not (root.is_dir() and os.access(root, os.R_OK | os.X_OK))]
    if bad:
        return _failed("Not a readable folder: " + ", ".join(bad),
                       action("open_settings:agent", "Open Agent Settings"))
    return _passed(", ".join(map(str, roots)))


def _roots_protected(ctx):
    guarded = [str(root) for root in _value(ctx.roots) if is_protected(root)]
    if guarded:
        return _failed(", ".join(guarded) + " " + ("is" if len(guarded) == 1 else "are")
                       + " in a folder macOS protects",
                       info(roots_protected_note(_agent_job(ctx)["program"])))
    return _passed("None protected")


def _console(ctx):
    name = _value(ctx.managername)
    if name != "Aqua":
        return _failed(name or "Unknown session", info(CONSOLE_NOTE))
    return _passed(name)


def _keep_awake(ctx):
    if not _running(ctx):
        return _passed("Not running")
    state = (_agent_file(ctx) or {}).get("keep_awake")
    if not isinstance(state, dict):
        return _passed("Not reported")
    reason = str(state.get("reason") or "")
    pid = state.get("pid")
    if reason.startswith("failed"):
        return _failed(reason, info(reason))
    full = dataclasses.asdict(_value(ctx.keep_awake))
    setting = {key: full[key] for key in ("when", "power", "display")}
    running = {key: state.get(key) for key in setting}
    remote = state.get("remote")
    if isinstance(remote, dict):
        # Remote access reports its own keys: the mode and the floor as a number.
        setting |= {"lid": full["lid"], "battery_floor": full["battery_floor"]}
        running |= {"lid": remote.get("mode"), "battery_floor": str(remote.get("battery_floor"))}
    if running != setting:
        changed = ", ".join(f"{key} {running[key]} (set to {setting[key]})"
                            for key in setting if running[key] != setting[key])
        return _failed(f"The agent still keeps {changed}", info(reason))
    if state.get("active") and not (isinstance(pid, int) and psutil.pid_exists(pid)):
        return _failed(f"{reason}, but caffeinate pid {pid} is gone", info(reason))
    return _passed(reason)


CHECKS: tuple[Check, ...] = (
    Check("wm_path", "error", "tether is the one launchd runs", _wm_path),
    Check("paired", "error", "This Mac is paired", _paired),
    Check("agent_plist", "error", "The agent's LaunchAgent exists", _agent_plist),
    Check("launcher", "error", "The agent's launcher is Tether's", _launcher),
    Check("agent_loaded", "error", "The agent is loaded", _agent_loaded),
    Check("agent_running", "error", "The agent is running", _agent_running),
    Check("agent_alive", "error", "The agent's loop comes round", _agent_alive),
    Check("fuse", "error", "The crash-loop fuse is not tripped", _fuse),
    Check("agent_status", "warn", "status.json is fresh", _agent_status),
    Check("stuck_threads", "warn", "No agent thread is stuck", _stuck_threads),
    Check("version_match", "warn", "The running agent is the installed version", _version_match),
    Check("plist_current", "warn", "Both LaunchAgents are current", _plist_current),
    Check("watchdog", "warn", "The watchdog is running", _watchdog),
    Check("core_health", "error", "The server answers", _core_health),
    Check("core_token", "error", "The server accepts this Mac", _core_token),
    Check("panel_link", "warn", "The panel link is open", _panel_link),
    Check("hooks", "error", "Claude Code's hooks point at tether", _hooks),
    Check("fast_hook", "error", "The fast hook is installed", _fast_hook),
    *_agent_checks(),
    Check("tool_tmux", "error", "tmux is installed", _tool("tmux")),
    Check("tool_uv", "error", "uv is installed", _tool("uv")),
    Check("tool_git", "error", "git is installed", _tool("git")),
    Check("tool_cswap", "info", "cswap is installed", _tool_cswap),
    Check("cswap_reads", "warn", "The agent reads cswap", _cswap_reads),
    Check("roots", "error", "Every root is a readable folder", _roots),
    Check("roots_protected", "info", "No root is in a protected folder", _roots_protected),
    Check("console", "info", "Running on this Mac's own screen", _console),
    Check("keep_awake", "info", "Keep-awake follows its setting", _keep_awake),
)


CHECK_IDS: tuple[str, ...] = tuple(check.id for check in CHECKS)


def run_checks(ctx: DoctorContext, checks: tuple[Check, ...] = CHECKS) -> list[dict]:
    results = []
    for check in checks:
        try:
            ok, detail, fix = check.judge(ctx)
        except _Unknown:
            ok, detail, fix = True, UNKNOWN, None
        except Exception as error:  # noqa: BLE001 - one check must not end the run
            ok, detail, fix = False, f"The check failed: {type(error).__name__}", None
        results.append({"id": check.id, "ok": ok, "severity": check.severity,
                        "title": check.title, "detail": detail, "fix": fix})
    return results


def healthy(results: list[dict]) -> bool:
    return not any(not r["ok"] and r["severity"] == "error" for r in results)


_ORDER = {"error": 0, "warn": 1, "info": 2}


def _fix_text(fix: dict | None) -> str | None:
    if fix is None:
        return None
    return fix["label"] if fix["kind"] == "action" else fix["text"]


def human(results: list[dict]) -> str:
    failing = sorted((r for r in results if not r["ok"]), key=lambda r: _ORDER[r["severity"]])
    counts = {severity: sum(1 for r in failing if r["severity"] == severity)
              for severity in _ORDER}
    unknown = sum(1 for r in results if r["ok"] and r["detail"] == UNKNOWN)
    lines = [(f"tether doctor: {counts['error']} errors, {counts['warn']} warnings, "
              f"{counts['info']} notes") + (f", {unknown} unknown" if unknown else "")]
    for result in failing:
        lines.append(f"FAIL {result['severity']:<5} {result['title']}: {result['detail']}")
        fix = _fix_text(result["fix"])
        if fix:
            lines.append(f"           fix: {fix}")
    lines += [f"ok         {r['title']}: {r['detail']}" for r in results if r["ok"]]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tether doctor")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    results = run_checks(collect_context())
    ok = healthy(results)
    if args.json:
        if ok:
            return cliout.emit_ok({"checks": results})
        cliout.emit_line({"v": 1, "ok": False, "checks": results})
        return 1
    print(human(results))
    return 0 if ok else 1
