import base64
import hashlib
import json
import logging
import os
import threading
from datetime import UTC, datetime, timedelta

import psycopg
from helpers import PANEL_TOKEN, assert_other_machine_refused, call, make_machine
from psycopg.rows import dict_row

from wm_core import machines, sessions

# Route handlers stamp ctx.now from the real clock, so codes minted at NOW must still be live.
NOW = datetime.now(UTC).replace(microsecond=0)
BOOT = "2026-11-20T08:00:00+00:00"
BEAT = {
    "agent_version": "0.1.0",
    "cswap_version": "0.29.0",
    "pid": 4321,
    "boot_time": BOOT,
    "roots": ["/Users/x"],
    "sessions": [],
}


def row(conn, machine_id: int) -> dict:
    found = conn.execute("SELECT * FROM machines WHERE id = %s", (machine_id,)).fetchone()
    conn.rollback()
    return found


def _paired(conn, name: str) -> tuple[int, str]:
    code = machines.create_machine(conn, name, NOW)["code"]
    paired = machines.pair(conn, code, f"{name}.local", "0.1.0", NOW)
    conn.commit()
    return paired["machine_id"], paired["token"]


def _pair_body(code: str) -> dict:
    return {"code": code, "hostname": "h", "agent_version": "0.1.0"}


def test_pair_mints_a_token_once_and_stores_only_its_hash(conn):
    created = machines.create_machine(conn, "Mac Studio", NOW)
    assert len(created["code"]) == 8 and set(created["code"]) <= set(machines.PAIR_ALPHABET)
    paired = machines.pair(conn, created["code"], "studio.local", "0.1.0", NOW)
    assert paired["machine_id"] == created["machine_id"]
    assert len(base64.urlsafe_b64decode(paired["token"] + "==")) == 32
    row = conn.execute("SELECT * FROM machines WHERE id = %s", (paired["machine_id"],)).fetchone()
    assert row["state"] == "active" and row["pair_code_sha256"] is None
    assert row["token_sha256"] == hashlib.sha256(paired["token"].encode()).hexdigest()
    assert paired["token"] not in json.dumps(row, default=str)
    assert row["hostname"] == "studio.local" and row["agent_version"] == "0.1.0"
    assert machines.machine_for_token(conn, paired["token"]) == paired["machine_id"]
    assert machines.pair(conn, created["code"], "studio.local", "0.1.0", NOW) is None  # single use


def test_pair_code_is_case_insensitive_and_ignores_spaces_and_dashes(conn):
    code = machines.create_machine(conn, "MacBook", NOW)["code"]
    conn.commit()
    loose = f" {code[:4].lower()}-{code[4:].lower()} "
    assert machines.normalize_code(loose) == code
    status, body = call(conn, "POST", "/api/machines/pair", None,
                        {"code": loose, "hostname": "mb", "agent_version": "0.1.0"})
    assert status == 200 and set(body) == {"machine_id", "token"}


def test_wrong_used_and_expired_codes_all_answer_the_same_403(conn):
    used = machines.create_machine(conn, "A", NOW)["code"]
    machines.pair(conn, used, "a", "0.1.0", NOW)
    expired = machines.create_machine(conn, "B", NOW - timedelta(seconds=601))["code"]
    conn.commit()
    answers = [call(conn, "POST", "/api/machines/pair", None, _pair_body(c))
               for c in (used, expired, "AAAAAAAA", "O0I1O0I1", "SHORT", "")]
    assert all(a == (403, {"detail": "Pair code not valid"}) for a in answers)
    for bad in ({"code": 12345678, "hostname": "h", "agent_version": "0.1.0"},
                {"code": "AAAAAAAA", "hostname": None, "agent_version": "0.1.0"},
                {"code": "AAAAAAAA", "hostname": "h"}):
        assert call(conn, "POST", "/api/machines/pair", None, bad)[0] == 400


def test_a_code_pairs_exactly_once_under_two_concurrent_calls(conn):
    created = machines.create_machine(conn, "Racer", NOW)
    conn.commit()
    barrier = threading.Barrier(2)
    results = []

    def attempt():
        with psycopg.connect(os.environ["WM_TEST_DSN"], row_factory=dict_row) as own:
            barrier.wait()
            results.append(machines.pair(own, created["code"], "r", "0.1.0", NOW))
            own.commit()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [r for r in results if r is not None]
    assert len(results) == 2 and len(winners) == 1
    stored = row(conn, created["machine_id"])
    assert stored["token_sha256"] == hashlib.sha256(winners[0]["token"].encode()).hexdigest()


def test_remove_revokes_the_token_and_keeps_sessions(conn):
    machine_id, token = _paired(conn, "Old Mac")
    session_id = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
        "VALUES (%s, 'platform', '/w', 'idle', 'panel') RETURNING id", (machine_id,)
    ).fetchone()["id"]
    conn.commit()
    before = conn.execute("SELECT * FROM sessions WHERE id = %s", (session_id,)).fetchone()
    conn.rollback()
    assert call(conn, "GET", "/api/machine/whoami", token)[0] == 200
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN) == (200, {"ok": True})
    assert machines.machine_for_token(conn, token) is None
    after = conn.execute("SELECT * FROM sessions WHERE id = %s", (session_id,)).fetchone()
    conn.rollback()
    assert after == before
    stored = row(conn, machine_id)
    assert stored["state"] == "removed" and stored["token_sha256"] is None
    assert call(conn, "GET", "/api/machine/whoami", token)[0] == 401
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN)[0] == 404
    listed = call(conn, "GET", "/api/machines", PANEL_TOKEN)[1]["machines"]
    assert machine_id not in [m["id"] for m in listed]


def test_name_reuse_resets_a_pairing_or_removed_row_and_refuses_an_active_one(conn):
    status, first = call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Spare"})
    assert status == 201 and set(first) == {"machine_id", "code", "expires_at"}
    status, again = call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Spare"})
    assert status == 201 and again["machine_id"] == first["machine_id"]
    assert again["code"] != first["code"]
    assert call(conn, "POST", "/api/machines/pair", None, _pair_body(first["code"]))[0] == 403

    machine_id, token = _paired(conn, "Studio")
    assert call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Studio"}) == (
        409, {"detail": "A paired machine already has this name"})
    assert machines.machine_for_token(conn, token) == machine_id

    conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
        "VALUES (%s, 'platform', '/w', 'ended', 'panel')", (machine_id,))
    conn.commit()
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN)[0] == 200
    status, rearmed = call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Studio"})
    assert status == 201 and rearmed["machine_id"] == machine_id
    assert row(conn, machine_id)["state"] == "pairing"
    status, paired = call(conn, "POST", "/api/machines/pair", None, _pair_body(rearmed["code"]))
    assert status == 200 and paired["machine_id"] == machine_id
    attached = conn.execute(
        "SELECT count(*) AS n FROM sessions WHERE machine_id = %s", (machine_id,)).fetchone()
    conn.rollback()
    assert attached["n"] == 1

    for bad in ({}, {"name": ""}, {"name": "   "}, {"name": 7}):
        assert call(conn, "POST", "/api/machines", PANEL_TOKEN, bad)[0] == 400


def test_rename_and_list_order_and_shape(conn):
    b_id, _ = _paired(conn, "Bravo")
    call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Alpha"})
    status, body = call(conn, "PATCH", f"/api/machines/{b_id}", PANEL_TOKEN, {"name": "Charlie"})
    assert status == 200 and body["machine"]["name"] == "Charlie"
    assert call(conn, "PATCH", f"/api/machines/{b_id}", PANEL_TOKEN, {"name": "Alpha"})[0] == 409
    assert call(conn, "PATCH", "/api/machines/9999", PANEL_TOKEN, {"name": "Zed"})[0] == 404
    assert call(conn, "PATCH", f"/api/machines/{b_id}", PANEL_TOKEN, {"name": ""})[0] == 400
    conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by) VALUES "
        "(%s, 'platform', '/w', 'idle', 'panel'), (%s, 'platform', '/w', 'running', 'panel'), "
        "(%s, 'platform', '/w', 'ended', 'panel')", (b_id, b_id, b_id))
    conn.commit()
    status, body = call(conn, "GET", "/api/machines", PANEL_TOKEN)
    assert status == 200
    listed = body["machines"]
    assert [m["name"] for m in listed] == ["Alpha", "Charlie"]
    assert [m["state"] for m in listed] == ["pairing", "active"]
    assert [m["non_ended_sessions"] for m in listed] == [0, 2]
    for m in listed:
        assert "token_sha256" not in m and "pair_code_sha256" not in m


def test_heartbeat_stores_accounts_only_when_sent(conn):
    machine_id, token = _paired(conn, "Beater")
    account = {"number": 2, "email": "a@example.com", "alias": "work", "active": True,
               "usage": {"five_hour": 12}, "login_expires_at": "2026-12-01T00:00:00+00:00",
               "unclaimedCredentials": "x", "extra": 1}
    first = {**BEAT, "accounts": {"active": 2, "accounts": [account], "auto_running": True},
             "recent_folders": ["/Users/x/work space"]}
    never = call(conn, "GET", "/api/machines", PANEL_TOKEN)[1]["machines"][0]
    assert (never["accounts"], never["cswap_auto"]) == (None, None)
    assert call(conn, "POST", "/api/machine/heartbeat", token, first) == (
        200, {"ok": True, "name": "Beater"})
    stored = row(conn, machine_id)
    sent = {"active": 2, "accounts": [{k: account[k] for k in (
        "number", "email", "alias", "active", "usage", "login_expires_at")}],
        "auto_running": True}
    assert stored["accounts"] == sent and "cswap_auto" not in stored
    assert "unclaimedCredentials" not in json.dumps(stored, default=str)
    assert stored["recent_folders"] == ["/Users/x/work space"]
    served = call(conn, "GET", "/api/machines", PANEL_TOKEN)[1]["machines"][0]
    assert (served["accounts"], served["cswap_auto"]) == (sent, True)
    first_seen = stored["last_seen_at"]

    second = {**BEAT, "agent_version": "0.1.1", "cswap_version": "0.30.0",
              "boot_time": "2026-11-20T09:00:00+00:00", "roots": ["/Users/x", "/srv"]}
    assert call(conn, "POST", "/api/machine/heartbeat", token, second)[0] == 200
    stored = row(conn, machine_id)
    assert stored["accounts"] == sent
    assert stored["recent_folders"] == ["/Users/x/work space"]
    assert stored["agent_version"] == "0.1.1" and stored["cswap_version"] == "0.30.0"
    assert stored["boot_time"] == datetime(2026, 11, 20, 9, tzinfo=UTC)
    assert stored["roots"] == ["/Users/x", "/srv"]
    assert stored["last_seen_at"] >= first_seen

    for bad in ({**BEAT, "pid": "1"}, {**BEAT, "boot_time": "yesterday"},
                {**BEAT, "boot_time": "2026-11-20T08:00:00"}, {**BEAT, "roots": "/"},
                {**BEAT, "sessions": [1]}, {**BEAT, "sessions": {}},
                {**BEAT, "agent_version": 1}, {**BEAT, "accounts": []},
                {**BEAT, "accounts": {"accounts": ["x"], "auto_running": True}},
                {**BEAT, "accounts": {"active": "2", "accounts": []}},
                {**BEAT, "recent_folders": [1]},
                {k: v for k, v in BEAT.items() if k != "sessions"}):
        assert call(conn, "POST", "/api/machine/heartbeat", token, bad)[0] == 400
    assert row(conn, machine_id)["agent_version"] == "0.1.1"


def test_heartbeat_passes_the_snapshot_and_boot_time_to_reconcile(conn, monkeypatch):
    machine_id, token = _paired(conn, "Snap")
    seen = []
    monkeypatch.setattr(sessions, "reconcile",
                        lambda c, mid, snap, boot, now: seen.append((mid, snap, boot, now)))
    assert call(conn, "POST", "/api/machine/heartbeat", token, {**BEAT, "sessions": None})[0] == 200
    snapshot = [{"session_id": 5, "generation": 1, "pane_dead": False, "exit_status": None,
                 "pane_pid": 99}]
    assert call(conn, "POST", "/api/machine/heartbeat", token,
                {**BEAT, "sessions": snapshot})[0] == 200
    assert [s[0] for s in seen] == [machine_id, machine_id]
    assert seen[0][1] is None and seen[1][1] == snapshot
    boot = seen[1][2]
    assert boot == datetime(2026, 11, 20, 8, tzinfo=UTC) and boot.tzinfo is not None
    assert seen[1][3].tzinfo is not None


def test_offline_after_60_seconds_is_computed_at_read_time(conn):
    machine_id, _ = _paired(conn, "Clock")
    assert machines.is_online(NOW - timedelta(seconds=59), NOW) is True
    assert machines.is_online(NOW - timedelta(seconds=61), NOW) is False
    assert machines.is_online(None, NOW) is False
    stored = row(conn, machine_id)
    never = machines.serialize_machine(stored, NOW)
    assert never["online"] is False and never["last_seen_age_seconds"] is None
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s",
                 (NOW - timedelta(seconds=59), machine_id))
    conn.commit()
    fresh = row(conn, machine_id)
    assert machines.serialize_machine(fresh, NOW)["online"] is True
    assert machines.serialize_machine(fresh, NOW)["last_seen_age_seconds"] == 59
    later = machines.serialize_machine(fresh, NOW + timedelta(seconds=2))
    assert later["online"] is False and later["last_seen_age_seconds"] == 61
    assert row(conn, machine_id) == fresh
    assert "token_sha256" not in never and "pair_code_sha256" not in never


def test_machine_routes_refuse_another_machine(conn):
    a_id, _ = make_machine(conn, "A")
    b_id, b_token = make_machine(conn, "B")
    status, _ = call(conn, "POST", "/api/machine/heartbeat", b_token,
                        {**BEAT, "machine_id": a_id, "agent_version": "9.9.9"})
    assert status == 200
    assert row(conn, a_id)["agent_version"] is None and row(conn, b_id)["agent_version"] == "9.9.9"
    assert call(conn, "GET", "/api/machine/whoami", b_token) == (200, {"machine_id": b_id, "name": "B"})
    assert call(conn, "POST", "/api/machine/watchdog-installed", b_token,
                {"installed": True, "machine_id": a_id}) == (200, {"has_watchdog": True})
    assert row(conn, a_id)["has_watchdog"] is False and row(conn, b_id)["has_watchdog"] is True
    for method, path in (("GET", "/api/machines"), ("POST", "/api/machines")):
        assert call(conn, method, path, b_token, {"name": "x"})[0] == 403  # a machine token is not owner/read
    for method, path in (("PATCH", f"/api/machines/{a_id}"), ("DELETE", f"/api/machines/{a_id}")):
        assert call(conn, method, path, b_token, {"name": "x"})[0] == 403
    status = assert_other_machine_refused(
        conn, "POST", lambda a: "/api/machine/heartbeat", lambda a: {**BEAT, "machine_id": a})
    assert status == 200


def test_rearming_a_removed_machine_forgets_what_its_last_agent_reported(conn):
    from wm_core import scheduler

    machine_id, token = _paired(conn, "Studio")
    beat = {**BEAT, "accounts": {"active": 1, "accounts": [], "auto_running": False},
            "recent_folders": ["/Users/x/w"]}
    assert call(conn, "POST", "/api/machine/heartbeat", token, beat)[0] == 200
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s",
                 (NOW - timedelta(days=3), machine_id))
    conn.commit()
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN)[0] == 200
    status, rearmed = call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Studio"})
    assert status == 201 and rearmed["machine_id"] == machine_id
    stored = row(conn, machine_id)
    for key in ("last_seen_at", "boot_time", "hostname", "agent_version", "cswap_version",
                "accounts"):
        assert stored[key] is None, key
    assert (stored["roots"], stored["recent_folders"]) == ([], [])
    assert call(conn, "POST", "/api/machines/pair", None, _pair_body(rearmed["code"]))[0] == 200
    # Paired but not yet heard from: no "not responding" before its first heartbeat.
    state = {"watch_since": NOW - timedelta(hours=1), "watch_last": NOW - timedelta(seconds=15)}
    scheduler.run_tick(conn, NOW, state, lambda _m: None)
    conn.commit()
    assert conn.execute("SELECT count(*) AS n FROM notifications").fetchone()["n"] == 0


def test_a_nul_byte_is_a_400_on_every_machine_route(conn):
    machine_id, token = _paired(conn, "Nul")
    for body in ({**BEAT, "agent_version": "0.1\x00"}, {**BEAT, "roots": ["/a\x00"]},
                 {**BEAT, "recent_folders": ["/a\x00"]},
                 {**BEAT, "accounts": {"accounts": [{"email": "a\x00"}]}},
                 {**BEAT, "sessions": [{"x\x00": 1}]}):
        assert call(conn, "POST", "/api/machine/heartbeat", token, body)[0] == 400
    assert call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "a\x00"})[0] == 400
    assert call(conn, "PATCH", f"/api/machines/{machine_id}", PANEL_TOKEN,
                {"name": "a\x00"})[0] == 400
    assert call(conn, "POST", "/api/machines/pair", None,
                {"code": "AAAAAAAA", "hostname": "h\x00", "agent_version": "0.1.0"})[0] == 400
    assert row(conn, machine_id)["agent_version"] == "0.1.0"


def test_an_id_past_int4_is_404_not_500(conn):
    huge = "/api/machines/99999999999"
    assert call(conn, "PATCH", huge, PANEL_TOKEN, {"name": "Zed"}) == (404, {"detail": "not found"})
    assert call(conn, "DELETE", huge, PANEL_TOKEN) == (404, {"detail": "not found"})


def test_machine_renames_itself(conn):
    machine_id, token = _paired(conn, "MacBook")
    other_id, _ = _paired(conn, "Studio")
    status, body = call(conn, "PATCH", "/api/machine/name", token,
                        {"name": "  Work MacBook  ", "machine_id": other_id})
    assert (status, body) == (200, {"machine_id": machine_id, "name": "Work MacBook"})
    assert row(conn, machine_id)["name"] == "Work MacBook"
    assert row(conn, other_id)["name"] == "Studio"
    assert call(conn, "GET", "/api/machine/whoami", token)[1]["name"] == "Work MacBook"
    assert call(conn, "PATCH", "/api/machine/name", token, {"name": "Work MacBook"}) == (
        200, {"machine_id": machine_id, "name": "Work MacBook"})
    assert call(conn, "PATCH", "/api/machine/name", None, {"name": "X"})[0] == 401
    assert call(conn, "PATCH", "/api/machine/name", PANEL_TOKEN, {"name": "X"})[0] == 403


def test_machine_rename_400_and_409_texts(conn):
    machine_id, token = _paired(conn, "MacBook")
    _paired(conn, "Studio")
    call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Spare"})
    empty = (400, {"detail": "name must be a non-empty string"})
    for bad in ({}, {"name": ""}, {"name": " \t "}, {"name": 7}):
        assert call(conn, "PATCH", "/api/machine/name", token, bad) == empty
    assert call(conn, "PATCH", "/api/machine/name", token, {"name": "a" * 101}) == (
        400, {"detail": "name must be at most 100 characters"})
    assert call(conn, "PATCH", "/api/machine/name", token, {"name": "a\x00"})[0] == 400
    for taken in ("Studio", "Spare"):
        assert call(conn, "PATCH", "/api/machine/name", token, {"name": taken}) == (
            409, {"detail": "Another machine already has this name"})
    assert row(conn, machine_id)["name"] == "MacBook"


def test_name_limit_counts_code_points(conn):
    _, token = _paired(conn, "MacBook")
    family = "\U0001F468\u200D\U0001F469\u200D\U0001F467\u200D\U0001F466"
    assert len(family) == 7
    for name, status in (("\u00e9" * 100, 200), ("\u00e9" * 101, 400),
                         (family * 14 + "ab", 200), (family * 14 + "abc", 400),
                         (family * 15, 400)):
        assert call(conn, "PATCH", "/api/machine/name", token, {"name": name})[0] == status, name


def test_rename_log_line_names_no_name(conn, caplog):
    machine_id, token = _paired(conn, "MacBook")
    with caplog.at_level(logging.INFO, logger="wm-core"):
        assert call(conn, "PATCH", "/api/machine/name", token, {"name": "Ann's Mac"})[0] == 200
    messages = [r.getMessage() for r in caplog.records]
    assert f"machine {machine_id} renamed by machine:{machine_id}" in messages
    assert not any("Ann's Mac" in m or "MacBook" in m for m in messages)


def test_heartbeat_answer_carries_the_name(conn):
    machine_id, token = _paired(conn, "MacBook")
    assert call(conn, "POST", "/api/machine/heartbeat", token, BEAT) == (
        200, {"ok": True, "name": "MacBook"})
    assert call(conn, "PATCH", f"/api/machines/{machine_id}", PANEL_TOKEN,
                {"name": "Renamed"})[0] == 200
    assert call(conn, "POST", "/api/machine/heartbeat", token, BEAT) == (
        200, {"ok": True, "name": "Renamed"})


def test_heartbeat_stores_the_power_object_and_serves_asleep(conn):
    machine_id, token = _paired(conn, "Lid")
    closed = {"lid": "closed", "sleep_disabled": False, "dark_wake": True, "extra": 1}
    assert call(conn, "POST", "/api/machine/heartbeat", token, {**BEAT, "power": closed})[0] == 200
    stored = row(conn, machine_id)
    assert stored["power"] == {"lid": "closed", "sleep_disabled": False, "dark_wake": True}
    served = call(conn, "GET", "/api/machines", PANEL_TOKEN)[1]["machines"][0]
    assert served["online"] is True and served["asleep"] is True   # a dark wake's beat
    assert call(conn, "POST", "/api/machine/heartbeat", token, BEAT)[0] == 200
    assert row(conn, machine_id)["power"] == stored["power"]       # absent keeps it
    assert call(conn, "POST", "/api/machine/heartbeat", token, {**BEAT, "power": None})[0] == 200
    assert row(conn, machine_id)["power"] is None                  # unreadable clears it
    for bad in ([], {"lid": "half"}, {"sleep_disabled": 1}, {"dark_wake": "yes"}):
        assert call(conn, "POST", "/api/machine/heartbeat", token, {**BEAT, "power": bad})[0] == 400


def test_is_asleep_needs_a_sleep_the_mac_allows():
    lid = {"lid": "closed", "sleep_disabled": False, "dark_wake": False}
    assert machines.is_asleep(lid, online=False) is True
    assert machines.is_asleep(lid, online=True) is False           # awake, lid closed: clamshell
    assert machines.is_asleep({**lid, "sleep_disabled": True}, online=False) is False
    assert machines.is_asleep({**lid, "sleep_disabled": None}, online=False) is False
    assert machines.is_asleep({**lid, "lid": "open"}, online=False) is False
    assert machines.is_asleep({**lid, "lid": None, "dark_wake": True}, online=True) is True
    assert machines.is_asleep(None, online=False) is False


def test_a_live_session_on_a_mac_asleep_reads_asleep():
    assert sessions.display_state("running", online=False, asleep=True) == sessions.ASLEEP_STATE
    assert sessions.display_state("running", online=True, asleep=True) == sessions.ASLEEP_STATE
    assert sessions.display_state("ended", online=False, asleep=True) == "ended"
    assert sessions.display_state("running", online=False) == sessions.OFFLINE_STATE
