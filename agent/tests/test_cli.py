import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests import contract
from wm_agent import cli

AGENT_DIR = Path(__file__).resolve().parent.parent


def test_commands_name_every_subcommand():
    assert cli.COMMANDS == {
        "pair": "wm_agent.pairing:main", "install": "wm_agent.install:main",
        "hook": "wm_agent.hook:main", "agent": "wm_agent.assemble:main",
        "watchdog": "wm_agent.watchdog:main",
        "ask": "wm_agent.session_cli:ask_main", "report": "wm_agent.session_cli:report_main",
        "meta": "wm_agent.session_cli:meta_main",
        "status": "wm_agent.status_cli:main", "doctor": "wm_agent.doctor:main",
        "ctl": "wm_agent.ctl:main", "config": "wm_agent.config_cli:main",
        "tools": "wm_agent.tools:main", "accounts": "wm_agent.accounts_cli:main",
        "agents": "wm_agent.agents_cli:main",
        "machine": "wm_agent.machine_cli:main", "join": "wm_agent.join:main",
        "continue": "wm_agent.handoff:continue_main", "dev": "wm_agent.devrecord:main",
    }


def test_added_commands_are_listed_in_usage():
    assert list(cli.ADDED_COMMANDS) == sorted(cli.ADDED_COMMANDS)
    assert set(cli.ADDED_COMMANDS) <= set(contract.load("wm-status-v1.json")["commands"])
    for entry in cli.ADDED_COMMANDS:
        command, *rest = entry.split()
        assert command in cli.COMMANDS, entry
        assert all(word in cli.USAGE[command].split(maxsplit=2)[2] for word in rest), entry


def test_cli_imports_a_subcommand_only_when_called(monkeypatch):
    probe = ("import sys, wm_agent.cli; "
             "print(sorted(m for m in sys.modules if m.startswith('wm_agent')))")
    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                            cwd=AGENT_DIR, check=True)
    assert result.stdout.strip() == "['wm_agent', 'wm_agent.cli']"
    heavy = ("import sys, wm_agent.cli; "
             "print(sorted(m for m in ('psutil', 'websockets', 'tomllib') if m in sys.modules))")
    result = subprocess.run([sys.executable, "-c", heavy], capture_output=True, text=True,
                            cwd=AGENT_DIR, check=True)
    assert result.stdout.strip() == "[]"

    monkeypatch.delitem(sys.modules, "wm_agent.install", raising=False)
    from wm_agent import pairing
    seen = []
    monkeypatch.setattr(pairing, "main", lambda argv: seen.append(argv) or 7)
    assert cli.main(["pair", "ABCD2345", "--server", "https://x.test"]) == 7
    assert seen == [["ABCD2345", "--server", "https://x.test"]]
    assert "wm_agent.pairing" in sys.modules and "wm_agent.install" not in sys.modules


def test_a_hook_whose_import_fails_exits_0_silently(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "psutil", None)
    monkeypatch.delitem(sys.modules, "wm_agent.hook", raising=False)
    monkeypatch.delitem(sys.modules, "wm_agent.procs", raising=False)
    assert cli.main(["hook", "Stop"]) == 0
    assert capsys.readouterr() == ("", "")
    monkeypatch.setitem(sys.modules, "wm_agent.pairing", None)
    with pytest.raises(ImportError):
        cli.main(["pair", "ABCD2345"])


def test_cli_unknown_subcommand_exits_2(capsys):
    assert cli.main(["nope"]) == 2
    assert cli.main([]) == 2
    err = capsys.readouterr().err
    assert "pair" in err and "install" in err and "hook" in err


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_cli_help_prints_one_line_per_command(flag, capsys):
    assert cli.main([flag]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "usage:"
    assert [line.split()[1] for line in out[1:-1]] == list(cli.COMMANDS)
    assert out[-1].strip() == "mooring --version"
    assert set(cli.USAGE) == set(cli.COMMANDS)


def test_cli_reads_sys_argv_when_called_without_arguments(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["wm", "--version"])
    assert cli.main() == 0
    assert capsys.readouterr().out == f"mooring {cli.agent_version()}\n"


def test_agent_version_reads_the_mooring_distribution():
    from importlib import metadata
    assert cli.agent_version() == metadata.version("mooring")
    assert cli.agent_version() != "0+unknown"


def test_both_entry_points_run_the_same_main():
    from importlib import metadata
    scripts = {point.name: point.value for point in metadata.distribution("mooring").entry_points
               if point.group == "console_scripts"}
    assert scripts == {"mooring": "wm_agent.cli:main", "wm": "wm_agent.cli:main"}


def test_agent_version_without_the_distribution(monkeypatch):
    from importlib import metadata

    def missing(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "version", missing)
    assert cli.agent_version() == "0+unknown"


JSON_COMMANDS = ("status", "doctor", "ctl", "config", "tools", "accounts", "machine", "join")


def test_new_subcommands_are_listed_with_usage(capsys):
    for name in JSON_COMMANDS:
        module_name, function_name = cli.COMMANDS[name].split(":")
        assert callable(getattr(importlib.import_module(module_name), function_name))
        assert cli.USAGE[name].startswith(f"mooring {name} ")
        assert "[--json]" in cli.USAGE[name]
    assert cli.USAGE["accounts"].startswith("mooring accounts switch <number> [--json]")
    assert cli.USAGE["machine"].startswith("mooring machine rename <name> [--json]")
    assert cli.USAGE["join"].startswith("mooring join --server <url> --name <name> [--json]")
    assert cli.USAGE["install"].startswith(
        "mooring install [--watchdog] [--launcher <path> | --no-launcher]")
    assert cli.main(["--help"]) == 0
    listed = capsys.readouterr().out
    assert all(f"  mooring {name} " in listed for name in JSON_COMMANDS)


def test_version_line_says_mooring(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["wm", "--version"])
    assert cli.main() == 0
    assert capsys.readouterr().out == f"mooring {cli.agent_version()}\n"


def test_usage_lines_all_start_with_mooring():
    assert all(line.startswith("mooring ") for line in cli.USAGE.values())


def test_no_printed_text_names_wm():
    from wm_agent import cliout
    texts = [*cli.USAGE.values(), *cliout.ERRORS.values()]
    assert [text for text in texts if re.search(r"\bwm\b", text)] == []


ROOT_REFUSED = "mooring must not run as root"


@pytest.mark.parametrize("command", sorted(set(cli.COMMANDS) - {"hook"}))
def test_root_is_refused_for_every_subcommand(command, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    module_name = cli.COMMANDS[command].split(":")[0]
    monkeypatch.setitem(sys.modules, module_name, None)

    assert cli.main([command, "--json"]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out) == {"v": 1, "ok": False,
                               "error": {"code": "root", "message": ROOT_REFUSED}}
    assert err == ""

    assert cli.main([command]) == 1
    assert capsys.readouterr() == ("", ROOT_REFUSED + "\n")


def test_root_hook_exits_0_and_prints_nothing(monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setitem(sys.modules, "wm_agent.hook", None)
    assert cli.main(["hook", "Stop"]) == 0
    assert cli.main(["hook", "Stop", "--json"]) == 0
    assert capsys.readouterr() == ("", "")
