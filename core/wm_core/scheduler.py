"""The scheduler thread: machine down/back alerts, command expiry, scheduled runs, the automatic
worktree cleanup and watchdog command expiry, every TICK_SECONDS.

Each pass opens its own connection and commits once, so a stalled pass never strands an
idle-in-transaction connection; each step is its own savepoint.
"""

import copy
import os
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from . import commands, db, http, machines, notify, schedules, sessions, watchdog

# A machine's heartbeat older than this is an outage the owner is told about. The agent beats
# every 15 s, so this is a machine that is off or offline, not a restart. A Mac asleep
# (`machines.is_asleep`) is not an outage and is never announced.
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


def owner_tz(environ=os.environ) -> ZoneInfo:
    """The owner's zone, `WM_TZ` (an IANA name), UTC when unset: quiet hours, the clock times in
    notices and a new schedule's zone. A name the system does not know stops core at start."""
    return ZoneInfo(environ.get("WM_TZ") or "UTC")


OWNER_TZ = owner_tz()


def _duration(seconds):
    """`17 min`, `3 h 4 min`, `2 d 5 h` - how long, as the owner reads it."""
    hours, minutes = divmod(int(seconds // 60), 60)
    if not hours:
        return f"{minutes} min"
    days, hours = divmod(hours, 24)
    if not days:
        return f"{hours} h {minutes} min"
    return f"{days} d {hours} h"


def open_outage(conn, machine_id: int) -> str | None:
    """The UTC ISO time of the last beat of the machine's announced, still open outage, or None.

    Only the latest down alert counts. The trailing colon in the pattern keeps machine 1 from
    matching machine 12's keys.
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
    """Tell the owner once when a machine stops beating, and once (silently) when it is back.

    A Mac asleep is neither: its silence opens no outage, and a beat from a dark wake (Power Nap
    or a maintenance wake, which falls asleep again) does not close one.

    A core or database outage leaves the same stale beats as a machine that is off, so a down
    alert also waits until this process has ticked without a gap for MACHINE_ALERT_SECONDS.
    Dedupe keys are built from the last beat's time and a fresh process reads open outages back
    from the outbox, so a redeploy mid-outage neither repeats the alert nor loses its back.
    """
    watched = _watched_for(now, state)
    if "down" not in state:
        state["down"] = open_outages(conn)
    down = state["down"]
    rows = conn.execute(
        "SELECT id, name, last_seen_at, power FROM machines "
        "WHERE state = 'active' AND last_seen_at IS NOT NULL ORDER BY id"
    ).fetchall()
    for machine in rows:
        machine_id, name = machine["id"], machine["name"]
        last = machine["last_seen_at"].astimezone(UTC)
        age = (now - last).total_seconds()
        announced = down.get(machine_id)
        power = machine["power"]
        if age > MACHINE_ALERT_SECONDS:
            start = last.isoformat()
            if announced == start or watched < MACHINE_ALERT_SECONDS:
                continue
            if machines.is_asleep(power, online=False):
                continue
            notify.write(conn, notify.machine_down(
                name, notify.clock(last, OWNER_TZ, now), _duration(age),
                f"{DOWN_KEY}{machine_id}:{start}"), session_id=None)
            down[machine_id] = start
        elif announced is not None and not (power or {}).get("dark_wake"):
            down_for = (last - datetime.fromisoformat(announced)).total_seconds()
            notify.write(conn, notify.machine_back(
                name, _duration(down_for), f"{BACK_KEY}{machine_id}:{announced}"),
                session_id=None)
            down[machine_id] = None


def _log_error(log, what, err):
    log(f"scheduler {what} error: {db.safe_exc(err)}")


def run_tick(conn, now: datetime, state: dict, log=print) -> None:
    """One tick's database work on `conn`; the caller commits. Each step is a savepoint, logged
    and skipped on failure. The alerts work on a copy of `state`, merged into `down` in place
    only once their savepoint is released."""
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
    """Tick every TICK_SECONDS until `should_stop()`; the thread never crashes. Each pass works
    on a DEEP copy of `state` (a rolled-back announcement must not survive) and keeps it only
    once the commit lands."""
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
