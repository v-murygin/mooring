import hashlib
import logging
import threading
import time
from datetime import timedelta

import psycopg
import pytest
from helpers import (
    BOT_TOKEN,
    PANEL_TOKEN,
    SECRET_KEY,
    TELEGRAM_TOKEN,
    call,
    make_machine,
    save_bot,
)
from psycopg.rows import dict_row

from wm_core import http, machines, telegram_bot, telegram_chats

TITLE = "Owner Name (@owner)"


@pytest.fixture(autouse=True)
def bot(conn, monkeypatch):
    monkeypatch.setenv("WM_SECRET_KEY", SECRET_KEY)
    monkeypatch.setattr(telegram_bot, "_env_status", None)
    monkeypatch.setattr(telegram_chats, "_failed", telegram_chats.deque())
    assert save_bot(conn)[0] == 200


def mint(conn, chat_id: int, title: str = TITLE) -> tuple[int, dict]:
    return call(conn, "POST", "/api/telegram/link-codes", TELEGRAM_TOKEN,
                {"chat_id": chat_id, "title": title})


def link(conn, code: str) -> tuple[int, dict]:
    return call(conn, "POST", "/api/telegram/chats/link", PANEL_TOKEN, {"code": code})


def at(conn, fn, *args) -> tuple[int, dict]:
    """Run a module function at a chosen time, committing like the router does."""
    try:
        answer = fn(conn, *args)
    except http.HttpError as err:
        conn.rollback()
        return err.status, {"detail": err.detail}
    conn.commit()
    return 200, answer


def open_codes(conn, chat_id: int, now) -> int:
    return conn.execute(
        "SELECT count(*) AS n FROM telegram_link_codes WHERE chat_id = %s AND expires_at > %s",
        (chat_id, now),
    ).fetchone()["n"]


def test_code_caps(conn):
    t0 = http.utcnow()
    rate = (429, {"detail": telegram_chats.RATE_TEXT})

    def mint_at(chat_id, seconds):
        return at(conn, telegram_chats.mint_code, chat_id, TITLE, t0 + timedelta(seconds=seconds))

    status, first = mint_at(1001, 0)
    assert status == 200
    assert mint_at(1001, 30) == rate
    status, second = mint_at(1001, 61)
    assert status == 200 and second["code"] != first["code"]
    assert open_codes(conn, 1001, t0 + timedelta(seconds=62)) == 1
    assert at(conn, telegram_chats.link, first["code"], t0 + timedelta(seconds=62))[0] == 400
    assert mint_at(1001, 122)[0] == 200
    assert mint_at(1001, 183) == rate
    assert mint_at(1001, 3700)[0] == 200

    later = 3 * 3600
    for chat_id in range(2000, 2020):
        assert mint_at(chat_id, later)[0] == 200, chat_id
    assert mint_at(2020, later) == rate
    assert mint_at(2000, later + 61)[0] == 200
    assert mint_at(2020, later + 601)[0] == 200


def test_mint_needs_an_unlinked_chat_and_a_bot(conn):
    _, minted = mint(conn, 1001)
    assert link(conn, minted["code"])[0] == 200
    assert mint(conn, 1001) == (409, {"detail": "This chat is already linked"})
    assert mint(conn, 1002, " ") == (400, {"detail": "title must be a non-empty string"})
    assert mint(conn, "1002") == (400, {"detail": "chat_id must be a chat id"})
    call(conn, "DELETE", "/api/telegram/bot", PANEL_TOKEN)
    assert mint(conn, 1002) == (409, {"detail": "No bot is configured"})


def test_code_expires_after_10_min(conn):
    t0 = http.utcnow()
    _, kept = at(conn, telegram_chats.mint_code, 1001, TITLE, t0)
    _, lapsed = at(conn, telegram_chats.mint_code, 1002, TITLE, t0)
    assert kept["expires_at"] == t0 + timedelta(minutes=10)
    assert at(conn, telegram_chats.link, kept["code"], t0 + timedelta(seconds=599)) == (
        200, {"chat_id": 1001, "title": TITLE})
    assert at(conn, telegram_chats.link, lapsed["code"], t0 + timedelta(seconds=600)) == (
        400, {"detail": telegram_chats.INVALID_CODE})


def test_code_single_use(conn):
    status, minted = mint(conn, 1001)
    assert status == 201
    assert machines.normalize_code(minted["code"]) != minted["code"]
    assert link(conn, minted["code"]) == (200, {"chat_id": 1001, "title": TITLE})
    assert link(conn, minted["code"]) == (400, {"detail": telegram_chats.INVALID_CODE})
    assert call(conn, "GET", "/api/telegram/chats", PANEL_TOKEN)[1]["chats"] == [
        {"chat_id": 1001, "title": TITLE, "muted": False, "refusing": False,
         "linked_at": conn.execute("SELECT linked_at FROM telegram_chats").fetchone()[
             "linked_at"]},
    ]


def test_codes_stored_only_hashed(conn):
    _, minted = mint(conn, 1001)
    bare = minted["code"].replace("-", "")
    assert len(bare) == 8 and set(bare) <= set(machines.PAIR_ALPHABET)
    rows = conn.execute(
        "SELECT code_sha256, row_to_json(c)::text AS j FROM telegram_link_codes c").fetchall()
    assert [r["code_sha256"] for r in rows] == [hashlib.sha256(bare.encode()).hexdigest()]
    assert bare not in rows[0]["j"] and minted["code"] not in rows[0]["j"]


def test_ten_failed_links_an_hour_then_429(conn):
    t0 = http.utcnow()
    _, minted = at(conn, telegram_chats.mint_code, 1001, TITLE, t0)
    for n in range(10):
        wrong = ["AAAA-AAAA", "nonsense", "", "ABCD-EFG1"][n % 4]
        assert link(conn, wrong) == (400, {"detail": telegram_chats.INVALID_CODE}), n
    assert link(conn, minted["code"]) == (429, {"detail": telegram_chats.TOO_MANY_TRIES})
    assert link(conn, 42) == (400, {"detail": "code must be a string"})
    an_hour_on = http.utcnow() + timedelta(hours=1, seconds=1)
    _, fresh = at(conn, telegram_chats.mint_code, 1001, TITLE, an_hour_on)
    assert at(conn, telegram_chats.link, fresh["code"], an_hour_on)[0] == 200


def test_failed_link_cap_holds_under_concurrent_tries(conn, _database):
    tries = 30
    barrier = threading.Barrier(tries)
    statuses = []

    def wrong_code():
        with psycopg.connect(_database, row_factory=dict_row) as own:
            barrier.wait()
            statuses.append(call(own, "POST", "/api/telegram/chats/link", PANEL_TOKEN,
                                 {"code": "AAAA-AAAA"})[0])

    threads = [threading.Thread(target=wrong_code) for _ in range(tries)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(statuses) == [400] * 10 + [429] * 20


def test_a_valid_code_does_not_use_up_a_try(conn):
    for _ in range(9):
        assert link(conn, "AAAA-AAAA")[0] == 400
    for chat_id in (1001, 1002):
        _, minted = mint(conn, chat_id)
        assert link(conn, minted["code"])[0] == 200
    assert link(conn, "AAAA-AAAA")[0] == 400
    assert link(conn, "AAAA-AAAA") == (429, {"detail": telegram_chats.TOO_MANY_TRIES})


def notices(conn) -> list[tuple]:
    rows = conn.execute(
        "SELECT chat_id, title, text FROM notifications ORDER BY id").fetchall()
    return [(r["chat_id"], r["title"], r["text"]) for r in rows]


def test_link_mute_unlink_queue_notices_to_that_chat_only(conn):
    for chat_id in (1001, 1002):
        _, minted = mint(conn, chat_id)
        assert link(conn, minted["code"])[0] == 200
    linked = ("✅ Linked to Mooring · this chat",
              "Notices arrive here. Send /help to see what you can do.")
    assert notices(conn) == [(1001, *linked), (1002, *linked)]
    # the owner just linked it: no sound
    assert {r["silent"] for r in conn.execute("SELECT silent FROM notifications")} == {True}

    status, row = call(conn, "PATCH", "/api/telegram/chats/1001", PANEL_TOKEN, {"muted": True})
    assert status == 200 and row["muted"] is True
    chats = call(conn, "GET", "/api/telegram/config", TELEGRAM_TOKEN)[1]["chats"]
    assert chats == [{"chat_id": 1001, "muted": True}, {"chat_id": 1002, "muted": False}]
    assert call(conn, "PATCH", "/api/telegram/chats/1001", PANEL_TOKEN, {"muted": "yes"}) == (
        400, {"detail": "muted must be a boolean"})
    assert call(conn, "PATCH", "/api/telegram/chats/-77", PANEL_TOKEN, {"muted": True}) == (
        404, {"detail": "This chat is not linked"})
    assert len(notices(conn)) == 2

    assert call(conn, "DELETE", "/api/telegram/chats/1001", PANEL_TOKEN) == (200, {"ok": True})
    unlinked = ("ℹ️ Unlinked from Mooring · this chat", "Send /start to link it again.")
    assert notices(conn)[2:] == [(1001, *unlinked)]
    assert [c["chat_id"] for c in call(conn, "GET", "/api/telegram/chats", PANEL_TOKEN)[1][
        "chats"]] == [1002]
    assert call(conn, "DELETE", "/api/telegram/chats/1001", PANEL_TOKEN) == (200, {"ok": True})
    assert len(notices(conn)) == 3
    assert call(conn, "DELETE", f"/api/telegram/chats/{2**63}", PANEL_TOKEN)[0] == 404
    assert call(conn, "DELETE", "/api/telegram/chats/" + "9" * 25, PANEL_TOKEN)[0] == 404

    notice_id = telegram_chats.notice_to(conn, 1002, "Title", "Text")
    conn.commit()
    assert notices(conn)[-1] == (1002, "Title", "Text")
    assert isinstance(notice_id, int)


@pytest.mark.parametrize("typed", ["{bare}", "{lower}", "{low_a}-{low_b}", " {code} "])
def test_dash_and_case_optional_in_the_code(conn, typed):
    _, minted = mint(conn, 1001)
    code = minted["code"]
    bare = code.replace("-", "")
    entry = typed.format(bare=bare, lower=bare.lower(), low_a=bare[:4].lower(),
                         low_b=bare[4:].lower(), code=code)
    assert link(conn, entry) == (200, {"chat_id": 1001, "title": TITLE})


def test_log_lines_carry_no_code_title_or_token(conn, caplog):
    caplog.set_level(logging.DEBUG)
    _, minted = mint(conn, 1001)
    link(conn, minted["code"])
    link(conn, "WRONG-CODE")
    call(conn, "PATCH", "/api/telegram/chats/1001", PANEL_TOKEN, {"muted": True})
    call(conn, "PATCH", "/api/telegram/chats/1001", PANEL_TOKEN, {"muted": False})
    call(conn, "DELETE", "/api/telegram/chats/1001", PANEL_TOKEN)
    call(conn, "DELETE", "/api/telegram/bot", PANEL_TOKEN)
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [
        "telegram chat linked: 1001 by panel",
        "telegram chat muted: 1001",
        "telegram chat unmuted: 1001",
        "telegram chat unlinked: 1001 by panel",
        "telegram bot removed",
    ]
    text = caplog.text
    for secret in (minted["code"], minted["code"].replace("-", ""), TITLE, "Owner",
                   BOT_TOKEN.split(":")[1]):
        assert secret not in text


def _waits_on_a_lock(watch, pid: int) -> None:
    for _ in range(100):
        row = watch.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s",
                            (pid,)).fetchone()
        if row and row["wait_event_type"] == "Lock":
            return
        time.sleep(0.05)
    raise AssertionError(f"backend {pid} never waited on a lock")


def test_linking_and_unlinking_one_chat_at_once_never_deadlock(conn, _database):
    # a code minted while the chat was being linked outlives that link
    _, minted = mint(conn, 1001)
    conn.execute("INSERT INTO telegram_chats (chat_id, title, linked_by) "
                 "VALUES (1001, 't', 'panel')")
    telegram_chats.notice_to(conn, 1001, "T", "x")
    conn.commit()
    holder = psycopg.connect(_database, row_factory=dict_row)
    watch = psycopg.connect(_database, row_factory=dict_row, autocommit=True)
    unlinking = psycopg.connect(_database, row_factory=dict_row)
    linking = psycopg.connect(_database, row_factory=dict_row)
    out = {}

    def run(name, own, fn, *args):
        try:
            fn(own, *args)
            own.commit()
            out[name] = "ok"
        except http.HttpError as err:
            own.rollback()
            out[name] = err.status
        except psycopg.Error as err:
            own.rollback()
            out[name] = type(err).__name__

    try:
        # the chat's open delivery held, so the unlink waits with the chat locked
        holder.execute("SELECT 1 FROM notification_deliveries WHERE chat_id = 1001 FOR UPDATE")
        threads = [
            threading.Thread(target=run, args=("unlink", unlinking, telegram_chats.unlink, 1001)),
            threading.Thread(target=run, args=("link", linking, telegram_chats.link,
                                               minted["code"], http.utcnow())),
        ]
        threads[0].start()
        _waits_on_a_lock(watch, unlinking.info.backend_pid)
        threads[1].start()
        _waits_on_a_lock(watch, linking.info.backend_pid)
        holder.rollback()
        for thread in threads:
            thread.join(10)
    finally:
        for own in (holder, watch, unlinking, linking):
            own.close()
    assert out == {"unlink": "ok", "link": 400}
    assert conn.execute("SELECT count(*) AS n FROM telegram_chats").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM telegram_link_codes").fetchone()["n"] == 0


def test_unlink_drops_that_chats_topics_only(conn):
    for chat_id in (1001, 1002):
        _, minted = mint(conn, chat_id)
        assert link(conn, minted["code"])[0] == 200
    mid = conn.execute("SELECT id FROM machines LIMIT 1").fetchone()
    mid = mid["id"] if mid else make_machine(conn, "m1")[0]
    sid = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by, last_activity_at) "
        "VALUES (%s, 'platform', '/w', 'running', 'test', now()) RETURNING id", (mid,),
    ).fetchone()["id"]
    for chat_id, topic in ((1001, 11), (1002, 12)):
        conn.execute(
            "INSERT INTO telegram_topics (chat_id, session_id, message_thread_id) "
            "VALUES (%s, %s, %s)", (chat_id, sid, topic),
        )
    conn.commit()
    assert call(conn, "DELETE", "/api/telegram/chats/1001", PANEL_TOKEN) == (200, {"ok": True})
    rows = conn.execute("SELECT chat_id, message_thread_id FROM telegram_topics").fetchall()
    assert [(r["chat_id"], r["message_thread_id"]) for r in rows] == [(1002, 12)]
