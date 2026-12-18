"""Continue on the Mac: a platform session ends with a `stop` whose args carry `handoff` (ids
only), and its Mac opens the conversation again by hand.

An idle session gets the `stop` at once. A session in a turn records
`core.handoff_requested {generation, requested_by}`, and the `stop` goes when the next
`agent.turn_ended` of that generation is ingested, in the event's transaction. A request is
pending while that event exists and no `stop` was queued after it, so a Stop in between cancels
it. Nothing here commits; the row is locked first, as in `sessions`.
"""

import re
from datetime import datetime

from . import commands, http, sessions


def _request(conn, session_id: int, generation: int) -> dict | None:
    """The payload of the pending request of this generation, if any."""
    row = conn.execute(
        "SELECT e.payload FROM session_events e "
        "WHERE e.session_id = %s AND e.type = 'core.handoff_requested' "
        "AND e.payload->>'generation' = %s "
        "AND NOT EXISTS (SELECT 1 FROM machine_commands c WHERE c.session_id = e.session_id "
        "                AND c.type = 'stop' AND c.created_at >= e.at) "
        "ORDER BY e.at DESC, e.id DESC LIMIT 1",
        (session_id, str(generation)),
    ).fetchone()
    return row["payload"] if row else None


def pending(conn, session_id: int, generation: int) -> bool:
    return _request(conn, session_id, generation) is not None


def _send(conn, row: dict, actor: str, now: datetime) -> str:
    """Queue the handoff `stop` for a locked platform row and record `core.handoff`."""
    spec = {"agent": row["agent"], "agent_session_id": row["agent_session_id"],
            "cwd": row["cwd"]}
    if row["account"] is not None:
        spec["account"] = row["account"]
    command_id = commands.insert(conn, row["machine_id"], "stop",
                                 {"session_id": row["id"], "handoff": spec},
                                 session_id=row["id"], requested_by=actor)
    sessions.record(conn, row["id"], "core.handoff",
                    {"generation": row["generation"], "command_id": command_id}, now)
    return command_id


def request(conn, session_id: int, actor: str, now: datetime, *,
            machine_id: int | None = None) -> dict:
    """The owner's (or, with `machine_id`, that Mac's own) Continue on the Mac:
    `{command_id}` when the stop is sent, `{pending: true}` when it waits for the turn."""
    row = sessions.locked_row(conn, session_id)
    if machine_id is not None and row["machine_id"] != machine_id:
        raise http.HttpError(404, "not found")
    if row["state"] == "ended":
        raise http.HttpError(409, "The session has already ended")
    if row["origin"] == "external":
        raise http.HttpError(409, "A session started outside the platform already runs on "
                                  "its Mac")
    if row["state"] == "starting":
        raise http.HttpError(409, "The session is still starting")
    if row["state"] == "needs_input" and row["needs_input_kind"] == "startup":
        # the agent never said who it is, so there is no conversation to open on the Mac
        raise http.HttpError(409, "The agent has not started in this session - stop it instead")
    if (row["capabilities"] or {}).get("continue_on_mac") is not True:
        raise http.HttpError(
            400, f"cannot_continue_on_mac: {row['agent']} does not reopen a conversation on "
                 "the Mac")
    if pending(conn, session_id, row["generation"]):
        name = sessions.machine_name(conn, row["machine_id"])
        raise http.HttpError(409, f"It continues on {name} once this turn ends")
    # a stop still waiting for its Mac counts too: a second one would only fail
    stopping = sessions.stop_after_start("%(sid)s", ("pending", "claimed", "done"))
    if conn.execute(stopping, {"sid": session_id}).fetchone() is not None:
        raise http.HttpError(409, "The session is stopping")
    if row["state"] == "idle":
        return {"command_id": _send(conn, row, actor, now)}
    sessions.record(conn, session_id, "core.handoff_requested",
                    {"generation": row["generation"], "requested_by": actor}, now)
    return {"pending": True}


def after_turn(conn, row: dict, now: datetime) -> None:
    """An `agent.turn_ended` of the row's generation was ingested: send a pending handoff's
    stop. `row` is the session row the event's transaction holds locked."""
    if row["origin"] != "platform" or row["state"] == "ended":
        return
    found = _request(conn, row["id"], row["generation"])
    if found is not None:
        _send(conn, row, found.get("requested_by") or "core", now)


def continue_command(row: dict) -> str | None:
    """The command that opens a handed-over conversation on its Mac, built from the checked
    conversation id and account number only; None for any other row, and for a Codex row on an
    account other than the first: a command to copy holds ids only, so it cannot say which
    `CODEX_HOME` the conversation lives in (`mooring continue` can)."""
    if row.get("state") != "ended" or row.get("end_reason") != "handed_off":
        return None
    agent, session_id = row.get("agent"), row.get("agent_session_id")
    account = row.get("account")
    if account is not None and (
            not sessions.is_int(account) or not 1 <= account <= sessions.ID_MAX):
        return None
    if agent == "claude":
        if not isinstance(session_id, str) or not sessions.UUID.fullmatch(session_id):
            return None
        command = f"claude --resume {session_id}"
        return command if account is None else f"cswap run {account} --share-history -- {command}"
    if agent == "codex":
        if not isinstance(session_id, str) or not sessions.AGENT_SESSION_ID_RX.fullmatch(session_id):
            return None
        return f"codex resume {session_id}" if account in (None, 1) else None
    return None


def progress(conn, session_id: int, machine_id: int) -> dict:
    """What `mooring continue` polls while it waits: `{state, end_reason, handoff_pending,
    stopping}` of a session of that Mac (404 for any other)."""
    row = conn.execute("SELECT * FROM sessions WHERE id = %s AND machine_id = %s",
                       (session_id, machine_id)).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    live = row["state"] != "ended"
    stopping = sessions.stop_after_start("%(sid)s", ("pending", "claimed", "done"))
    return {
        "state": row["state"], "end_reason": row["end_reason"],
        "handoff_pending": live and pending(conn, session_id, row["generation"]),
        "stopping": live and conn.execute(stopping, {"sid": session_id}).fetchone() is not None,
    }


def _owner_route(ctx):
    return 200, request(ctx.conn, http.path_id(ctx.params["id"]), ctx.principal.actor, ctx.now)


def _machine_route(ctx):
    return 200, request(ctx.conn, http.path_id(ctx.params["id"]), ctx.principal.actor, ctx.now,
                        machine_id=ctx.principal.machine_id)


def _progress_route(ctx):
    return 200, progress(ctx.conn, http.path_id(ctx.params["id"]), ctx.principal.machine_id)


ROUTES = [
    http.Route("POST", re.compile(r"/api/sessions/(?P<id>\d+)/handoff"), "owner", _owner_route),
    http.Route("POST", re.compile(r"/api/machine/sessions/(?P<id>\d+)/handoff"), "machine",
               _machine_route),
    http.Route("GET", re.compile(r"/api/machine/sessions/(?P<id>\d+)/handoff"), "machine",
               _progress_route),
]
