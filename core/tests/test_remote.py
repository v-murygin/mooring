"""The quiet notice of a session started, resumed, switched or typed into from the panel or
Telegram (`remote.py`), and its kind's place in the owner's settings."""

from datetime import timedelta

from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call
from psycopg.types.json import Jsonb
from test_sessions import add_session, body, machine, start

from wm_core import http, sessions, tgsettings


def remote_rows(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT title, text, silent, dedupe_key, session_id, buttons FROM notifications "
        "WHERE kind = 'remote_action' ORDER BY id").fetchall()
    conn.commit()
    return rows


def test_a_start_from_the_panel_or_telegram_is_noticed_quietly(conn):
    mid, _ = machine(conn, "studio")
    sid, command_id = start(conn, mid)
    status, out = call(conn, "POST", "/api/sessions", TELEGRAM_TOKEN, body(mid, title=None))
    assert status == 201
    first, second = remote_rows(conn)
    assert (first["title"], first["text"]) == (
        "\U0001f6e1️ Started from the panel · build", f"cs-{sid} on studio.")
    assert first["silent"] is False and first["session_id"] == sid  # the level decides
    assert first["dedupe_key"] == f"remote:{command_id}"
    assert first["buttons"][0]["text"] == "Open in panel"
    assert second["title"] == (
        f"\U0001f6e1️ Started from Telegram · Session {out['session_id']}")


def test_a_scheduled_start_is_not_a_remote_action(conn):
    mid, _ = machine(conn)
    sessions.create(conn, body(mid), "schedule:1", http.utcnow())
    conn.commit()
    assert remote_rows(conn) == []


def test_a_resume_is_noticed(conn):
    mid, _ = machine(conn, "studio")
    sid = add_session(conn, mid, state="ended")
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", TELEGRAM_TOKEN,
                       {"message": "go on"})
    assert status == 201
    [row] = remote_rows(conn)
    assert (row["title"], row["text"]) == (
        f"\U0001f6e1️ Resumed from Telegram · Session {sid}", f"cs-{sid} on studio.")
    assert row["dedupe_key"] == f"remote:{out['command_id']}"


def test_a_refused_resume_is_not_noticed(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="running")
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 409
    assert remote_rows(conn) == []


def test_an_account_switch_is_noticed_with_the_account_as_the_owner_calls_it(conn):
    mid, _ = machine(conn, "studio")
    conn.execute("UPDATE machines SET accounts = %s WHERE id = %s",
                 (Jsonb({"active": 1, "accounts": [{"number": 3, "alias": "work"}]}), mid))
    conn.commit()
    status, out = call(conn, "POST", f"/api/machines/{mid}/switch-account", PANEL_TOKEN,
                       {"account": 3})
    assert status == 201
    [row] = remote_rows(conn)
    assert (row["title"], row["text"], row["session_id"], row["buttons"]) == (
        "\U0001f6e1️ Account switched from the panel · studio", "To work.", None, [])
    assert row["dedupe_key"] == f"remote:{out['command_id']}"


def test_typing_is_noticed_once_after_thirty_quiet_minutes(conn):
    mid, _ = machine(conn, "studio")
    sid = add_session(conn, mid)
    path = f"/api/sessions/{sid}/typed"
    assert call(conn, "POST", path, PANEL_TOKEN, {}) == (200, {"noticed": True})
    assert call(conn, "POST", path, TELEGRAM_TOKEN, {}) == (200, {"noticed": False})
    [row] = remote_rows(conn)
    assert (row["title"], row["text"], row["session_id"]) == (
        f"\U0001f6e1️ Typed into from the panel · Session {sid}",
        f"cs-{sid} on studio, the first input in 30 minutes.", sid)
    # every report counts as input: 29 minutes after the last one is still the same stretch
    conn.execute("UPDATE session_events SET at = at - interval '29 minutes' "
                 "WHERE type = 'core.typed_remotely'")
    conn.commit()
    assert call(conn, "POST", path, TELEGRAM_TOKEN, {}) == (200, {"noticed": False})
    conn.execute("UPDATE session_events SET at = at - interval '31 minutes' "
                 "WHERE type = 'core.typed_remotely'")
    conn.commit()
    assert call(conn, "POST", path, TELEGRAM_TOKEN, {}) == (200, {"noticed": True})
    assert remote_rows(conn)[1]["title"] == (
        f"\U0001f6e1️ Typed into from Telegram · Session {sid}")


def test_typed_needs_a_front_and_a_session(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    assert call(conn, "POST", "/api/sessions/9999/typed", PANEL_TOKEN, {})[0] == 404
    assert call(conn, "POST", f"/api/sessions/{sid}/typed", token, {})[0] in (403, 404)
    assert remote_rows(conn) == []


def test_remote_action_is_a_silent_kind_the_owner_can_turn_off(conn):
    assert tgsettings.DEFAULTS["remote_action"] == "silent"
    assert "remote_action" not in tgsettings.NEVER_OFF | tgsettings.WATCHABLE
    status, out = call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN,
                       {"kinds": {"remote_action": "off"}})
    assert status == 200 and out["settings"]["kinds"]["remote_action"] == "off"


def test_the_quiet_stretch_is_thirty_minutes():
    from wm_core import remote
    assert remote.QUIET == timedelta(minutes=30)
