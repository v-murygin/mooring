"""The machine-scope helper itself: what it can express and what it catches."""

import re

import pytest
from helpers import assert_other_machine_refused

from wm_core import api, http


def _a_watchdog_command(conn, machine_id: int) -> int:
    return conn.execute(
        "INSERT INTO watchdog_commands (machine_id, command, requested_by) "
        "VALUES (%s, 'restart', 'test') RETURNING id",
        (machine_id,),
    ).fetchone()["id"]


def _route(monkeypatch, scope: str, handler):
    pattern = re.compile(r"/api/machine/probe/(?P<id>\d+)")
    monkeypatch.setattr(api, "ROUTES", [http.Route("POST", pattern, scope, handler)])


def _probe_path(conn):
    """`path_for` addressing a watchdog command of A it creates."""
    return lambda a_id: f"/api/machine/probe/{_a_watchdog_command(conn, a_id)}"


def test_a_row_path_for_creates_is_part_of_the_baseline(conn):
    def path_for(a_id):
        return f"/api/machine/watchdog/commands/{_a_watchdog_command(conn, a_id)}/result"

    status = assert_other_machine_refused(
        conn, "POST", path_for, {"status": "done"}, b_has_watchdog=True
    )
    assert status == 404


def test_a_row_body_creates_is_part_of_the_baseline(conn):
    def body(a_id):
        return {"command_id": _a_watchdog_command(conn, a_id)}

    status = assert_other_machine_refused(conn, "POST", lambda _a: "/api/nothing", body)
    assert status == 404


def test_a_watchdog_machine_b_reaches_the_handler(conn, monkeypatch):
    seen = []

    def handler(ctx):
        seen.append(ctx.principal.scopes)
        return 200, {}

    _route(monkeypatch, "watchdog", handler)
    assert assert_other_machine_refused(conn, "POST", _probe_path(conn), b_has_watchdog=True) == 200
    assert seen == [frozenset({"machine", "watchdog"})]


def test_without_a_watchdog_b_stops_at_the_router(conn, monkeypatch):
    seen = []
    _route(monkeypatch, "watchdog", lambda ctx: seen.append(ctx) or (200, {}))
    assert assert_other_machine_refused(conn, "POST", _probe_path(conn)) == 403
    assert seen == []


def test_a_route_that_changes_a_row_of_a_fails_the_helper(conn, monkeypatch):
    def handler(ctx):
        ctx.conn.execute(
            "UPDATE watchdog_commands SET status = 'done' WHERE id = %s", (ctx.params["id"],)
        )
        return 200, {}

    _route(monkeypatch, "machine", handler)
    with pytest.raises(AssertionError, match="machine A's rows changed"):
        assert_other_machine_refused(conn, "POST", _probe_path(conn))


def test_free_port_never_hands_out_a_port_that_is_in_use():
    import socket

    from helpers import free_port

    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        taken = held.getsockname()[1]
        ports = {free_port() for _ in range(20)}
    assert taken not in ports
    assert all(p > 1023 for p in ports)
