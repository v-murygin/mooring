"""Server side of the per-machine watchdog: its heartbeat, the owner's commands, its ledger.

The watchdog is a launchd job beside the agent and independent of it, so a hung agent can
still be revived from the panel. The owner's start/stop/restart/update land here as rows;
the watchdog polls `claim`, does the work locally and posts the result.

Every function is scoped by machine_id and leaves the commit to the caller.

EVERY COMMAND STATE CHANGE WRITES TWO ROWS: a `watchdog_events` row (the record) and an
outbox notification (what reaches the owner's phone). A command that can stop the agent is
reachable from a browser, and the notification is what makes that visible.
"""

import re

from psycopg.types.json import Jsonb

from . import db, http

COMMANDS = ("start", "stop", "restart", "update")
RESULT_STATUSES = ("done", "failed")

# An unclaimed command older than this is `expired`, never run. A restart pressed at noon
# must not fire at midnight when a dead watchdog comes back.
PENDING_TTL_MINUTES = 15

TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
EVENT_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# The watchdog carries a machine token with no actor of its own; one fixed name is honest.
WATCHDOG_ACTOR = "watchdog"
CORE_ACTOR = "core"

STATUS_COMMANDS = 10
STATUS_EVENTS = 20

_SOURCE = "watchdog"


class CommandStateError(Exception):
    """A result posted for a command that is not in a state to take it."""


def _iso(value):
    return value.isoformat() if value is not None else None


def serialize_command(row) -> dict:
    return {
        "id": row["id"],
        "command": row["command"],
        "args": row["args"],
        "requested_by": row["requested_by"],
        "requested_at": _iso(row["requested_at"]),
        "status": row["status"],
        "claimed_at": _iso(row["claimed_at"]),
        "finished_at": _iso(row["finished_at"]),
        "detail": row["detail"],
    }


def _serialize_event(row) -> dict:
    return {
        "id": row["id"],
        "at": _iso(row["at"]),
        "actor": row["actor"],
        "type": row["type"],
        "command_id": row["command_id"],
        "payload": row["payload"],
    }


def _machine_name(conn, machine_id: int) -> str:
    row = conn.execute("SELECT name FROM machines WHERE id = %s", (machine_id,)).fetchone()
    return row["name"] if row else f"machine {machine_id}"


def _record_event(conn, machine_id, actor, type_, title, text, *, command_id=None, payload=None):
    """Append one ledger row AND one owner notification; return the event id."""
    event_id = conn.execute(
        "INSERT INTO watchdog_events (machine_id, actor, type, command_id, payload) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (machine_id, actor, type_, command_id, None if payload is None else Jsonb(payload)),
    ).fetchone()["id"]
    db.insert_notification(conn, title, text, source=_SOURCE)
    return event_id


def _command_changed(conn, row, actor, type_, text):
    name = _machine_name(conn, row["machine_id"])
    _record_event(
        conn,
        row["machine_id"],
        actor,
        type_,
        f"Watchdog on {name}: {row['command']} {type_}",
        text,
        command_id=row["id"],
        payload={"command": row["command"], "status": row["status"], "detail": row["detail"]},
    )


def expire_stale(conn) -> None:
    """Expire every pending command, on every machine, older than PENDING_TTL_MINUTES.

    Asked by `request` and `claim` before they read the pending set, and by the scheduler
    tick: the tick is what tells the owner a command went nowhere when the watchdog is the
    thing that is dead, since a dead watchdog never claims.
    """
    rows = conn.execute(
        "UPDATE watchdog_commands SET status = 'expired', finished_at = now(), "
        "detail = COALESCE(detail, 'not claimed within "
        f"{PENDING_TTL_MINUTES} minutes') "
        "WHERE status = 'pending' "
        f"AND requested_at < now() - interval '{PENDING_TTL_MINUTES} minutes' "
        "RETURNING *"
    ).fetchall()
    for row in rows:
        _command_changed(
            conn,
            row,
            CORE_ACTOR,
            "expired",
            f"{row['command']} requested by {row['requested_by']} was not picked up within "
            f"{PENDING_TTL_MINUTES} minutes and will not run. The watchdog is not polling: "
            "check the machine (launchctl print "
            "gui/$(id -u)/com.murygin.workflow-murygin.watchdog).",
        )


def request(conn, machine_id: int, command: str, actor: str, args: dict | None = None) -> dict:
    """Queue `command` for this machine's watchdog: `{"command": row, "created": bool}`.

    An identical PENDING command (same machine, same command, whatever its tag) is returned
    rather than duplicated; the partial unique index `uq_watchdog_pending` makes that a
    database fact, so two racing requests cannot both insert.

    Raises ValueError for a command outside COMMANDS, or an `update` without a valid tag.
    """
    if command not in COMMANDS:
        raise ValueError(f"command must be one of {', '.join(COMMANDS)}")
    if command == "update":
        tag = (args or {}).get("tag")
        if not isinstance(tag, str) or not TAG_RE.match(tag):
            raise ValueError("update needs args.tag like v0.2.0")
        stored = {"tag": tag}
    else:
        stored = {}
    expire_stale(conn)
    row = conn.execute(
        "INSERT INTO watchdog_commands (machine_id, command, args, requested_by) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (machine_id, command) WHERE status = 'pending' DO NOTHING RETURNING *",
        (machine_id, command, Jsonb(stored), actor),
    ).fetchone()
    if row is None:
        # The NEWEST row for the command, not "the pending one": DO NOTHING locks nothing, so
        # the watchdog's claim can commit between the INSERT and this read, which under READ
        # COMMITTED then finds no pending row. The row the press collided with is still the
        # newest, and it is the command that serves this press, pending or already running.
        row = conn.execute(
            "SELECT * FROM watchdog_commands WHERE machine_id = %s AND command = %s "
            "ORDER BY id DESC LIMIT 1",
            (machine_id, command),
        ).fetchone()
        return {"command": serialize_command(row), "created": False}
    _command_changed(
        conn,
        row,
        actor,
        "requested",
        f"{command} requested by {actor}; the watchdog picks it up on its next pass, or it "
        f"expires in {PENDING_TTL_MINUTES} minutes.",
    )
    return {"command": serialize_command(row), "created": True}


def claim(conn, machine_id: int) -> dict | None:
    """Take this machine's oldest pending command, or None.

    One at a time, oldest first: the watchdog runs commands sequentially, and `update`
    re-executes the watchdog itself after posting its result. SKIP LOCKED so a second
    watchdog can neither take the same row nor block on it.
    """
    expire_stale(conn)
    row = conn.execute(
        "UPDATE watchdog_commands SET status = 'claimed', claimed_at = now() "
        "WHERE id = (SELECT id FROM watchdog_commands "
        "            WHERE status = 'pending' AND machine_id = %s "
        "            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) "
        "RETURNING *",
        (machine_id,),
    ).fetchone()
    if row is None:
        return None
    _command_changed(
        conn,
        row,
        WATCHDOG_ACTOR,
        "claimed",
        f"The watchdog is running {row['command']} (requested by {row['requested_by']}).",
    )
    return serialize_command(row)


def finish(conn, machine_id: int, command_id: int, status: str, detail: str | None) -> dict | None:
    """Record how a claimed command ended; None if this machine has no such command.

    Idempotent for a repeat of the SAME ending. Any other state raises CommandStateError:
    a result for a command the watchdog never claimed is about something that did not happen.
    """
    if status not in RESULT_STATUSES:
        raise ValueError(f"status must be one of {', '.join(RESULT_STATUSES)}")
    standing = conn.execute(
        "SELECT * FROM watchdog_commands WHERE id = %s AND machine_id = %s FOR UPDATE",
        (command_id, machine_id),
    ).fetchone()
    if standing is None:
        return None
    if standing["status"] == status:
        return serialize_command(standing)
    if standing["status"] != "claimed":
        raise CommandStateError(
            f"command {command_id} is {standing['status']}, and only a claimed command "
            "takes a result"
        )
    row = conn.execute(
        "UPDATE watchdog_commands SET status = %s, finished_at = now(), detail = %s "
        "WHERE id = %s RETURNING *",
        (status, detail, command_id),
    ).fetchone()
    outcome = "succeeded" if status == "done" else "FAILED"
    _command_changed(
        conn,
        row,
        WATCHDOG_ACTOR,
        status,
        f"{row['command']} {outcome}" + (f": {detail}" if detail else "."),
    )
    return serialize_command(row)


def record_heartbeat(conn, machine_id: int, version: str, pid: int, state: dict) -> None:
    conn.execute(
        "INSERT INTO watchdog_heartbeat (machine_id, version, pid, state) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (machine_id) DO UPDATE SET "
        "at = now(), version = EXCLUDED.version, pid = EXCLUDED.pid, state = EXCLUDED.state",
        (machine_id, version, pid, Jsonb(state)),
    )


def heartbeat_age_seconds(conn, machine_id: int) -> float | None:
    """Seconds since this machine's watchdog last beat (database clock), None if never."""
    row = conn.execute(
        "SELECT extract(epoch from (now() - at)) AS age FROM watchdog_heartbeat "
        "WHERE machine_id = %s",
        (machine_id,),
    ).fetchone()
    return None if row is None else float(row["age"])


def status(conn, machine_id: int) -> dict:
    """Everything the panel's Watchdog section draws for one machine, in one read."""
    age = heartbeat_age_seconds(conn, machine_id)
    beat = conn.execute(
        "SELECT * FROM watchdog_heartbeat WHERE machine_id = %s", (machine_id,)
    ).fetchone()
    commands = conn.execute(
        "SELECT * FROM watchdog_commands WHERE machine_id = %s ORDER BY id DESC LIMIT %s",
        (machine_id, STATUS_COMMANDS),
    ).fetchall()
    events = conn.execute(
        "SELECT * FROM watchdog_events WHERE machine_id = %s ORDER BY id DESC LIMIT %s",
        (machine_id, STATUS_EVENTS),
    ).fetchall()
    return {
        "heartbeat": None
        if beat is None or age is None
        else {
            "at": _iso(beat["at"]),
            "age_seconds": age,
            "version": beat["version"],
            "pid": beat["pid"],
            "state": beat["state"],
        },
        "commands": [serialize_command(r) for r in commands],
        "events": [_serialize_event(r) for r in events],
        "pending_ttl_seconds": PENDING_TTL_MINUTES * 60,
    }


def report_event(
    conn,
    machine_id: int,
    type_: str,
    payload: dict | None,
    command_id: int | None,
    detail: str | None,
) -> None:
    """An event the watchdog reports on its own - an automatic restart, giving up after its
    restart budget. Ledger AND outbox. A `command_id` that is not this machine's raises
    LookupError."""
    if (
        command_id is not None
        and conn.execute(
            "SELECT 1 FROM watchdog_commands WHERE id = %s AND machine_id = %s",
            (command_id, machine_id),
        ).fetchone()
        is None
    ):
        raise LookupError(f"no command {command_id} on this machine")
    name = _machine_name(conn, machine_id)
    _record_event(
        conn,
        machine_id,
        WATCHDOG_ACTOR,
        type_,
        f"Watchdog on {name}: {type_}",
        detail or f"The watchdog reported {type_}.",
        command_id=command_id,
        payload=payload,
    )


# --- routes -----------------------------------------------------------------------------


def _has_nul(value) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_nul(v) for v in value)
    return False


def _refuse_nul(body: dict) -> None:
    for name in sorted(body):
        if _has_nul(name) or _has_nul(body[name]):
            raise http.HttpError(400, f"{name} must not contain a NUL byte")


def _live_machine(ctx):
    """The machine row a panel route addresses; 404 for an unknown or removed one."""
    row = ctx.conn.execute(
        "SELECT id, has_watchdog FROM machines WHERE id = %s AND state <> 'removed'",
        (int(ctx.params["id"]),),
    ).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    return row


def _status_route(ctx):
    machine = _live_machine(ctx)
    return 200, status(ctx.conn, machine["id"])


def _request_route(ctx):
    machine = _live_machine(ctx)
    _refuse_nul(ctx.body)
    command = ctx.body.get("command")
    if command not in COMMANDS:
        raise http.HttpError(400, "command must be one of " + ", ".join(COMMANDS))
    if not machine["has_watchdog"]:
        raise http.HttpError(409, "this machine has no watchdog")
    tag = ctx.body.get("tag")
    if command == "update" and (not isinstance(tag, str) or not TAG_RE.match(tag)):
        raise http.HttpError(400, "update needs a tag like v0.2.0")
    result = request(
        ctx.conn,
        machine["id"],
        command,
        ctx.principal.actor,
        {"tag": tag} if command == "update" else None,
    )
    return (201 if result["created"] else 200), result


def _claim_route(ctx):
    return 200, {"command": claim(ctx.conn, ctx.principal.machine_id)}


def _result_route(ctx):
    _refuse_nul(ctx.body)
    status_ = ctx.body.get("status")
    detail = ctx.body.get("detail")
    if status_ not in RESULT_STATUSES:
        raise http.HttpError(400, "status must be done or failed")
    if detail is not None and not isinstance(detail, str):
        raise http.HttpError(400, "detail must be a string")
    try:
        row = finish(
            ctx.conn, ctx.principal.machine_id, int(ctx.params["id"]), status_, detail or None
        )
    except CommandStateError as exc:
        raise http.HttpError(409, str(exc)) from exc
    if row is None:
        raise http.HttpError(404, "not found")
    return 200, row


def _heartbeat_route(ctx):
    """A beat missing a field still says the watchdog was alive this second; a field of the
    wrong type is a 400."""
    _refuse_nul(ctx.body)
    version = ctx.body.get("version")
    if version is not None and not isinstance(version, str):
        raise http.HttpError(400, "version must be a string")
    pid = ctx.body.get("pid")
    if pid is not None and (isinstance(pid, bool) or not isinstance(pid, int)):
        raise http.HttpError(400, "pid must be an integer")
    state = ctx.body.get("state")
    if state is not None and not isinstance(state, dict):
        raise http.HttpError(400, "state must be an object")
    machine_id = ctx.principal.machine_id
    record_heartbeat(ctx.conn, machine_id, version or "", pid or 0, state or {})
    row = ctx.conn.execute(
        "SELECT extract(epoch from (now() - last_seen_at)) AS age FROM machines WHERE id = %s",
        (machine_id,),
    ).fetchone()
    age = None if row is None or row["age"] is None else float(row["age"])
    return 200, {"agent_age_seconds": age}


def _event_route(ctx):
    _refuse_nul(ctx.body)
    type_ = ctx.body.get("type")
    if not isinstance(type_, str) or not EVENT_TYPE_RE.match(type_):
        raise http.HttpError(400, "type must match [a-z][a-z0-9_]{0,63}")
    payload = ctx.body.get("payload")
    if payload is not None and not isinstance(payload, dict):
        raise http.HttpError(400, "payload must be an object")
    detail = ctx.body.get("detail")
    if detail is not None and not isinstance(detail, str):
        raise http.HttpError(400, "detail must be a string")
    command_id = ctx.body.get("command_id")
    if command_id is not None and (isinstance(command_id, bool) or not isinstance(command_id, int)):
        raise http.HttpError(400, "command_id must be an integer")
    try:
        report_event(ctx.conn, ctx.principal.machine_id, type_, payload, command_id, detail or None)
    except LookupError as exc:
        raise http.HttpError(404, "not found") from exc
    return 201, {"ok": True}


ROUTES = [
    http.Route("GET", re.compile(r"/api/machines/(?P<id>\d+)/watchdog"), "read", _status_route),
    http.Route(
        "POST",
        re.compile(r"/api/machines/(?P<id>\d+)/watchdog/commands"),
        "owner",
        _request_route,
    ),
    http.Route(
        "POST", re.compile(r"/api/machine/watchdog/commands/claim"), "watchdog", _claim_route
    ),
    http.Route(
        "POST",
        re.compile(r"/api/machine/watchdog/commands/(?P<id>\d+)/result"),
        "watchdog",
        _result_route,
    ),
    http.Route(
        "POST", re.compile(r"/api/machine/watchdog/heartbeat"), "watchdog", _heartbeat_route
    ),
    http.Route("POST", re.compile(r"/api/machine/watchdog/events"), "watchdog", _event_route),
]
