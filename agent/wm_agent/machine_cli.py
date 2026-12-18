"""`mooring machine rename <name>`: rename this Mac on the platform."""
import argparse
import logging
import sys

from wm_agent import cliout
from wm_agent.config import load_credentials
from wm_agent.http import CoreClient, CoreUnreachable

log = logging.getLogger("wm.machine")

REQUEST_TIMEOUT_SECONDS = 20


def _failure(code: str, **fields) -> dict:
    return {"v": 1, "ok": False, "error": {"code": code, "message": cliout.message(code, **fields)}}


def rename(name: str, *, client=None) -> dict:
    """Rename this machine; the answer, or a failure in the same envelope."""
    if client is None:
        creds = load_credentials()
        if creds is None:
            return _failure("not_paired")
        client = CoreClient(creds.server, creds.token, timeout=REQUEST_TIMEOUT_SECONDS)
    try:
        status, body = client.request("PATCH", "/api/machine/name", {"name": name}, retry=False)
    except CoreUnreachable as error:
        return _failure("unreachable", server=client.server, detail=str(error))
    if status == 400:
        return _failure("bad_name", detail=str(body.get("detail", "")))
    if status == 409:
        return _failure("name_taken")
    if status in (401, 403):
        return _failure("refused", server=client.server, action="rename", status=status,
                        detail=str(body.get("detail", "")))
    machine_id, new_name = body.get("machine_id"), body.get("name")
    if (status != 200 or type(machine_id) is not int or not isinstance(new_name, str)):
        return _failure("bad_answer", server=client.server, action="rename",
                        outcome="check the name in the panel")
    log.info("machine rename: done")
    return {"v": 1, "ok": True, "machine_id": machine_id, "name": new_name}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="mooring machine")
    commands = parser.add_subparsers(dest="command", required=True)
    rename_parser = commands.add_parser("rename")
    rename_parser.add_argument("name")
    rename_parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    with cliout.agent_log(log):
        answer = rename(args.name)
    if args.json:
        cliout.emit_line(answer)
    elif answer["ok"]:
        print(f"This Mac is now called {answer['name']}")
    else:
        print(answer["error"]["message"], file=sys.stderr)
    return 0 if answer["ok"] else 1
