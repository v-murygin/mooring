"""The live status message of a session (`live.py`): one silent message per turn, edited as
the session works, waits and finishes; and the outbox restart that puts a new turn's message
at the bottom of the chat."""

from datetime import timedelta

from helpers import TELEGRAM_TOKEN, call
from test_outbox import _claim, _deliver, _step, _stored, chat  # noqa: F401 - chat is autouse
from test_sessions import add_session, item, machine, post_events

from wm_core import http, sessions, tgsettings

GEAR = "⚙️"


def live_on(conn, level="silent"):
    assert call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN,
                {"kinds": {"live": level}})[0] == 200


def rows(conn) -> list[dict]:
    out = conn.execute(
        "SELECT title, text, silent, thread_key, thread_step, callbacks, kind FROM notifications "
        "WHERE kind = 'live' ORDER BY id").fetchall()
    conn.commit()
    return out


def age_last(conn, seconds: int) -> None:
    """The newest live row `seconds` older, as if it had been written then."""
    conn.execute("UPDATE notifications SET created_at = created_at - %s WHERE id = "
                 "(SELECT max(id) FROM notifications WHERE kind = 'live')",
                 (timedelta(seconds=seconds),))
    conn.commit()


def prompt(conn, token, sid):
    assert post_events(conn, token, item(sid, "UserPromptSubmit"))[1]["accepted"] == 1


def test_off_by_default_writes_nothing(conn):
    assert tgsettings.DEFAULTS["live"] == "off"
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="idle")
    prompt(conn, token, sid)
    assert rows(conn) == []


def test_a_turn_is_one_thread_first_progress_and_done(conn):
    live_on(conn)
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="idle")
    prompt(conn, token, sid)
    [first] = rows(conn)
    assert first["kind"] == "live" and first["silent"] is True
    assert (first["thread_key"], first["thread_step"]) == (f"live:{sid}", "first")
    assert first["title"] == f"{GEAR} Running · Session {sid}"
    assert first["text"].startswith("Since ")
    assert first["callbacks"] == [{"text": "Stop", "data": f"lx:{sid}", "style": "danger"}]

    # a tool right after the start waits for the next edit window
    post_events(conn, token, item(sid, "PostToolUse", tool_name="Bash", call_key="k1"))
    assert len(rows(conn)) == 1
    age_last(conn, 10)
    post_events(conn, token, item(sid, "PostToolUse", tool_name="Read", call_key="k2"))
    progress = rows(conn)[-1]
    assert progress["thread_step"] == "progress"
    assert progress["text"] == f"{first['text']} · last tool Read"
    # the same tool again changes nothing
    age_last(conn, 10)
    post_events(conn, token, item(sid, "PostToolUse", tool_name="Read", call_key="k3"))
    assert len(rows(conn)) == 2

    # a change of state is never held back
    post_events(conn, token, item(sid, "PermissionRequest", tool_name="Bash", call_key="k4"))
    waiting = rows(conn)[-1]
    assert (waiting["thread_step"], waiting["title"]) == (
        "progress", f"⏸️ Waiting for you · Session {sid}")
    assert waiting["callbacks"] == first["callbacks"]
    post_events(conn, token, item(sid, "PostToolUse", tool_name="Bash", call_key="k4"))
    assert rows(conn)[-1]["title"] == first["title"]  # running again, at once

    post_events(conn, token, item(sid, "Stop"))
    done = rows(conn)[-1]
    assert (done["thread_step"], done["title"]) == ("final_ok", f"✅ Done · Session {sid}")
    assert done["text"].startswith("Took ") and done["callbacks"] == []

    prompt(conn, token, sid)
    again = rows(conn)[-1]
    assert (again["thread_key"], again["thread_step"]) == (f"live:{sid}", "first")


def test_a_progress_row_keeps_the_start_time_its_first_row_showed(conn):
    # the start is read once, from the first row's own text: a second read of the clock (the
    # stored created_at) puts "Since" into another minute whenever a minute boundary falls between
    live_on(conn)
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="idle")
    prompt(conn, token, sid)
    [first] = rows(conn)
    age_last(conn, 3600)  # an hour earlier: always another minute than the text shows
    post_events(conn, token, item(sid, "PostToolUse", tool_name="Read", call_key="k1"))
    progress = rows(conn)[-1]
    assert progress["thread_step"] == "progress"
    assert progress["text"] == f"{first['text']} · last tool Read"


def test_an_end_closes_an_open_turn(conn):
    live_on(conn)
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="idle")
    prompt(conn, token, sid)
    sessions.end_session(conn, sid, "exited", exit_status=0, now=http.utcnow())
    conn.commit()
    ended = rows(conn)[-1]
    assert (ended["thread_step"], ended["title"]) == (
        "final_ok", f"⏹️ Ended · Session {sid}")
    assert ended["callbacks"] == []


def test_an_external_session_has_no_stop_button(conn):
    live_on(conn)
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="idle", origin="external")
    prompt(conn, token, sid)
    assert rows(conn)[0]["callbacks"] == []


def test_turned_off_mid_turn_still_closes_the_message(conn):
    live_on(conn)
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="idle")
    prompt(conn, token, sid)
    live_on(conn, "off")
    post_events(conn, token, item(sid, "PermissionRequest", tool_name="Bash", call_key="k"))
    post_events(conn, token, item(sid, "PostToolUse", tool_name="Bash", call_key="k"))
    assert len(rows(conn)) == 1
    post_events(conn, token, item(sid, "Stop"))
    assert rows(conn)[-1]["thread_step"] == "final_ok"


def test_a_new_turn_in_a_backlog_still_restarts_the_message(conn):
    """The previous turn's message was delivered; the next turn's first and progress steps
    queued up: the claim leases the newest step as a first, so the bot puts the message at
    the bottom again instead of editing the old one in place."""
    live_on(conn)
    done = _step(conn, "first", key="live:9", kind="live")
    _claim(conn)
    _deliver(conn, done, 50)
    first = _step(conn, "first", key="live:9", kind="live")
    progress = _step(conn, "progress", key="live:9", kind="live")
    claimed = _claim(conn)
    assert (claimed["id"], claimed["thread_step"], claimed["thread_message_id"]) == (
        progress, "first", 50)
    assert _stored(conn, first)["suppressed_at"] is not None


def test_a_usage_reading_writes_no_live_row(conn):
    live_on(conn)
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="running")
    windows = [{"kind": "five_hour", "used_percent": 5, "resets_at": None}]
    event = {**item(sid, "agent.usage", windows=windows),
             "event_id": "6f1c1c0e-2b1d-4f5e-9a55-3f0c1f3d5a11"}
    assert post_events(conn, token, event)[1]["accepted"] == 1
    assert rows(conn) == []
