"""A session's pull request: the heartbeat's `prs`, stored on the session, its status, and one
notice per pull request when that status changes to one the owner acts on.

Only `{number, url, state, checks, conflict, review}` reaches core; never a title or a log.
"""

from datetime import datetime

from psycopg.types.json import Jsonb

from . import notify, sessions

INVALID = object()
URL_MAX_CHARS = 300
_KEYS = frozenset({"number", "url", "state", "checks", "conflict", "review"})
_STATES = frozenset({"open", "draft", "merged", "closed"})
_CHECKS = frozenset({"failing", "pending", "passing", "none"})
_REVIEWS = frozenset({"approved", "changes_requested", "required", "none"})
LABELS = {
    "merged": "Merged", "closed": "Closed", "conflict": "Conflict",
    "checks_failing": "CI failing", "changes_requested": "Changes requested",
    "checks_pending": "CI running", "approved": "Approved", "open": "Open", "draft": "Draft",
}
# The statuses a change into sends a notice: the headline's emoji and the meaning line.
_NOTIFY = {
    "checks_failing": (notify.FAILED, "A check failed on the pull request."),
    "conflict": (notify.WARNING, "The pull request has a merge conflict."),
    "changes_requested": ("✏️", "A review asks for changes."),
    "merged": ("\U0001f7e3", "The pull request was merged."),
}
PASSING_AGAIN = "passing_again"


def clean(value):
    """The value as stored: the dict, None for `null`, `INVALID` for anything else."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != _KEYS:
        return INVALID
    number, url = value["number"], value["url"]
    if type(number) is not int or number <= 0:
        return INVALID
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > URL_MAX_CHARS:
        return INVALID
    if (value["state"] not in _STATES or value["checks"] not in _CHECKS
            or value["review"] not in _REVIEWS or type(value["conflict"]) is not bool):
        return INVALID
    return dict(value)


def status(pr: dict | None) -> str | None:
    """One status, the first that holds: merged, closed, conflict, checks failing, changes
    requested, checks pending, approved, else open (draft for a draft)."""
    if not pr:
        return None
    if pr["state"] in ("merged", "closed"):
        return pr["state"]
    if pr["conflict"]:
        return "conflict"
    if pr["checks"] == "failing":
        return "checks_failing"
    if pr["review"] == "changes_requested":
        return "changes_requested"
    if pr["checks"] == "pending":
        return "checks_pending"
    if pr["review"] == "approved":
        return "approved"
    return "draft" if pr["state"] == "draft" else "open"


def _last_notice_was_failing(conn, url: str) -> bool:
    """Whether the newest `pr` notice about this pull request said CI failing: a run that
    passes after it is "CI passing again", however many polls saw it running between."""
    prefix = f"pr:{url}:"
    row = conn.execute(
        "SELECT dedupe_key FROM notifications WHERE kind = 'pr' "
        "AND left(dedupe_key, length(%s)) = %s ORDER BY id DESC LIMIT 1",
        (prefix, prefix),
    ).fetchone()
    return row is not None and row["dedupe_key"].startswith(f"{prefix}checks_failing:")


def _change(conn, old: dict | None, new: dict | None) -> str | None:
    """The notice a change calls for, or None: never for a first value or a quiet change."""
    if old is None or new is None:
        return None
    after = status(new)
    if after in _NOTIFY and after != status(old):
        return after
    if (new["checks"] == "passing" and old["checks"] != "passing" and old["url"] == new["url"]
            and _last_notice_was_failing(conn, new["url"])):
        return PASSING_AGAIN
    return None


def apply(conn, machine_id: int, value, now: datetime) -> None:
    """Store each readable entry for a live session of this machine; anything else is skipped
    on its own and never fails the heartbeat."""
    if not isinstance(value, dict):
        return
    wanted: dict[int, dict | None] = {}
    for key, entry in value.items():
        cleaned = clean(entry)
        if isinstance(key, str) and key.isdecimal() and cleaned is not INVALID:
            wanted[int(key)] = cleaned
    if not wanted:
        return
    rows = conn.execute(
        "SELECT id, pr FROM sessions WHERE machine_id = %s AND state <> 'ended' "
        "AND id = ANY(%s) ORDER BY id FOR UPDATE",
        (machine_id, sorted(wanted)),
    ).fetchall()
    noticed: set[tuple[str, str]] = set()
    for row in rows:
        new = wanted[row["id"]]
        if new == row["pr"]:
            continue
        conn.execute("UPDATE sessions SET pr = %s WHERE id = %s",
                     (None if new is None else Jsonb(new), row["id"]))
        change = _change(conn, row["pr"], new)
        if change is None or (new["url"], change) in noticed:
            continue
        noticed.add((new["url"], change))
        loaded = sessions.load_view(conn, row["id"], lock=False)
        if loaded is not None:
            notify.write(conn, notice(loaded[1], change, new, now), session_id=row["id"])


def notice(view, change: str, pr: dict, now: datetime) -> notify.Notice:
    if change == PASSING_AGAIN:
        emoji, label, text = notify.DONE, "CI passing again", "Every check passed."
    else:
        (emoji, text), label = _NOTIFY[change], LABELS[change]
    return notify.Notice(
        kind="pr", title=notify.headline(emoji, label, notify.name_of(view)), text=text,
        dedupe_key=f"pr:{pr['url']}:{change}:{now.isoformat()}", silent=False,
        facts=notify.context(view.machine_name, f"PR #{pr['number']}"), marker_id=None,
        buttons=({"text": "Pull request", "url": pr["url"]},),
    )
