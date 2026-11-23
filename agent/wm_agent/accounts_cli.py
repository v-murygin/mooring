"""`tether accounts switch <number>`: make a cswap account the active one."""
import argparse
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from wm_agent import cliout, paths, tools, watchdog
from wm_agent.cswap import Cswap, CswapError
from wm_agent.install import launchd_path_env

log = logging.getLogger("wm.accounts")


def _failure(code: str, **fields) -> dict:
    return {"v": 1, "ok": False, "error": {"code": code, "message": cliout.message(code, **fields)}}


def _cswap() -> Cswap | None:
    path = tools._locate("cswap", Path.home(), launchd_path_env(), watchdog.run)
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


@contextmanager
def _agent_log() -> Iterator[None]:
    """The run's log line goes to the agent's log file, beside the agent's own lines."""
    try:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(paths.state_dir() / "agent.log")
    except OSError:
        yield
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    level = log.level
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        yield
    finally:
        log.removeHandler(handler)
        log.setLevel(level)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tether accounts")
    commands = parser.add_subparsers(dest="command", required=True)
    switch_parser = commands.add_parser("switch")
    switch_parser.add_argument("number", type=int)
    switch_parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    with _agent_log():
        answer = switch(args.number)
    if args.json:
        cliout.emit_line(answer)
    elif answer["ok"]:
        print(f"Account {answer['account']} is " + ("now active" if answer["changed"]
                                                    else "already active"))
    else:
        print(answer["error"]["message"], file=sys.stderr)
    return 0 if answer["ok"] else 1
