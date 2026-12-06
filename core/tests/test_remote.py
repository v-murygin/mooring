"""The quiet notice of a session started or resumed, a Mac's account switched, or a machine shell
opened, from the panel or Telegram (`remote.py`), and its kind's place in the owner's settings."""

from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, account, call
from psycopg.types.json import Jsonb
from test_sessions import add_session, body, machine, start

from wm_core import http, remote, sessions, tgsettings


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
                 (Jsonb([account("codex", 3, label="not this"),
                         account("claude", 3, label="work")]), mid))
    conn.commit()
    status, out = call(conn, "POST", f"/api/machines/{mid}/switch-account", PANEL_TOKEN,
                       {"account": 3})
    assert status == 201
    [row] = remote_rows(conn)
    assert (row["title"], row["text"], row["session_id"], row["buttons"]) == (
        "\U0001f6e1️ Account switched from the panel · studio", "To work.", None, [])
    assert row["dedupe_key"] == f"remote:{out['command_id']}"


def test_shell_opened_notice(conn):
    viewer = "ab" * 16
    remote.shell_opened(conn, "studio", viewer)
    conn.commit()
    [row] = remote_rows(conn)
    assert (row["title"], row["text"], row["session_id"], row["buttons"]) == (
        "\U0001f6e1️ Shell opened from the panel · studio", "On studio.", None, [])
    assert row["silent"] is False and row["dedupe_key"] == f"remote:shell:{viewer}"
    remote.shell_opened(conn, "studio", viewer)
    conn.commit()
    assert len(remote_rows(conn)) == 1


def test_the_typed_route_is_gone(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid)
    assert call(conn, "POST", f"/api/sessions/{sid}/typed", PANEL_TOKEN, {})[0] == 404


def test_remote_action_is_a_silent_kind_the_owner_can_turn_off(conn):
    assert tgsettings.DEFAULTS["remote_action"] == "silent"
    assert "remote_action" not in tgsettings.NEVER_OFF | tgsettings.WATCHABLE
    status, out = call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN,
                       {"kinds": {"remote_action": "off"}})
    assert status == 200 and out["settings"]["kinds"]["remote_action"] == "off"
