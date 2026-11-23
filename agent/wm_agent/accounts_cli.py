"""`tether accounts switch <number>`: make a cswap account the active one."""
import argparse
import logging
import sys
from pathlib import Path

from wm_agent import cliout, paths, tools
from wm_agent.cswap import Cswap, CswapError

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


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tether accounts")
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
