"""`wm pair <code> --server <url>`: trade a one-time pairing code for this machine's token."""
import argparse
import socket
import sys
import urllib.parse

from wm_agent.cli import agent_version
from wm_agent.config import Credentials, load_credentials, save_credentials
from wm_agent.http import CoreClient, CoreUnreachable

_LOOPBACK_HOSTS = ("127.0.0.1", "localhost")


def _server_url(raw: str) -> str | None:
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


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="wm pair")
    parser.add_argument("code")
    parser.add_argument("--server", required=True)
    args = parser.parse_args(argv)
    server = _server_url(args.server)
    if server is None:
        print(f"--server must be https://..., or http://127.0.0.1:<port> or "
              f"http://localhost:<port>; got {args.server}", file=sys.stderr)
        return 2
    previous = load_credentials()
    body = {"code": args.code, "hostname": socket.gethostname(), "agent_version": agent_version()}
    try:
        status, answer = CoreClient(server, None).request("POST", "/api/machines/pair", body,
                                                          retry=False)
    except CoreUnreachable as error:
        print(f"Cannot reach {server}: {error}", file=sys.stderr)
        return 1
    if status != 200:
        print(f"Pairing refused by {server} (HTTP {status}): {answer.get('detail', '')}",
              file=sys.stderr)
        return 1
    machine_id, token = answer.get("machine_id"), answer.get("token")
    if (not isinstance(machine_id, int) or isinstance(machine_id, bool)
            or not isinstance(token, str) or not token):
        print(f"Unexpected pairing answer from {server}: nothing was saved", file=sys.stderr)
        return 1
    save_credentials(Credentials(server, machine_id, token))
    print(f"Paired as machine {machine_id} with {server}")
    if previous is not None:
        print(f"Replaced the previous pairing (machine {previous.machine_id})")
    return 0
