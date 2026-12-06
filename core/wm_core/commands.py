"""The machine command queue: insert, the long-poll claim, results, expiry, and the owner
routes that wait on one command (folders) or only queue it (switch account).

No re-offer, no attempts: a command is claimed once, answered once, or expires."""

import logging
import re
import time
import uuid
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from . import db, http, machines, redact, remote, sessions

COMMAND_TYPES = ("start", "stop", "resume", "switch_account", "list_dir", "worktree_remove")
PENDING_TTL_SECONDS = 60
CLAIMED_TIMEOUTS = {
    "start": 90, "resume": 90, "stop": 90, "switch_account": 90, "list_dir": 15,
    "worktree_remove": 60,
}
CLAIM_WAIT_MAX_SECONDS = 25
FOLDERS_WAIT_SECONDS = 15

_RESULT_POLL_SECONDS = 0.5

log = logging.getLogger("wm-core")

# The waiting code reads the clock and sleeps through these, so tests can replace them.
_monotonic = time.monotonic
_sleep = time.sleep

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


def _with_str_id(row: dict | None) -> dict | None:
    if row is not None:
        row["id"] = str(row["id"])
    return row


def insert(
    conn, machine_id: int, type_: str, args: dict, *, session_id: int | None, requested_by: str
) -> str:
    """Queue one command; return its id. The caller commits.

    `created_at` comes from core's clock, the one the TTL is compared against, and each row
    gets its own: commands inserted in one transaction are claimed in insert order."""
    if type_ not in COMMAND_TYPES:
        raise ValueError(f"unknown command type {type_!r}")
    command_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO machine_commands "
        "(id, machine_id, session_id, type, args, requested_by, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (command_id, machine_id, session_id, type_, Jsonb(args), requested_by, http.utcnow()),
    )
    return command_id


def claim_one(conn, machine_id: int, now: datetime) -> dict | None:
    """Claim this machine's oldest pending command still inside its TTL: a command queued while
    the machine slept must not run when it wakes, after the owner was told it was unreachable."""
    row = conn.execute(
        "UPDATE machine_commands SET status = 'claimed', claimed_at = %(now)s "
        " WHERE id = (SELECT id FROM machine_commands "
        "              WHERE machine_id = %(mid)s AND status = 'pending' "
        "                AND created_at >= %(now)s - %(ttl)s "
        "              ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED) "
        "RETURNING id, type, session_id, args",
        {"now": now, "mid": machine_id, "ttl": timedelta(seconds=PENDING_TTL_SECONDS)},
    ).fetchone()
    return _with_str_id(row)


def record_result(
    conn,
    machine_id: int,
    command_id: str,
    status: str,
    detail: str | None,
    data: dict | None,
    now: datetime,
) -> str:
    """Apply a result to a claimed command; any other row keeps it in `late_result` only.

    The command's session is locked before the command row, the order `expire_stale`,
    `events.ingest` and `sessions.reconcile` take: a result posted as its command times out
    waits for the tick instead of deadlocking with it. The agent's `detail` text passes through
    `redact` before it is stored."""
    detail = redact.text(detail)
    named = conn.execute(
        "SELECT session_id FROM machine_commands WHERE id = %s AND machine_id = %s",
        (command_id, machine_id),
    ).fetchone()
    if named is not None and named["session_id"] is not None:
        conn.execute("SELECT id FROM sessions WHERE id = %s FOR UPDATE", (named["session_id"],))
    row = conn.execute(
        "UPDATE machine_commands SET status = %s, result = %s, detail = %s, finished_at = %s "
        " WHERE id = %s AND machine_id = %s AND status = 'claimed' RETURNING *",
        (
            status, Jsonb({"status": status, "detail": detail, "data": data}), detail, now,
            command_id, machine_id,
        ),
    ).fetchone()
    if row is not None:
        sessions.on_command_result(conn, _with_str_id(row), now)
        return "applied"
    late = Jsonb({"status": status, "detail": detail, "data": data, "at": now.isoformat()})
    row = conn.execute(
        "UPDATE machine_commands SET late_result = %s WHERE id = %s AND machine_id = %s "
        "RETURNING id",
        (late, command_id, machine_id),
    ).fetchone()
    return "late" if row is not None else "unknown"


def _settle_each(conn, now, ids, params, update, hook_name) -> None:
    """Run `update` and its session hook once per id, each in its own savepoint: a hook that
    raises on one row leaves that row as it was and the rest settle."""
    for command_id in ids:
        try:
            with conn.transaction():
                row = conn.execute(update, {**params, "now": now, "id": command_id}).fetchone()
                if row is not None:
                    getattr(sessions, hook_name)(conn, _with_str_id(row), now)
        except Exception as err:  # noqa: BLE001 - one row must not hold back the others
            log.error("command expiry failed for %s: %s", command_id, type(err).__name__)


def expire_stale(conn, now: datetime) -> None:
    """Pending past its TTL -> expired; claimed past its type's timeout -> failed. Never
    commits; the first SELECT opens the caller's transaction, so each row's block is a
    savepoint inside it.

    Every session the expiring rows name is locked first, in ascending id and in one
    statement - the order `sessions.reconcile` and `events.ingest` take - because the hooks
    lock their session one row at a time and hold it to the end of the tick."""
    passes = [(
        ("SELECT id, session_id FROM machine_commands "
         " WHERE status = 'pending' AND created_at < %(cutoff)s ORDER BY created_at, id"),
        {
            "cutoff": now - timedelta(seconds=PENDING_TTL_SECONDS),
            "detail": f"not claimed within {PENDING_TTL_SECONDS} s",
        },
        ("UPDATE machine_commands SET status = 'expired', finished_at = %(now)s, "
         "       detail = %(detail)s "
         " WHERE id = %(id)s AND status = 'pending' RETURNING *"),
        "on_command_expired",
    )]
    for type_, seconds in CLAIMED_TIMEOUTS.items():
        passes.append((
            ("SELECT id, session_id FROM machine_commands "
             " WHERE status = 'claimed' AND type = %(type)s AND claimed_at < %(cutoff)s "
             "ORDER BY claimed_at, id"),
            {
                "type": type_, "cutoff": now - timedelta(seconds=seconds),
                "detail": f"no result within {seconds} s",
            },
            ("UPDATE machine_commands SET status = 'failed', finished_at = %(now)s, "
             "       detail = %(detail)s "
             " WHERE id = %(id)s AND status = 'claimed' RETURNING *"),
            "on_command_timeout",
        ))
    found = [(conn.execute(select, params).fetchall(), params, update, hook)
             for select, params, update, hook in passes]
    named = sorted({r["session_id"] for rows, *_ in found for r in rows
                    if r["session_id"] is not None})
    if named:
        conn.execute("SELECT id FROM sessions WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                     (named,))
    for rows, params, update, hook in found:
        _settle_each(conn, now, [r["id"] for r in rows], params, update, hook)


def wait_for_result(command_id: str, timeout: float) -> dict | None:
    """The command's row once it is finished, or None after `timeout` seconds. Polls on its own
    autocommit connection, so the waiting request holds no transaction."""
    deadline = _monotonic() + timeout
    with db.connect() as conn:
        conn.autocommit = True
        while True:
            row = conn.execute(
                "SELECT * FROM machine_commands "
                " WHERE id = %s AND status IN ('done', 'failed', 'expired')",
                (command_id,),
            ).fetchone()
            if row is not None:
                return _with_str_id(row)
            remaining = deadline - _monotonic()
            if remaining <= 0:
                return None
            _sleep(min(_RESULT_POLL_SECONDS, remaining))


def get_command(conn, command_id: str) -> dict | None:
    row = conn.execute(
        "SELECT id, type, session_id, machine_id, status, detail, created_at, finished_at "
        "  FROM machine_commands WHERE id = %s",
        (command_id,),
    ).fetchone()
    return _with_str_id(row)


def _active_machine(conn, machine_id: str) -> int:
    row = conn.execute(
        "SELECT id FROM machines WHERE id = %s AND state = 'active'", (http.path_id(machine_id),)
    ).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    return row["id"]


def _wait_param(query: dict[str, str]) -> int:
    try:
        wait = int(query.get("wait", "0"))
    except ValueError:
        return 0
    return max(0, min(wait, CLAIM_WAIT_MAX_SECONDS))


def _claim_route(ctx):
    machine_id = ctx.principal.machine_id
    deadline = _monotonic() + _wait_param(ctx.query)
    while True:
        # An agent restarted mid-poll closes its socket; a command claimed for that orphaned
        # request would never run.
        if ctx.client_gone():
            return 200, {"command": None}
        command = claim_one(ctx.conn, machine_id, http.utcnow())
        # Commit every pass: the connection must sit idle, never idle in a transaction.
        ctx.conn.commit()
        if command is not None:
            return 200, {"command": command}
        remaining = deadline - _monotonic()
        if remaining <= 0:
            return 200, {"command": None}
        _sleep(min(1, remaining))


def _result_route(ctx):
    http.refuse_nul(ctx.body)
    status = ctx.body.get("status")
    detail = ctx.body.get("detail")
    data = ctx.body.get("data")
    if status not in ("done", "failed"):
        raise http.HttpError(400, "status must be done or failed")
    if detail is not None and not isinstance(detail, str):
        raise http.HttpError(400, "detail must be a string or null")
    if data is not None and not isinstance(data, dict):
        raise http.HttpError(400, "data must be an object or null")
    outcome = record_result(
        ctx.conn, ctx.principal.machine_id, ctx.params["id"], status, detail, data, ctx.now
    )
    if outcome == "unknown":
        raise http.HttpError(404, "not found")
    return 200, {"outcome": outcome}


def _get_command_route(ctx):
    command = get_command(ctx.conn, ctx.params["id"])
    if command is None:
        raise http.HttpError(404, "not found")
    return 200, {"command": command}


def _folders_route(ctx):
    path = ctx.query.get("path")
    if not isinstance(path, str) or not path or "\x00" in path:
        raise http.HttpError(400, "path must be a non-empty string")
    machine_id = _active_machine(ctx.conn, ctx.params["id"])
    command_id = insert(
        ctx.conn, machine_id, "list_dir", {"path": path}, session_id=None,
        requested_by=ctx.principal.actor,
    )
    ctx.conn.commit()
    row = wait_for_result(command_id, FOLDERS_WAIT_SECONDS)
    if row is None:
        return 504, {"detail": "machine unreachable"}
    if row["status"] != "done":
        return 502, {"detail": row["detail"] or "listing failed"}
    data = row["result"]["data"] or {}
    return 200, {"entries": data.get("entries", [])}


def _switch_account_route(ctx):
    account = ctx.body.get("account")
    if not isinstance(account, int) or isinstance(account, bool) or account < 1:
        raise http.HttpError(400, "account must be an integer >= 1")
    machine_id = _active_machine(ctx.conn, ctx.params["id"])
    # a switch is cswap's: the account must be a Claude account the Mac reported
    held = ctx.conn.execute("SELECT name, accounts FROM machines WHERE id = %s",
                            (machine_id,)).fetchone()
    machines.check_account(held["accounts"], held["name"], "claude", account)
    command_id = insert(
        ctx.conn, machine_id, "switch_account", {"account": account}, session_id=None,
        requested_by=ctx.principal.actor,
    )
    remote.account_switch(ctx.conn, ctx.principal.actor, machine_id, account, command_id)
    return 201, {"command_id": command_id}


ROUTES = [
    http.Route("GET", re.compile(rf"/api/commands/(?P<id>{_UUID})"), "read", _get_command_route),
    http.Route("POST", re.compile(r"/api/machine/commands/claim"), "machine", _claim_route),
    http.Route(
        "POST", re.compile(rf"/api/machine/commands/(?P<id>{_UUID})/result"), "machine",
        _result_route,
    ),
    http.Route("GET", re.compile(r"/api/machines/(?P<id>\d+)/folders"), "owner", _folders_route),
    http.Route(
        "POST", re.compile(r"/api/machines/(?P<id>\d+)/switch-account"), "owner",
        _switch_account_route,
    ),
]
