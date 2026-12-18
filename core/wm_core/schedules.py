"""Scheduled tasks: the schedule rows and their routes, and the scheduler step that starts runs.

`tick` takes due and waiting schedules `FOR UPDATE SKIP LOCKED`, each in its own savepoint. Lock
order: the schedule, its runs, what `sessions.create` writes, the notices. A run is unique on
`(schedule_id, due_at)`, so a due never starts twice. A sleeping Mac gets a `waiting` run, never a
`start` the pending TTL would expire. `scheduler` imports this module at its top.
"""

import logging
import re
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from . import http, machines, notify, recurrence, scheduler, sessions, states

log = logging.getLogger("wm-core")

NAME_MAX = 80
PROMPT_MAX = 8192
TITLE_MAX = 120
CWD_MAX = 4096
CATCH_UP_DEFAULT = 720
CATCH_UP_MAX = 2880
OVERLAPS = ("skip", "wait", "parallel")
COALESCE_STEPS = 10_000
RUNS_SHOWN = 50
UPCOMING = 5
# The states of a previous run that block the next one under `skip` and `wait`. An idle session
# sits at the prompt with its turn done, so it is no overlap; one that needs input still is: the
# owner owes it an answer.
OVERLAP_STATES = ("starting", "running", "needs_input")
# With `catch_up_minutes = 0` only a tick this close to its due starts it.
ON_TIME = timedelta(seconds=60)
PASSED = "That time has passed"
NO_PROMPT = "This session has no first prompt - create the schedule in the panel"

_ID_MAX = 2**31 - 1
_REQUIRED = ("name", "machine_id", "cwd", "prompt", "agent", "model", "effort",
             "permission_mode", "recurrence")


# --- body checks ------------------------------------------------------------------------------


def _bad(detail: str):
    raise http.HttpError(400, detail)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _name(value) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= NAME_MAX:
        _bad(f"name must be 1 to {NAME_MAX} characters")
    return value.strip()


def _machine_id(value) -> int:
    if not _is_int(value):
        _bad("machine_id must be an integer")
    return value


def _text(key: str, maximum: int):
    def check(value) -> str:
        if not isinstance(value, str) or not value or len(value) > maximum:
            _bad(f"{key} must be a non-empty string of at most {maximum} characters")
        return value
    return check


def _prompt(value) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= PROMPT_MAX:
        _bad(f"prompt must be 1 to {PROMPT_MAX} characters")
    if value.startswith("-"):
        # the agent hands the prompt to claude as one argv item, where a dash reads as a flag
        _bad("prompt must not start with -")
    http.refuse_model_command(value)
    return value


def _title(value) -> str | None:
    if value is not None and (not isinstance(value, str) or len(value) > TITLE_MAX):
        _bad(f"title must be null or a string of at most {TITLE_MAX} characters")
    return value or None


def _choice(key: str, allowed: tuple[str, ...]):
    def check(value) -> str:
        if value not in allowed:
            _bad(f"{key} must be one of {', '.join(allowed)}")
        return value
    return check


def _agent(value) -> str:
    if not isinstance(value, str) or not states.AGENT_RX.fullmatch(value):
        _bad("agent must be an agent name (a-z, 0-9, -, from a letter)")
    return value


def _effort(value) -> str:
    if not isinstance(value, str) or not states.EFFORT_RX.fullmatch(value):
        _bad(sessions.EFFORT_SHAPE)
    return value


def _account(value) -> int | None:
    if value is not None and (not _is_int(value) or not 1 <= value <= _ID_MAX):
        _bad("account must be null or an integer >= 1")
    return value


def _flag(key: str):
    def check(value) -> bool:
        if not isinstance(value, bool):
            _bad(f"{key} must be true or false")
        return value
    return check


def _tz(value) -> str:
    recurrence.zone(value)
    return value


def _catch_up(value) -> int:
    if not _is_int(value) or not 0 <= value <= CATCH_UP_MAX:
        _bad(f"catch_up_minutes must be an integer from 0 to {CATCH_UP_MAX}")
    return value


def _checks() -> dict:
    """Each body field's check, in this order, so a body with two bad fields always names the
    same one. `recurrence` is checked against the zone afterwards (`_rule`)."""
    return {
        "name": _name, "machine_id": _machine_id, "cwd": _text("cwd", CWD_MAX),
        "prompt": _prompt, "title": _title, "model": _text("model", 200),
        "effort": _effort,
        "permission_mode": _choice("permission_mode", sessions.PERMISSION_MODES),
        "agent": _agent,
        "account": _account, "worktree": _flag("worktree"),
        "recurrence": lambda value: value, "tz": _tz, "overlap": _choice("overlap", OVERLAPS),
        "catch_up_minutes": _catch_up, "enabled": _flag("enabled"),
    }


def _defaults() -> dict:
    return {"title": None, "account": None, "worktree": False,
            "tz": scheduler.OWNER_TZ.key, "overlap": "skip",
            "catch_up_minutes": CATCH_UP_DEFAULT, "enabled": True}


def _fields(body: dict) -> dict:
    """The checked fields of a body; 400 for an unknown or bad one."""
    checks = _checks()
    unknown = sorted(set(body) - set(checks))
    if unknown:
        _bad(f"unknown field {unknown[0]!r}")
    return {key: check(body[key]) for key, check in checks.items() if key in body}


def _active_machine(conn, machine_id: int) -> None:
    found = 0 < machine_id <= _ID_MAX and conn.execute(
        "SELECT 1 FROM machines WHERE id = %s AND state = 'active'", (machine_id,)
    ).fetchone()
    if not found:
        raise http.HttpError(404, "not found")


def _from_session(conn, value, body: dict) -> dict:
    """The fields a schedule takes from a session: its machine, folder (a worktree session's
    repo, with `worktree: true`), model, effort, mode, first prompt and a name. A session whose
    folder is in another session's worktree (a fork of it) takes that worktree's repo the same
    way, removed or not: each run makes its own worktree and never works in that folder."""
    if not _is_int(value):
        _bad("from_session must be an integer")
    row = conn.execute(
        "SELECT machine_id, cwd, title, agent, model, effort, permission_mode, worktree "
        "FROM sessions WHERE id = %s", (value,),
    ).fetchone() if 0 < value <= _ID_MAX else None
    if row is None:
        raise http.HttpError(404, "not found")
    prompt = sessions.first_prompt(conn, value)
    if prompt is None and "prompt" not in body:
        _bad(NO_PROMPT)
    named = prompt if prompt is not None else body["prompt"]
    cwd, worktree = row["cwd"], False
    tree = row["worktree"] or sessions.in_worktree(conn, row) or {}
    path, repo = tree.get("path"), tree.get("repo")
    if isinstance(path, str) and isinstance(repo, str):
        # the same subfolder of the repo the session ran in, in a fresh worktree per run
        if cwd == path or cwd.startswith(path + "/"):
            cwd = repo + cwd[len(path):]
        else:
            cwd = repo
        worktree = True
    fields = {"machine_id": row["machine_id"], "cwd": cwd, "worktree": worktree,
              "agent": row["agent"], "model": row["model"], "effort": row["effort"],
              "permission_mode": row["permission_mode"], "prompt": prompt,
              "name": (row["title"] or " ".join(named.split())[:40])[:NAME_MAX]}
    return {k: v for k, v in fields.items() if v is not None}


def _rule(fields: dict) -> dict:
    return recurrence.validate(fields["recurrence"], fields["tz"])


def _first_due(rule: dict, tz: str, now: datetime, anchor: datetime) -> datetime:
    found = recurrence.next_after(rule, tz, now, anchor)
    if found is None:
        _bad(PASSED)
    return found


# --- rows and views ---------------------------------------------------------------------------


_VIEW_SQL = (
    "SELECT s.*, m.name AS machine_name, lr.status AS lr_status, lr.due_at AS lr_due_at, "
    "       lr.session_id AS lr_session_id, lr.reason AS lr_reason "
    "  FROM schedules s JOIN machines m ON m.id = s.machine_id "
    "  LEFT JOIN LATERAL (SELECT r.status, r.due_at, r.session_id, r.reason "
    "                       FROM schedule_runs r WHERE r.schedule_id = s.id "
    "                      ORDER BY r.due_at DESC, r.id DESC LIMIT 1) lr ON true "
    " WHERE s.deleted_at IS NULL"
)
_LAST_RUN = ("status", "due_at", "session_id", "reason")


def _view(row: dict) -> dict:
    """Every column but `deleted_at`, plus `machine_name`, `describe` and `last_run`."""
    out = {k: v for k, v in row.items() if k != "deleted_at" and not k.startswith("lr_")}
    out["describe"] = recurrence.describe(row["recurrence"], row["tz"])
    out["last_run"] = ({k: row[f"lr_{k}"] for k in _LAST_RUN}
                       if row.get("lr_status") is not None else None)
    return out


def _load_view(conn, schedule_id: int) -> dict:
    row = conn.execute(_VIEW_SQL + " AND s.id = %s", (schedule_id,)).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    return _view(row)


def _locked(conn, schedule_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM schedules WHERE id = %s AND deleted_at IS NULL FOR UPDATE", (schedule_id,)
    ).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    return row


def _machine(conn, machine_id: int) -> dict:
    return conn.execute(
        "SELECT id, name, state, last_seen_at, power FROM machines WHERE id = %s", (machine_id,)
    ).fetchone()


def _check_catalog(conn, fields: dict, *, new: bool = True) -> None:
    """The agent, model, effort and mode a saved schedule names, against what its machine
    reported (as a start checks them). A Mac that has not reported yet is not checked: the run
    refuses then. The account is checked when the run starts. An agent that is off on that Mac
    is refused only when `new`: the schedule is created, or its agent or machine changes, so an
    edit of its prompt or time still saves."""
    row = conn.execute("SELECT name, agents FROM machines WHERE id = %s",
                       (fields["machine_id"],)).fetchone()
    if row["agents"] is not None:
        machines.check_catalog(row["agents"], row["name"], fields["agent"], fields["model"],
                               fields["effort"], fields["permission_mode"], new=new)


def _insert_run(conn, schedule_id: int, due: datetime, status: str, reason: str | None,
                now: datetime, *, manual: bool = False) -> int | None:
    """The run of one due, or None when that due already has one."""
    row = conn.execute(
        "INSERT INTO schedule_runs (schedule_id, due_at, manual, status, reason, created_at, "
        "updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (schedule_id, due_at) DO NOTHING RETURNING id",
        (schedule_id, due, manual, status, reason, now, now),
    ).fetchone()
    return row["id"] if row else None


def _set_run(conn, run_id: int, status: str, reason: str | None, now: datetime, *,
             session_id: int | None = None) -> None:
    conn.execute(
        "UPDATE schedule_runs SET status = %s, reason = %s, "
        "session_id = COALESCE(%s, session_id), updated_at = %s WHERE id = %s",
        (status, reason, session_id, now, run_id),
    )


def _cancel_waiting(conn, schedule_id: int, reason: str, now: datetime) -> None:
    conn.execute(
        "UPDATE schedule_runs SET status = 'cancelled', reason = %s, updated_at = %s "
        "WHERE schedule_id = %s AND status = 'waiting'",
        (reason, now, schedule_id),
    )


def _waiting(conn, schedule_id: int) -> dict | None:
    return conn.execute(
        "SELECT * FROM schedule_runs WHERE schedule_id = %s AND status = 'waiting' FOR UPDATE",
        (schedule_id,),
    ).fetchone()


# --- notices ----------------------------------------------------------------------------------


def _local(at: datetime, tz: str) -> str:
    """`Mon Nov 23 09:00` on the schedule's wall clock."""
    local = at.astimezone(recurrence.zone(tz))
    return f"{local:%a %b} {local.day} {local:%H:%M}"


def _notice(schedule: dict, run_id: int, status: str, title: str, text: str, *,
            missed: bool, facts=()) -> notify.Notice:
    return notify.Notice(
        kind="schedule_missed" if missed else "schedule", title=title, text=text,
        dedupe_key=f"schedule:{schedule['id']}:run:{run_id}:{status}", silent=not missed,
        facts=tuple(facts), marker_id=None,
    )


def _notify_started(conn, schedule: dict, machine: dict, run_id: int, session_id: int) -> None:
    notice = _notice(schedule, run_id, "started",
                     notify.headline(notify.STARTED, "Started", schedule["name"]), "",
                     missed=False, facts=notify.context(machine["name"]))
    notify.write(conn, notice, session_id=session_id)


def _notify_skipped(conn, schedule: dict, run_id: int, live_id: int) -> None:
    notice = _notice(schedule, run_id, "skipped",
                     notify.headline(notify.SKIPPED, "Skipped", schedule["name"]),
                     "The previous run is still going.", missed=False)
    notify.write(conn, notice, session_id=live_id)


def _missed_text(schedule: dict, machine: dict, due: datetime, now: datetime, cause: str,
                 detail: str) -> str:
    at = notify.clock(due, recurrence.zone(schedule["tz"]), now)
    if cause == "offline":
        return f"{machine['name']} was offline at {at}."
    if cause == "core_down":
        return f"Mooring's server was down at {at}."
    if cause == "busy":
        return f"The previous run was still going at {at}."
    if cause == "removed":
        return "Its machine was removed."
    return notify.plain_line(detail) or "It could not be started."


def _notify_missed(conn, schedule: dict, machine: dict, run_id: int, status: str, due: datetime,
                   now: datetime, cause: str, detail: str = "") -> None:
    """`cause`: `offline`, `core_down`, `busy`, `removed`, or `failed` (`detail` = the refusal)."""
    notice = _notice(
        schedule, run_id, status, notify.headline(notify.FAILED, "Did not run", schedule["name"]),
        _missed_text(schedule, machine, due, now, cause, detail), missed=True,
    )
    notify.write(conn, notice, session_id=None)


# --- the scheduler step -----------------------------------------------------------------------


def _window(schedule: dict) -> timedelta:
    return max(timedelta(minutes=schedule["catch_up_minutes"]), ON_TIME)


def _live_session(conn, schedule_id: int) -> int | None:
    """The previous run still at work (OVERLAP_STATES), for both the due and the waiting run."""
    row = conn.execute(
        "SELECT id FROM sessions WHERE schedule_id = %s AND state = ANY(%s) ORDER BY id LIMIT 1",
        (schedule_id, list(OVERLAP_STATES)),
    ).fetchone()
    return row["id"] if row else None


def _obstacle(conn, schedule: dict, machine: dict, now: datetime) -> tuple[str | None, int | None]:
    """What keeps a run from starting now: `removed`, `offline` (also a Mac asleep, whose Power
    Nap beat reads online), or `overlap` (with the live session) under a `skip` or `wait` policy;
    `(None, None)` when nothing does."""
    if machine["state"] == "removed":
        return "removed", None
    online = machines.is_online(machine["last_seen_at"], now)
    if not online or machines.is_asleep(machine["power"], online):
        return "offline", None
    if schedule["overlap"] != "parallel":
        live = _live_session(conn, schedule["id"])
        if live is not None:
            return "overlap", live
    return None, None


def _start_body(schedule: dict, due: datetime) -> dict:
    body = {
        "machine_id": schedule["machine_id"], "cwd": schedule["cwd"],
        "agent": schedule["agent"], "model": schedule["model"],
        "effort": schedule["effort"], "permission_mode": schedule["permission_mode"],
        "prompt": schedule["prompt"],
        "title": schedule["title"] or f"{schedule['name']} - {_local(due, schedule['tz'])}",
    }
    if schedule["account"] is not None:
        body["account"] = schedule["account"]
    if schedule["worktree"]:
        body["worktree"] = True
    return body


def _create(conn, schedule: dict, due: datetime, now: datetime) -> dict:
    return sessions.create(conn, _start_body(schedule, due), f"schedule:{schedule['id']}", now,
                           schedule_id=schedule["id"])


def _start(conn, schedule: dict, machine: dict, run_id: int, due: datetime,
           now: datetime) -> None:
    """Start the run's session; a refusal (bad folder, version gate) fails the run and tells
    the owner. In its own savepoint, so a refusal leaves nothing of the create behind."""
    try:
        with conn.transaction():
            created = _create(conn, schedule, due, now)
    except http.HttpError as err:
        _set_run(conn, run_id, "failed", err.detail, now)
        _notify_missed(conn, schedule, machine, run_id, "failed", due, now, "failed", err.detail)
        return
    _set_run(conn, run_id, "started", None, now, session_id=created["session_id"])
    _notify_started(conn, schedule, machine, run_id, created["session_id"])


def _machine_removed(conn, schedule: dict, machine: dict, run_id: int | None, due: datetime,
                     now: datetime) -> None:
    """A run for a removed machine fails, and the schedule is paused: it could never run."""
    reason = "machine removed"
    if run_id is not None:
        _set_run(conn, run_id, "failed", reason, now)
    else:
        run_id = _insert_run(conn, schedule["id"], due, "failed", reason, now)
    conn.execute(
        "UPDATE schedules SET enabled = false, next_run_at = NULL, updated_at = %s WHERE id = %s",
        (now, schedule["id"]),
    )
    if run_id is not None:
        _notify_missed(conn, schedule, machine, run_id, "failed", due, now, "removed")


def _settle_waiting(conn, schedule: dict, machine: dict, run: dict, now: datetime) -> bool:
    """Start a waiting run whose reason cleared, or miss it past the catch-up window. True
    when the schedule was paused (its machine is gone)."""
    if now - run["due_at"] > _window(schedule):
        reason = (f"{machine['name']} stayed offline" if run["reason"] == "offline"
                  else "previous run still running")
        _set_run(conn, run["id"], "missed", reason, now)
        _notify_missed(conn, schedule, machine, run["id"], "missed", run["due_at"], now,
                       "offline" if run["reason"] == "offline" else "busy")
        return False
    obstacle, live = _obstacle(conn, schedule, machine, now)
    if obstacle == "removed":
        _machine_removed(conn, schedule, machine, run["id"], run["due_at"], now)
        return True
    if obstacle == "overlap" and schedule["overlap"] == "skip":
        reason = f"previous run cs-{live} still running"
        _set_run(conn, run["id"], "skipped", reason, now)
        _notify_skipped(conn, schedule, run["id"], live)
    elif obstacle is not None:
        if run["reason"] != obstacle:
            _set_run(conn, run["id"], "waiting", obstacle, now)
    else:
        _start(conn, schedule, machine, run["id"], run["due_at"], now)
    return False


def _coalesce(schedule: dict, now: datetime) -> tuple[list[datetime], datetime | None]:
    """Every due from `next_run_at` up to `now` (at most COALESCE_STEPS more), and the one
    after the last of them."""
    rule, tz, anchor = schedule["recurrence"], schedule["tz"], schedule["anchor_at"]
    dues = [schedule["next_run_at"]]
    following = recurrence.next_after(rule, tz, dues[-1], anchor)
    while following is not None and following <= now and len(dues) <= COALESCE_STEPS:
        dues.append(following)
        following = recurrence.next_after(rule, tz, following, anchor)
    return dues, following


def _settle_due(conn, schedule: dict, machine: dict, now: datetime) -> None:
    """Settle a schedule whose `next_run_at` has come."""
    dues, following = _coalesce(schedule, now)
    due = dues[-1]
    if len(dues) > 1:
        folded = len(dues) - 1
        noun = "run" if folded == 1 else "runs"
        _insert_run(conn, schedule["id"], dues[0], "missed",
                    f"{folded} {noun} missed while core was down", now)
    conn.execute(
        "UPDATE schedules SET next_run_at = %s, enabled = enabled AND %s, updated_at = %s "
        "WHERE id = %s",
        (following, following is not None, now, schedule["id"]),
    )
    if now - due > _window(schedule):
        reason = f"core was down at {_local(due, schedule['tz'])}"
        run_id = _insert_run(conn, schedule["id"], due, "missed", reason, now)
        if run_id is not None:
            _notify_missed(conn, schedule, machine, run_id, "missed", due, now, "core_down")
        return
    obstacle, live = _obstacle(conn, schedule, machine, now)
    if obstacle == "removed":
        _machine_removed(conn, schedule, machine, None, due, now)
        return
    if obstacle == "overlap" and schedule["overlap"] == "skip":
        reason = f"previous run cs-{live} still running"
        run_id = _insert_run(conn, schedule["id"], due, "skipped", reason, now)
        if run_id is not None:
            _notify_skipped(conn, schedule, run_id, live)
        return
    if obstacle is not None:
        # offline, or overlap under `wait`: one waiting run per schedule
        if _waiting(conn, schedule["id"]) is None:
            _insert_run(conn, schedule["id"], due, "waiting", obstacle, now)
        else:
            reason = (f"still waiting for {machine['name']}" if obstacle == "offline"
                      else f"still waiting for cs-{live} to finish its turn")
            _insert_run(conn, schedule["id"], due, "skipped", reason, now)
        return
    run_id = _insert_run(conn, schedule["id"], due, "started", None, now)
    if run_id is not None:
        _start(conn, schedule, machine, run_id, due, now)


def _tick_one(conn, schedule: dict, now: datetime) -> None:
    """The waiting run whatever `enabled` says (a `once` is done the moment its due waits, and
    pause and delete cancel a waiting run), then a due of an enabled schedule."""
    machine = _machine(conn, schedule["machine_id"])
    run = _waiting(conn, schedule["id"])
    if run is not None and _settle_waiting(conn, schedule, machine, run, now):
        return
    if (schedule["enabled"] and schedule["next_run_at"] is not None
            and schedule["next_run_at"] <= now):
        _settle_due(conn, schedule, machine, now)


def tick(conn, now: datetime) -> None:
    """One pass over the due and waiting schedules, each in its own savepoint; a failing
    one is logged by id and type and tried again next tick."""
    rows = conn.execute(
        "SELECT * FROM schedules s WHERE s.deleted_at IS NULL "
        "   AND ((s.enabled AND s.next_run_at <= %(now)s) OR EXISTS (SELECT 1 FROM schedule_runs r "
        "        WHERE r.schedule_id = s.id AND r.status = 'waiting')) "
        " ORDER BY s.id FOR UPDATE SKIP LOCKED",
        {"now": now},
    ).fetchall()
    for row in rows:
        try:
            with conn.transaction():
                _tick_one(conn, row, now)
        except Exception as err:  # noqa: BLE001 - one bad schedule must not block the rest
            log.error("schedule %s tick failed: %s", row["id"], type(err).__name__)


# --- owner actions ----------------------------------------------------------------------------


# The fields a Mac's report decides: a change to one is checked against it.
CATALOG_FIELDS = frozenset(("machine_id", "agent", "model", "effort", "permission_mode"))
_COLUMNS = ("name", "machine_id", "cwd", "prompt", "title", "agent", "model", "effort",
            "permission_mode", "account", "worktree", "recurrence", "tz", "overlap",
            "catch_up_minutes", "enabled")


def create(conn, body: dict, actor: str, now: datetime) -> dict:
    """A schedule from a body, or from a session (`from_session`) with the body's fields over
    it. Its first due is the first occurrence after now; a `once` already past is 400."""
    http.refuse_nul(body)
    given = dict(body)
    if "from_session" in given:
        source = given.pop("from_session")
        _fields(given)
        given = {**_from_session(conn, source, given), **given}
    fields = {**_defaults(), **_fields(given)}
    for key in _REQUIRED:
        if key not in fields:
            _bad(f"{key} is required")
    fields["recurrence"] = _rule(fields)
    _active_machine(conn, fields["machine_id"])
    _check_catalog(conn, fields)
    if fields["worktree"]:
        sessions.require_features(conn, fields["machine_id"])
    first = _first_due(fields["recurrence"], fields["tz"], now, now)
    values = {**fields, "recurrence": Jsonb(fields["recurrence"])}
    row = conn.execute(
        f"INSERT INTO schedules ({', '.join(_COLUMNS)}, anchor_at, next_run_at, created_by, "
        f"created_at, updated_at) VALUES ({', '.join(f'%({c})s' for c in _COLUMNS)}, "
        "%(now)s, %(next)s, %(actor)s, %(now)s, %(now)s) RETURNING id",
        {**values, "next": first if fields["enabled"] else None, "actor": actor, "now": now},
    ).fetchone()
    return {"schedule": _load_view(conn, row["id"])}


def update(conn, schedule_id: int, body: dict, now: datetime) -> dict:
    """Change any field. A new `recurrence` or `tz` re-anchors at now and recomputes the next
    due; enabling recomputes it from now (time missed while paused is not caught up); pausing
    clears it. A waiting run is cancelled only by a body `enabled: false` or a new `recurrence`
    or `tz`; any other edit leaves it waiting."""
    http.refuse_nul(body)
    row = _locked(conn, schedule_id)
    changes = _fields(body)
    fields = {**{k: row[k] for k in _COLUMNS}, **changes}
    timing = "recurrence" in changes or "tz" in changes
    if timing:
        fields["recurrence"] = _rule(fields)
        timing = fields["recurrence"] != row["recurrence"] or fields["tz"] != row["tz"]
    if "machine_id" in changes:
        _active_machine(conn, fields["machine_id"])
    if CATALOG_FIELDS & changes.keys():
        _check_catalog(conn, fields, new=bool({"agent", "machine_id"} & changes.keys()))
    if fields["worktree"] and ("worktree" in changes or "machine_id" in changes):
        sessions.require_features(conn, fields["machine_id"])
    anchor = now if timing else row["anchor_at"]
    following = row["next_run_at"]
    if not fields["enabled"]:
        following = None
        # only a pause asked for here: a done `once` is disabled while its due still waits, and
        # an edit of its name or prompt must not drop that run
        if changes.get("enabled") is False:
            _cancel_waiting(conn, schedule_id, "schedule paused", now)
    elif timing or not row["enabled"]:
        following = _first_due(fields["recurrence"], fields["tz"], now, anchor)
    if timing:
        _cancel_waiting(conn, schedule_id, "schedule changed", now)
    values = {**fields, "recurrence": Jsonb(fields["recurrence"])}
    conn.execute(
        f"UPDATE schedules SET {', '.join(f'{c} = %({c})s' for c in _COLUMNS)}, "
        "anchor_at = %(anchor)s, next_run_at = %(next)s, updated_at = %(now)s WHERE id = %(id)s",
        {**values, "anchor": anchor, "next": following, "now": now, "id": schedule_id},
    )
    return {"schedule": _load_view(conn, schedule_id)}


def delete(conn, schedule_id: int, now: datetime) -> None:
    """Soft: the row stays for its runs and sessions, paused and out of every list."""
    _locked(conn, schedule_id)
    conn.execute(
        "UPDATE schedules SET deleted_at = %s, enabled = false, next_run_at = NULL, "
        "updated_at = %s WHERE id = %s",
        (now, now, schedule_id),
    )
    _cancel_waiting(conn, schedule_id, "schedule deleted", now)


def run_now(conn, schedule_id: int, now: datetime) -> dict:
    """A manual run due now on an online machine; overlap is ignored and `next_run_at` stays. A
    refused start answers its error and records nothing."""
    schedule = _locked(conn, schedule_id)
    machine = _machine(conn, schedule["machine_id"])
    online = machines.is_online(machine["last_seen_at"], now)
    if machine["state"] == "active" and machines.is_asleep(machine["power"], online):
        raise http.HttpError(409, f"{machine['name']} is asleep - wake it first")
    if machine["state"] != "active" or not online:
        raise http.HttpError(409, f"{machine['name']} is offline")
    run_id = _insert_run(conn, schedule_id, now, "started", None, now, manual=True)
    if run_id is None:
        raise http.HttpError(409, "A run of this schedule is starting - try again")
    created = _create(conn, schedule, now, now)
    _set_run(conn, run_id, "started", None, now, session_id=created["session_id"])
    _notify_started(conn, schedule, machine, run_id, created["session_id"])
    return {"run_id": run_id, "session_id": created["session_id"]}


def preview(body: dict, now: datetime) -> dict:
    """The words and the next UPCOMING times of a rule, as the form types it."""
    http.refuse_nul(body)
    unknown = sorted(set(body) - {"recurrence", "tz"})
    if unknown:
        _bad(f"unknown field {unknown[0]!r}")
    tz = body.get("tz", scheduler.OWNER_TZ.key)
    rule = recurrence.validate(body.get("recurrence"), tz)
    times = recurrence.upcoming(rule, tz, now, now, UPCOMING)
    if not times:
        _bad(PASSED)
    return {"describe": recurrence.describe(rule, tz), "upcoming": times}


# --- reads ------------------------------------------------------------------------------------


def _runs(conn, schedule_id: int, now: datetime) -> list[dict]:
    rows = conn.execute(
        "SELECT r.*, s.state AS session_state, m.last_seen_at AS machine_seen, "
        "       m.power AS machine_power "
        "  FROM schedule_runs r LEFT JOIN sessions s ON s.id = r.session_id "
        "  LEFT JOIN machines m ON m.id = s.machine_id "
        " WHERE r.schedule_id = %s ORDER BY r.due_at DESC, r.id DESC LIMIT %s",
        (schedule_id, RUNS_SHOWN),
    ).fetchall()
    out = []
    for row in rows:
        state, seen, power = row.pop("session_state"), row.pop("machine_seen"), row.pop("machine_power")
        online = machines.is_online(seen, now)
        row["display_state"] = (None if state is None else sessions.display_state(
            state, online, machines.is_asleep(power, online)))
        out.append(row)
    return out


def _upcoming(view: dict) -> list[datetime]:
    first = view["next_run_at"]
    if not view["enabled"] or first is None:
        return []
    return [first, *recurrence.upcoming(view["recurrence"], view["tz"], first, view["anchor_at"],
                                        UPCOMING - 1)]


def _list_route(ctx):
    rows = ctx.conn.execute(_VIEW_SQL + " ORDER BY s.name, s.id").fetchall()
    return 200, {"schedules": [_view(r) for r in rows]}


def _get_route(ctx):
    schedule_id = http.path_id(ctx.params["id"])
    view = _load_view(ctx.conn, schedule_id)
    return 200, {"schedule": view, "runs": _runs(ctx.conn, schedule_id, ctx.now),
                 "upcoming": _upcoming(view)}


def _create_route(ctx):
    return 201, create(ctx.conn, ctx.body, ctx.principal.actor, ctx.now)


def _update_route(ctx):
    return 200, update(ctx.conn, http.path_id(ctx.params["id"]), ctx.body, ctx.now)


def _delete_route(ctx):
    delete(ctx.conn, http.path_id(ctx.params["id"]), ctx.now)
    return 204, {}


def _run_route(ctx):
    return 201, run_now(ctx.conn, http.path_id(ctx.params["id"]), ctx.now)


def _preview_route(ctx):
    return 200, preview(ctx.body, ctx.now)


ROUTES = [
    http.Route("GET", re.compile(r"/api/schedules"), "read", _list_route),
    http.Route("POST", re.compile(r"/api/schedules"), "owner", _create_route),
    http.Route("POST", re.compile(r"/api/schedules/preview"), "read", _preview_route),
    http.Route("GET", re.compile(r"/api/schedules/(?P<id>\d+)"), "read", _get_route),
    http.Route("PATCH", re.compile(r"/api/schedules/(?P<id>\d+)"), "owner", _update_route),
    http.Route("DELETE", re.compile(r"/api/schedules/(?P<id>\d+)"), "owner", _delete_route),
    http.Route("POST", re.compile(r"/api/schedules/(?P<id>\d+)/run"), "owner", _run_route),
]
