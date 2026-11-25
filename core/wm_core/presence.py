"""Which sessions the owner is watching in the panel right now, in memory only.

The panel reports the whole set of session ids that have an active browser on them (visible
and touched in the last minutes), on every change and every few seconds. Each report replaces
the set, and each id in it counts as watched for TTL_SECONDS. Nothing is stored: a core restart
empties the map, and a panel that stops reporting lets every entry lapse, so presence fails
open and a notice is sent as usual.
"""

import re
import threading
from datetime import timedelta

from . import auth, http

TTL_SECONDS = 45
# A report names at most this many sessions; a longer list is refused, never cut.
MAX_SESSIONS = 200

_lock = threading.Lock()
_until: dict[int, object] = {}  # session id -> the instant it stops counting as watched


def report(session_ids: list[int], now) -> None:
    """Replace the watched set: each id counts until `now` + TTL_SECONDS."""
    until = now + timedelta(seconds=TTL_SECONDS)
    with _lock:
        _until.clear()
        _until.update(dict.fromkeys(session_ids, until))


def watched(session_id: int | None, now) -> bool:
    if session_id is None:
        return False
    with _lock:
        until = _until.get(session_id)
    return until is not None and now < until


def clear() -> None:
    with _lock:
        _until.clear()


def _session_ids(body: dict) -> list[int]:
    value = body.get("session_ids")
    if not isinstance(value, list) or len(value) > MAX_SESSIONS or not all(
        type(v) is int and 0 < v < 2**31 for v in value
    ):
        raise http.HttpError(400, "session_ids must be a list of session ids")
    return value


def _put_route(ctx):
    auth.require_panel(ctx.principal)
    report(_session_ids(ctx.body), ctx.now)
    return 200, {"ok": True}


ROUTES = [
    http.Route("PUT", re.compile(r"/api/presence"), "owner", _put_route),
]
