"""The `wm` entry point. It imports a subcommand's module only when that subcommand
runs: `wm hook` fires on every hook event and must not pay for the daemon's imports."""
import importlib
import os
import sys

COMMANDS: dict[str, str] = {
    "pair": "wm_agent.pairing:main",
    "install": "wm_agent.install:main",
    "hook": "wm_agent.hook:main",
    "agent": "wm_agent.assemble:main",
    "watchdog": "wm_agent.watchdog:main",
    "ask": "wm_agent.session_cli:ask_main",
    "report": "wm_agent.session_cli:report_main",
    "meta": "wm_agent.session_cli:meta_main",
    "status": "wm_agent.status_cli:main",
    "doctor": "wm_agent.doctor:main",
    "ctl": "wm_agent.ctl:main",
    "config": "wm_agent.config_cli:main",
    "agents": "wm_agent.agents_cli:main",
    "tools": "wm_agent.tools:main",
    "accounts": "wm_agent.accounts_cli:main",
    "machine": "wm_agent.machine_cli:main",
    "join": "wm_agent.join:main",
    "continue": "wm_agent.handoff:continue_main",
    "dev": "wm_agent.devrecord:main",
}

# The commands added after 0.5.0, as `mooring status --json` lists them under `commands`: the app
# turns a feature on only when its entry is there, so an entry is added only once it runs.
# Sorted, one per line.
ADDED_COMMANDS: tuple[str, ...] = (
    "accounts signin",
    "accounts switch",
    "agents check",
    "continue",
    "install --launcher",
    "join",
    "machine rename",
    "tools latest",
)

# One line per command, for `wm --help` and each command's own `-h`/`--help`.
USAGE: dict[str, str] = {
    "pair": "mooring pair <code> --server <url>  pair this Mac with the platform, once",
    "install": "mooring install [--watchdog] [--launcher <path> | --no-launcher]  "
               "install the hooks and the LaunchAgents",
    "hook": "mooring hook <event>  run by Claude Code's hooks, not by hand",
    "agent": "mooring agent  the agent; launchd runs it",
    "watchdog": "mooring watchdog  the watchdog; launchd runs it",
    "ask": "mooring ask <text...>  inside a session: ask the owner a question",
    "report": "mooring report --status done|failed --summary-file <file> [--attach <json file>]...",
    "meta": "mooring meta key=value...  inside a session: label it",
    "status": "mooring status [--json]  the agent, the watchdog and power on this Mac",
    "doctor": "mooring doctor [--json]  check the install and the agent, with a fix for each failure",
    "ctl": "mooring ctl start|stop|restart|update <tag> [--json]  control the agent's launchd job",
    "config": "mooring config get|set <key> <json value> [--json]  read or change config.toml",
    "agents": "mooring agents check [--env NAME=VALUE] [--json] -- <command> [args]  "
              "whether a command speaks ACP",
    "tools": "mooring tools [run <tool> <action> | prepare cswap | latest] [--json]  "
             "the tools the agent uses",
    "accounts": "mooring accounts switch <number> [--json] | signin <agent> <id>  "
                "make a cswap account the active one, or sign an account in",
    "machine": "mooring machine rename <name> [--json]  rename this Mac on the platform",
    "join": "mooring join --server <url> --name <name> [--json]  "
            "ask to connect this Mac; approve it in the panel",
    "continue": "mooring continue <session>  open a session handed over to this Mac here",
    "dev": "mooring dev record|redact ...  record an agent CLI's protocol for the tests",
}


def asks_for_help(argv: list[str]) -> bool:
    return argv[:1] in (["-h"], ["--help"])


def print_usage(command: str, note: str = "") -> int:
    """A command's `-h`/`--help`: its usage on stdout, and nothing else done."""
    print(f"usage: {USAGE[command]}" + (f"\n{note}" if note else ""))
    return 0


def agent_version() -> str:
    metadata = importlib.import_module("importlib.metadata")
    try:
        return metadata.version("mooring")
    except metadata.PackageNotFoundError:
        return "0+unknown"


def _usage() -> str:
    return "usage:\n" + "".join(f"  {line}\n" for line in USAGE.values()) + "  mooring --version"


def _refuse_root(args: list[str]) -> int:
    """Nothing runs as root; the hook, which fires inside every claude, refuses silently."""
    if args[0] == "hook":
        return 0
    from wm_agent import cliout
    if cliout.json_mode(args[1:]):
        return cliout.emit_fail("root")
    print(cliout.message("root"), file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["--version"]:
        print(f"mooring {agent_version()}")
        return 0
    if asks_for_help(args):
        print(_usage())
        return 0
    if not args or args[0] not in COMMANDS:
        print(_usage(), file=sys.stderr)
        return 2
    if os.geteuid() == 0:
        return _refuse_root(args)
    module_name, function_name = COMMANDS[args[0]].split(":")
    try:
        return getattr(importlib.import_module(module_name), function_name)(args[1:])
    except BaseException:
        # The hook runs inside every claude: even a broken install (a half-rebuilt venv,
        # a bad wheel) must exit 0 and print nothing.
        if args[0] == "hook":
            return 0
        raise
