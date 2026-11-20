"""The `wm` entry point. It imports a subcommand's module only when that subcommand
runs: `wm hook` fires on every hook event and must not pay for the daemon's imports."""
import importlib
import sys

COMMANDS: dict[str, str] = {
    "pair": "wm_agent.pairing:main",
    "install": "wm_agent.install:main",
    "hook": "wm_agent.hook:main",
    "agent": "wm_agent.assemble:main",
    "watchdog": "wm_agent.watchdog:main",
    "run": "wm_agent.run:main",
    "ask": "wm_agent.session_cli:ask_main",
    "report": "wm_agent.session_cli:report_main",
    "meta": "wm_agent.session_cli:meta_main",
}


def agent_version() -> str:
    metadata = importlib.import_module("importlib.metadata")
    try:
        return metadata.version("workflow-murygin")
    except metadata.PackageNotFoundError:
        return "0+unknown"


def _usage() -> int:
    print("usage: wm {" + ",".join(COMMANDS) + "} ... | wm --version", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["--version"]:
        print(f"wm {agent_version()}")
        return 0
    if not args or args[0] not in COMMANDS:
        return _usage()
    module_name, function_name = COMMANDS[args[0]].split(":")
    try:
        return getattr(importlib.import_module(module_name), function_name)(args[1:])
    except BaseException:
        # The hook runs inside every claude: even a broken install (a half-rebuilt venv,
        # a bad wheel) must exit 0 and print nothing.
        if args[0] == "hook":
            return 0
        raise
