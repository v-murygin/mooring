"""Presence: a session the owner watches in the panel gets its own notices silently."""

from datetime import UTC, datetime, timedelta

import pytest
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call, make_machine

from wm_core import auth, db, outbox, presence, push, tgsettings

PATH = "/api/presence"
CHAT = 1001
T0 = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def lanes(conn):
    """One linked chat and one push subscription, so every notice has both lanes to claim."""
    conn.execute(
        "INSERT INTO telegram_chats (chat_id, title, muted, linked_by) "
        "VALUES (%s, 't', false, 'panel')", (CHAT,))
    push.upsert_subscription(conn, {
        "endpoint": "https://push.example.com/1",
        "keys": {"p256dh": "B" * 87, "auth": "a" * 22}, "label": "iPhone"})
    conn.commit()


def _session(conn) -> int:
    count = conn.execute("SELECT count(*) AS n FROM machines").fetchone()["n"]
    mid, _ = make_machine(conn, f"m{count}")
    sid = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
        "VALUES (%s, 'platform', '/x', 'needs_input', 't') RETURNING id", (mid,),
    ).fetchone()["id"]
    conn.commit()
    return sid


def _note(conn, kind, session_id=None) -> int:
    nid, _ = db.insert_notification(conn, "T", "x", kind=kind, session_id=session_id)
    conn.commit()
    return nid


def _report(conn, ids, token=PANEL_TOKEN):
    return call(conn, "PUT", PATH, token, {"session_ids": ids})


def _stored(conn, nid, column):
    value = conn.execute(f"SELECT {column} FROM notifications WHERE id = %s",
                         (nid,)).fetchone()[column]
    conn.rollback()
    return value


def test_a_watched_sessions_notice_is_silent_on_telegram_and_not_pushed(conn):
    watched, other = _session(conn), _session(conn)
    assert _report(conn, [watched]) == (200, {"ok": True})
    mine = _note(conn, "needs_input", watched)
    theirs = _note(conn, "needs_input", other)
    now = datetime.now(UTC)
    first = outbox.claim(conn, now)
    assert (first["id"], first["silent"]) == (mine, True)
    second = outbox.claim(conn, now)
    assert (second["id"], second["silent"]) == (theirs, False)
    conn.commit()
    # The stored flag stays the builder's; only the claim's answer is silent.
    assert _stored(conn, mine, "silent") is False
    pushed = outbox.push_claim(conn, now)
    assert pushed["notification"]["id"] == theirs
    conn.commit()
    assert _stored(conn, mine, "push_done_at") is not None


def test_every_session_kind_goes_silent_and_never_off(conn):
    sid = _session(conn)
    presence.report([sid], T0)
    settings = tgsettings.load(conn)
    for kind in tgsettings.WATCHABLE:
        row = {"kind": kind, "silent": False, "session_id": sid}
        assert tgsettings.effective(row, settings, T0) == "silent", kind
    settings["kinds"]["report"] = "off"
    row = {"kind": "report", "silent": False, "session_id": sid}
    assert tgsettings.effective(row, settings, T0) == "off"
    assert tgsettings.WATCHABLE == {"needs_input", "failed", "report", "paused", "pr"}


def test_machine_and_other_kinds_are_never_quieted(conn):
    sid = _session(conn)
    presence.report([sid], T0)
    settings = tgsettings.load(conn)
    settings["kinds"] = dict.fromkeys(tgsettings.KINDS, "normal")
    for kind in [*sorted(set(tgsettings.KINDS) - tgsettings.WATCHABLE), None]:
        row = {"kind": kind, "silent": False, "session_id": sid}
        assert tgsettings.effective(row, settings, T0) == "send", kind
    # A watched session never quiets a notice of no session.
    row = {"kind": "failed", "silent": False, "session_id": None}
    assert tgsettings.effective(row, settings, T0) == "send"


def test_presence_lapses_after_the_ttl(conn):
    sid = _session(conn)
    presence.report([sid], T0)
    edge = T0 + timedelta(seconds=presence.TTL_SECONDS)
    assert presence.watched(sid, edge - timedelta(seconds=1))
    assert not presence.watched(sid, edge)
    row = {"kind": "needs_input", "silent": False, "session_id": sid}
    assert tgsettings.effective(row, tgsettings.load(conn), edge) == "send"


def test_each_report_replaces_the_set(conn):
    a, b = _session(conn), _session(conn)
    presence.report([a, b], T0)
    assert presence.watched(a, T0) and presence.watched(b, T0)
    presence.report([b], T0)
    assert not presence.watched(a, T0) and presence.watched(b, T0)
    assert _report(conn, [])[0] == 200
    assert not presence.watched(b, datetime.now(UTC))


def test_the_route_answers_only_the_panel(conn):
    sid = _session(conn)
    assert _report(conn, [sid], TELEGRAM_TOKEN) == (403, {"detail": auth.PANEL_ONLY})
    _, machine = make_machine(conn, "mac")
    assert _report(conn, [sid], machine) == (403, {"detail": "owner scope required"})
    assert _report(conn, [sid], None)[0] == 401
    assert not presence.watched(sid, datetime.now(UTC))


@pytest.mark.parametrize("body", [
    {}, {"session_ids": None}, {"session_ids": "1"}, {"session_ids": [0]},
    {"session_ids": [True]}, {"session_ids": [1.0]}, {"session_ids": ["1"]},
    {"session_ids": [2**31]}, {"session_ids": list(range(1, presence.MAX_SESSIONS + 2))},
])
def test_a_bad_report_is_400_and_changes_nothing(conn, body):
    presence.report([7], T0)
    status, answer = call(conn, "PUT", PATH, PANEL_TOKEN, body)
    assert status == 400 and answer["detail"]
    assert presence.watched(7, T0)


def test_the_owner_can_turn_the_watched_quiet_off(conn):
    sid = _session(conn)
    presence.report([sid], T0)
    row = {"kind": "needs_input", "silent": False, "session_id": sid}
    status, body = call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN,
                        {"watching": False})
    assert status == 200 and body["settings"]["watching"] is False
    assert tgsettings.effective(row, tgsettings.load(conn), T0) == "send"
    status, body = call(conn, "PUT", "/api/telegram/settings", TELEGRAM_TOKEN,
                        {"watching": True})
    assert status == 200 and body["settings"]["watching"] is True
    assert tgsettings.effective(row, tgsettings.load(conn), T0) == "silent"
