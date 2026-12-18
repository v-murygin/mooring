"""`mooring join` end to end: the real command in a subprocess with a scratch home, a real core
on a real Postgres, and the owner's Approve or Deny through the real panel behind Access."""
import json
import os
import queue
import stat
import subprocess
import threading
from datetime import UTC, datetime

from tests import contract
from tests.integration.conftest import WM
from wm_agent import cli, paths
from wm_agent.config import load_credentials
from wm_agent.http import CoreClient

MOORING = WM.parent / "mooring"
# Core asks for a poll every 3 s; an answer lands within two polls.
DONE_SECONDS = 15


class Join:
    """A `mooring join --json` run; its stdout read line by line on a thread of its own."""

    def __init__(self, server: str, name: str):
        self.process = subprocess.Popen(
            [str(MOORING), "join", "--server", server, "--name", name, "--json"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=dict(os.environ))
        self._lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.process.stdout:
            self._lines.put(json.loads(line))
        self._lines.put(None)

    def line(self, timeout: float) -> dict:
        line = self._lines.get(timeout=timeout)
        assert line is not None, f"the run ended early: {self.process.stderr.read()}"
        return line

    def finish(self) -> int:
        try:
            return self.process.wait(timeout=DONE_SECONDS)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()


def open_request(owner, request: dict) -> dict:
    [row] = [r for r in owner.get("/api/join-requests")["requests"] if r["id"] == request["id"]]
    return row


def heartbeat(server: str, token: str) -> tuple[int, dict]:
    body = {"agent_version": cli.agent_version(), "cswap_version": None, "pid": os.getpid(),
            "boot_time": datetime.now(UTC).isoformat(), "roots": [], "sessions": None}
    return CoreClient(server, token).request("POST", "/api/machine/heartbeat", body, retry=False)


def test_join_then_approve_then_the_agent_authenticates(core_server, owner, panel):
    join = Join(core_server.url, "it-join")
    try:
        request = join.line(timeout=10)
        contract.assert_shape(request, contract.load_lines("wm-join-v1.jsonl")[0])
        assert (request["t"], request["server"]) == ("request", core_server.url)
        row = open_request(owner, request)
        assert (row["name"], row["fingerprint"]) == ("it-join", request["fingerprint"])
        assert not paths.credentials_path().exists()

        approved = panel.post(f"join-requests/{request['id']}/approve", {"name": "Studio"})
        done = join.line(timeout=DONE_SECONDS)
        assert join.finish() == 0
    finally:
        join.finish()
    contract.assert_shape(done, contract.load_lines("wm-join-v1.jsonl")[-1])
    assert done == {"t": "done", "ok": True, "machine_id": approved["machine_id"],
                    "name": "Studio", "replaced_machine_id": None, "error": None}
    assert owner.get("/api/join-requests")["requests"] == []

    creds = load_credentials()
    assert (creds.server, creds.machine_id) == (core_server.url, approved["machine_id"])
    assert stat.S_IMODE(paths.credentials_path().stat().st_mode) == 0o600
    assert creds.token not in (core_server.log.read_text() + panel.log.read_text())
    status, answer = heartbeat(creds.server, creds.token)
    assert (status, answer) == (200, {"ok": True, "name": "Studio"})
    [machine] = [m for m in owner.get("/api/machines")["machines"]
                 if m["id"] == approved["machine_id"]]
    assert machine["online"] is True


def test_deny_ends_the_join(core_server, owner, panel):
    join = Join(core_server.url, "it-join")
    try:
        request = join.line(timeout=10)
        panel.post(f"join-requests/{request['id']}/deny", {})
        done = join.line(timeout=DONE_SECONDS)
        assert join.finish() == 1
    finally:
        join.finish()
    contract.assert_shape(done, contract.load_lines("wm-join-denied-v1.jsonl")[-1])
    assert done == {"t": "done", "ok": False, "machine_id": None, "name": None,
                    "replaced_machine_id": None,
                    "error": {"code": "join_denied",
                              "message": "The request was denied in the panel"}}
    assert not paths.credentials_path().exists()
    assert owner.get("/api/join-requests")["requests"] == []
    assert [m for m in owner.get("/api/machines")["machines"] if m["name"] == "it-join"] == []
