"""The scheduler thread: every TICK_SECONDS, the machine down and back alerts, the expiry of
stale commands, the scheduled runs (schedules.py), the automatic worktree cleanup and the expiry
of watchdog commands.

Connection model: the loop holds no database connection. Each pass opens its own
`with db.connect() as conn:` (non-autocommit), runs the tick on it and commits once, so a stalled
pass never strands an idle-in-transaction connection. Inside the tick each step runs in its own
savepoint, so one failing step neither rolls back nor blocks the others.
"""

import copy
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from . import commands, db, http, schedules, sessions, watchdog

# A machine's heartbeat older than this is an outage the owner is told about. The agent beats
# every 15 s, so this is a machine that is asleep, off or offline, not a restart.
MACHINE_ALERT_SECONDS = 900
# A gap this long between two committed ticks is a core that was down or could not reach its
# database - and then no beat could land either, so a heartbeat's age says nothing about the
# machine. One watch for every machine: the gap is core's, not a machine's.
WATCH_GAP_SECONDS = 300
TICK_SECONDS = 15
# The two dedupe keys of one outage, `<key><machine id>:<UTC ISO time of the last beat>`, which
# make the outbox, not this process's memory, the record of whether an outage was announced.
DOWN_KEY = "machine-down:"
BACK_KEY = "machine-back:"
OWNER_TZ = ZoneInfo("America/New_York")


def _duration(seconds):
    """`17 min`, `3 h 4 min`, `2 d 5 h` - how long, as the owner reads it."""
    hours, minutes = divmod(int(seconds // 60), 60)
    if not hours:
        return f"{minutes} min"
    days, hours = divmod(hours, 24)
    if not days:
        return f"{hours} h {minutes} min"
    return f"{days} d {hours} h"


def _owner_time(dt):
    local = dt.astimezone(OWNER_TZ)
    return f"{local:%b} {local.day}, {local:%H:%M %Z}"


def open_outage(conn, machine_id: int) -> str | None:
    """The machine's outage the outbox says was announced and has not come back, by the UTC ISO
    time of its last beat - or None.

    The latest down alert only, because an outage is over the moment a later one starts. Only
    the scheduler's own rows, so no other row is read back as a time to parse. The trailing
    colon in the pattern keeps machine 1 from matching machine 12's keys.
    """
    prefix = f"{DOWN_KEY}{machine_id}:"
    row = conn.execute(
        "SELECT dedupe_key FROM notifications WHERE source = 'scheduler' AND dedupe_key LIKE %s "
        "ORDER BY id DESC LIMIT 1",
        (f"{prefix}%",),
    ).fetchone()
    if row is None:
        return None
    start = row["dedupe_key"][len(prefix):]
    back = conn.execute(
        "SELECT 1 FROM notifications WHERE source = 'scheduler' AND dedupe_key = %s",
        (f"{BACK_KEY}{machine_id}:{start}",),
    ).fetchone()
    return None if back else start


def open_outages(conn) -> dict[int, str]:
    """Every active machine's open outage; a machine without one is absent."""
    outages = {}
    for row in conn.execute("SELECT id FROM machines WHERE state = 'active' ORDER BY id"):
        start = open_outage(conn, row["id"])
        if start is not None:
            outages[row["id"]] = start
    return outages


def _watched_for(now, state):
    """Seconds this process has ticked without a gap, which is how long a beat could have
    landed and been seen.

    Kept in `state`, so a fresh process starts at zero, and only a committed tick moves it, so a
    run of failed ticks is a gap too.
    """
    last = state.get("watch_last")
    if last is None or (now - last).total_seconds() > WATCH_GAP_SECONDS:
        state["watch_since"] = now
    state["watch_last"] = now
    return (now - state["watch_since"]).total_seconds()


def machine_alerts(conn, now: datetime, state: dict) -> None:
    """Tell the owner once when a machine stops beating, and once when it is back.

    A machine never heard from (`last_seen_at` NULL) says nothing. The age is read against
    `now`, the tick's clock, not the database's.

    UNLESS CORE WAS THE ONE AWAY. Core stores the beats, so a core or database outage longer
    than the threshold leaves the same stale rows as machines that are off. The down alert
    therefore also waits until this process has ticked without a gap for MACHINE_ALERT_SECONDS
    (`_watched_for`): long enough for a live machine to have beaten into it.

    FIRE-ONCE THROUGH `state` AND THROUGH THE OUTBOX. `state["down"]` holds each machine's
    announced outage (its last beat's time); each row's dedupe key is built from that same time,
    and a fresh process reads the open outages back from the outbox before its first decision -
    so a redeploy mid-outage neither repeats the alert nor loses the back that ends it. `state`
    moves only with a committed tick (`run_tick`, `scheduler_loop`), so a rolled-back row is
    written again on the next tick.

    The back is silent: it closes the alert, and nothing waits on the owner.
    """
    watched = _watched_for(now, state)
    if "down" not in state:
        state["down"] = open_outages(conn)
    down = state["down"]
    machines = conn.execute(
        "SELECT id, name, last_seen_at FROM machines "
        "WHERE state = 'active' AND last_seen_at IS NOT NULL ORDER BY id"
    ).fetchall()
    for machine in machines:
        machine_id, name = machine["id"], machine["name"]
        last = machine["last_seen_at"].astimezone(UTC)
        age = (now - last).total_seconds()
        announced = down.get(machine_id)
        if age > MACHINE_ALERT_SECONDS:
            start = last.isoformat()
            if announced == start or watched < MACHINE_ALERT_SECONDS:
                continue
            db.insert_notification(
                conn, f"{name} is not responding",
                "No heartbeat from its workflow-murygin agent for over 15 minutes. "
                "Its sessions show as unknown until it is back.",
                facts=[f"Last heartbeat={_owner_time(last)}", f"Age={_duration(age)}"],
                dedupe_key=f"{DOWN_KEY}{machine_id}:{start}", source="scheduler",
                kind="machine_down",
            )
            down[machine_id] = start
        elif announced is not None:
            down_for = (last - datetime.fromisoformat(announced)).total_seconds()
            db.insert_notification(
                conn, f"{name} is back",
                "Its agent is sending heartbeats again.",
                facts=[f"Downtime={_duration(down_for)}"], silent=True,
                dedupe_key=f"{BACK_KEY}{machine_id}:{announced}", source="scheduler",
                kind="machine_back",
            )
            down[machine_id] = None


def _log_error(log, what, err):
    log(f"scheduler {what} error: {db.safe_exc(err)}")


def run_tick(conn, now: datetime, state: dict, log=print) -> None:
    """One tick's database work on `conn`; the caller commits.

    Five savepoints, each logged and skipped on failure so the others still run: the machine
    alerts, the command expiry, the scheduled runs (each schedule in a savepoint of its own), the
    worktree cleanup, the watchdog command expiry. The alerts run on a copy of `state`
    that is merged back only once their savepoint is released - into the nested `down` dict in
    place, so the copy `scheduler_loop` takes is what keeps a tick that fails at its commit from
    keeping its announcements.
    """
    # Opens the tick's transaction: on an idle connection a `transaction()` block is the outer
    # transaction and commits on its own, and the blocks below must be savepoints.
    conn.execute("SELECT 1")
    alerted = copy.deepcopy(state)
    try:
        with conn.transaction():
            machine_alerts(conn, now, alerted)
    except Exception as err:  # noqa: BLE001 - one failing step must not stop the others
        _log_error(log, "machine alerts", err)
    else:
        state["watch_since"] = alerted["watch_since"]
        state["watch_last"] = alerted["watch_last"]
        down = state.setdefault("down", {})
        down.clear()
        down.update(alerted["down"])
    try:
        with conn.transaction():
            commands.expire_stale(conn, now)
    except Exception as err:  # noqa: BLE001 - one failing step must not stop the others
        _log_error(log, "command expiry", err)
    try:
        with conn.transaction():
            schedules.tick(conn, now)
    except Exception as err:  # noqa: BLE001 - one failing step must not stop the others
        _log_error(log, "schedules", err)
    try:
        with conn.transaction():
            sessions.queue_worktree_cleanup(conn, now)
    except Exception as err:  # noqa: BLE001 - one failing step must not stop the others
        _log_error(log, "worktree cleanup", err)
    try:
        with conn.transaction():
            watchdog.expire_stale(conn)
    except Exception as err:  # noqa: BLE001 - one failing step must not stop the others
        _log_error(log, "watchdog expiry", err)


def scheduler_loop(should_stop, now_fn=None, sleep_fn=time.sleep, log=print) -> None:
    """Tick every TICK_SECONDS until `should_stop()`; the thread never crashes.

    Each pass ticks on a DEEP copy of `state` and keeps it only once the commit lands: `down` is
    a nested dict, and a shallow copy would let a rolled-back tick's announcement survive, so
    the alert it wrote would never be written again. Any error is logged and `state` kept. The
    sleep runs in 1 s steps, checking `should_stop`, so shutdown stays responsive.
    """
    if now_fn is None:
        now_fn = http.utcnow
    state = {}
    while not should_stop():
        try:
            with db.connect() as conn:
                ticked = copy.deepcopy(state)
                run_tick(conn, now_fn(), ticked, log)
                conn.commit()
            state = ticked
        except Exception as err:  # noqa: BLE001 - never crash the scheduler thread
            _log_error(log, "tick", err)
        for _ in range(TICK_SECONDS):
            if should_stop():
                break
            sleep_fn(1)
