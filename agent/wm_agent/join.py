"""`mooring join --server <url> --name <name>`: ask to connect this Mac without a pairing
code; the owner approves the request in the panel.

A 32-byte secret lives only in this process: core gets its sha256 with the request and the
secret itself with each poll, and answers the token to the poll that proves it after the
approval. The secret is never written, printed or logged."""
import argparse
import base64
import hashlib
import logging
import secrets
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from wm_agent import cliout, pairing
from wm_agent.cli import agent_version
from wm_agent.config import load_credentials
from wm_agent.http import CoreClient, CoreUnreachable

log = logging.getLogger("wm-agent.join")

# Core's PAIR_ALPHABET: the symbols the fingerprint is spelled in.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# A fixed hash label, kept from the first release: changing it changes every fingerprint.
_FP_PREFIX = b"tether-join-fp:"
POLL_SECONDS = 3
BACKOFF_CAP_SECONDS = 30
REQUEST_TIMEOUT = 10
CANCEL_TIMEOUT = 2
# Core keeps a request pending 10 minutes and an approved one claimable 10 more: past this,
# measured on the monotonic clock from the create, no request of this run can still connect.
GIVE_UP_SECONDS = 20 * 60
# What the `refused` and `bad_answer` messages call this command's request.
ACTION = "connect request"


class _Stopped(BaseException):
    """SIGTERM or SIGINT arrived while waiting."""


def fingerprint(secret_sha256: str) -> str:
    """The first 40 bits of sha256(prefix + hash), most significant first, as 8 symbols:
    `XXXX-XXXX`. Computed here from this Mac's own secret, never taken from core."""
    digest = hashlib.sha256(_FP_PREFIX + bytes.fromhex(secret_sha256)).digest()
    bits = int.from_bytes(digest[:5], "big")
    symbols = "".join(_ALPHABET[(bits >> (35 - 5 * i)) & 31] for i in range(8))
    return f"{symbols[:4]}-{symbols[4:]}"


class _Signals:
    """The first SIGTERM or SIGINT marks the run stopped, and interrupts it unless `held`;
    every later one is ignored, so stopping itself cannot be interrupted."""

    def __init__(self):
        self.stopped = False
        self.held = False

    def handle(self, *_) -> None:
        if self.stopped:
            return
        self.stopped = True
        if not self.held:
            raise _Stopped


@contextmanager
def _stop_on_signals() -> Iterator[_Signals]:
    signals = _Signals()
    if threading.current_thread() is not threading.main_thread():
        yield signals
        return
    previous = {sig: signal.signal(sig, signals.handle) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield signals
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _done(emit, machine_id=None, name=None, replaced=None, code=None, **fields) -> int:
    error = {"code": code, "message": cliout.message(code, **fields)} if code else None
    emit({"t": "done", "ok": code is None, "machine_id": machine_id, "name": name,
          "replaced_machine_id": replaced, "error": error})
    return 1 if code else 0


def _bad_answer(server: str) -> dict:
    return {"server": server, "action": ACTION, "outcome": "nothing was saved"}


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _create(client, server: str, name: str, secret_sha256: str):
    """Core's created request, or the fields of the failure (`code` and its message holes)."""
    body = {"name": name, "hostname": socket.gethostname(), "agent_version": agent_version(),
            "secret_sha256": secret_sha256}
    try:
        status, answer = client.request("POST", "/api/machines/join", body, retry=False,
                                        timeout=REQUEST_TIMEOUT)
    except CoreUnreachable as error:
        return {"code": "unreachable", "server": server, "detail": str(error)}
    if status in (401, 404):
        return {"code": "join_unsupported", "server": server}
    if status == 429:
        return {"code": "join_busy"}
    if status >= 500:
        return {"code": "unreachable", "server": server, "detail": f"HTTP {status}"}
    if status != 201:
        return {"code": "refused", "server": server, "action": ACTION, "status": status,
                "detail": answer.get("detail", "")}
    if not isinstance(answer.get("id"), str) or not isinstance(answer.get("expires_at"), str):
        return {"code": "bad_answer", **_bad_answer(server)}
    return answer


def _poll_every(answer: dict) -> int:
    seconds = answer.get("poll_seconds")
    if _is_int(seconds) and 1 <= seconds <= BACKOFF_CAP_SECONDS:
        return seconds
    return POLL_SECONDS


def run(server: str, name: str, *, emit: Callable[[dict], None],
        client_factory: Callable[[str], CoreClient] = lambda server: CoreClient(server, None),
        sleep: Callable[[float], None] = time.sleep, secret: bytes | None = None,
        monotonic: Callable[[], float] = time.monotonic) -> int:
    """Ask, wait for the owner's answer, save the credentials on approval. Every outcome ends
    with one `done` line; polling ends on core's answer, never on this Mac's wall clock."""
    secret = secrets.token_bytes(32) if secret is None else secret
    secret_sha256 = hashlib.sha256(secret).hexdigest()
    client = client_factory(server)
    previous = load_credentials()
    replaced = previous.machine_id if previous else None
    request_id = None
    with _stop_on_signals() as signals:
        try:
            # Held: core may store the request before a signal lands, and only its id cancels it.
            signals.held = True
            created = _create(client, server, name, secret_sha256)
            request_id = created.get("id")
            if signals.stopped:
                raise _Stopped
            if "code" in created:
                return _done(emit, **created)
            signals.held = False
            log.info("join: request made")
            emit({"t": "request", "id": request_id, "fingerprint": fingerprint(secret_sha256),
                  "expires_at": created["expires_at"], "server": server})
            return _wait(client, server, emit, request_id, secret, replaced, signals,
                         poll_every=_poll_every(created), sleep=sleep, monotonic=monotonic)
        except (_Stopped, KeyboardInterrupt):
            signals.stopped = True
            if request_id is not None:
                _cancel(client, request_id, secret)
            return _done(emit, code="cancelled")


def _secret_text(secret: bytes) -> str:
    return base64.urlsafe_b64encode(secret).rstrip(b"=").decode()


def _wait(client, server, emit, request_id, secret, replaced, signals, *, poll_every, sleep,
          monotonic) -> int:
    started = monotonic()
    body = {"id": request_id, "secret": _secret_text(secret)}
    reachable, failures = True, 0
    while True:
        sleep(min(poll_every * 2 ** max(failures - 1, 0), BACKOFF_CAP_SECONDS))
        try:
            status, answer = client.request("POST", "/api/machines/join/poll", body,
                                            retry=False, timeout=REQUEST_TIMEOUT)
        except CoreUnreachable:
            status, answer = None, {}
        if status is None or status >= 500:
            failures += 1
            if reachable:
                reachable = False
                emit({"t": "waiting", "reachable": False})
            if monotonic() - started >= GIVE_UP_SECONDS:
                signals.held = True
                return _done(emit, code="join_expired")
            continue
        failures = 0
        if not reachable:
            reachable = True
            emit({"t": "waiting", "reachable": True})
        state = answer.get("state") if status == 200 else None
        if state == "pending":
            continue
        # A final answer: the run ends with it and with no other `done` line. An approved one
        # carries the token, so the run also ends with what it saved.
        signals.held = True
        if state == "approved":
            return _connected(emit, server, answer, replaced)
        if state == "denied":
            log.info("join: denied")
            return _done(emit, code="join_denied")
        if state == "expired":
            return _done(emit, code="join_expired")
        if state == "cancelled":
            return _done(emit, code="cancelled")
        return _done(emit, code="bad_answer", **_bad_answer(server))


def _connected(emit, server: str, answer: dict, replaced) -> int:
    machine_id, name, token = answer.get("machine_id"), answer.get("name"), answer.get("token")
    if (not _is_int(machine_id) or not isinstance(name, str)
            or not isinstance(token, str) or not token):
        return _done(emit, code="bad_answer", **_bad_answer(server))
    pairing.save_credentials(server, machine_id, token)
    log.info("join: approved as machine %s", machine_id)
    return _done(emit, machine_id=machine_id, name=name, replaced=replaced)


def _cancel(client, request_id: str, secret: bytes) -> None:
    """One best-effort cancel, so the panel stops listing the request."""
    try:
        client.request("POST", "/api/machines/join/cancel",
                       {"id": request_id, "secret": _secret_text(secret)}, retry=False,
                       timeout=CANCEL_TIMEOUT)
    except (CoreUnreachable, KeyboardInterrupt):
        pass


def human(name: str) -> Callable[[dict], None]:
    """The stream as text for a run that asked as `name`: progress on stdout, a failure on
    stderr."""
    server = ""

    def emit(line: dict) -> None:
        nonlocal server
        if line["t"] == "request":
            server = line["server"]
            print(f"Code {line['fingerprint']}")
            print(f'In the panel, approve "New Mac {name} wants to connect" - only if it shows '
                  f"the same code. This request ends at {cliout.clock(line['expires_at'])}.",
                  flush=True)
        elif line["t"] == "waiting":
            text = "Reached {} again" if line["reachable"] else "Cannot reach {} - still trying"
            print(text.format(server), flush=True)
        elif line["ok"]:
            print(f"Connected as {line['name']} (machine {line['machine_id']}) with {server}")
            if line["replaced_machine_id"] is not None:
                print(f"Replaced the previous pairing (machine {line['replaced_machine_id']})")
        else:
            print(line["error"]["message"], file=sys.stderr)

    return emit


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="mooring join")
    parser.add_argument("--server", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    server = pairing.server_url(args.server)
    if server is None:
        if args.json:
            return cliout.emit_fail("bad_server", exit_code=2)
        print(cliout.message("bad_server") + f"; got {args.server}", file=sys.stderr)
        return 2
    with cliout.agent_log(log):
        return run(server, args.name, emit=cliout.emit_line if args.json else human(args.name))
