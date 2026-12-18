"""Server side of the per-machine watchdog: its heartbeat, the owner's commands, its ledger.

Every function is scoped by machine_id and leaves the commit to the caller. Every command state
change writes a `watchdog_events` row AND an outbox notification: a command that can stop the
agent is reachable from a browser, and the notification makes that visible.
"""

import re

from psycopg.types.json import Jsonb

from . import db, http, notify

COMMANDS = ("start", "stop", "restart", "update")
RESULT_STATUSES = ("done", "failed")
# The watchdog's one-line reason for a failure; a longer one is cut.
SUMMARY_CHARS = 200

# An unclaimed command older than this is `expired`, never run. A restart pressed at noon
# must not fire at midnight when a dead watchdog comes back.
PENDING_TTL_MINUTES = 15

# Matched with `fullmatch`: `$` would accept a trailing newline, `\d` non-ASCII digits.
TAG_RE = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
EVENT_TYPE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")

# The watchdog carries a machine token with no actor of its own; one fixed name is honest.
WATCHDOG_ACTOR = "watchdog"
CORE_ACTOR = "core"

STATUS_COMMANDS = 10
STATUS_EVENTS = 20

_SOURCE = "watchdog"

# Each command is one Telegram message: its notices are the steps of one thread.
_THREAD_STEPS = {
    "requested": "first", "claimed": "progress", "done": "final_ok",
    "failed": "final_fail", "expired": "final_fail",
}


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


# (in progress, done, failed, expired) statuses per command; `{v}` is the release. The machine
# is the headline's subject.
_HEADLINES = {
    "update": ("Updating to {v}", "Updated to {v}", "Update to {v} failed",
               "Update to {v} not picked up"),
    "restart": ("Restarting the agent", "Agent restarted", "Agent restart failed",
                "Agent restart not picked up"),
    "start": ("Starting the agent", "Agent started", "Agent start failed",
              "Agent start not picked up"),
    "stop": ("Stopping the agent", "Agent stopped", "Agent stop failed",
             "Agent stop not picked up"),
}
_STEP_COLUMN = {"requested": 0, "claimed": 0, "done": 1, "failed": 2, "expired": 3}
_STEP_EMOJI = {"requested": notify.PROGRESS, "claimed": notify.PROGRESS, "done": notify.DONE,
               "failed": notify.FAILED, "expired": notify.FAILED}
_PLAIN_FAILURE = {"update": "Installing failed."}
_GAVE_UP_TEXT = (
    "The watchdog restarted it 3 times in an hour and stopped trying. "
    "Start it from here, the panel or the Mac."
)
_DONE_TEXTS = {
    "update": "The agent runs the new version.",
    "stop": "Sessions keep running in tmux; start it again from here, the panel or the Mac.",
}


def command_texts(name: str, row: dict, type_: str) -> tuple[str, str]:
    """The headline and the meaning line of a command's step (`requested`, `claimed`, `done`,
    `failed`, `expired`). A failure says the watchdog's own `summary` when it sent one, else
    the plain line a 0.5 watchdog gets."""
    command = row["command"]
    tag = ((row.get("args") or {}).get("tag") or "").removeprefix("v")
    status = _HEADLINES[command][_STEP_COLUMN[type_]].format(v=tag)
    title = notify.headline(_STEP_EMOJI[type_], status, name)
    if type_ == "requested":
        text = f"Waiting for {name}'s watchdog to pick it up."
    elif type_ == "claimed":
        text = ("Installing - the agent restarts when it is done." if command == "update"
                else "Working on it.")
    elif type_ == "done":
        text = _DONE_TEXTS.get(command, "")
    elif type_ == "failed":
        text = (notify.plain_line(row.get("summary"))
                or _PLAIN_FAILURE.get(command, "It did not work."))
    else:
        text = (f"Its watchdog did not pick it up within {PENDING_TTL_MINUTES} minutes - "
                "it may not be running. Check the Mac.")
    return title, text


def event_texts(name: str, type_: str, payload: dict | None, detail: str | None) -> tuple[str, str]:
    """The headline and the meaning line of an event the watchdog reports on its own."""
    headline = notify.headline
    if type_ == "restarted":
        if (payload or {}).get("ok") is False:
            return (headline(notify.FAILED, "Agent restart failed", name),
                    "The watchdog tries again on its next pass.")
        return (headline(notify.DONE, "Agent restarted", name),
                "It had stopped responding; the watchdog restarted it.")
    if type_ == "gave_up":
        return headline(notify.WARNING, "Agent keeps stopping", name), _GAVE_UP_TEXT
    if type_ == "launcher_fallback":
        return (headline(notify.WARNING, "Agent starts without Mooring", name),
                "Mooring.app is gone from the Mac, so the agent now starts directly.")
    return (headline(notify.WARNING, f"Watchdog: {type_.replace('_', ' ')}", name),
            notify.plain_line(detail))


def _record_event(conn, machine_id, actor, type_, title, text, *, command_id=None, payload=None,
                  silent=False, thread=None, details=None):
    """Append one ledger row AND one owner notification; return the event id. `thread` is the
    command's `(thread_key, thread_step)`. `details` (`"command"` or `"event"`) adds the button
    the bot answers with that row's raw output, read from core: `wo:<command id>` or
    `we:<event id>`."""
    event_id = conn.execute(
        "INSERT INTO watchdog_events (machine_id, actor, type, command_id, payload) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (machine_id, actor, type_, command_id, None if payload is None else Jsonb(payload)),
    ).fetchone()["id"]
    callbacks = []
    if details is not None:
        data = f"wo:{command_id}" if details == "command" else f"we:{event_id}"
        callbacks = [{"text": "Show output", "data": data}]
    thread_key, thread_step = thread or (None, None)
    db.insert_notification(
        conn, title, text, source=_SOURCE, kind=_SOURCE, silent=silent, callbacks=callbacks,
        thread_key=thread_key, thread_step=thread_step,
    )
    return event_id


def _has_output(detail) -> bool:
    return isinstance(detail, str) and bool(detail.strip())


def _command_changed(conn, row, actor, type_):
    name = _machine_name(conn, row["machine_id"])
    title, text = command_texts(name, row, type_)
    _record_event(
        conn,
        row["machine_id"],
        actor,
        type_,
        title,
        text,
        command_id=row["id"],
        payload={"command": row["command"], "status": row["status"], "detail": row["detail"]},
        # the owner's own press is no news: only a failure or an expiry makes a sound
        silent=type_ in ("requested", "claimed", "done"),
        thread=(f"watchdog:command:{row['id']}", _THREAD_STEPS[type_]),
        details="command" if type_ == "failed" and _has_output(row["detail"]) else None,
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
        _command_changed(conn, row, CORE_ACTOR, "expired")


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
        if not isinstance(tag, str) or not TAG_RE.fullmatch(tag):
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
    _command_changed(conn, row, actor, "requested")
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
    _command_changed(conn, row, WATCHDOG_ACTOR, "claimed")
    return serialize_command(row)


def finish(
    conn, machine_id: int, command_id: int, status: str, detail: str | None,
    summary: str | None = None,
) -> dict | None:
    """Record how a claimed command ended; None if this machine has no such command.
    `summary` is the watchdog's one-line reason the failure notice says.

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
        "UPDATE watchdog_commands SET status = %s, finished_at = now(), detail = %s, "
        "summary = %s WHERE id = %s RETURNING *",
        (status, detail, summary, command_id),
    ).fetchone()
    _command_changed(conn, row, WATCHDOG_ACTOR, status)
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
    title, text = event_texts(_machine_name(conn, machine_id), type_, payload, detail)
    failed_restart = type_ == "restarted" and (payload or {}).get("ok") is False
    _record_event(
        conn,
        machine_id,
        WATCHDOG_ACTOR,
        type_,
        title,
        text,
        command_id=command_id,
        payload=payload,
        silent=type_ == "restarted" and not failed_restart,
        details="event" if failed_restart and _has_output((payload or {}).get("detail")) else None,
    )


# --- routes -----------------------------------------------------------------------------


def _live_machine(ctx):
    """The machine row a panel route addresses; 404 for an unknown or removed one."""
    row = ctx.conn.execute(
        "SELECT id, has_watchdog FROM machines WHERE id = %s AND state <> 'removed'",
        (http.path_id(ctx.params["id"]),),
    ).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    return row


def _status_route(ctx):
    machine = _live_machine(ctx)
    return 200, status(ctx.conn, machine["id"])


def _request_route(ctx):
    machine = _live_machine(ctx)
    http.refuse_nul(ctx.body)
    command = ctx.body.get("command")
    if command not in COMMANDS:
        raise http.HttpError(400, "command must be one of " + ", ".join(COMMANDS))
    if not machine["has_watchdog"]:
        raise http.HttpError(409, "this machine has no watchdog")
    tag = ctx.body.get("tag")
    if command == "update" and (not isinstance(tag, str) or not TAG_RE.fullmatch(tag)):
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
    http.refuse_nul(ctx.body)
    status_ = ctx.body.get("status")
    detail = ctx.body.get("detail")
    if status_ not in RESULT_STATUSES:
        raise http.HttpError(400, "status must be done or failed")
    if detail is not None and not isinstance(detail, str):
        raise http.HttpError(400, "detail must be a string")
    summary = ctx.body.get("summary")
    if summary is not None and not isinstance(summary, str):
        raise http.HttpError(400, "summary must be a string")
    try:
        row = finish(
            ctx.conn, ctx.principal.machine_id, http.path_id(ctx.params["id"]), status_,
            detail or None, (summary or "")[:SUMMARY_CHARS] or None,
        )
    except CommandStateError as exc:
        raise http.HttpError(409, str(exc)) from exc
    if row is None:
        raise http.HttpError(404, "not found")
    return 200, row


def _command_detail_route(ctx):
    row = ctx.conn.execute(
        "SELECT detail FROM watchdog_commands WHERE id = %s", (http.path_id(ctx.params["id"]),)
    ).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    return 200, {"detail": row["detail"]}


def _event_detail_route(ctx):
    row = ctx.conn.execute(
        "SELECT payload FROM watchdog_events WHERE id = %s", (http.path_id(ctx.params["id"]),)
    ).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    detail = (row["payload"] or {}).get("detail")
    return 200, {"detail": detail if isinstance(detail, str) else None}


def _heartbeat_route(ctx):
    """A beat missing a field still says the watchdog was alive this second; a field of the
    wrong type is a 400."""
    http.refuse_nul(ctx.body)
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
    # last_seen_at is written from core's clock, so its age is read against core's clock too.
    row = ctx.conn.execute(
        "SELECT last_seen_at FROM machines WHERE id = %s", (machine_id,)
    ).fetchone()
    seen = None if row is None else row["last_seen_at"]
    age = None if seen is None else (ctx.now - seen).total_seconds()
    return 200, {"agent_age_seconds": age}


def _event_route(ctx):
    http.refuse_nul(ctx.body)
    type_ = ctx.body.get("type")
    if not isinstance(type_, str) or not EVENT_TYPE_RE.fullmatch(type_):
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
        "GET", re.compile(r"/api/watchdog/commands/(?P<id>\d+)"), "read", _command_detail_route
    ),
    http.Route(
        "GET", re.compile(r"/api/watchdog/events/(?P<id>\d+)"), "read", _event_detail_route
    ),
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
