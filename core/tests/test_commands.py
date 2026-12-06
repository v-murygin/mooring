import json
import socket
import threading
import time
import urllib.request
from datetime import UTC, datetime, timedelta

import pytest
from helpers import PANEL_TOKEN, account, call, make_machine

from wm_core import api, commands, db, http, sessions


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, conn, command, now):
        self.calls.append(command)


class FakeClock:
    def __init__(self, on_sleep=None):
        self.t = 0.0
        self.on_sleep = on_sleep

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        if self.on_sleep is not None:
            self.on_sleep()
        self.t += seconds


def fetch(conn, cid):
    return conn.execute("SELECT * FROM machine_commands WHERE id = %s", (cid,)).fetchone()


def status_of(conn, cid):
    return fetch(conn, cid)["status"]


def set_times(conn, cid, *, created_at=None, claimed_at=None, status=None):
    if created_at is not None:
        conn.execute("UPDATE machine_commands SET created_at = %s WHERE id = %s", (created_at, cid))
    if claimed_at is not None:
        conn.execute("UPDATE machine_commands SET claimed_at = %s WHERE id = %s", (claimed_at, cid))
    if status is not None:
        conn.execute("UPDATE machine_commands SET status = %s WHERE id = %s", (status, cid))
    conn.commit()


@pytest.fixture
def core_server(conn):
    server = http.make_server("127.0.0.1", 0, api.ROUTES)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def post_claim(base, token, wait):
    req = urllib.request.Request(
        f"{base}/api/machine/commands/claim?wait={wait}", data=b"", method="POST",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, json.load(r)


def test_claim_returns_at_once_when_pending(conn):
    mid, token = make_machine(conn, "A")
    cid = commands.insert(conn, mid, "list_dir", {"path": "~"}, session_id=None,
                          requested_by="panel")
    conn.commit()
    t0 = time.monotonic()
    status, body = call(conn, "POST", "/api/machine/commands/claim?wait=25", token)
    assert status == 200 and time.monotonic() - t0 < 1
    assert body == {"command": {"id": cid, "type": "list_dir", "session_id": None,
                                "args": {"path": "~"}}}
    assert status_of(conn, cid) == "claimed"


def test_claim_waits_and_returns_null_after_wait(core_server, conn):
    _, token = make_machine(conn, "A")
    t0 = time.monotonic()
    assert post_claim(core_server, token, 2) == (200, {"command": None})
    assert 1.8 <= time.monotonic() - t0 <= 3.5


def test_a_command_inserted_during_the_wait_is_returned(core_server, conn):
    mid, token = make_machine(conn, "A")
    inserted = {}

    def later():
        time.sleep(1)
        with db.connect() as c:
            inserted["id"] = commands.insert(c, mid, "stop", {"session_id": 7}, session_id=None,
                                             requested_by="panel")
            c.commit()

    worker = threading.Thread(target=later)
    t0 = time.monotonic()
    worker.start()
    status, body = post_claim(core_server, token, 5)
    elapsed = time.monotonic() - t0
    worker.join()
    assert status == 200 and elapsed < 3
    assert body["command"]["id"] == inserted["id"] and body["command"]["type"] == "stop"


def test_the_long_poll_holds_no_transaction_while_it_waits(core_server, conn):
    _, token = make_machine(conn, "A")
    result = {}
    poll = threading.Thread(target=lambda: result.update(r=post_claim(core_server, token, 4)))
    poll.start()
    states = []
    with db.connect() as sampler:
        sampler.autocommit = True
        time.sleep(0.5)
        for _ in range(3):
            rows = sampler.execute(
                "SELECT state FROM pg_stat_activity WHERE datname = current_database() "
                "AND backend_type = 'client backend' AND pid <> pg_backend_pid() AND pid <> %s",
                (conn.info.backend_pid,),
            ).fetchall()
            assert len(rows) == 1, rows
            states.append(rows[0]["state"])
            time.sleep(1)
    poll.join()
    assert result["r"] == (200, {"command": None})
    assert "idle in transaction" not in states, states
    assert set(states) <= {"idle", "active"} and "idle" in states, states


def test_two_claims_never_get_the_same_command(conn):
    mid, _ = make_machine(conn, "A")
    first = commands.insert(conn, mid, "list_dir", {"path": "~"}, session_id=None,
                            requested_by="panel")
    second = commands.insert(conn, mid, "list_dir", {"path": "/"}, session_id=None,
                             requested_by="panel")
    conn.commit()
    now = datetime.now(UTC)
    with db.connect() as c1, db.connect() as c2:
        got1 = commands.claim_one(c1, mid, now)
        got2 = commands.claim_one(c2, mid, now)
        assert {got1["id"], got2["id"]} == {first, second}
        assert commands.claim_one(c2, mid, now) is None
        c1.commit()
        c2.commit()
    assert status_of(conn, first) == status_of(conn, second) == "claimed"


def test_commands_inserted_in_one_transaction_are_claimed_in_insert_order(conn, monkeypatch):
    mid, _ = make_machine(conn, "A")
    stamp = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(http, "utcnow", lambda: stamp)
    first = commands.insert(conn, mid, "list_dir", {"path": "~"}, session_id=None,
                            requested_by="panel")
    assert fetch(conn, first)["created_at"] == stamp  # core's clock, not the database's
    monkeypatch.undo()
    ids = [commands.insert(conn, mid, "list_dir", {"path": str(i)}, session_id=None,
                           requested_by="panel") for i in range(8)]
    conn.commit()
    conn.execute("DELETE FROM machine_commands WHERE id = %s", (first,))
    conn.commit()
    now = datetime.now(UTC)
    claimed = [commands.claim_one(conn, mid, now)["id"] for _ in ids]
    conn.commit()
    assert claimed == ids


def test_a_command_older_than_60s_is_never_claimed(conn):
    mid, token = make_machine(conn, "A")
    cid = commands.insert(conn, mid, "start", {"session_id": 1}, session_id=None,
                          requested_by="panel")
    conn.commit()
    created = fetch(conn, cid)["created_at"]
    assert commands.claim_one(conn, mid, created + timedelta(seconds=61)) is None
    conn.rollback()
    set_times(conn, cid, created_at=datetime.now(UTC) - timedelta(seconds=61))
    assert call(conn, "POST", "/api/machine/commands/claim?wait=0", token) == (
        200, {"command": None})
    assert status_of(conn, cid) == "pending"


def test_unclaimed_after_60s_expires(conn, monkeypatch):
    mid, _ = make_machine(conn, "A")
    hook = Recorder()
    monkeypatch.setattr(sessions, "on_command_expired", hook)
    cid = commands.insert(conn, mid, "start", {"session_id": 1}, session_id=None,
                          requested_by="panel")
    conn.commit()
    created = fetch(conn, cid)["created_at"]
    commands.expire_stale(conn, created + timedelta(seconds=59))
    conn.commit()
    assert status_of(conn, cid) == "pending" and hook.calls == []
    commands.expire_stale(conn, created + timedelta(seconds=61))
    conn.commit()
    row = fetch(conn, cid)
    assert row["status"] == "expired" and row["detail"] == "not claimed within 60 s"
    assert row["finished_at"] == created + timedelta(seconds=61)
    assert len(hook.calls) == 1 and hook.calls[0]["id"] == cid
    assert hook.calls[0]["status"] == "expired"


def test_an_expiry_hook_that_raises_holds_back_only_its_own_row(conn, monkeypatch):
    mid, _ = make_machine(conn, "A")
    seen = []

    def hook(c, command, now):
        seen.append(command["id"])
        if len(seen) == 1:
            raise RuntimeError("session row in an unexpected state")

    monkeypatch.setattr(sessions, "on_command_expired", hook)
    t = datetime.now(UTC).replace(microsecond=0)
    bad, good = (commands.insert(conn, mid, "start", {"session_id": n}, session_id=None,
                                 requested_by="panel") for n in (1, 2))
    conn.commit()
    set_times(conn, bad, created_at=t)
    set_times(conn, good, created_at=t + timedelta(seconds=1))
    commands.expire_stale(conn, t + timedelta(seconds=120))
    conn.commit()
    assert seen == [bad, good]
    assert (status_of(conn, bad), status_of(conn, good)) == ("pending", "expired")


def test_claimed_timeouts_are_90_and_15_seconds(conn, monkeypatch):
    mid, _ = make_machine(conn, "A")
    hook = Recorder()
    monkeypatch.setattr(sessions, "on_command_timeout", hook)
    t = datetime.now(UTC).replace(microsecond=0)
    start = commands.insert(conn, mid, "start", {"session_id": 1}, session_id=None,
                            requested_by="panel")
    listing = commands.insert(conn, mid, "list_dir", {"path": "~"}, session_id=None,
                              requested_by="panel")
    conn.commit()
    for cid in (start, listing):
        set_times(conn, cid, created_at=t, claimed_at=t, status="claimed")

    commands.expire_stale(conn, t + timedelta(seconds=14))
    conn.commit()
    assert status_of(conn, listing) == "claimed" and status_of(conn, start) == "claimed"
    commands.expire_stale(conn, t + timedelta(seconds=16))
    conn.commit()
    row = fetch(conn, listing)
    assert row["status"] == "failed" and row["detail"] == "no result within 15 s"
    assert status_of(conn, start) == "claimed"
    commands.expire_stale(conn, t + timedelta(seconds=89))
    conn.commit()
    assert status_of(conn, start) == "claimed"
    commands.expire_stale(conn, t + timedelta(seconds=91))
    conn.commit()
    row = fetch(conn, start)
    assert row["status"] == "failed" and row["detail"] == "no result within 90 s"
    assert row["finished_at"] == t + timedelta(seconds=91)
    assert [c["id"] for c in hook.calls] == [listing, start]


def test_a_result_applies_once_and_calls_the_session_hook(conn, monkeypatch):
    mid, token = make_machine(conn, "A")
    hook = Recorder()
    monkeypatch.setattr(sessions, "on_command_result", hook)
    cid = commands.insert(conn, mid, "start", {"session_id": 1}, session_id=None,
                          requested_by="panel")
    conn.commit()
    assert call(conn, "POST", "/api/machine/commands/claim?wait=0", token)[1]["command"]["id"] \
        == cid
    status, body = call(conn, "POST", f"/api/machine/commands/{cid}/result", token,
                        {"status": "done", "detail": None, "data": {"pane_pid": 4242}})
    assert (status, body) == (200, {"outcome": "applied"})
    r = fetch(conn, cid)
    assert r["status"] == "done" and r["finished_at"] is not None
    assert r["result"] == {"status": "done", "detail": None, "data": {"pane_pid": 4242}}
    assert r["late_result"] is None
    assert len(hook.calls) == 1 and hook.calls[0]["id"] == cid
    assert hook.calls[0]["status"] == "done"

    status, body = call(conn, "POST", f"/api/machine/commands/{cid}/result", token,
                        {"status": "failed", "detail": "again", "data": None})
    assert (status, body) == (200, {"outcome": "late"})
    r = fetch(conn, cid)
    assert r["status"] == "done" and r["late_result"]["status"] == "failed"
    assert len(hook.calls) == 1

    for bad in ({"status": "ok"}, {"status": "done", "data": [1]}, {"status": "done", "data": "x"},
                {"status": "done", "detail": "a\x00b"}, {"status": "done", "data": {"e": "\x00"}}):
        assert call(conn, "POST", f"/api/machine/commands/{cid}/result", token, bad)[0] == 400
    unknown = "00000000-0000-4000-8000-000000000000"
    assert call(conn, "POST", f"/api/machine/commands/{unknown}/result", token,
                {"status": "done"})[0] == 404


def test_a_late_result_changes_nothing_but_late_result(conn, monkeypatch):
    mid, token = make_machine(conn, "A")
    cid = commands.insert(conn, mid, "start", {"session_id": 1}, session_id=None,
                          requested_by="panel")
    conn.execute("UPDATE machine_commands SET status = 'expired' WHERE id = %s", (cid,))
    hook = Recorder()
    monkeypatch.setattr(sessions, "on_command_result", hook)
    status, body = call(conn, "POST", f"/api/machine/commands/{cid}/result", token,
                        {"status": "done", "detail": None, "data": {"pane_pid": 4242}})
    assert (status, body) == (200, {"outcome": "late"})
    r = fetch(conn, cid)
    assert r["status"] == "expired" and r["result"] is None
    assert r["late_result"]["data"] == {"pane_pid": 4242}
    assert hook.calls == []


def test_folders_answers_504_after_15s(conn, monkeypatch):
    mid, _ = make_machine(conn, "A")
    clock = FakeClock()
    monkeypatch.setattr(commands, "_monotonic", clock.monotonic)
    monkeypatch.setattr(commands, "_sleep", clock.sleep)
    status, body = call(conn, "GET", f"/api/machines/{mid}/folders?path=~/Development",
                        PANEL_TOKEN)
    assert (status, body) == (504, {"detail": "machine unreachable"})
    assert clock.t == 15
    rows = conn.execute(
        "SELECT type, args, status, requested_by FROM machine_commands WHERE machine_id = %s",
        (mid,),
    ).fetchall()
    assert rows == [{"type": "list_dir", "args": {"path": "~/Development"}, "status": "pending",
                     "requested_by": "panel"}]


def test_folders_returns_the_entries_or_502_on_a_failed_listing(conn, monkeypatch):
    mid, token = make_machine(conn, "A")
    entries = [{"name": "repo", "git": True}, {"name": "notes", "git": False}]
    answer = {}

    def agent_answers():
        if answer.get("sent"):
            return
        with db.connect() as agent:
            claimed = call(agent, "POST", "/api/machine/commands/claim?wait=0", token)[1]
            assert claimed["command"]["args"] == {"path": answer["path"]}
            cid = claimed["command"]["id"]
            assert call(agent, "POST", f"/api/machine/commands/{cid}/result", token,
                        answer["body"])[1] == {"outcome": "applied"}
        answer["sent"] = True

    clock = FakeClock(on_sleep=agent_answers)
    monkeypatch.setattr(commands, "_monotonic", clock.monotonic)
    monkeypatch.setattr(commands, "_sleep", clock.sleep)

    answer.update(path="~", body={"status": "done", "detail": None, "data": {"entries": entries}})
    assert call(conn, "GET", f"/api/machines/{mid}/folders?path=~", PANEL_TOKEN) == (
        200, {"entries": entries})

    answer.clear()
    answer.update(path="/nope", body={"status": "failed", "detail": "not under a root",
                                      "data": None})
    assert call(conn, "GET", f"/api/machines/{mid}/folders?path=/nope", PANEL_TOKEN) == (
        502, {"detail": "not under a root"})

    assert call(conn, "GET", f"/api/machines/{mid}/folders", PANEL_TOKEN)[0] == 400
    assert call(conn, "GET", f"/api/machines/{mid}/folders?path=", PANEL_TOKEN)[0] == 400
    assert call(conn, "GET", f"/api/machines/{mid}/folders?path=a%00b", PANEL_TOKEN)[0] == 400
    assert call(conn, "GET", "/api/machines/9999/folders?path=~", PANEL_TOKEN)[0] == 404
    conn.execute("UPDATE machines SET state = 'removed' WHERE id = %s", (mid,))
    conn.commit()
    assert call(conn, "GET", f"/api/machines/{mid}/folders?path=~", PANEL_TOKEN)[0] == 404


def test_switch_account_inserts_one_command(conn):
    mid, _ = make_machine(conn, "A", accounts=[account("claude", 3), account("codex", 4)])
    status, body = call(conn, "POST", f"/api/machines/{mid}/switch-account", PANEL_TOKEN,
                        {"account": 3})
    assert status == 201
    rows = conn.execute(
        "SELECT id, type, args, session_id, status FROM machine_commands WHERE machine_id = %s",
        (mid,),
    ).fetchall()
    assert rows == [{"id": rows[0]["id"], "type": "switch_account", "args": {"account": 3},
                     "session_id": None, "status": "pending"}]
    assert body == {"command_id": str(rows[0]["id"])}
    for bad in ({"account": 0}, {"account": "2"}, {"account": True}, {}):
        assert call(conn, "POST", f"/api/machines/{mid}/switch-account", PANEL_TOKEN,
                    bad)[0] == 400
    # a switch is cswap's: an account the Mac lists only for Codex, or not at all, is refused
    for unknown in (4, 5):
        status, out = call(conn, "POST", f"/api/machines/{mid}/switch-account", PANEL_TOKEN,
                           {"account": unknown})
        assert status == 400 and out["detail"].startswith("unknown_account"), unknown
    assert call(conn, "POST", "/api/machines/9999/switch-account", PANEL_TOKEN,
                {"account": 2})[0] == 404
    assert conn.execute("SELECT count(*) AS n FROM machine_commands").fetchone()["n"] == 1


def test_a_claim_whose_client_went_away_claims_nothing(core_server, conn):
    mid, token = make_machine(conn, "A")
    port = int(core_server.rsplit(":", 1)[1])
    raw = socket.create_connection(("127.0.0.1", port))
    raw.sendall(
        b"POST /api/machine/commands/claim?wait=5 HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        b"Authorization: Bearer " + token.encode() + b"\r\nContent-Length: 0\r\n\r\n"
    )
    time.sleep(0.5)
    raw.close()
    time.sleep(1.5)
    cid = commands.insert(conn, mid, "list_dir", {"path": "~"}, session_id=None,
                          requested_by="panel")
    conn.commit()
    time.sleep(2)
    assert status_of(conn, cid) == "pending"
    conn.rollback()
    status, body = post_claim(core_server, token, 0)
    assert status == 200 and body["command"]["id"] == cid


def test_get_command_reports_status_and_hides_args(conn):
    mid, token = make_machine(conn, "A")
    cid = commands.insert(conn, mid, "stop", {"session_id": 5}, session_id=None,
                          requested_by="panel")
    conn.commit()
    status, body = call(conn, "GET", f"/api/commands/{cid}", PANEL_TOKEN)
    assert status == 200 and body["command"]["status"] == "pending"
    assert set(body["command"]) == {"id", "type", "session_id", "machine_id", "status", "detail",
                                    "created_at", "finished_at"}
    created = fetch(conn, cid)["created_at"]
    commands.expire_stale(conn, created + timedelta(seconds=61))
    conn.commit()
    status, body = call(conn, "GET", f"/api/commands/{cid}", PANEL_TOKEN)
    assert status == 200
    command = body["command"]
    assert command["id"] == cid and command["machine_id"] == mid and command["type"] == "stop"
    assert command["status"] == "expired" and command["detail"] == "not claimed within 60 s"
    assert command["finished_at"] is not None
    assert "args" not in command and "result" not in command
    unknown = "00000000-0000-4000-8000-000000000000"
    assert call(conn, "GET", f"/api/commands/{unknown}", PANEL_TOKEN)[0] == 404
    assert call(conn, "GET", f"/api/commands/{cid}", token)[0] == 403


def test_command_routes_refuse_another_machine(conn):
    a_id, _ = make_machine(conn, "A")
    _, b_token = make_machine(conn, "B")
    cid = commands.insert(conn, a_id, "list_dir", {"path": "~"}, session_id=None,
                          requested_by="panel")
    conn.commit()
    assert call(conn, "POST", "/api/machine/commands/claim?wait=0", b_token) == (
        200, {"command": None})
    assert status_of(conn, cid) == "pending"
    conn.execute("UPDATE machine_commands SET status = 'claimed', claimed_at = now() WHERE id = %s",
                 (cid,))
    conn.commit()
    assert call(conn, "POST", f"/api/machine/commands/{cid}/result", b_token,
                {"status": "done", "data": {"entries": []}})[0] == 404
    assert status_of(conn, cid) == "claimed"
    assert call(conn, "GET", f"/api/machines/{a_id}/folders?path=~", b_token)[0] == 403
