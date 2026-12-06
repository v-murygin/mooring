"""The live status message: one silent Telegram message per session turn, edited in place as
the session works, waits for the owner and finishes.

Kind `live`, off until the owner turns it on in Settings; it never makes a sound. Every row of
a session shares the thread `live:<session id>`. A turn opens with a `first` step, which the
bot sends after deleting the previous turn's message, so a session keeps one status message at
the bottom of its topic; `progress` steps edit it; `final_ok` (Done, Ended) closes it and drops
the Stop button. The claim leases only a thread's newest step, so a burst of changes is one
edit. Only state, the last tool's name and times are shown, never session text.
"""

from datetime import datetime, timedelta

from . import db, notify, scheduler, tgsettings
from .states import Effect, Event, SessionView

KIND = "live"
# A change of the last tool alone waits this long after the previous row; a change of state
# never waits.
TOOL_EDIT_GAP = timedelta(seconds=5)
RUNNING = "⚙️"
ENDED = "⏹️"
_TOOL_EVENTS = ("PostToolUse", "PostToolUseFailure")
_LIVE = ("running", "needs_input")


def thread_key(session_id: int) -> str:
    return f"live:{session_id}"


def _on(conn) -> bool:
    return tgsettings.load(conn)["kinds"].get(KIND) != "off"


def _last(conn, session_id: int) -> dict | None:
    return conn.execute(
        "SELECT thread_step, title, text, created_at FROM notifications "
        "WHERE session_id = %s AND kind = %s ORDER BY id DESC LIMIT 1",
        (session_id, KIND),
    ).fetchone()


def _turn_start(conn, session_id: int) -> datetime | None:
    return conn.execute(
        "SELECT max(created_at) AS at FROM notifications "
        "WHERE session_id = %s AND kind = %s AND thread_step = 'first'",
        (session_id, KIND),
    ).fetchone()["at"]


def _since(conn, session_id: int) -> str | None:
    """The "Since 10:42" the turn's first row showed. A turn's start is read once, when its first
    row is written; a later row reads it back, never the clock again, so the two cannot differ
    when a minute turns between them."""
    row = conn.execute(
        "SELECT text FROM notifications "
        "WHERE session_id = %s AND kind = %s AND thread_step = 'first' ORDER BY id DESC LIMIT 1",
        (session_id, KIND),
    ).fetchone()
    return row["text"].partition(" · ")[0] if row else None


def _took(start: datetime | None, now: datetime) -> str:
    if start is None:
        return ""
    minutes = int((now - start).total_seconds() // 60)
    if minutes < 1:
        return "Took under a minute."
    hours, rest = divmod(minutes, 60)
    return f"Took {hours} h {rest} min." if hours else f"Took {minutes} min."


def _write(conn, session_id: int, step: str, title: str, text: str, stop: bool) -> None:
    callbacks = ([{"text": "Stop", "data": f"lx:{session_id}", "style": "danger"}]
                 if stop else [])
    db.insert_notification(
        conn, title, text, buttons=[notify.open_button(session_id)], callbacks=callbacks,
        silent=True, session_id=session_id, kind=KIND, thread_key=thread_key(session_id),
        thread_step=step,
    )


def after_event(conn, before: SessionView, effect: Effect, event: Event,
                now: datetime) -> None:
    """The row one event's effect calls for, if any. An end is `closed` by `end_session`."""
    if effect.state == "ended":
        return
    last = _last(conn, before.id)
    open_turn = last is not None and last["thread_step"] != "final_ok"
    if effect.state not in _LIVE:
        if open_turn:
            title = notify.headline(notify.DONE, "Done", notify.name_of(before))
            _write(conn, before.id, "final_ok", title, _took(_turn_start(conn, before.id), now),
                   stop=False)
        return
    if not _on(conn):
        return
    state_changed = before.state != effect.state or not open_turn
    tool = event.fields.get("tool_name") if event.type in _TOOL_EVENTS else None
    if not state_changed and tool is None:
        return
    text = (_since(conn, before.id) if open_turn else None) or (
        f"Since {notify.clock(now, scheduler.OWNER_TZ, now)}")
    if tool and effect.state == "running":
        text += f" · last tool {tool}"
    if effect.state == "running":
        title = notify.headline(RUNNING, "Running", notify.name_of(before))
    else:
        title = notify.headline(notify.WAITING, "Waiting for you", notify.name_of(before))
    if open_turn and not state_changed:
        if (title, text) == (last["title"], last["text"]):
            return
        if now - last["created_at"] < TOOL_EDIT_GAP:
            return
    _write(conn, before.id, "progress" if open_turn else "first", title, text,
           stop=before.origin != "external")


def closed(conn, view: SessionView, now: datetime) -> None:
    """The session ended: an open turn's message says so and loses its Stop button."""
    last = _last(conn, view.id)
    if last is None or last["thread_step"] == "final_ok":
        return
    title = notify.headline(ENDED, "Ended", notify.name_of(view))
    _write(conn, view.id, "final_ok", title, _took(_turn_start(conn, view.id), now), stop=False)
