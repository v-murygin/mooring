"""`mooring accounts switch <number>`: make a cswap account the active one.
`mooring accounts signin <agent> <id>`: sign one account of an agent in, in this terminal."""
import argparse
import logging
import os
import re
import sys
from pathlib import Path

from wm_agent import cli, cliout, paths, tools
from wm_agent.adapters import acp_profiles, codex_launch, registry
from wm_agent.config import load_config
from wm_agent.cswap import Cswap, CswapError, run_prefix

log = logging.getLogger("wm.accounts")


def _failure(code: str, **fields) -> dict:
    return {"v": 1, "ok": False, "error": {"code": code, "message": cliout.message(code, **fields)}}


def _cswap() -> Cswap | None:
    path = tools.find_cswap()
    return None if path is None else Cswap(path)


def switch(number: int, *, cswap=None, marker: Path | None = None) -> dict:
    """Switch to account `number`; the answer, or a failure in the same envelope. The marker the
    daemon watches is written only after cswap switched."""
    if cswap is None:
        cswap = _cswap()
    if cswap is None:
        return _failure("cswap_missing")
    try:
        accounts = cswap.list()
    except CswapError as error:
        return _failure("switch_failed", message=str(error))
    known = [account.number for account in accounts.items]
    if number not in known:
        return _failure("bad_account", n=number, known=", ".join(str(n) for n in known) or "none")
    if accounts.active == number:
        return {"v": 1, "ok": True, "account": number, "changed": False}
    try:
        cswap.switch(number)
    except CswapError as error:
        return _failure("switch_failed", message=str(error))
    target = marker or paths.accounts_reread_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    except OSError as error:
        log.warning("accounts switch: could not write the marker (%s)", type(error).__name__)
    log.info("accounts switch: to account %d", number)
    return {"v": 1, "ok": True, "account": number, "changed": True}


_ACCOUNT_ID = re.compile(r"[1-9][0-9]{0,5}")
CLAUDE_HINT = "In Claude Code, type /login to sign this account in"


class _Refused(Exception):
    """A sign-in that does not start: its one line for the terminal."""


def _label(agent: str) -> str:
    return next((tool.name for tool in tools.TOOLS if tool.id == agent), agent)


def _signin_command(agent: str, account: int, *, config, cswap, locate
                    ) -> tuple[list[str], dict[str, str], str | None]:
    """`(argv, the variables it sets, a line to print first)` for one account's sign-in, or
    `_Refused`."""
    program = locate(agent)
    if program is None:
        raise _Refused(f"{_label(agent)} is not installed")
    if agent == codex_launch.AGENT:
        homes = config().codex_homes
        if account > len(homes):
            raise _Refused(f"No Codex folder {account}; codex_homes lists {len(homes)}")
        home = homes[account - 1]
        return ([program, "login"], {codex_launch.HOME_ENV: str(home)},
                f"Signing in the Codex folder {home}")
    if agent == registry.HOOKED_AGENT:
        if cswap is None:
            found = locate("cswap")
            cswap = None if found is None else Cswap(found)
        if cswap is None:
            if account != 1:
                raise _Refused(f"No Claude account {account} without cswap; use 1")
            return [program], {}, CLAUDE_HINT
        try:
            known = [item.number for item in cswap.list().items]
        except (CswapError, OSError) as error:
            raise _Refused(f"cswap could not list its accounts: {error}") from None
        if account not in known:
            raise _Refused(cliout.message("bad_account", n=account,
                                          known=", ".join(map(str, known)) or "none"))
        return [*run_prefix(cswap.binary, account), program], {}, CLAUDE_HINT
    if account != 1:
        raise _Refused(f"{_label(agent)} has one account: 1")
    return [program, *acp_profiles.PROFILES[agent].signin_args], {}, None


def signin(argv: list[str], *, execvpe=os.execvpe, config=load_config, cswap=None,
           locate=tools.locate) -> int:
    """`mooring accounts signin <agent> <id>`: exec the agent's sign-in for account `<id>` (from
    1) in this terminal, never through a shell, with the `WM_*` variables removed from its
    environment. Exit 2 with one line for an agent outside the registry, an id that is not a
    positive integer or is past the agent's accounts, and an agent that is not installed. Exit 1 when the exec
    fails."""
    if len(argv) != 2:
        print(f"usage: {cli.USAGE['accounts']}", file=sys.stderr)
        return 2
    agent, text = argv
    if agent not in registry.AGENTS:
        print(f"No agent named {agent}; known: {', '.join(registry.AGENTS)}", file=sys.stderr)
        return 2
    if not _ACCOUNT_ID.fullmatch(text):
        print(f"Not an account number: {text} (1, 2, ...)", file=sys.stderr)
        return 2
    try:
        command, extra, note = _signin_command(agent, int(text), config=config, cswap=cswap,
                                               locate=locate)
    except (_Refused, ValueError) as refused:
        print(str(refused), file=sys.stderr)
        return 2
    env = {key: value for key, value in os.environ.items() if not key.startswith("WM_")}
    env.update(extra)
    if note:
        print(note, file=sys.stderr)
    try:
        execvpe(command[0], command, env)
    except OSError as error:
        print(f"Could not start {command[0]}: {error.strerror or type(error).__name__}",
              file=sys.stderr)
        return 1
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["signin"]:
        return signin(argv[1:])
    parser = argparse.ArgumentParser(prog="mooring accounts")
    commands = parser.add_subparsers(dest="command", required=True)
    switch_parser = commands.add_parser("switch")
    switch_parser.add_argument("number", type=int)
    switch_parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    with cliout.agent_log(log):
        answer = switch(args.number)
    if args.json:
        cliout.emit_line(answer)
    elif answer["ok"]:
        print(f"Account {answer['account']} is " + ("now active" if answer["changed"]
                                                    else "already active"))
    else:
        print(answer["error"]["message"], file=sys.stderr)
    return 0 if answer["ok"] else 1
