"""Machine scope as a table over every machine route: machine B's token never reads or
changes machine A's rows, whatever the path or the body names."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from helpers import assert_other_machine_refused

from wm_core import api, commands


def _session(conn, a_id: int) -> int:
    return conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by, tmux_name) "
        "VALUES (%s, 'platform', '/w', 'running', 'test', NULL) RETURNING id",
        (a_id,),
    ).fetchone()["id"]


def _pending_command(conn, a_id: int) -> str:
    return commands.insert(conn, a_id, "list_dir", {"path": "/w"}, session_id=None,
                           requested_by="test")


def _claimed_command(conn, a_id: int) -> str:
    command_id = _pending_command(conn, a_id)
    conn.execute("UPDATE machine_commands SET status = 'claimed', claimed_at = now() "
                 "WHERE id = %s", (command_id,))
    return command_id


def _watchdog_command(conn, a_id: int, status: str = "pending") -> int:
    return conn.execute(
        "INSERT INTO watchdog_commands (machine_id, command, requested_by, status) "
        "VALUES (%s, 'restart', 'test', %s) RETURNING id",
        (a_id, status),
    ).fetchone()["id"]


@dataclass(frozen=True)
class Case:
    method: str
    path: str  # an example path; the route's pattern must match it
    path_for: Callable  # (conn, a_id) -> the path addressing A's rows
    body: Callable | None  # (conn, a_id) -> the body naming A
    statuses: tuple[int, ...]


def _fixed(path: str) -> Callable:
    return lambda conn, a_id: path


def _naming_a(**extra) -> Callable:
    return lambda conn, a_id: {"machine_id": a_id, **extra}


_BEAT = {"agent_version": "0.1.0", "cswap_version": None, "pid": 7,
         "boot_time": "2026-11-20T08:00:00+00:00", "roots": [], "sessions": []}
_SOME_UUID = str(uuid.uuid4())

CASES = [
    Case("POST", "/api/machine/heartbeat", _fixed("/api/machine/heartbeat"),
         lambda conn, a_id: {**_BEAT, "machine_id": a_id,
                             "sessions": [{"session_id": _session(conn, a_id), "generation": 0,
                                           "pane_dead": True, "exit_status": 1,
                                           "pane_pid": 1}]},
         (200,)),
    Case("GET", "/api/machine/whoami", _fixed("/api/machine/whoami"), None, (200,)),
    Case("PATCH", "/api/machine/name", _fixed("/api/machine/name"),
         _naming_a(name="machine-b renamed"), (200,)),
    Case("POST", "/api/machine/watchdog-installed", _fixed("/api/machine/watchdog-installed"),
         _naming_a(installed=False), (200,)),
    Case("POST", "/api/machine/commands/claim",
         lambda conn, a_id: _pending_command(conn, a_id) and "/api/machine/commands/claim",
         _naming_a(), (200,)),
    Case("POST", f"/api/machine/commands/{_SOME_UUID}/result",
         lambda conn, a_id: f"/api/machine/commands/{_claimed_command(conn, a_id)}/result",
         lambda conn, a_id: {"status": "done", "detail": None, "data": None}, (404,)),
    Case("POST", "/api/machine/watchdog/commands/claim",
         lambda conn, a_id: _watchdog_command(conn, a_id) and "/api/machine/watchdog/commands/claim",
         _naming_a(), (200,)),
    Case("POST", "/api/machine/watchdog/commands/1/result",
         lambda conn, a_id: (
             f"/api/machine/watchdog/commands/{_watchdog_command(conn, a_id, 'claimed')}/result"),
         lambda conn, a_id: {"status": "done"}, (404,)),
    Case("POST", "/api/machine/watchdog/heartbeat", _fixed("/api/machine/watchdog/heartbeat"),
         _naming_a(version="0.1.0", pid=9, state={}), (200,)),
    Case("POST", "/api/machine/watchdog/events", _fixed("/api/machine/watchdog/events"),
         lambda conn, a_id: {"type": "restarted", "command_id": _watchdog_command(conn, a_id)},
         (404,)),
    Case("POST", "/api/machine/sessions", _fixed("/api/machine/sessions"),
         _naming_a(origin="external", cwd="/w", agent_pid=77,
                   agent_pid_start="2026-11-20T09:00:00+00:00",
                   agent_session_id="3f0c9a52-6d2b-4a3e-9c1f-0d7f6b2e8a10"), (201,)),
    Case("GET", "/api/machine/external-sessions", _fixed("/api/machine/external-sessions"),
         None, (200,)),
    Case("POST", "/api/machine/sessions/1/handoff",
         lambda conn, a_id: f"/api/machine/sessions/{_session(conn, a_id)}/handoff",
         lambda conn, a_id: {}, (404,)),
    Case("GET", "/api/machine/sessions/1/handoff",
         lambda conn, a_id: f"/api/machine/sessions/{_session(conn, a_id)}/handoff",
         None, (404,)),
    Case("POST", "/api/machine/events", _fixed("/api/machine/events"),
         lambda conn, a_id: {"events": [{
             "event_id": str(uuid.uuid4()), "session_id": _session(conn, a_id),
             "generation": 0, "type": "wm.ask", "at": "2026-11-20T09:00:00+00:00",
             "agent_session_id": None, "fields": {"text": "Ready?"},
         }]},
         (200,)),
]


def _machine_routes():
    return [r for r in api.ROUTES if r.scope in ("machine", "watchdog")]


def test_every_machine_route_is_in_the_scope_table():
    for route in _machine_routes():
        covered = [c for c in CASES if c.method == route.method
                   and route.pattern.fullmatch(c.path)]
        assert covered, f"no scope case for {route.method} {route.pattern.pattern}"
    for case in CASES:
        assert any(r.method == case.method and r.pattern.fullmatch(case.path)
                   for r in _machine_routes()), f"{case.method} {case.path} is no machine route"


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c.method} {c.path}")
def test_another_machine_is_refused_on_every_machine_route(conn, case):
    def path_for(a_id):
        return case.path_for(conn, a_id)

    body = (lambda a_id: case.body(conn, a_id)) if case.body is not None else None
    status = assert_other_machine_refused(conn, case.method, path_for, body, b_has_watchdog=True)
    assert status in case.statuses
