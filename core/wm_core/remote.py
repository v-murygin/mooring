"""A notice when a session is started, resumed or typed into, or a Mac's account is switched,
from the panel or Telegram, so someone who got into either one leaves a trace.

Kind `remote_action`: silent out of the box; `normal` makes a sound and also sends it by web
push; `off` drops it. It goes to the main chat, never to a session's topic. A start or resume
is one notice per command. Typing is one notice per session after QUIET with no typing from either front: the panel and
the bot report it on `POST /api/sessions/<id>/typed`, since keys never pass through core.
"""

import re
import uuid
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from . import http, notify

KIND = "remote_action"
QUIET = timedelta(minutes=30)
SHIELD = "\U0001f6e1️"
FRONTS = {"panel": "the panel", "telegram": "Telegram"}
_STATUS = {"start": "Started", "resume": "Resumed", "typed": "Typed into"}
TYPED_EVENT = "core.typed_remotely"


def _session(conn, session_id: int) -> dict | None:
    return conn.execute(
        "SELECT s.id, s.title, m.name AS machine FROM sessions s "
        "JOIN machines m ON m.id = s.machine_id WHERE s.id = %s", (session_id,)
    ).fetchone()


def _name(row: dict) -> str:
    return notify.first_line(row["title"], 100) or f"Session {row['id']}"


def _notice(title: str, text: str, dedupe_key: str) -> notify.Notice:
    # Not written silent: the kind's level decides, so `normal` also reaches web push.
    return notify.Notice(kind=KIND, title=title, text=text, dedupe_key=dedupe_key, silent=False,
                         facts=(), marker_id=None, source="platform")


def session_action(conn, actor: str, action: str, session_id: int, command_id: str) -> None:
    """A `start` or `resume` command the panel or Telegram asked for; nothing for any other
    actor (a schedule's run)."""
    if actor not in FRONTS:
        return
    row = _session(conn, session_id)
    title = notify.headline(SHIELD, f"{_STATUS[action]} from {FRONTS[actor]}", _name(row))
    notify.write(conn, _notice(title, f"cs-{row['id']} on {row['machine']}.",
                               f"remote:{command_id}"), session_id=session_id)


def account_switch(conn, actor: str, machine_id: int, account: int, command_id: str) -> None:
    if actor not in FRONTS:
        return
    row = conn.execute("SELECT name, accounts FROM machines WHERE id = %s",
                       (machine_id,)).fetchone()
    name = notify.account_name((row["accounts"] or {}).get("accounts"), account)
    title = notify.headline(SHIELD, f"Account switched from {FRONTS[actor]}", row["name"])
    notify.write(conn, _notice(title, f"To {name}.", f"remote:{command_id}"), session_id=None)


def typed(conn, actor: str, session_id: int, now: datetime) -> bool:
    """Record one report of typing; notice it (True) when the last report is QUIET ago or
    there is none."""
    if conn.execute("SELECT 1 FROM sessions WHERE id = %s FOR UPDATE",
                    (session_id,)).fetchone() is None:
        raise http.HttpError(404, "not found")
    last = conn.execute(
        "SELECT max(at) AS at FROM session_events WHERE session_id = %s AND type = %s",
        (session_id, TYPED_EVENT),
    ).fetchone()["at"]
    event_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO session_events (event_id, session_id, type, at, payload) "
        "VALUES (%s, %s, %s, %s, %s)",
        (event_id, session_id, TYPED_EVENT, now, Jsonb({"by": actor})),
    )
    if last is not None and now - last < QUIET:
        return False
    row = _session(conn, session_id)
    title = notify.headline(SHIELD, f"{_STATUS['typed']} from {FRONTS[actor]}", _name(row))
    text = f"cs-{row['id']} on {row['machine']}, the first input in 30 minutes."
    notify.write(conn, _notice(title, text, f"remote:typed:{session_id}:{event_id}"),
                 session_id=session_id)
    return True


def _typed_route(ctx):
    return 200, {"noticed": typed(ctx.conn, ctx.principal.actor,
                                  http.path_id(ctx.params["id"]), ctx.now)}


ROUTES = [
    http.Route("POST", re.compile(r"/api/sessions/(?P<id>\d+)/typed"), "owner", _typed_route),
]
