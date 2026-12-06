"""Sessions: the rows and their routes, the one guarded end, the session effects of machine
commands, and reconciliation against heartbeat snapshots.

Nothing here commits. Lock order: the `sessions` rows first (`FOR UPDATE`, ascending id, one
statement), then any event or notification. `commands` and `machines` import this module at their
top. The two-absences counter lives in memory: a restart can only delay a `vanished`.
"""

import logging
import re
import threading
import uuid
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from . import answers, commands, http, machines, notify, prs, remote, states

log = logging.getLogger("wm-core")

PERMISSION_MODES = states.PERMISSION_MODES
ORIGINS = ("platform", "external")
STATES = ("starting", "running", "needs_input", "idle", "ended")
RUNS_IN = ("terminal", "desktop", "ide")
LIST_LIMIT = 200
EVENTS_SHOWN = 100
OFFLINE_STATE = "unknown - machine offline"
ASLEEP_STATE = "unknown - machine asleep"
EXPIRED_START = "The machine did not pick up the start (machine unreachable)."
LOST_START = "The machine did not answer the start and does not list the session."
FAILED_START = "The start failed."
# An ended session's worktree is offered to the agent for removal this long after the end;
# a removal that got no answer (machine asleep, no result) is offered again after the retry.
WORKTREE_CLEANUP_AFTER = timedelta(hours=24)
WORKTREE_CLEANUP_RETRY = timedelta(hours=1)
# A hook of a hand-started process that a Continue in panel stopped still finds that row this
# long after the resume's result; the agent stops the process before it answers.
CONTINUED_WINDOW = timedelta(minutes=5)

_STARTS = ("start", "resume")
_LIVE = ("running", "needs_input", "idle")
_NOT_DONE = ("stop", "switch_account", "worktree_remove")
ID_MAX = 2**31 - 1
# The list carries no report bodies (up to 64 KB each, attachments more); the detail route does.
_LIST_OMITS = ("report", "report_attachments")
_TEXT_MAX = 4096
_WORKTREE_KEYS = ("path", "branch", "repo")
UUID = states.UUID_RX
AGENT_SESSION_ID_RX = states.AGENT_SESSION_ID_RX

# (session_id, generation) -> consecutive non-null snapshots that omitted it.
_absences: dict[tuple[int, int], int] = {}
_absences_lock = threading.Lock()


# --- body checks ------------------------------------------------------------------------------


def is_int(value) -> bool:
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


EFFORT_SHAPE = "effort must be a short token (A-Z, a-z, 0-9, ., _, -; at most 32)"


def _effort(body: dict, *, required: bool) -> str | None:
    """The effort a body names: a token of the shape `states.EFFORT_RX`; whether the model takes
    it is `machines.check_catalog`'s call."""
    value = body.get("effort")
    if value is None and not required:
        return None
    if not isinstance(value, str) or not states.EFFORT_RX.fullmatch(value):
        raise http.HttpError(400, EFFORT_SHAPE)
    return value


def _agent(body: dict, *, required: bool) -> str | None:
    """The agent a body names: a name by the shape agents have, which the Mac's report then has
    to list (`machines.check_catalog`). Core holds no list of agents of its own."""
    value = body.get("agent")
    if value is None and not required:
        return None
    if not isinstance(value, str) or not states.AGENT_RX.fullmatch(value):
        raise http.HttpError(400, "agent must be an agent name (a-z, 0-9, -, from a letter)")
    return value


def _account(body: dict) -> int | None:
    if "switch_to" in body:
        raise http.HttpError(400, "switch_to is not a field; use account")
    value = body.get("account")
    if value is None:
        return None
    if not is_int(value) or not 1 <= value <= ID_MAX:
        raise http.HttpError(400, "account must be an integer >= 1")
    return value


def _resume_from(body: dict, agent: str) -> str | None:
    """The conversation a start continues: a UUID for Claude, an id of AGENT_SESSION_ID_RX for
    any other agent."""
    value = body.get("resume_from")
    if value is None:
        return None
    if agent != "claude":
        if not isinstance(value, str) or not AGENT_SESSION_ID_RX.fullmatch(value):
            raise http.HttpError(400, "resume_from must be a conversation id")
        return value
    try:
        return str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError):
        raise http.HttpError(400, "resume_from must be a UUID") from None


def _carry_from(body: dict, agent: str | None) -> dict | None:
    """The other agent's conversation a new session continues (`carry_from`): its agent,
    conversation id and account. The Mac reads it and hands it to the new agent as a file; core
    keeps nothing of it."""
    value = body.get("carry_from")
    if value is None:
        return None
    if not isinstance(value, dict) or not value.keys() <= {"agent", "conversation", "account"}:
        raise http.HttpError(400, "carry_from must be an object of agent, conversation, account")
    source = _agent(value, required=True)
    if source == agent:
        raise http.HttpError(400, "carry_from names the new session's own agent")
    conversation = value.get("conversation")
    if not isinstance(conversation, str) or not AGENT_SESSION_ID_RX.fullmatch(conversation):
        raise http.HttpError(400, "carry_from.conversation must be a conversation id")
    return {"agent": source, "conversation": conversation, "account": _account(value)}


def _fork_from(body: dict) -> int | None:
    value = body.get("fork_from")
    if value is not None and not is_int(value):
        raise http.HttpError(400, "fork_from must be an integer")
    return value


def _fork_at(body: dict) -> str | None:
    """The `uuid` of the transcript line of the prompt a fork is cut after: an identifier,
    never the prompt's text."""
    value = body.get("fork_at")
    if value is None:
        return None
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise http.HttpError(400, "fork_at must be a UUID")
    return value.lower()


def _worktree_flag(body: dict) -> bool:
    value = body.get("worktree")
    if value is None:
        return False
    if not isinstance(value, bool):
        raise http.HttpError(400, "worktree must be true or false")
    return value


def _pid(value) -> int | None:
    """A process id Postgres can store, or None."""
    return value if is_int(value) and 0 < value <= ID_MAX else None


def _iso_time(body: dict, key: str) -> datetime:
    try:
        value = datetime.fromisoformat(body.get(key))
    except (TypeError, ValueError):
        raise http.HttpError(400, f"{key} must be an ISO time") from None
    if value.tzinfo is None:
        raise http.HttpError(400, f"{key} must carry a time zone")
    return value


# --- rows and views ---------------------------------------------------------------------------


def stop_after_start(session: str, statuses: tuple[str, ...]) -> str:
    """SQL selecting a `stop` `c` of `session` (an SQL expression for its id) queued after its
    newest start/resume, with one of `statuses` or claimed and never answered (`failed` with no
    result), which most likely ran. A stop that expired unclaimed or that the agent answered
    `failed` stopped nothing."""
    listed = ", ".join(f"'{status}'" for status in statuses)
    return (
        "SELECT 1 FROM machine_commands c "
        f" WHERE c.session_id = {session} AND c.type = 'stop' "
        f"   AND (c.status IN ({listed}) OR (c.status = 'failed' AND c.result IS NULL)) "
        "   AND c.created_at > COALESCE((SELECT max(b.created_at) FROM machine_commands b "
        f"                                 WHERE b.session_id = {session} "
        "                                   AND b.type IN ('start', 'resume')), '-infinity')"
    )


# A stop counts only once the agent took it.
_STOP_COUNTS = stop_after_start("s.id", ("claimed", "done"))
# a stop still waiting for its Mac counts too
_STOPPING = stop_after_start("%(sid)s", ("pending", "claimed", "done"))

_VIEW_SQL = (
    "SELECT s.*, m.name AS machine_name, "
    f"  EXISTS ({_STOP_COUNTS}) AS stop_requested, "
    # the stop that counts was Continue on the Mac's
    f"  EXISTS ({_STOP_COUNTS} AND c.args ? 'handoff') AS handoff_requested, "
    "  EXISTS (SELECT 1 FROM session_events e "
    "           WHERE e.session_id = s.id "
    "             AND NOT starts_with(e.type, 'wm.') AND NOT starts_with(e.type, 'agent.') "
    "             AND NOT starts_with(e.type, 'core.') "
    "             AND e.payload->>'generation' = s.generation::text) AS saw_hook, "
    "  EXISTS (SELECT 1 FROM session_events e "
    "           WHERE e.session_id = s.id AND e.type = 'agent.identified' "
    "             AND e.payload->>'generation' = s.generation::text) AS saw_identified "
    "FROM sessions s JOIN machines m ON m.id = s.machine_id WHERE s.id = %s"
)


def _view(row: dict) -> states.SessionView:
    return states.SessionView(
        id=row["id"], machine_id=row["machine_id"], origin=row["origin"], state=row["state"],
        needs_input_kind=row["needs_input_kind"],
        markers=states.markers_from_rows(row["markers"]), generation=row["generation"],
        prompted=row["prompted"], title=row["title"] or row.get("agent_title"),
        machine_name=row.get("machine_name") or "",
        last_error=row["last_error"], stop_requested=bool(row.get("stop_requested")),
        handoff_requested=bool(row.get("handoff_requested")), marker_seq=row["marker_seq"],
        saw_hook=bool(row.get("saw_hook")), saw_identified=bool(row.get("saw_identified")),
        agent=row["agent"],
    )


def load_view(conn, session_id: int, *, lock: bool) -> tuple[dict, states.SessionView] | None:
    """The row (with `machine_name`) and the view events map on; `FOR UPDATE` when `lock`."""
    sql = _VIEW_SQL + (" FOR UPDATE OF s" if lock else "")
    row = conn.execute(sql, (session_id,)).fetchone()
    if row is None:
        return None
    return row, _view(row)


def machine_name(conn, machine_id: int) -> str:
    row = conn.execute("SELECT name FROM machines WHERE id = %s", (machine_id,)).fetchone()
    return row["name"] if row else ""


def _session_title(conn, session_id: int | None) -> str | None:
    if session_id is None:
        return None
    row = conn.execute("SELECT COALESCE(title, agent_title) AS title FROM sessions WHERE id = %s",
                       (session_id,)).fetchone()
    return row["title"] if row else None


def _switch_target(conn, command: dict) -> str | None:
    """The account a `switch_account` command names, as the owner calls it."""
    if command["type"] != "switch_account":
        return None
    row = conn.execute(
        "SELECT accounts FROM machines WHERE id = %s", (command["machine_id"],)
    ).fetchone()
    accounts = row["accounts"] if row else None
    return notify.account_name(accounts, command["args"]["account"])


def record(conn, session_id: int, type_: str, payload: dict, now: datetime) -> None:
    """One `core.*` row in `session_events`: a change core made on its own."""
    conn.execute(
        "INSERT INTO session_events (event_id, session_id, type, at, payload) "
        "VALUES (%s, %s, %s, %s, %s)",
        (str(uuid.uuid4()), session_id, type_, now, Jsonb(payload)),
    )


def locked_row(conn, session_id: int) -> dict:
    row = conn.execute("SELECT * FROM sessions WHERE id = %s FOR UPDATE", (session_id,)).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    return row


def _insert(conn, machine_id: int, origin: str, cwd: str, agent_session_id: str, *,
            agent: str, created_by: str, now: datetime, title: str | None = None,
            model: str | None = None,
            effort: str | None = None, permission_mode: str | None = None,
            prompted: bool = False, forked_from: int | None = None,
            schedule_id: int | None = None) -> int:
    """A `starting` platform row in platform tmux as `cs-<id>`."""
    session_id = conn.execute(
        "SELECT nextval(pg_get_serial_sequence('sessions', 'id')) AS id"
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO sessions (id, machine_id, origin, title, cwd, model, effort, "
        "permission_mode, agent, agent_session_id, tmux_name, generation, state, prompted, "
        "created_by, last_activity_at, forked_from, schedule_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 'starting', %s, %s, %s, %s, %s)",
        (session_id, machine_id, origin, title, cwd, model, effort, permission_mode, agent,
         agent_session_id, f"cs-{session_id}", prompted, created_by, now, forked_from,
         schedule_id),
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
    # a stop still pending has nothing left to stop; the agent never gets it
    conn.execute(
        "UPDATE machine_commands SET status = 'expired', finished_at = %s, "
        "detail = 'the session ended' "
        "WHERE session_id = %s AND type = 'stop' AND status = 'pending'",
        (now, session_id),
    )
    record(conn, session_id, "core.ended",
           {"generation": row["generation"], "reason": reason, "exit_status": exit_status}, now)
    view = _view({**row, "machine_name": machine_name(conn, row["machine_id"])})
    notice = notify.ended(view, reason, detail if detail is not None else exit_status)
    if notice is not None:
        notify.write(conn, notice, session_id=session_id)
    from . import live  # imported here: live imports scheduler, which imports this module

    live.closed(conn, view, now)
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
        identity = effect.identity or {}
        conn.execute(
            "UPDATE sessions SET state = %(state)s, needs_input_kind = %(kind)s, "
            "markers = %(markers)s, marker_seq = %(seq)s, last_error = %(error)s, "
            "agent_session_id = COALESCE(%(agent_sid)s, agent_session_id), "
            "agent = COALESCE(%(agent)s, agent), model = COALESCE(%(model)s, model), "
            "effort = COALESCE(%(effort)s, effort), "
            "permission_mode = COALESCE(%(mode)s, permission_mode), "
            "capabilities = COALESCE(%(capabilities)s, capabilities), "
            "agent_title = COALESCE(%(agent_title)s, agent_title), "
            "start_result_at = CASE WHEN %(started)s THEN COALESCE(start_result_at, %(now)s) "
            "                       ELSE start_result_at END, "
            "last_activity_at = CASE WHEN %(activity)s THEN %(now)s ELSE last_activity_at END "
            "WHERE id = %(id)s AND state <> 'ended'",
            {
                "state": effect.state, "kind": effect.needs_input_kind,
                "markers": Jsonb(states.markers_to_rows(effect.markers)),
                "seq": effect.marker_seq, "error": effect.last_error,
                "agent_sid": effect.agent_session_id, "started": effect.start_result, "now": now,
                "activity": effect.activity, "id": session_id,
                "agent": identity.get("agent"), "model": identity.get("model"),
                "effort": identity.get("effort"), "mode": identity.get("permission_mode"),
                "capabilities": (Jsonb(identity["capabilities"])
                                 if "capabilities" in identity else None),
                "agent_title": identity.get("agent_title"),
            },
        )
    if effect.usage:
        # a reading for the account the session runs on, of the session's own agent: its pinned
        # one, else that agent's active one on the Mac
        row = conn.execute("SELECT machine_id, agent, account FROM sessions WHERE id = %s",
                           (session_id,)).fetchone()
        if row is not None:
            machines.apply_usage(conn, row["machine_id"], row["agent"], row["account"],
                                 list(effect.usage))
    for notice in effect.notices:
        notify.write(conn, notice, session_id=session_id)


# --- create, stop, resume, register -----------------------------------------------------------


def require_features(conn, machine_id: int, minimum: str | None = None) -> None:
    """409 for a machine whose agent predates `minimum`, by default the version with fork,
    worktree and worktree_remove."""
    minimum = minimum or machines.AGENT_FEATURES_VERSION
    row = conn.execute(
        "SELECT name, agent_version FROM machines WHERE id = %s", (machine_id,)
    ).fetchone()
    if not machines.supports_features(row["agent_version"], minimum):
        raise http.HttpError(
            409, f"{row['name']} runs agent {row['agent_version'] or 'unknown'}; "
                 f"update it to {minimum} first")


def _fork_source(conn, source_id: int, machine_id: int) -> dict:
    """The row a fork copies its folder and conversation from; 409 when that folder was in a
    worktree that is removed, which the fork could not start in."""
    row = conn.execute(
        "SELECT id, machine_id, cwd, COALESCE(title, agent_title) AS title, agent, agent_session_id "
        "FROM sessions WHERE id = %s",
        (source_id,),
    ).fetchone() if 0 < source_id <= ID_MAX else None
    if row is None:
        raise http.HttpError(404, "not found")
    if row["machine_id"] != machine_id:
        raise http.HttpError(400, "fork_from is a session of another machine")
    if not row["agent_session_id"]:
        raise http.HttpError(409, "This session has no conversation to fork")
    _refuse_removed_worktree(conn, machine_id, row["cwd"])
    return row


def create(conn, body: dict, actor: str, now: datetime, *,
           schedule_id: int | None = None) -> dict:
    """A `starting` platform row and its `start` command, in the caller's transaction.

    A fork (`fork_from`, a session id) takes its folder and conversation from the source row;
    `carry_from` (another agent's conversation, see `_carry_from`) starts the new agent on a copy
    of it, read on the Mac; it goes with neither `resume_from` nor `fork_from`.
    a `cwd` in the body is ignored. A fork and a worktree need an agent of 0.4.0 or later.
    `fork_at` (the `uuid` of a prompt's transcript line, only with `fork_from`) cuts the copy
    after that prompt's turn; it needs an agent of FORK_AT_VERSION, so an older agent never
    starts a whole copy instead.
    `schedule_id` links a run of a schedule (schedules.tick) to the row."""
    http.refuse_nul(body)
    machine_id = body.get("machine_id")
    if not is_int(machine_id):
        raise http.HttpError(400, "machine_id must be an integer")
    fork_from = _fork_from(body)
    fork_at = _fork_at(body)
    if fork_at is not None and fork_from is None:
        raise http.HttpError(400, "fork_at needs fork_from")
    worktree = _worktree_flag(body)
    cwd = _required_text(body, "cwd") if fork_from is None else None
    model = _required_text(body, "model")
    effort = _effort(body, required=True)
    mode = _choice(body, "permission_mode", PERMISSION_MODES, required=True)
    # a fork takes its agent from its source, so it may leave the agent out
    agent = _agent(body, required=fork_from is None)
    prompt = _optional_text(body, "prompt")
    http.refuse_model_command(prompt)
    title = _optional_text(body, "title")
    account = _account(body)
    if fork_from is not None and body.get("resume_from") is not None:
        raise http.HttpError(400, "fork_from cannot be combined with resume_from")
    resume_from = _resume_from(body, agent) if fork_from is None else None
    if body.get("carry_from") is not None and (fork_from is not None or resume_from is not None):
        raise http.HttpError(400, "carry_from cannot be combined with resume_from or fork_from")
    carry_from = _carry_from(body, agent)
    active = conn.execute(
        "SELECT name, agents, accounts FROM machines WHERE id = %s AND state = 'active'",
        (machine_id,),
    ).fetchone() if 0 < machine_id <= ID_MAX else None
    if active is None:
        raise http.HttpError(404, "not found")
    source = _fork_source(conn, fork_from, machine_id) if fork_from is not None else None
    if source is not None:
        # a fork continues its source's conversation, which only that agent can read
        if agent is not None and agent != source["agent"]:
            raise http.HttpError(400, "A fork keeps its agent")
        agent = source["agent"]
        cwd = source["cwd"]
        if title is None:
            title = f"{source['title'] or 'cs-' + str(source['id'])} (fork)"
    entry = machines.check_catalog(active["agents"], active["name"], agent, model, effort, mode)
    machines.check_account(active["accounts"], active["name"], agent, account)
    if fork_at is not None and not machines.can(entry, "fork_at"):
        raise http.HttpError(400, f"fork_at_unsupported: {agent} on {active['name']} cannot "
                                  f"fork from a chosen message")
    # the newest version a start needs is the one the refusal names
    if fork_at is not None:
        require_features(conn, machine_id, machines.FORK_AT_VERSION)
    elif source is not None or worktree:
        require_features(conn, machine_id)
    # an agent that picks its own session id is sent none: the row gets it from `agent.identified`
    chosen = machines.can(entry, "chosen_session_id")
    agent_session_id = (resume_from or str(uuid.uuid4())) if chosen else resume_from
    session_id = _insert(
        conn, machine_id, "platform", cwd, agent_session_id, agent=agent, created_by=actor,
        now=now, title=title, model=model, effort=effort, permission_mode=mode,
        prompted=bool(prompt), forked_from=fork_from, schedule_id=schedule_id,
    )
    args = {
        "session_id": session_id, "generation": 0, "origin": "platform", "cwd": cwd,
        "agent": agent, "model": model, "effort": effort, "permission_mode": mode,
        "prompt": prompt, "title": title,
    }
    if chosen:
        args["agent_session_id"] = agent_session_id
    if account is not None:
        args["account"] = account
    if resume_from is not None:
        args["resume_from"] = resume_from
    if source is not None:
        args["fork_from"] = source["agent_session_id"]
    if carry_from is not None:
        args["carry_from"] = carry_from
    if fork_at is not None:
        args["fork_at"] = fork_at
    if worktree:
        args["worktree"] = True
    command_id = commands.insert(conn, machine_id, "start", args, session_id=session_id,
                                 requested_by=actor)
    return {"session_id": session_id, "command_id": command_id}


def stop(conn, session_id: int, actor: str, now: datetime) -> dict:
    row = locked_row(conn, session_id)
    if row["origin"] == "external":
        raise http.HttpError(
            409, "A session started outside the platform cannot be stopped from here")
    if row["state"] == "ended":
        raise http.HttpError(409, "The session has already ended")
    command_id = commands.insert(conn, row["machine_id"], "stop", {"session_id": session_id},
                                 session_id=session_id, requested_by=actor)
    return {"command_id": command_id}


def first_prompt(conn, session_id: int) -> str | None:
    row = conn.execute(
        "SELECT args->>'prompt' AS prompt FROM machine_commands "
        "WHERE session_id = %s AND type = 'start' ORDER BY created_at, id LIMIT 1",
        (session_id,),
    ).fetchone()
    return row["prompt"] if row else None


def _offered_model(agents: list | None, agent: str, stored: str | None) -> str | None:
    """The session's own model, or the Mac's default for the agent when its report no longer
    offers the stored one (Claude can report a model id outside its table)."""
    entry = next((a for a in agents or [] if a["agent"] == agent), None)
    if entry is None or stored is None or not entry.get("default_model"):
        return stored
    if any(m["value"] == stored for m in entry["models"]):
        return stored
    return entry["default_model"]


def resume(conn, session_id: int, body: dict, actor: str, now: datetime) -> dict:
    """A new generation of an ended session; an external row becomes a platform one
    ("Continue in panel").

    A live external row is resumed only while it is idle with no dialog open: the command then
    carries `stop_external`, the hand-started process's pid and start time, read before the
    UPDATE clears them, and the agent stops that process first. The report fields stay: they
    hold the newest report until a later generation stores its own. When the ended generation
    never reported a start and no message is given, the command carries the session's first
    prompt: the agent starts the conversation fresh with it when no transcript was ever
    written."""
    http.refuse_nul(body)
    model = _optional_text(body, "model")
    effort = _effort(body, required=False)
    mode = _choice(body, "permission_mode", PERMISSION_MODES, required=False)
    agent = _agent(body, required=False)
    message = _optional_text(body, "message")
    http.refuse_model_command(message)
    account = _account(body)
    row = locked_row(conn, session_id)
    held = conn.execute("SELECT name, agents, accounts FROM machines WHERE id = %s",
                        (row["machine_id"],)).fetchone()
    stop_external = None
    if row["state"] != "ended":
        if row["origin"] != "external":
            raise http.HttpError(409, "The session is still running")
        # an open dialog turns the row `needs_input`, so the markers are checked first
        if row["state"] in ("idle", "needs_input") and row["markers"]:
            raise http.HttpError(409, f"A dialog is open in the terminal on {held['name']}")
        if row["state"] != "idle":
            raise http.HttpError(
                409, f"It is in a turn on {held['name']} - continue once it ends")
        stop_external = {"agent_pid": row["agent_pid"],
                         "agent_pid_start": row["agent_pid_start"].isoformat()}
    if agent is not None and agent != row["agent"]:
        raise http.HttpError(400, "A session keeps its agent")
    if row["worktree"] and "removed_at" in row["worktree"]:
        raise http.HttpError(409, "Its worktree was removed - Duplicate it instead")
    _refuse_removed_worktree(conn, row["machine_id"], row["cwd"])
    if _removal_open(conn, session_id):
        raise http.HttpError(409, "Its worktree is being removed - try again in a minute")
    if model is None:
        model = _offered_model(held["agents"], row["agent"], row["model"])
    effort, mode = effort or row["effort"], mode or row["permission_mode"]
    if not (model and effort and mode):
        # an external row has none of its own; the agent refuses a resume without
        raise http.HttpError(400, "model, effort and permission_mode are required for this session")
    machines.check_catalog(held["agents"], held["name"], row["agent"], model, effort, mode,
                           new=False)
    # no `account` keeps the session's pin; an explicit null unpins; a number pins to it, and
    # must be an account of the session's agent on this Mac
    if "account" not in body:
        account = row["account"]
    else:
        machines.check_account(held["accounts"], held["name"], row["agent"], account)
    prompt = (first_prompt(conn, session_id)
              if message is None and row["start_result_at"] is None else None)
    row = conn.execute(
        "UPDATE sessions SET generation = generation + 1, state = 'starting', end_reason = NULL, "
        "exit_status = NULL, ended_at = NULL, start_result_at = NULL, last_error = NULL, "
        "needs_input_kind = NULL, markers = '[]', prompted = %s, model = %s, effort = %s, "
        "permission_mode = %s, account = %s, "
        "origin = CASE WHEN origin = 'external' THEN 'platform' "
        "ELSE origin END, tmux_name = 'cs-' || id, agent_pid = NULL, agent_pid_start = NULL, "
        # back in the lists; a worktree kept by the automatic cleanup is checked again later
        "archived_at = NULL, worktree = worktree - 'kept_at' - 'has_changes', "
        "last_activity_at = %s WHERE id = %s RETURNING *",
        # the agent starts claude with the message, else the first prompt: either is input
        (bool(message or prompt), model, effort, mode, account, now, session_id),
    ).fetchone()
    args = {
        "session_id": session_id, "generation": row["generation"], "cwd": row["cwd"],
        "agent": row["agent"], "model": model, "effort": effort, "permission_mode": mode,
    }
    # the conversation to go on with; a row whose agent never named one starts a new one
    if row["agent_session_id"] is not None:
        args["agent_session_id"] = row["agent_session_id"]
    if message is not None:
        args["message"] = message
    if prompt is not None:
        args["prompt"] = prompt
    if account is not None:
        args["account"] = account
    if stop_external is not None:
        args["stop_external"] = stop_external
    command_id = commands.insert(conn, row["machine_id"], "resume", args, session_id=session_id,
                                 requested_by=actor)
    record(conn, session_id, "core.resumed", {"generation": row["generation"]}, now)
    return {"session_id": session_id, "command_id": command_id}


# --- archive and worktree removal -------------------------------------------------------------


def _with_machine(conn, row: dict, now: datetime) -> dict:
    return serialize_session(row, _machine_rows(conn, [row["machine_id"]])[row["machine_id"]], now)


def archive(conn, session_id: int, now: datetime) -> dict:
    """Hide an ended session from the lists; archiving it again keeps the first time."""
    row = locked_row(conn, session_id)
    if row["state"] != "ended":
        raise http.HttpError(409, "A running session cannot be archived")
    if row["archived_at"] is None:
        row = conn.execute(
            "UPDATE sessions SET archived_at = %s WHERE id = %s RETURNING *", (now, session_id)
        ).fetchone()
        record(conn, session_id, "core.archived", {}, now)
    return {"session": _with_machine(conn, row, now)}


def rename(conn, session_id: int, body: dict, now: datetime) -> dict:
    """Set the owner's own name for the session, or clear it with null or a blank, so the
    agent's name (`agent_title`) shows again. The name is a label: one line, cut to
    `states.TITLE_MAX`."""
    if "title" not in body:
        raise http.HttpError(400, "title is required")
    value = body["title"]
    if value is not None and not isinstance(value, str):
        raise http.HttpError(400, "title must be a string or null")
    title = states.clean_title(value)
    locked_row(conn, session_id)
    row = conn.execute(
        "UPDATE sessions SET title = %s WHERE id = %s RETURNING *", (title, session_id)
    ).fetchone()
    record(conn, session_id, "core.renamed", {"cleared": title is None}, now)
    return {"session": _with_machine(conn, row, now)}


def unarchive(conn, session_id: int, now: datetime) -> dict:
    row = locked_row(conn, session_id)
    if row["archived_at"] is not None:
        row = conn.execute(
            "UPDATE sessions SET archived_at = NULL WHERE id = %s RETURNING *", (session_id,)
        ).fetchone()
        record(conn, session_id, "core.unarchived", {}, now)
    return {"session": _with_machine(conn, row, now)}


def archive_ended(conn, body: dict, now: datetime) -> dict:
    """Archive every ended, not yet archived session (of one machine when `machine_id` is
    given); one `core.archived` event per row."""
    machine_id = body.get("machine_id")
    if machine_id is not None and not is_int(machine_id):
        raise http.HttpError(400, "machine_id must be an integer")
    where, params = "state = 'ended' AND archived_at IS NULL", []
    if machine_id is not None:
        if not 0 < machine_id <= ID_MAX:
            return {"archived": 0}
        where += " AND machine_id = %s"
        params.append(machine_id)
    ids = [r["id"] for r in conn.execute(
        f"SELECT id FROM sessions WHERE {where} ORDER BY id FOR UPDATE", params
    ).fetchall()]
    if ids:
        conn.execute("UPDATE sessions SET archived_at = %s WHERE id = ANY(%s)", (now, ids))
    for session_id in ids:
        record(conn, session_id, "core.archived", {}, now)
    return {"archived": len(ids)}


def _removal_open(conn, session_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM machine_commands WHERE session_id = %s AND type = 'worktree_remove' "
        "AND status IN ('pending', 'claimed')",
        (session_id,),
    ).fetchone() is not None


def worktree_holding(conn, machine_id: int, cwd: str | None) -> dict | None:
    """`{id, worktree}` of the session whose worktree holds `cwd`, as its folder or a folder
    inside it, removed or not. A fork of a worktree session keeps the source's folder and has
    no worktree of its own, so it can outlive the tree."""
    if not cwd:
        return None
    return conn.execute(
        "SELECT id, worktree FROM sessions WHERE machine_id = %(mid)s "
        "AND (%(cwd)s = worktree->>'path' OR starts_with(%(cwd)s, (worktree->>'path') || '/')) "
        "ORDER BY id LIMIT 1",
        {"mid": machine_id, "cwd": cwd},
    ).fetchone()


def in_worktree(conn, row: dict) -> dict | None:
    """`{path, repo}` of another session's worktree (removed or not) that holds the folder of
    `row`, a session with no worktree of its own: what a schedule made from it repeats in."""
    if row["worktree"]:
        return None
    holder = worktree_holding(conn, row["machine_id"], row["cwd"])
    if holder is None:
        return None
    return {"path": holder["worktree"]["path"], "repo": holder["worktree"]["repo"]}


def _refuse_removed_worktree(conn, machine_id: int, cwd: str | None) -> None:
    """409 when `cwd` is in a worktree that is removed, naming the worktree's own session (a
    Duplicate of that one makes a new worktree of the same repository, while a Duplicate of a
    fork would reuse the missing folder), or whose removal is queued or running."""
    owner = worktree_holding(conn, machine_id, cwd)
    if owner is None:
        return
    if "removed_at" in owner["worktree"]:
        raise http.HttpError(409, f"Its worktree was removed - Duplicate cs-{owner['id']} instead")
    if _removal_open(conn, owner["id"]):
        raise http.HttpError(409, "Its worktree is being removed - try again in a minute")


def _worktree_in_use(conn, row: dict, path: str) -> bool:
    """A live session other than `row` works in the worktree at `path` (a fork of a worktree
    session keeps the source's folder)."""
    return conn.execute(
        "SELECT 1 FROM sessions WHERE machine_id = %(mid)s AND id <> %(sid)s "
        "AND state <> 'ended' AND (cwd = %(path)s OR starts_with(cwd, %(path)s || '/'))",
        {"mid": row["machine_id"], "sid": row["id"], "path": path},
    ).fetchone() is not None


def _removal_args(session_id: int, worktree: dict, *, auto: bool) -> dict:
    args = {"session_id": session_id, "path": worktree["path"], "repo": worktree["repo"]}
    if auto:
        # the agent removes it only when clean and its branch has nothing beyond its base
        args.update(auto=True, branch=worktree["branch"])
        if "base" in worktree:
            args["base"] = worktree["base"]
    return args


def request_worktree_remove(conn, session_id: int, actor: str, now: datetime) -> dict:
    """Queue the owner's removal of an ended session's worktree; the branch stays."""
    row = locked_row(conn, session_id)
    worktree = row["worktree"]
    if row["state"] != "ended":
        raise http.HttpError(409, "The session is still running")
    if not worktree:
        raise http.HttpError(409, "This session has no worktree")
    if "removed_at" in worktree:
        raise http.HttpError(409, "Its worktree was already removed")
    if _removal_open(conn, session_id):
        raise http.HttpError(409, "Its worktree removal is already queued")
    if _worktree_in_use(conn, row, worktree["path"]):
        raise http.HttpError(409, "Another session works in this worktree")
    require_features(conn, row["machine_id"])
    command_id = commands.insert(
        conn, row["machine_id"], "worktree_remove",
        _removal_args(session_id, worktree, auto=False), session_id=session_id,
        requested_by=actor,
    )
    return {"command_id": command_id}


def queue_worktree_cleanup(conn, now: datetime) -> int:
    """Offer the agent the worktree of each session ended WORKTREE_CLEANUP_AFTER ago that is
    neither removed nor kept, on an online machine whose agent knows the command; a refusal
    marks it kept. One offer per WORKTREE_CLEANUP_RETRY, and a worktree another session works in
    waits. Returns the count."""
    rows = conn.execute(
        "SELECT s.id, s.machine_id, s.worktree, m.agent_version FROM sessions s "
        "  JOIN machines m ON m.id = s.machine_id "
        " WHERE s.state = 'ended' AND s.ended_at <= %(ended)s AND s.worktree IS NOT NULL "
        "   AND NOT s.worktree ? 'removed_at' AND NOT s.worktree ? 'kept_at' "
        "   AND m.state = 'active' AND m.last_seen_at >= %(seen)s "
        "   AND NOT EXISTS (SELECT 1 FROM machine_commands c "
        "                    WHERE c.session_id = s.id AND c.type = 'worktree_remove' "
        "                      AND (c.status IN ('pending', 'claimed') "
        "                           OR c.created_at > %(retry)s)) "
        "   AND NOT EXISTS (SELECT 1 FROM sessions o "
        "                    WHERE o.machine_id = s.machine_id AND o.id <> s.id "
        "                      AND (o.cwd = s.worktree->>'path' "
        "                           OR starts_with(o.cwd, (s.worktree->>'path') || '/')) "
        "                      AND (o.state <> 'ended' OR o.ended_at > %(ended)s)) "
        " ORDER BY s.id FOR UPDATE OF s SKIP LOCKED",
        {
            "ended": now - WORKTREE_CLEANUP_AFTER,
            "seen": now - timedelta(seconds=machines.ONLINE_SECONDS),
            "retry": now - WORKTREE_CLEANUP_RETRY,
        },
    ).fetchall()
    queued = 0
    for row in rows:
        if not machines.supports_features(row["agent_version"]):
            continue
        commands.insert(
            conn, row["machine_id"], "worktree_remove",
            _removal_args(row["id"], row["worktree"], auto=True), session_id=row["id"],
            requested_by="scheduler",
        )
        queued += 1
    return queued


def _registered(conn, keys: dict) -> dict | None:
    """The answer for the external row of `(machine, pid, pid start)`, if there is one:
    `attached` when this generation began by attaching (so a repeated registration of the same
    process gets the same answer)."""
    row = conn.execute(
        "SELECT s.id, s.generation, EXISTS (SELECT 1 FROM session_events e "
        "  WHERE e.session_id = s.id AND e.type = 'core.attached' "
        "    AND e.payload->>'generation' = s.generation::text) AS attached "
        "FROM sessions s WHERE s.machine_id = %(mid)s AND s.origin = 'external' "
        "AND s.agent_pid = %(pid)s AND s.agent_pid_start = %(start)s",
        keys,
    ).fetchone()
    if row is None:
        return None
    return {"session_id": row["id"], "generation": row["generation"],
            "attached": row["attached"]}


def _continued(conn, keys: dict, now: datetime) -> dict | None:
    """The row a hand-started process left for Continue in panel (its resume's `stop_external`
    names the process), with the generation that process ran under: a hook of it that comes
    while it is being stopped (an agent restarted in that window has forgotten it) stays on that
    row, as an older generation's event, and never makes a new row. Only a resume pending,
    claimed or done within `CONTINUED_WINDOW` counts: a failed or expired one put the row back
    as the process's external row, and the scan stays short."""
    row = conn.execute(
        "SELECT session_id, (args->>'generation')::int - 1 AS generation FROM machine_commands "
        "WHERE machine_id = %(mid)s AND type = 'resume' AND session_id IS NOT NULL "
        "AND (status IN ('pending', 'claimed') "
        "     OR (status = 'done' AND finished_at > %(since)s)) "
        "AND args->'stop_external'->>'agent_pid' = %(pid)s::text "
        "AND (args->'stop_external'->>'agent_pid_start')::timestamptz = %(start)s "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        {**keys, "since": now - CONTINUED_WINDOW},
    ).fetchone()
    if row is None:
        return None
    return {"session_id": row["session_id"], "generation": row["generation"],
            "attached": False}


def register(conn, machine_id: int, body: dict, now: datetime) -> dict:
    """A session this machine did not start: a hand-started agent. In order: the external row
    of the same `(machine_id, agent_pid, agent_pid_start)` (idempotent); else the row whose
    Continue in panel stops that process, at the process's old generation; else the newest row of
    this machine whose conversation (`agent_session_id`) was handed over to it (`handed_off`),
    which gets the next generation as an external row; else a new row."""
    http.refuse_nul(body)
    if body.get("origin") != "external":
        raise http.HttpError(400, "origin must be external")
    cwd = _required_text(body, "cwd")
    actor = f"machine:{machine_id}"
    pid = _pid(body.get("agent_pid"))
    if pid is None:
        raise http.HttpError(400, "agent_pid must be a process id")
    pid_start = _iso_time(body, "agent_pid_start")
    agent_session_id = _required_text(body, "agent_session_id")
    keys = {"mid": machine_id, "pid": pid, "start": pid_start}
    found = _registered(conn, keys) or _continued(conn, keys, now)
    if found is not None:
        return found
    attached = conn.execute(
        "UPDATE sessions SET generation = generation + 1, origin = 'external', "
        "state = 'running', agent_pid = %(pid)s, agent_pid_start = %(start)s, cwd = %(cwd)s, "
        "end_reason = NULL, exit_status = NULL, ended_at = NULL, start_result_at = NULL, "
        "last_error = NULL, needs_input_kind = NULL, markers = '[]', prompted = false, "
        "tmux_name = NULL, pane_pid = NULL, archived_at = NULL, last_activity_at = %(now)s "
        "WHERE id = (SELECT id FROM sessions WHERE machine_id = %(mid)s "
        "            AND agent_session_id = %(agent_sid)s AND state = 'ended' "
        "            AND end_reason = 'handed_off' "
        "            ORDER BY ended_at DESC NULLS LAST, id DESC LIMIT 1 FOR UPDATE) "
        "AND state = 'ended' RETURNING id, generation",
        {**keys, "cwd": cwd, "agent_sid": agent_session_id, "now": now},
    ).fetchone()
    if attached is not None:
        record(conn, attached["id"], "core.attached", {"generation": attached["generation"]},
               now)
        return {"session_id": attached["id"], "generation": attached["generation"],
                "attached": True}
    row = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, agent_session_id, agent_pid, "
        "agent_pid_start, generation, state, created_by, last_activity_at) "
        "VALUES (%(mid)s, 'external', %(cwd)s, %(agent_sid)s, %(pid)s, %(start)s, 0, 'running', "
        "%(actor)s, %(now)s) "
        "ON CONFLICT (machine_id, agent_pid, agent_pid_start) WHERE origin = 'external' "
        "DO NOTHING RETURNING id",
        {**keys, "cwd": cwd, "agent_sid": agent_session_id, "actor": actor, "now": now},
    ).fetchone()
    if row is None:
        # a registration of the same process that committed in between
        return _registered(conn, keys)
    return {"session_id": row["id"], "generation": 0, "attached": False}


def external_rows(conn, machine_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, generation, agent_pid, agent_pid_start FROM sessions "
        "WHERE machine_id = %s AND origin = 'external' AND state <> 'ended' ORDER BY id",
        (machine_id,),
    ).fetchall()
    return [{"session_id": r["id"], "generation": r["generation"], "agent_pid": r["agent_pid"],
             "agent_pid_start": r["agent_pid_start"]} for r in rows]


# --- machine commands -------------------------------------------------------------------------


def _automatic(command: dict) -> bool:
    return command["type"] == "worktree_remove" and (command.get("args") or {}).get("auto") is True


def _command_not_done(conn, command: dict) -> None:
    if _automatic(command):
        # the cleanup tells no one; a kept worktree shows as kept on the row instead
        return
    session_id = command.get("session_id")
    if session_id is not None:
        conn.execute("SELECT 1 FROM sessions WHERE id = %s FOR UPDATE", (session_id,))
    notice = notify.command_not_done(
        machine_name(conn, command["machine_id"]), command, _session_title(conn, session_id),
        _switch_target(conn, command),
    )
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


def _worktree_result(conn, command: dict, now: datetime) -> None:
    """A removal that ran marks the worktree removed; an automatic one the agent refused marks
    it kept, with `has_changes` when that was the reason, so the cleanup leaves it alone."""
    data = (command.get("result") or {}).get("data") or {}
    if command["status"] == "done":
        mark = {"removed_at": now.isoformat()}
    elif _automatic(command):
        mark = {"kept_at": now.isoformat()}
        if data.get("has_changes") is True:
            mark["has_changes"] = True
    else:
        return
    conn.execute(
        "UPDATE sessions SET worktree = worktree || %s WHERE id = %s AND worktree IS NOT NULL",
        (Jsonb(mark), command["session_id"]),
    )


def _text(value) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= _TEXT_MAX else None


def _result_worktree(value) -> dict | None:
    """`{path, branch, repo}` (and `base` when the agent sends one) of strings, else None."""
    if not isinstance(value, dict):
        return None
    out = {k: _text(value.get(k)) for k in _WORKTREE_KEYS}
    if None in out.values():
        return None
    if _text(value.get("base")) is not None:
        out["base"] = value["base"]
    return out


def on_command_result(conn, command: dict, now: datetime) -> None:
    """The `record_result` hook, for a result applied to a claimed command."""
    if command["type"] == "worktree_remove" and command.get("session_id") is not None:
        _worktree_result(conn, command, now)
    if command["type"] in _NOT_DONE:
        if command["status"] == "failed":
            _command_not_done(conn, command)
        return
    row = _current_start(conn, command)
    if row is None or row["state"] == "ended":
        return
    if command["status"] == "done":
        data = (command.get("result") or {}).get("data") or {}
        # a worktree start reports the folder claude runs in and the worktree it made
        fresh = command["type"] == "start"
        worktree = _result_worktree(data.get("worktree")) if fresh else None
        # the row mirrors the account the agent ran on: null is plain `claude -p`, the Mac's active
        account = data.get("account")
        conn.execute(
            "UPDATE sessions SET pane_pid = COALESCE(%s, pane_pid), "
            "start_result_at = COALESCE(start_result_at, %s), "
            "state = CASE WHEN state = 'starting' THEN 'running' ELSE state END, "
            "cwd = COALESCE(%s, cwd), worktree = COALESCE(%s, worktree), "
            "account = %s, last_activity_at = %s WHERE id = %s",
            (_pid(data.get("pane_pid")), now, _text(data.get("cwd")) if fresh else None,
             Jsonb(worktree) if worktree is not None else None,
             account if is_int(account) and 1 <= account <= ID_MAX else None, now,
             row["id"]),
        )
        if row["state"] == "starting":
            record(conn, row["id"], "core.running",
                   {"generation": row["generation"], "via": "start_result"}, now)
    else:
        data = (command.get("result") or {}).get("data") or {}
        if _stops_external(command) and data.get("external_stopped") is not True:
            _continue_not_taken(conn, row, command, now)
            return
        # The agent reports a failed start only after it killed the pane, so a heartbeat's pane
        # list or an event that made the row live first does not save it. A result applies once,
        # to the command's own generation: a late or duplicate one never gets here.
        end_session(conn, row["id"], "start_failed", exit_status=None, now=now,
                    detail=command.get("detail") or FAILED_START)


def _stops_external(command: dict) -> bool:
    return command["type"] == "resume" and "stop_external" in (command.get("args") or {})


def _continue_not_taken(conn, row: dict, command: dict, now: datetime) -> None:
    """A Continue in panel whose resume left the hand-started process running (answered
    `failed` without `external_stopped`, expired unclaimed, or unanswered with its pane absent
    from two heartbeats): the row is that process's live external row again, at its current generation,
    `idle` as core found it, so a retry is taken. Nothing ended, so no end is written; the
    owner gets the not-done notice."""
    held = command["args"]["stop_external"]
    conn.execute(
        "UPDATE sessions SET origin = 'external', state = 'idle', agent_pid = %s, "
        "agent_pid_start = %s::timestamptz, tmux_name = NULL, pane_pid = NULL, "
        "start_result_at = NULL, needs_input_kind = NULL, markers = '[]', prompted = false, "
        "last_activity_at = %s WHERE id = %s",
        (held["agent_pid"], held["agent_pid_start"], now, row["id"]),
    )
    record(conn, row["id"], "core.continue_failed",
           {"generation": row["generation"], "command_id": command["id"]}, now)
    _command_not_done(conn, command)


def on_command_expired(conn, command: dict, now: datetime) -> None:
    """The hook for a command that expired unclaimed: it never ran."""
    if command["type"] in _NOT_DONE:
        _command_not_done(conn, command)
        return
    row = _current_start(conn, command)
    if row is None or row["state"] != "starting":
        return
    if _stops_external(command):
        _continue_not_taken(conn, row, command, now)
    else:
        end_session(conn, row["id"], "start_failed", exit_status=None, now=now,
                    detail=EXPIRED_START)


def on_command_timeout(conn, command: dict, now: datetime) -> None:
    """The hook for a claimed command with no result in time. A start or resume then leaves
    `starting` only by its events or the snapshot; the timeout is recorded. A Continue in panel
    included: the resume may have run while core was down, so the next heartbeats decide it
    (`reconcile`), never the timeout itself."""
    if command["type"] in _NOT_DONE:
        _command_not_done(conn, command)
        return
    if command["type"] in _STARTS and command.get("session_id") is not None:
        record(conn, command["session_id"], "core.start_timeout",
               {"generation": (command.get("args") or {}).get("generation"),
                "command_id": command["id"]}, now)


# --- reconciliation ---------------------------------------------------------------------------


def _snapshot_items(snapshot: list[dict]) -> dict[int, dict]:
    items = {}
    for entry in snapshot:
        if isinstance(entry, dict) and is_int(entry.get("session_id")) \
                and is_int(entry.get("generation")):
            items[entry["session_id"]] = entry
    return items


def _lost_start(conn, session_id: int) -> dict | None:
    """The newest start/resume when it was claimed and never answered (`failed` with no
    result), else None."""
    row = conn.execute(
        "SELECT * FROM machine_commands WHERE session_id = %s "
        "AND type IN ('start', 'resume') ORDER BY created_at DESC, id DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    if row is None or row["status"] != "failed" or row["result"] is not None:
        return None
    row["id"] = str(row["id"])
    return row


def _absent(key: tuple[int, int]) -> int:
    with _absences_lock:
        _absences[key] = _absences.get(key, 0) + 1
        return _absences[key]


def _listed(key: tuple[int, int]) -> None:
    with _absences_lock:
        _absences.pop(key, None)


def _handed_off(conn, session_id: int) -> bool:
    """The agent took this generation's Continue on the Mac `stop`: any end then reads
    `handed_off`, and the agent may hold the handoff record already."""
    _, view = load_view(conn, session_id, lock=False)
    return view.handoff_requested


def _rebooted(conn, machine_id: int, rows: list[dict], boot_time: datetime, now: datetime) -> set:
    ended, restarted = set(), 0
    for row in rows:
        if row["origin"] == "external":
            before = row["agent_pid_start"] is not None and row["agent_pid_start"] < boot_time
        else:
            before = row["start_result_at"] is not None and row["start_result_at"] < boot_time
        if not before:
            continue
        reason = "handed_off" if _handed_off(conn, row["id"]) else "rebooted"
        if end_session(conn, row["id"], reason, exit_status=None, now=now):
            ended.add(row["id"])
            restarted += reason == "rebooted"
    if restarted:
        notice = notify.restarted(machine_name(conn, machine_id), restarted, machine_id,
                                  boot_time)
        notify.write(conn, notice, session_id=None)
    return ended


def reconcile(conn, machine_id: int, snapshot: list[dict] | None, boot_time: datetime | None,
              now: datetime) -> None:
    """The heartbeat hook. The boot rule runs on every beat, a null snapshot included; only a
    non-null snapshot moves platform rows. Silence moves nothing."""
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
            reason, detail, lost = "vanished", None, None
            if counts and _handed_off(conn, row["id"]):
                reason = "handed_off"  # a handoff stop that found no pane
        else:
            lost = _lost_start(conn, row["id"])
            counts = lost is not None
            reason, detail = "start_failed", LOST_START
        if counts and _absent(key) >= 2:
            if lost is not None and _stops_external(lost):
                # a Continue in panel whose pane two beats did not list: the hand-started
                # process was not taken over, so the row is its external row again
                _listed(key)
                _continue_not_taken(conn, row, lost, now)
            else:
                end_session(conn, row["id"], reason, exit_status=None, now=now, detail=detail)


def _apply_listed(conn, row: dict, entry: dict, now: datetime) -> None:
    """A dead pane ends the session whatever its state (it is never promoted first); a live one
    moves `starting` to `running`, and gives a live row whose start result was lost its
    `start_result_at`, so the absence and boot rules apply to it."""
    if entry.get("pane_dead") is True:
        exit_status = entry.get("exit_status") if is_int(entry.get("exit_status")) else None
        _, view = load_view(conn, row["id"], lock=False)
        reason = states.end_reason_for(exit_status, view.stop_requested, view.handoff_requested)
        end_session(conn, row["id"], reason, exit_status=exit_status, now=now)
    elif row["state"] in _LIVE and row["start_result_at"] is None:
        conn.execute("UPDATE sessions SET start_result_at = %s WHERE id = %s", (now, row["id"]))
    elif row["state"] == "starting":
        conn.execute(
            "UPDATE sessions SET state = 'running', start_result_at = %s, "
            "pane_pid = COALESCE(%s, pane_pid), last_activity_at = %s WHERE id = %s",
            (now, _pid(entry.get("pane_pid")), now, row["id"]),
        )
        record(conn, row["id"], "core.running",
               {"generation": row["generation"], "via": "snapshot"}, now)


# --- reads ------------------------------------------------------------------------------------


def display_state(state: str, online: bool, asleep: bool = False) -> str:
    """The state the fronts show: a live row on an asleep or offline machine is unknown."""
    if state == "ended":
        return state
    if asleep:
        return ASLEEP_STATE
    return state if online else OFFLINE_STATE


def serialize_session(row: dict, machine_row: dict, now: datetime) -> dict:
    """The public view of a row. Offline is read here, never stored: silence moves nothing."""
    out = {k: v for k, v in row.items() if k != "machine_name"}
    online = machines.is_online(machine_row["last_seen_at"], now)
    asleep = machines.is_asleep(machine_row["power"], online)
    out["online"] = online
    out["asleep"] = asleep
    out["machine_name"] = machine_row["name"]
    out["display_state"] = display_state(row["state"], online, asleep)
    out["pr_status"] = prs.status(row.get("pr"))
    return out


def _machine_rows(conn, machine_ids) -> dict[int, dict]:
    rows = conn.execute(
        "SELECT id, name, last_seen_at, accounts, power FROM machines WHERE id = ANY(%s)",
        (sorted(set(machine_ids)),),
    ).fetchall()
    return {r["id"]: r for r in rows}


_ARCHIVED = "s.state = 'ended' AND s.archived_at IS NOT NULL"
_VIEWS = {
    "active": "s.state <> 'ended'", "ended": "s.state = 'ended' AND s.archived_at IS NULL",
    "all": "s.archived_at IS NULL", "archived": _ARCHIVED,
}


def _list_route(ctx):
    view = ctx.query.get("view", "active")
    if view not in _VIEWS:
        raise http.HttpError(400, "view must be active, ended, all or archived")
    where, params = [_VIEWS[view]], []
    if "machine_id" in ctx.query:
        try:
            machine_id = int(ctx.query["machine_id"])
        except ValueError:
            raise http.HttpError(400, "machine_id must be an integer") from None
        if not 0 < machine_id <= ID_MAX:
            return 200, {"sessions": [], "archived_count": 0}
        where.append("s.machine_id = %s")
        params.append(machine_id)
    # every archived row, whatever the other filters, except the machine
    archived_count = ctx.conn.execute(
        f"SELECT count(*) AS n FROM sessions s WHERE {' AND '.join([_ARCHIVED, *where[1:]])}",
        params,
    ).fetchone()["n"]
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
                              for r in listed], "archived_count": archived_count}


def _runs_in(conn, row: dict) -> str | None:
    """Which app runs a hand-started process, from the newest `SessionStart` of the row's
    generation (the hook adds `runs_in`); null for any other value or none."""
    found = conn.execute(
        "SELECT payload->'fields'->>'runs_in' AS runs_in FROM session_events "
        "WHERE session_id = %s AND type = 'SessionStart' AND payload->>'generation' = %s "
        "ORDER BY at DESC, id DESC LIMIT 1",
        (row["id"], str(row["generation"])),
    ).fetchone()
    value = found["runs_in"] if found else None
    return value if value in RUNS_IN else None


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
    out = serialize_session(row, machine_row, ctx.now)
    # what a Duplicate prefills; null for a row no `start` with a prompt began
    out["start_prompt"] = first_prompt(ctx.conn, session_id)
    out["in_worktree"] = in_worktree(ctx.conn, row)
    from . import handoff  # imported here: handoff builds on this module

    out["handoff_pending"] = (row["state"] != "ended"
                              and handoff.pending(ctx.conn, session_id, row["generation"]))
    out["stopping"] = (row["state"] != "ended"
                       and ctx.conn.execute(_STOPPING, {"sid": session_id}).fetchone()
                       is not None)
    out["continue_command"] = handoff.continue_command(row)
    out["runs_in"] = _runs_in(ctx.conn, row)
    return 200, {
        "session": out,
        "events": list(reversed(recent)),
        "answer": answers.offer(row),
    }


def _create_route(ctx):
    out = create(ctx.conn, ctx.body, ctx.principal.actor, ctx.now)
    remote.session_action(ctx.conn, ctx.principal.actor, "start", out["session_id"],
                          out["command_id"])
    return 201, out


def _stop_route(ctx):
    return 201, stop(ctx.conn, http.path_id(ctx.params["id"]), ctx.principal.actor, ctx.now)


def _resume_route(ctx):
    out = resume(ctx.conn, http.path_id(ctx.params["id"]), ctx.body, ctx.principal.actor,
                 ctx.now)
    remote.session_action(ctx.conn, ctx.principal.actor, "resume", out["session_id"],
                          out["command_id"])
    return 201, out


def _archive_route(ctx):
    return 200, archive(ctx.conn, http.path_id(ctx.params["id"]), ctx.now)


def _rename_route(ctx):
    return 200, rename(ctx.conn, http.path_id(ctx.params["id"]), ctx.body, ctx.now)


def _unarchive_route(ctx):
    return 200, unarchive(ctx.conn, http.path_id(ctx.params["id"]), ctx.now)


def _archive_ended_route(ctx):
    return 200, archive_ended(ctx.conn, ctx.body, ctx.now)


def _worktree_remove_route(ctx):
    return 201, request_worktree_remove(
        ctx.conn, http.path_id(ctx.params["id"]), ctx.principal.actor, ctx.now)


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
    http.Route("POST", re.compile(r"/api/sessions/(?P<id>\d+)/archive"), "owner", _archive_route),
    http.Route("POST", re.compile(r"/api/sessions/(?P<id>\d+)/title"), "owner", _rename_route),
    http.Route(
        "POST", re.compile(r"/api/sessions/(?P<id>\d+)/unarchive"), "owner", _unarchive_route),
    http.Route("POST", re.compile(r"/api/sessions/archive-ended"), "owner", _archive_ended_route),
    http.Route(
        "POST", re.compile(r"/api/sessions/(?P<id>\d+)/worktree/remove"), "owner",
        _worktree_remove_route),
    http.Route("POST", re.compile(r"/api/machine/sessions"), "machine", _register_route),
    http.Route("GET", re.compile(r"/api/machine/external-sessions"), "machine", _external_route),
]
