"""The owner's Telegram notification settings: quiet hours and a level per notification kind.

One row in `telegram_settings`, read and written by the bot over `/api/telegram/settings` and
applied by `outbox.claim` and `outbox.push_claim`, so the bot's delivery loop sends what it is
given. A session's own notice while the owner watches it in the panel (`presence`) is silent.
"""

import re

from psycopg.types.json import Jsonb

from . import http, presence, scheduler

# Every `notifications.kind` a writer sets: notify's builders, the scheduler's machine alerts,
# the watchdog's ledger notices, the scheduled runs' notices (schedules.py), the notice of an
# action taken from the panel or Telegram (remote.py) and the live status message (live.py).
KINDS = (
    "needs_input", "failed", "report", "paused", "machine_down", "machine_back", "restarted",
    "command_not_done", "watchdog", "schedule", "schedule_missed", "remote_action", "live",
    "pr",
)
LEVELS = ("normal", "silent", "off")
# The level of a kind the owner never set: a sound only where the owner must act. A report, a
# pause, a Mac back, a restart (the owner's own, or one "offline" already sounded for) and a
# scheduled run's start, skip or miss are news, so they arrive silent. The live status message
# is off until the owner turns it on.
DEFAULTS = {
    "needs_input": "normal", "failed": "normal", "report": "silent", "paused": "silent",
    "machine_down": "normal", "machine_back": "silent", "restarted": "silent",
    "command_not_done": "normal", "watchdog": "normal", "schedule": "silent",
    "schedule_missed": "silent", "remote_action": "silent", "live": "off", "pr": "silent",
}
# The messages the bot exists for: they may go silent, never unsent.
NEVER_OFF = frozenset({"needs_input", "failed", "machine_down"})
# A session's own notices: silent while the owner watches that session in the panel. A machine's,
# the watchdog's, a command's and a schedule's notices are never.
WATCHABLE = frozenset({"needs_input", "failed", "report", "paused", "pr"})

_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def _normalized(stored: dict) -> dict:
    """Every kind present: a kind never set is at its DEFAULTS level. `watching` (quiet while
    the owner watches the session in the panel) is on until it is turned off."""
    kinds = stored.get("kinds") or {}
    return {"quiet": stored.get("quiet"), "kinds": {k: kinds.get(k, DEFAULTS[k]) for k in KINDS},
            "watching": stored.get("watching", True)}


def load(conn) -> dict:
    """`{quiet, kinds, watching}`; no row yet is no quiet window, every kind at its DEFAULTS
    level and `watching` on."""
    row = conn.execute("SELECT settings FROM telegram_settings WHERE id = 1").fetchone()
    return _normalized(row["settings"] if row else {})


def _quiet(value) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"start", "end"}:
        raise http.HttpError(400, "quiet must be null or {start, end}")
    for name in ("start", "end"):
        if not isinstance(value[name], str) or not _TIME.fullmatch(value[name]):
            raise http.HttpError(400, f"quiet.{name} must be HH:MM")
    if value["start"] == value["end"]:
        raise http.HttpError(400, "quiet.start and quiet.end must differ")
    return {"start": value["start"], "end": value["end"]}


def _kinds(value) -> dict:
    if not isinstance(value, dict):
        raise http.HttpError(400, "kinds must be an object")
    for kind, level in value.items():
        if kind not in KINDS:
            raise http.HttpError(400, f"unknown kind {kind!r}")
        if level not in LEVELS:
            raise http.HttpError(400, f"{kind} must be one of {', '.join(LEVELS)}")
        if level == "off" and kind in NEVER_OFF:
            raise http.HttpError(400, f"{kind} cannot be off")
    return value


def save(conn, body: dict) -> dict:
    """Merge `{quiet?, kinds?, watching?}` into the stored settings and return them: `quiet`
    replaces the window (null clears it), `kinds` sets the levels it names, `watching` turns
    the watched session's quiet on or off. 400 for anything else. Only the levels ever set are
    stored, so a kind the owner never set keeps following DEFAULTS."""
    http.refuse_nul(body)
    unknown = sorted(set(body) - {"quiet", "kinds", "watching"})
    if unknown:
        raise http.HttpError(400, f"unknown field {unknown[0]!r}")
    quiet = _quiet(body["quiet"]) if "quiet" in body else None
    kinds = _kinds(body["kinds"]) if "kinds" in body else {}
    if "watching" in body and not isinstance(body["watching"], bool):
        raise http.HttpError(400, "watching must be true or false")
    # the row first, then locked: two saves at once each merge into the other's result
    conn.execute("INSERT INTO telegram_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING")
    row = conn.execute(
        "SELECT settings FROM telegram_settings WHERE id = 1 FOR UPDATE"
    ).fetchone()
    stored = dict(row["settings"])
    if "quiet" in body:
        stored["quiet"] = quiet
    stored["kinds"] = {**(stored.get("kinds") or {}), **kinds}
    if "watching" in body:
        stored["watching"] = body["watching"]
    conn.execute(
        "UPDATE telegram_settings SET settings = %s, updated_at = now() WHERE id = 1",
        (Jsonb(stored),),
    )
    return _normalized(stored)


def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def quiet_now(settings: dict, now) -> bool:
    """Whether `now` is inside the quiet window, read on the owner's wall clock. The window
    includes its start and excludes its end, and wraps midnight when the end is earlier."""
    quiet = settings["quiet"]
    if quiet is None:
        return False
    local = now.astimezone(scheduler.OWNER_TZ)
    at = local.hour * 60 + local.minute
    start, end = _minutes(quiet["start"]), _minutes(quiet["end"])
    if start < end:
        return start <= at < end
    return at >= start or at < end


def effective(row: dict, settings: dict, now) -> str:
    """`off`, `silent` or `send` for one outbox row. A row without a kind, or of a kind this
    module does not list, is `normal`. With `watching` on, a watched session makes its own
    notice silent, never off: Telegram still delivers it, without sound, and web push skips
    it."""
    level = settings["kinds"].get(row["kind"], "normal")
    if level == "off":
        return "off"
    if row["silent"] or level == "silent" or quiet_now(settings, now):
        return "silent"
    if (settings.get("watching", True) and row["kind"] in WATCHABLE
            and presence.watched(row.get("session_id"), now)):
        return "silent"
    return "send"


def _answer(settings: dict, now) -> dict:
    return {
        "settings": settings,
        "quiet_now": quiet_now(settings, now),
        "tz": scheduler.OWNER_TZ.key,
    }


def _get_route(ctx):
    return 200, _answer(load(ctx.conn), ctx.now)


def _put_route(ctx):
    return 200, _answer(save(ctx.conn, ctx.body), ctx.now)


ROUTES = [
    http.Route("GET", re.compile(r"/api/telegram/settings"), "owner", _get_route),
    http.Route("PUT", re.compile(r"/api/telegram/settings"), "owner", _put_route),
]
