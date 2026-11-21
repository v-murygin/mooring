"""Sessions (spec 8): the rows and their routes, the one guarded end, the session effects of
machine commands, and reconciliation against heartbeat snapshots (spec 7).

Every function writes in the caller's transaction and never commits; a route commits once
through the dispatcher. Lock order everywhere: the `sessions` rows first (`FOR UPDATE`, in
ascending id, one statement), then any session event or notification, so an event batch and a
heartbeat on the same sessions can never deadlock.

`commands` and `machines` import this module at their top, so neither is read here at module
top.

The two-absences counter is this process's memory (spec 15): a restart starts every count
again, which can only delay a `vanished`, never cause one.
"""

import logging
import re
import threading
import uuid
from datetime import datetime

from psycopg.types.json import Jsonb

from . import answers, commands, http, machines, notify, states

log = logging.getLogger("wm-core")

EFFORTS = ("low", "medium", "high", "xhigh", "max")
PERMISSION_MODES = ("acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan")
ORIGINS = ("platform", "local", "external")
STATES = ("starting", "running", "needs_input", "idle", "ended")
LIST_LIMIT = 200
EVENTS_SHOWN = 100
OFFLINE_STATE = "unknown - machine offline"
EXPIRED_START = "The machine did not pick up the start (machine unreachable)."
LOST_START = "The machine did not answer the start and does not list the session."
FAILED_START = "The start failed."

_STARTS = ("start", "resume")
_LIVE = ("running", "needs_input", "idle")
_NOT_DONE = ("stop", "switch_account")
_ID_MAX = 2**31 - 1
# The list carries no report bodies (up to 64 KB each, attachments more); the detail route does.
_LIST_OMITS = ("report", "report_attachments")

# (session_id, generation) -> consecutive non-null snapshots that omitted it.
_absences: dict[tuple[int, int], int] = {}
_absences_lock = threading.Lock()


# --- body checks ------------------------------------------------------------------------------


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _required_text(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value:
        raise http.HttpError(400, f"{key} must be a non-empty string")
    return value


def _optional_text(body: dict, key: str) -> str | None:
    """A string or null; an empty string reads as not given."""
    value = body.get(key)
    if value is not None and not isinstance(value, str):
        raise http.HttpError(400, f"{key} must be a string")
    return value or None


def _choice(body: dict, key: str, allowed: tuple[str, ...], *, required: bool) -> str | None:
    value = body.get(key)
    if value is None and not required:
        return None
    if value not in allowed:
        raise http.HttpError(400, f"{key} must be one of {', '.join(allowed)}")
    return value


def _account(body: dict) -> int | None:
    value = body.get("switch_to")
    if value is None:
        return None
    if not _is_int(value) or value < 1:
        raise http.HttpError(400, "switch_to must be an integer >= 1")
    return value


def _resume_from(body: dict) -> str | None:
    value = body.get("resume_from")
    if value is None:
        return None
    try:
        return str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError):
        raise http.HttpError(400, "resume_from must be a UUID") from None


def _pid(value) -> int | None:
    """A process id Postgres can store, or None."""
    return value if _is_int(value) and 0 < value <= _ID_MAX else None


def _iso_time(body: dict, key: str) -> datetime:
    try:
        value = datetime.fromisoformat(body.get(key))
    except (TypeError, ValueError):
        raise http.HttpError(400, f"{key} must be an ISO time") from None
    if value.tzinfo is None:
        raise http.HttpError(400, f"{key} must carry a time zone")
    return value


# --- rows and views ---------------------------------------------------------------------------


_VIEW_SQL = (
    "SELECT s.*, m.name AS machine_name, "
    # a stop counts only once the agent took it, and only against the newest start/resume:
    # a stop that expired unclaimed or that the agent answered `failed` stopped nothing, while
    # one claimed and never answered (`failed` with no result) most likely ran
    "  EXISTS (SELECT 1 FROM machine_commands c "
    "           WHERE c.session_id = s.id AND c.type = 'stop' "
    "             AND (c.status IN ('claimed', 'done') "
    "                  OR (c.status = 'failed' AND c.result IS NULL)) "
    "             AND c.created_at > COALESCE((SELECT max(b.created_at) FROM machine_commands b "
    "                                           WHERE b.session_id = s.id "
    "                                             AND b.type IN ('start', 'resume')), "
    "                                         '-infinity')) AS stop_requested, "
    "  EXISTS (SELECT 1 FROM session_events e "
    "           WHERE e.session_id = s.id "
    "             AND NOT starts_with(e.type, 'wm.') AND NOT starts_with(e.type, 'core.') "
    "             AND e.payload->>'generation' = s.generation::text) AS saw_hook "
    "FROM sessions s JOIN machines m ON m.id = s.machine_id WHERE s.id = %s"
)


def _view(row: dict) -> states.SessionView:
    return states.SessionView(
        id=row["id"], machine_id=row["machine_id"], origin=row["origin"], state=row["state"],
        needs_input_kind=row["needs_input_kind"],
        markers=states.markers_from_rows(row["markers"]), generation=row["generation"],
        prompted=row["prompted"], title=row["title"], machine_name=row.get("machine_name") or "",
        last_error=row["last_error"], stop_requested=bool(row.get("stop_requested")),
        marker_seq=row["marker_seq"], saw_hook=bool(row.get("saw_hook")),
    )


def load_view(conn, session_id: int, *, lock: bool) -> tuple[dict, states.SessionView] | None:
    """The row (with `machine_name`) and the view C4 maps events on; `FOR UPDATE` when `lock`."""
    sql = _VIEW_SQL + (" FOR UPDATE OF s" if lock else "")
    row = conn.execute(sql, (session_id,)).fetchone()
    if row is None:
        return None
    return row, _view(row)


def _machine_name(conn, machine_id: int) -> str:
    row = conn.execute("SELECT name FROM machines WHERE id = %s", (machine_id,)).fetchone()
    return row["name"] if row else ""


def _record(conn, session_id: int, type_: str, payload: dict, now: datetime) -> None:
    """One `core.*` row in `session_events`: a change core made on its own."""
    conn.execute(
        "INSERT INTO session_events (event_id, session_id, type, at, payload) "
        "VALUES (%s, %s, %s, %s, %s)",
        (str(uuid.uuid4()), session_id, type_, now, Jsonb(payload)),
    )


def _locked_row(conn, session_id: int) -> dict:
    row = conn.execute("SELECT * FROM sessions WHERE id = %s FOR UPDATE", (session_id,)).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    return row


def _insert(conn, machine_id: int, origin: str, cwd: str, claude_session_id: str, *,
            created_by: str, now: datetime, title: str | None = None, model: str | None = None,
            effort: str | None = None, permission_mode: str | None = None,
            prompted: bool = False) -> int:
    """A `starting` platform or local row in platform tmux as `cs-<id>`."""
    session_id = conn.execute(
        "SELECT nextval(pg_get_serial_sequence('sessions', 'id')) AS id"
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO sessions (id, machine_id, origin, title, cwd, model, effort, "
        "permission_mode, claude_session_id, tmux_name, generation, state, prompted, created_by, "
        "last_activity_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 'starting', %s, %s, %s)",
        (session_id, machine_id, origin, title, cwd, model, effort, permission_mode,
         claude_session_id, f"cs-{session_id}", prompted, created_by, now),
    )
    return session_id


# --- the end ----------------------------------------------------------------------------------


def _forget(session_id: int) -> None:
    with _absences_lock:
        for key in [k for k in _absences if k[0] == session_id]:
            del _absences[key]


def end_session(conn, session_id: int, reason: str, *, exit_status: int | None, now: datetime,
                detail: str | None = None) -> bool:
    """The one way into `ended`. Guarded by `state <> 'ended'`, so two paths ending one session
    write one end and one message. `detail` is the `start_failed` text; a `crashed` end shows
    the exit status."""
    row = conn.execute(
        "UPDATE sessions SET state = 'ended', end_reason = %s, exit_status = %s, ended_at = %s, "
        "markers = '[]', needs_input_kind = NULL, last_activity_at = %s "
        "WHERE id = %s AND state <> 'ended' RETURNING *",
        (reason, exit_status, now, now, session_id),
    ).fetchone()
    if row is None:
        return False
    _forget(session_id)
    _record(conn, session_id, "core.ended",
            {"generation": row["generation"], "reason": reason, "exit_status": exit_status}, now)
    view = _view({**row, "machine_name": _machine_name(conn, row["machine_id"])})
    notice = notify.ended(view, reason, detail if detail is not None else exit_status)
    if notice is not None:
        notify.write(conn, notice, session_id=session_id)
    return True


def apply_effect(conn, session_id: int, effect: states.Effect, event_id: str | None,
                 now: datetime) -> None:
    """Write one event's effect on a row the caller holds locked, and its notices.

    `event_id` names the triggering event (None for a change core makes itself); the notices
    already carry the keys built from it, so it is not written again here.
    """
    if effect.state == "ended":
        end_session(conn, session_id, effect.end_reason, exit_status=effect.exit_status, now=now)
    else:
        conn.execute(
            "UPDATE sessions SET state = %(state)s, needs_input_kind = %(kind)s, "
            "markers = %(markers)s, marker_seq = %(seq)s, last_error = %(error)s, "
            "claude_session_id = COALESCE(%(csid)s, claude_session_id), "
            "start_result_at = CASE WHEN %(started)s THEN COALESCE(start_result_at, %(now)s) "
            "                       ELSE start_result_at END, "
            "last_activity_at = %(now)s WHERE id = %(id)s AND state <> 'ended'",
            {
                "state": effect.state, "kind": effect.needs_input_kind,
                "markers": Jsonb(states.markers_to_rows(effect.markers)),
                "seq": effect.marker_seq, "error": effect.last_error,
                "csid": effect.claude_session_id, "started": effect.start_result, "now": now,
                "id": session_id,
            },
        )
    for notice in effect.notices:
        notify.write(conn, notice, session_id=session_id)


# --- create, stop, resume, register -----------------------------------------------------------


def create(conn, body: dict, actor: str, now: datetime) -> dict:
    """A `starting` platform row and its `start` command, in the caller's transaction."""
    http.refuse_nul(body)
    machine_id = body.get("machine_id")
    if not _is_int(machine_id):
        raise http.HttpError(400, "machine_id must be an integer")
    cwd = _required_text(body, "cwd")
    model = _required_text(body, "model")
    effort = _choice(body, "effort", EFFORTS, required=True)
    mode = _choice(body, "permission_mode", PERMISSION_MODES, required=True)
    prompt = _optional_text(body, "prompt")
    title = _optional_text(body, "title")
    switch_to = _account(body)
    resume_from = _resume_from(body)
    active = 0 < machine_id <= _ID_MAX and conn.execute(
        "SELECT 1 FROM machines WHERE id = %s AND state = 'active'", (machine_id,)
    ).fetchone()
    if not active:
        raise http.HttpError(404, "not found")
    claude_session_id = resume_from or str(uuid.uuid4())
    session_id = _insert(
        conn, machine_id, "platform", cwd, claude_session_id, created_by=actor, now=now,
        title=title, model=model, effort=effort, permission_mode=mode, prompted=bool(prompt),
    )
    args = {
        "session_id": session_id, "generation": 0, "origin": "platform", "cwd": cwd,
        "model": model, "effort": effort, "permission_mode": mode, "prompt": prompt,
        "title": title, "claude_session_id": claude_session_id,
    }
    if switch_to is not None:
        args["switch_to"] = switch_to
    if resume_from is not None:
        args["resume_from"] = resume_from
    command_id = commands.insert(conn, machine_id, "start", args, session_id=session_id,
                                 requested_by=actor)
    return {"session_id": session_id, "command_id": command_id}


def stop(conn, session_id: int, actor: str, now: datetime) -> dict:
    row = _locked_row(conn, session_id)
    if row["origin"] == "external":
        raise http.HttpError(
            409, "A session started outside the platform cannot be stopped from here")
    if row["state"] == "ended":
        raise http.HttpError(409, "The session has already ended")
    command_id = commands.insert(conn, row["machine_id"], "stop", {"session_id": session_id},
                                 session_id=session_id, requested_by=actor)
    return {"command_id": command_id}


def _first_prompt(conn, session_id: int) -> str | None:
    row = conn.execute(
        "SELECT args->>'prompt' AS prompt FROM machine_commands "
        "WHERE session_id = %s AND type = 'start' ORDER BY created_at, id LIMIT 1",
        (session_id,),
    ).fetchone()
    return row["prompt"] if row else None


def resume(conn, session_id: int, body: dict, actor: str, now: datetime) -> dict:
    """A new generation of an ended session; an ended external row becomes a platform one
    ("Resume in platform").

    The report fields stay: they hold the newest report until a later generation stores its
    own. When the ended generation never reported a start and no message is given, the command
    carries the session's first prompt: the agent starts the conversation fresh with it when
    no transcript was ever written."""
    http.refuse_nul(body)
    model = _optional_text(body, "model")
    effort = _choice(body, "effort", EFFORTS, required=False)
    mode = _choice(body, "permission_mode", PERMISSION_MODES, required=False)
    message = _optional_text(body, "message")
    switch_to = _account(body)
    row = _locked_row(conn, session_id)
    if row["state"] != "ended":
        raise http.HttpError(409, "The session is still running")
    model, effort, mode = model or row["model"], effort or row["effort"], mode or row["permission_mode"]
    if not (model and effort and mode):
        # an external or `wm run` row has none of its own; the agent refuses a resume without
        raise http.HttpError(400, "model, effort and permission_mode are required for this session")
    prompt = (_first_prompt(conn, session_id)
              if message is None and row["start_result_at"] is None else None)
    row = conn.execute(
        "UPDATE sessions SET generation = generation + 1, state = 'starting', end_reason = NULL, "
        "exit_status = NULL, ended_at = NULL, start_result_at = NULL, last_error = NULL, "
        "needs_input_kind = NULL, markers = '[]', prompted = %s, model = %s, effort = %s, "
        "permission_mode = %s, origin = CASE WHEN origin = 'external' THEN 'platform' "
        "ELSE origin END, tmux_name = 'cs-' || id, claude_pid = NULL, claude_pid_start = NULL, "
        "last_activity_at = %s WHERE id = %s RETURNING *",
        # the agent starts claude with the message, else the first prompt: either is input
        (bool(message or prompt), model, effort, mode, now, session_id),
    ).fetchone()
    args = {
        "session_id": session_id, "generation": row["generation"], "cwd": row["cwd"],
        "model": model, "effort": effort, "permission_mode": mode,
        "claude_session_id": row["claude_session_id"],
    }
    if message is not None:
        args["message"] = message
    if prompt is not None:
        args["prompt"] = prompt
    if switch_to is not None:
        args["switch_to"] = switch_to
    command_id = commands.insert(conn, row["machine_id"], "resume", args, session_id=session_id,
                                 requested_by=actor)
    _record(conn, session_id, "core.resumed", {"generation": row["generation"]}, now)
    return {"session_id": session_id, "command_id": command_id}


def register(conn, machine_id: int, body: dict, now: datetime) -> dict:
    """A session this machine started itself: `wm run` (local, then started through a `start`
    command, so the agent stays the only owner of its pane map) or a hand-started `claude`
    (external, idempotent by `(machine_id, claude_pid, claude_pid_start)`)."""
    http.refuse_nul(body)
    origin = body.get("origin")
    if origin not in ("local", "external"):
        raise http.HttpError(400, "origin must be local or external")
    cwd = _required_text(body, "cwd")
    actor = f"machine:{machine_id}"
    if origin == "local":
        extra = body.get("extra_args", [])
        if not isinstance(extra, list) or not all(isinstance(a, str) for a in extra):
            raise http.HttpError(400, "extra_args must be a list of strings")
        claude_session_id = str(uuid.uuid4())
        session_id = _insert(conn, machine_id, "local", cwd, claude_session_id, created_by=actor,
                             now=now)
        args = {"session_id": session_id, "generation": 0, "origin": "local", "cwd": cwd,
                "claude_session_id": claude_session_id, "extra_args": extra}
        commands.insert(conn, machine_id, "start", args, session_id=session_id,
                        requested_by=actor)
        return {"session_id": session_id}
    pid = _pid(body.get("claude_pid"))
    if pid is None:
        raise http.HttpError(400, "claude_pid must be a process id")
    pid_start = _iso_time(body, "claude_pid_start")
    claude_session_id = _required_text(body, "claude_session_id")
    keys = {"mid": machine_id, "pid": pid, "start": pid_start}
    row = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, claude_session_id, claude_pid, "
        "claude_pid_start, generation, state, created_by, last_activity_at) "
        "VALUES (%(mid)s, 'external', %(cwd)s, %(csid)s, %(pid)s, %(start)s, 0, 'running', "
        "%(actor)s, %(now)s) "
        "ON CONFLICT (machine_id, claude_pid, claude_pid_start) WHERE origin = 'external' "
        "DO NOTHING RETURNING id",
        {**keys, "cwd": cwd, "csid": claude_session_id, "actor": actor, "now": now},
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT id FROM sessions WHERE machine_id = %(mid)s AND origin = 'external' "
            "AND claude_pid = %(pid)s AND claude_pid_start = %(start)s",
            keys,
        ).fetchone()
    return {"session_id": row["id"]}


def external_rows(conn, machine_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, claude_pid, claude_pid_start FROM sessions "
        "WHERE machine_id = %s AND origin = 'external' AND state <> 'ended' ORDER BY id",
        (machine_id,),
    ).fetchall()
    return [{"session_id": r["id"], "claude_pid": r["claude_pid"],
             "claude_pid_start": r["claude_pid_start"]} for r in rows]


# --- machine commands -------------------------------------------------------------------------


def _command_not_done(conn, command: dict) -> None:
    session_id = command.get("session_id")
    if session_id is not None:
        conn.execute("SELECT 1 FROM sessions WHERE id = %s FOR UPDATE", (session_id,))
    notice = notify.command_not_done(_machine_name(conn, command["machine_id"]), command)
    if notice is not None:
        notify.write(conn, notice, session_id=session_id)


def _current_start(conn, command: dict) -> dict | None:
    """The locked row a start or resume is for, while it still runs that command's generation."""
    if command["type"] not in _STARTS or command.get("session_id") is None:
        return None
    row = conn.execute(
        "SELECT * FROM sessions WHERE id = %s FOR UPDATE", (command["session_id"],)
    ).fetchone()
    if row is None or row["generation"] != (command.get("args") or {}).get("generation"):
        return None
    return row


def on_command_result(conn, command: dict, now: datetime) -> None:
    """C2's `record_result` hook, for a result applied to a claimed command."""
    if command["type"] in _NOT_DONE:
        if command["status"] == "failed":
            _command_not_done(conn, command)
        return
    row = _current_start(conn, command)
    if row is None or row["state"] == "ended":
        return
    if command["status"] == "done":
        data = (command.get("result") or {}).get("data") or {}
        conn.execute(
            "UPDATE sessions SET pane_pid = COALESCE(%s, pane_pid), "
            "start_result_at = COALESCE(start_result_at, %s), "
            "state = CASE WHEN state = 'starting' THEN 'running' ELSE state END, "
            "last_activity_at = %s WHERE id = %s",
            (_pid(data.get("pane_pid")), now, now, row["id"]),
        )
        if row["state"] == "starting":
            _record(conn, row["id"], "core.running",
                    {"generation": row["generation"], "via": "start_result"}, now)
    elif row["state"] == "starting":
        end_session(conn, row["id"], "start_failed", exit_status=None, now=now,
                    detail=command.get("detail") or FAILED_START)


def on_command_expired(conn, command: dict, now: datetime) -> None:
    """C2's hook for a command that expired unclaimed: it never ran."""
    if command["type"] in _NOT_DONE:
        _command_not_done(conn, command)
        return
    row = _current_start(conn, command)
    if row is not None and row["state"] == "starting":
        end_session(conn, row["id"], "start_failed", exit_status=None, now=now,
                    detail=EXPIRED_START)


def on_command_timeout(conn, command: dict, now: datetime) -> None:
    """C2's hook for a claimed command with no result in time. A start or resume then leaves
    `starting` only by its events or the snapshot; the timeout is recorded."""
    if command["type"] in _NOT_DONE:
        _command_not_done(conn, command)
        return
    if command["type"] in _STARTS and command.get("session_id") is not None:
        _record(conn, command["session_id"], "core.start_timeout",
                {"generation": (command.get("args") or {}).get("generation"),
                 "command_id": command["id"]}, now)


# --- reconciliation ---------------------------------------------------------------------------


def _snapshot_items(snapshot: list[dict]) -> dict[int, dict]:
    items = {}
    for entry in snapshot:
        if isinstance(entry, dict) and _is_int(entry.get("session_id")) \
                and _is_int(entry.get("generation")):
            items[entry["session_id"]] = entry
    return items


def _start_lost(conn, session_id: int) -> bool:
    """The newest start/resume was claimed and never answered (C2 marked it `failed` with no
    result)."""
    row = conn.execute(
        "SELECT status, result FROM machine_commands WHERE session_id = %s "
        "AND type IN ('start', 'resume') ORDER BY created_at DESC, id DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    return row is not None and row["status"] == "failed" and row["result"] is None


def _absent(key: tuple[int, int]) -> int:
    with _absences_lock:
        _absences[key] = _absences.get(key, 0) + 1
        return _absences[key]


def _listed(key: tuple[int, int]) -> None:
    with _absences_lock:
        _absences.pop(key, None)


def _rebooted(conn, machine_id: int, rows: list[dict], boot_time: datetime, now: datetime) -> set:
    ended = set()
    for row in rows:
        if row["origin"] == "external":
            before = row["claude_pid_start"] is not None and row["claude_pid_start"] < boot_time
        else:
            before = row["start_result_at"] is not None and row["start_result_at"] < boot_time
        if before and end_session(conn, row["id"], "rebooted", exit_status=None, now=now):
            ended.add(row["id"])
    if ended:
        notice = notify.restarted(_machine_name(conn, machine_id), len(ended), machine_id,
                                  boot_time)
        notify.write(conn, notice, session_id=None)
    return ended


def reconcile(conn, machine_id: int, snapshot: list[dict] | None, boot_time: datetime | None,
              now: datetime) -> None:
    """C1's heartbeat hook. The boot rule runs on every beat, a null snapshot included; only a
    non-null snapshot moves platform and local rows. Silence moves nothing."""
    rows = conn.execute(
        "SELECT * FROM sessions WHERE machine_id = %s AND state <> 'ended' ORDER BY id FOR UPDATE",
        (machine_id,),
    ).fetchall()
    ended = _rebooted(conn, machine_id, rows, boot_time, now) if boot_time is not None else set()
    if snapshot is None:
        return
    items = _snapshot_items(snapshot)
    for row in rows:
        if row["origin"] == "external" or row["id"] in ended:
            continue
        key = (row["id"], row["generation"])
        entry = items.get(row["id"])
        if entry is not None and entry["generation"] == row["generation"]:
            _listed(key)
            _apply_listed(conn, row, entry, now)
            continue
        if row["state"] in _LIVE:
            counts = row["start_result_at"] is not None and row["start_result_at"] < now
            reason, detail = "vanished", None
        else:
            counts = _start_lost(conn, row["id"])
            reason, detail = "start_failed", LOST_START
        if counts and _absent(key) >= 2:
            end_session(conn, row["id"], reason, exit_status=None, now=now, detail=detail)


def _apply_listed(conn, row: dict, entry: dict, now: datetime) -> None:
    """A dead pane ends the session whatever its state (it is never promoted first); a live one
    moves `starting` to `running`, and gives a live row whose start result was lost its
    `start_result_at`, so the absence and boot rules apply to it."""
    if entry.get("pane_dead") is True:
        exit_status = entry.get("exit_status") if _is_int(entry.get("exit_status")) else None
        _, view = load_view(conn, row["id"], lock=False)
        end_session(conn, row["id"], states.end_reason_for(exit_status, view.stop_requested),
                    exit_status=exit_status, now=now)
    elif row["state"] in _LIVE and row["start_result_at"] is None:
        conn.execute("UPDATE sessions SET start_result_at = %s WHERE id = %s", (now, row["id"]))
    elif row["state"] == "starting":
        conn.execute(
            "UPDATE sessions SET state = 'running', start_result_at = %s, "
            "pane_pid = COALESCE(%s, pane_pid), last_activity_at = %s WHERE id = %s",
            (now, _pid(entry.get("pane_pid")), now, row["id"]),
        )
        _record(conn, row["id"], "core.running",
                {"generation": row["generation"], "via": "snapshot"}, now)


# --- reads ------------------------------------------------------------------------------------


def serialize_session(row: dict, machine_row: dict, now: datetime) -> dict:
    """The public view of a row. Offline is read here, never stored: silence moves nothing."""
    out = {k: v for k, v in row.items() if k != "machine_name"}
    online = machines.is_online(machine_row["last_seen_at"], now)
    out["online"] = online
    out["machine_name"] = machine_row["name"]
    out["account"] = (machine_row["accounts"] or {}).get("active")
    out["display_state"] = (
        row["state"] if row["state"] == "ended" or online else OFFLINE_STATE
    )
    return out


def _machine_rows(conn, machine_ids) -> dict[int, dict]:
    rows = conn.execute(
        "SELECT id, name, last_seen_at, accounts FROM machines WHERE id = ANY(%s)",
        (sorted(set(machine_ids)),),
    ).fetchall()
    return {r["id"]: r for r in rows}


_VIEWS = {"active": "s.state <> 'ended'", "ended": "s.state = 'ended'", "all": "true"}


def _list_route(ctx):
    view = ctx.query.get("view", "active")
    if view not in _VIEWS:
        raise http.HttpError(400, "view must be active, ended or all")
    where, params = [_VIEWS[view]], []
    if "machine_id" in ctx.query:
        try:
            machine_id = int(ctx.query["machine_id"])
        except ValueError:
            raise http.HttpError(400, "machine_id must be an integer") from None
        if not 0 < machine_id <= _ID_MAX:
            return 200, {"sessions": []}
        where.append("s.machine_id = %s")
        params.append(machine_id)
    for key, allowed in (("state", STATES), ("origin", ORIGINS)):
        if key in ctx.query:
            if ctx.query[key] not in allowed:
                raise http.HttpError(400, f"{key} must be one of {', '.join(allowed)}")
            where.append(f"s.{key} = %s")
            params.append(ctx.query[key])
    rows = ctx.conn.execute(
        f"SELECT s.* FROM sessions s WHERE {' AND '.join(where)} "
        "ORDER BY s.last_activity_at DESC NULLS LAST, s.id DESC LIMIT %s",
        (*params, LIST_LIMIT),
    ).fetchall()
    found = _machine_rows(ctx.conn, [r["machine_id"] for r in rows])
    listed = [{k: v for k, v in r.items() if k not in _LIST_OMITS} for r in rows]
    return 200, {"sessions": [serialize_session(r, found[r["machine_id"]], ctx.now)
                              for r in listed]}


def _get_route(ctx):
    session_id = http.path_id(ctx.params["id"])
    row = ctx.conn.execute("SELECT * FROM sessions WHERE id = %s", (session_id,)).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    machine_row = _machine_rows(ctx.conn, [row["machine_id"]])[row["machine_id"]]
    recent = ctx.conn.execute(
        "SELECT id, event_id, type, at, payload FROM session_events WHERE session_id = %s "
        "ORDER BY at DESC, id DESC LIMIT %s",
        (session_id, EVENTS_SHOWN),
    ).fetchall()
    return 200, {
        "session": serialize_session(row, machine_row, ctx.now),
        "events": list(reversed(recent)),
        "answer": answers.offer(row),
    }


def _create_route(ctx):
    return 201, create(ctx.conn, ctx.body, ctx.principal.actor, ctx.now)


def _stop_route(ctx):
    return 201, stop(ctx.conn, http.path_id(ctx.params["id"]), ctx.principal.actor, ctx.now)


def _resume_route(ctx):
    return 201, resume(ctx.conn, http.path_id(ctx.params["id"]), ctx.body, ctx.principal.actor,
                       ctx.now)


def _register_route(ctx):
    return 201, register(ctx.conn, ctx.principal.machine_id, ctx.body, ctx.now)


def _external_route(ctx):
    return 200, {"sessions": external_rows(ctx.conn, ctx.principal.machine_id)}


ROUTES = [
    http.Route("POST", re.compile(r"/api/sessions"), "owner", _create_route),
    http.Route("GET", re.compile(r"/api/sessions"), "read", _list_route),
    http.Route("GET", re.compile(r"/api/sessions/(?P<id>\d+)"), "read", _get_route),
    http.Route("POST", re.compile(r"/api/sessions/(?P<id>\d+)/stop"), "owner", _stop_route),
    http.Route("POST", re.compile(r"/api/sessions/(?P<id>\d+)/resume"), "owner", _resume_route),
    http.Route("POST", re.compile(r"/api/machine/sessions"), "machine", _register_route),
    http.Route("GET", re.compile(r"/api/machine/external-sessions"), "machine", _external_route),
]
