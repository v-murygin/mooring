"""`wm pair <code> --server <url>`: trade a one-time pairing code for this machine's token."""
import argparse
import socket
import sys
import urllib.parse
from pathlib import Path

from wm_agent import cliout, config
from wm_agent.cli import agent_version
from wm_agent.config import Credentials, load_credentials
from wm_agent.http import CoreClient, CoreUnreachable
from wm_agent.paths import credentials_path

_LOOPBACK_HOSTS = ("127.0.0.1", "localhost")


def save_credentials(server: str, machine_id: int, token: str) -> Path:
    """The one writer of this Mac's credentials, for `mooring pair` and `mooring join`: 0600."""
    config.save_credentials(Credentials(server, machine_id, token))
    return credentials_path()


def server_url(raw: str) -> str | None:
    """`https://<host>`, or `http://127.0.0.1:<port>` / `http://localhost:<port>`, without
    a trailing `/`; None for anything else."""
    url = raw.rstrip("/")
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme == "https" and parts.hostname:
        return url
    if parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS and port:
        return url
    return None


def _fail(as_json: bool, code: str, exit_code: int = 1, note: str = "", **fields) -> int:
    if as_json:
        return cliout.emit_fail(code, exit_code=exit_code, **fields)
    print(cliout.message(code, **fields) + note, file=sys.stderr)
    return exit_code


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="mooring pair")
    parser.add_argument("code")
    parser.add_argument("--server", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    server = server_url(args.server)
    if server is None:
        return _fail(args.json, "bad_server", exit_code=2, note=f"; got {args.server}")
    previous = load_credentials()
    body = {"code": args.code, "hostname": socket.gethostname(), "agent_version": agent_version()}
    try:
        status, answer = CoreClient(server, None).request("POST", "/api/machines/pair", body,
                                                          retry=False)
    except CoreUnreachable as error:
        return _fail(args.json, "unreachable", server=server, detail=str(error))
    if status != 200:
        return _fail(args.json, "refused", server=server, action="pairing", status=status,
                     detail=answer.get("detail", ""))
    machine_id, token = answer.get("machine_id"), answer.get("token")
    if (not isinstance(machine_id, int) or isinstance(machine_id, bool)
            or not isinstance(token, str) or not token):
        return _fail(args.json, "bad_answer", server=server, action="pairing",
                     outcome="nothing was saved")
    save_credentials(server, machine_id, token)
    if args.json:
        return cliout.emit_ok({"machine_id": machine_id, "server": server,
                               "replaced_machine_id": previous.machine_id if previous else None})
    print(f"Paired as machine {machine_id} with {server}")
    if previous is not None:
        print(f"Replaced the previous pairing (machine {previous.machine_id})")
    return 0
