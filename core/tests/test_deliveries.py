import threading
import time

import psycopg
import pytest
from helpers import BOT_TOKEN, PANEL_TOKEN, SECRET_KEY, TELEGRAM_TOKEN, call, save_bot

from wm_core import db, deliveries, telegram_bot, telegram_chats

OTHER_TOKEN = "987654321:BBHotherTokenValue_9876543210-zyxwvut"


@pytest.fixture(autouse=True)
def secret_key(monkeypatch):
    monkeypatch.setenv("WM_SECRET_KEY", SECRET_KEY)
    monkeypatch.setattr(telegram_bot, "_env_status", None)
    monkeypatch.setattr(telegram_chats, "_failed", telegram_chats.deque())


def linked(conn, chat_id: int, *, muted: bool = False) -> None:
    conn.execute(
        "INSERT INTO telegram_chats (chat_id, title, muted, linked_by) VALUES (%s, 't', %s, 'panel')",
        (chat_id, muted),
    )
    conn.commit()


def notice(conn, **kw) -> int:
    nid, _ = db.insert_notification(conn, "T", "x", **kw)
    conn.commit()
    return nid


def chats_of(conn, nid: int) -> list[int]:
    rows = conn.execute(
        "SELECT chat_id FROM notification_deliveries WHERE notification_id = %s ORDER BY chat_id",
        (nid,),
    ).fetchall()
    conn.rollback()
    return [r["chat_id"] for r in rows]


def open_deliveries(conn) -> list[tuple[int, int]]:
    rows = conn.execute(
        "SELECT notification_id, chat_id FROM notification_deliveries "
        "WHERE delivered_at IS NULL AND refused_at IS NULL ORDER BY notification_id, chat_id"
    ).fetchall()
    conn.rollback()
    return [(r["notification_id"], r["chat_id"]) for r in rows]


def suppressed(conn, nid: int, chat_id: int) -> bool:
    row = conn.execute(
        "SELECT delivered_at, suppressed_at FROM notification_deliveries "
        "WHERE notification_id = %s AND chat_id = %s",
        (nid, chat_id),
    ).fetchone()
    conn.rollback()
    return row["suppressed_at"] is not None and row["delivered_at"] == row["suppressed_at"]


def claim_all(conn) -> list[tuple[int, int]]:
    claimed = []
    while True:
        row = call(conn, "POST", "/api/outbox/claim", TELEGRAM_TOKEN)[1]["notification"]
        if row is None:
            return claimed
        claimed.append((row["id"], row["chat_id"]))


def test_a_notice_gets_one_delivery_per_linked_unmuted_chat(conn):
    assert chats_of(conn, notice(conn)) == []
    linked(conn, 1001)
    linked(conn, 1002)
    linked(conn, 1003, muted=True)
    nid = notice(conn)
    assert chats_of(conn, nid) == [1001, 1002]
    assert deliveries.targets(conn) == [1001, 1002]
    # a dedupe hit makes no second set
    first = notice(conn, dedupe_key="k")
    assert notice(conn, dedupe_key="k") == first
    assert chats_of(conn, first) == [1001, 1002]


def test_a_targeted_notice_goes_to_its_chat_only(conn):
    linked(conn, 1001)
    linked(conn, 1002)
    linked(conn, 1003, muted=True)
    assert chats_of(conn, notice(conn, chat_id=1002)) == [1002]
    assert chats_of(conn, notice(conn, chat_id=1003)) == [1003]
    assert chats_of(conn, notice(conn, chat_id=4444)) == []


def test_a_chat_linked_later_gets_no_older_notice(conn):
    linked(conn, 1001)
    older = notice(conn)
    linked(conn, 1002)
    newer = notice(conn)
    assert chats_of(conn, older) == [1001]
    assert chats_of(conn, newer) == [1001, 1002]
    assert claim_all(conn) == [(older, 1001), (newer, 1001), (newer, 1002)]


def test_unlinking_a_chat_drops_its_undelivered_deliveries(conn):
    linked(conn, 1001)
    linked(conn, 1002)
    nid = notice(conn)
    assert call(conn, "DELETE", "/api/telegram/chats/1001", PANEL_TOKEN) == (200, {"ok": True})
    assert suppressed(conn, nid, 1001)
    unlink_notice = conn.execute(
        "SELECT id FROM notifications WHERE chat_id = 1001").fetchone()["id"]
    conn.rollback()
    # the chat's own unlink notice is queued before the row goes, and is kept
    assert open_deliveries(conn) == [(nid, 1002), (unlink_notice, 1001)]
    after = notice(conn)
    assert chats_of(conn, after) == [1002]
    assert claim_all(conn) == [(nid, 1002), (unlink_notice, 1001), (after, 1002)]


def test_muting_drops_open_and_skips_new_notices(conn):
    linked(conn, 1001)
    linked(conn, 1002)
    nid = notice(conn)
    status, row = call(conn, "PATCH", "/api/telegram/chats/1001", PANEL_TOKEN, {"muted": True})
    assert status == 200 and row["muted"] is True
    assert suppressed(conn, nid, 1001)
    muted = notice(conn)
    assert chats_of(conn, muted) == [1002]
    assert call(conn, "PATCH", "/api/telegram/chats/1001", PANEL_TOKEN, {"muted": False})[0] == 200
    unmuted = notice(conn)
    assert chats_of(conn, unmuted) == [1001, 1002]
    assert open_deliveries(conn) == [(nid, 1002), (muted, 1002), (unmuted, 1001), (unmuted, 1002)]


@pytest.mark.parametrize("change", [
    lambda c: telegram_chats.set_muted(c, 1001, True),
    lambda c: telegram_chats.unlink(c, 1001),
    telegram_bot._drop_chats,
], ids=["mute", "unlink", "another bot"])
def test_a_notice_queued_during_the_change_waits_and_leaves_the_chat_out(conn, _database, change):
    linked(conn, 1001)
    changing = psycopg.connect(_database, row_factory=psycopg.rows.dict_row)
    queued = {}

    def queue():
        with psycopg.connect(_database, row_factory=psycopg.rows.dict_row) as other:
            queued["id"], _ = db.insert_notification(other, "T", "x")
            other.commit()

    try:
        change(changing)
        sender = threading.Thread(target=queue)
        sender.start()
        time.sleep(0.3)
        changing.commit()
        sender.join(5)
    finally:
        changing.close()
    assert chats_of(conn, queued["id"]) == []


def test_switching_bot_drops_every_open_delivery(conn):
    assert save_bot(conn)[0] == 200
    linked(conn, 1001)
    linked(conn, 1002)
    nid = notice(conn)
    # a token of the same bot keeps the chats and what they still have to get
    assert save_bot(conn, BOT_TOKEN)[0] == 200
    assert open_deliveries(conn) == [(nid, 1001), (nid, 1002)]
    assert save_bot(conn, OTHER_TOKEN, "newbot")[0] == 200
    assert open_deliveries(conn) == []
    assert suppressed(conn, nid, 1001) and suppressed(conn, nid, 1002)
    assert chats_of(conn, notice(conn)) == []
    linked(conn, 1003)
    kept = notice(conn)
    assert call(conn, "DELETE", "/api/telegram/bot", PANEL_TOKEN)[0] == 200
    assert suppressed(conn, kept, 1003)
    assert open_deliveries(conn) == [] and claim_all(conn) == []


def _session(conn) -> int:
    mid = conn.execute(
        "INSERT INTO machines (name, state) VALUES ('m', 'active') RETURNING id"
    ).fetchone()["id"]
    return conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
        "VALUES (%s, 'platform', '/x', 'needs_input', 't') RETURNING id",
        (mid,),
    ).fetchone()["id"]


def test_import_backfills_undelivered_notices_and_prompts(conn):
    chat = 5550001
    # a live database: its prompts are still keyed on the message alone
    conn.execute("ALTER TABLE telegram_prompts DROP CONSTRAINT telegram_prompts_pkey")
    conn.execute("ALTER TABLE telegram_prompts ALTER COLUMN chat_id DROP NOT NULL")
    conn.execute("ALTER TABLE telegram_prompts ADD PRIMARY KEY (telegram_message_id)")
    sid = _session(conn)
    sent = notice(conn, session_id=sid)
    conn.execute("UPDATE notifications SET delivered_at = now(), telegram_message_id = 500 "
                 "WHERE id = %s", (sent,))
    waiting = notice(conn)
    refused = notice(conn)
    conn.execute("UPDATE notifications SET refused_at = now() WHERE id = %s", (refused,))
    elsewhere = notice(conn, chat_id=chat + 1)
    conn.execute("INSERT INTO telegram_prompts (telegram_message_id, session_id, marker_id) "
                 "VALUES (501, %s, 3)", (sid,))
    conn.commit()

    assert call(conn, "POST", "/api/telegram/import", TELEGRAM_TOKEN,
                {"token": BOT_TOKEN, "chat_id": chat, "chat_title": "Owner"})[0] == 201
    assert open_deliveries(conn) == [(waiting, chat)]
    assert chats_of(conn, refused) == [] and chats_of(conn, elsewhere) == []
    assert conn.execute("SELECT chat_id FROM telegram_prompts").fetchone()["chat_id"] == chat
    conn.rollback()
    # a reply to a message sent before the import still finds its session
    status, target = call(conn, "GET", f"/api/telegram/messages/{chat}/500", TELEGRAM_TOKEN)
    assert (status, target["session_id"], target["other_prompt"]) == (200, sid, None)
    status, target = call(conn, "GET", f"/api/telegram/messages/{chat}/501", TELEGRAM_TOKEN)
    assert (status, target["other_prompt"]) == (200, {"marker_id": 3})
    assert claim_all(conn) == [(waiting, chat)]
    # a new prompt is stored under the old key too
    assert call(conn, "POST", "/api/telegram/prompts", TELEGRAM_TOKEN,
                {"chat_id": chat, "telegram_message_id": 502, "session_id": sid,
                 "marker_id": 4})[0] == 201
    status, target = call(conn, "GET", f"/api/telegram/messages/{chat}/502", TELEGRAM_TOKEN)
    assert (status, target["other_prompt"]) == (200, {"marker_id": 4})
    # the repeat import changes nothing
    assert call(conn, "POST", "/api/telegram/import", TELEGRAM_TOKEN,
                {"token": BOT_TOKEN, "chat_id": chat, "chat_title": "Owner"})[0] == 200
    assert chats_of(conn, waiting) == [chat]
    assert deliveries.backfill(conn, chat) == 0
