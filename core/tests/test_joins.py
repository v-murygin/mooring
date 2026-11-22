import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call, make_machine
from psycopg.rows import dict_row

from wm_core import joins, machines

JOIN = "/api/machines/join"
POLL = "/api/machines/join/poll"
CANCEL = "/api/machines/join/cancel"
LIST = "/api/join-requests"


def _secret() -> tuple[str, str]:
    raw = secrets.token_bytes(32)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode(), hashlib.sha256(raw).hexdigest()


def _body(secret_sha256: str, **over) -> dict:
    return {"name": "MacBook", "hostname": "MacBook-Pro.local", "agent_version": "0.6.0",
            "secret_sha256": secret_sha256, **over}


def _ask(conn, name: str = "MacBook") -> tuple[str, str]:
    """A pending request: (id, secret)."""
    secret, digest = _secret()
    status, body = call(conn, "POST", JOIN, None, _body(digest, name=name))
    assert status == 201, body
    return str(body["id"]), secret


def _poll(conn, request_id: str, secret: str) -> tuple[int, dict]:
    return call(conn, "POST", POLL, None, {"id": request_id, "secret": secret})


def _approve(conn, request_id: str, name: str = "MacBook", token: str = PANEL_TOKEN):
    return call(conn, "POST", f"/api/join-requests/{request_id}/approve", token, {"name": name})


def _deny(conn, request_id: str):
    return call(conn, "POST", f"/api/join-requests/{request_id}/deny", PANEL_TOKEN)


def _shift(conn, request_id: str, **columns: timedelta) -> None:
    """Move a request's times by the given offsets from now."""
    for column, offset in columns.items():
        conn.execute(f"UPDATE join_requests SET {column} = now() + %s WHERE id = %s",
                     (offset, request_id))
    conn.commit()


def _request_row(conn, request_id: str) -> dict:
    found = conn.execute("SELECT * FROM join_requests WHERE id = %s", (request_id,)).fetchone()
    conn.rollback()
    return found


def _machine(conn, machine_id: int) -> dict:
    found = conn.execute("SELECT * FROM machines WHERE id = %s", (machine_id,)).fetchone()
    conn.rollback()
    return found


def test_create_answers_the_request_and_stores_only_the_hash(conn):
    secret, digest = _secret()
    status, body = call(conn, "POST", JOIN, None, _body(digest, name="  MacBook  "))
    assert status == 201
    assert set(body) == {"id", "fingerprint", "expires_at", "poll_seconds"}
    assert body["poll_seconds"] == 3 and body["fingerprint"] == joins.fingerprint(digest)
    stored = _request_row(conn, str(body["id"]))
    assert stored["state"] == "pending" and stored["name"] == "MacBook"
    assert stored["secret_sha256"] == digest and secret not in json.dumps(stored, default=str)
    assert stored["expires_at"] - stored["created_at"] == timedelta(minutes=10)
    assert body["expires_at"] == stored["expires_at"]
    assert uuid.UUID(str(body["id"])).version == 4


def _too_long_name():
    return "a" * 101


@pytest.mark.parametrize("over", [
    {"name": None}, {"name": ""}, {"name": "  "}, {"name": 5}, {"name": _too_long_name()},
    {"name": "Mac\x00"},
    {"hostname": None}, {"hostname": ""}, {"hostname": "h" * 256}, {"hostname": 7},
    {"hostname": "h\x00"},
    {"agent_version": None}, {"agent_version": "0.6"}, {"agent_version": "v0.6.0"},
    {"agent_version": 6},
    {"secret_sha256": None}, {"secret_sha256": "A" * 64}, {"secret_sha256": "a" * 63},
    {"secret_sha256": "a" * 65}, {"secret_sha256": "g" * 64}, {"secret_sha256": 1},
], ids=lambda over: "-".join(f"{k}={v!r}"[:30] for k, v in over.items()))
def test_create_validates_each_field(conn, over):
    _, digest = _secret()
    body = {k: v for k, v in {**_body(digest), **over}.items() if v is not None}
    status, answer = call(conn, "POST", JOIN, None, body)
    assert status == 400, answer
    assert conn.execute("SELECT count(*) AS n FROM join_requests").fetchone()["n"] == 0


def test_create_accepts_the_field_limits(conn):
    for name, hostname, version in (("a" * 100, "h" * 255, "0.6.0-beta.1"),
                                    ("b", "h", "10.20.30")):
        _, digest = _secret()
        assert call(conn, "POST", JOIN, None, _body(digest, name=name, hostname=hostname,
                                                    agent_version=version))[0] == 201


def test_a_reused_secret_hash_is_refused(conn):
    _, digest = _secret()
    assert call(conn, "POST", JOIN, None, _body(digest))[0] == 201
    assert call(conn, "POST", JOIN, None, _body(digest))[0] == 409
    assert conn.execute("SELECT count(*) AS n FROM join_requests").fetchone()["n"] == 1


def test_three_open_requests_then_429(conn):
    ids = [_ask(conn, f"Mac {i}")[0] for i in range(3)]
    _, digest = _secret()
    assert call(conn, "POST", JOIN, None, _body(digest)) == (429, {"detail": joins.BUSY})
    assert joins.BUSY == ("Too many Macs are waiting to connect. Approve or deny them in the "
                          "panel, or pair with a code.")
    assert _deny(conn, ids[0])[0] == 200
    _ask(conn, "Mac 3")
    assert call(conn, "POST", JOIN, None, _body(_secret()[1]))[0] == 429
    _shift(conn, ids[1], expires_at=timedelta(seconds=-1))
    _ask(conn, "Mac 4")


def _seed(conn, n: int, *, state: str, age: timedelta) -> None:
    for _ in range(n):
        digest = _secret()[1]
        conn.execute(
            "INSERT INTO join_requests (id, name, hostname, agent_version, secret_sha256, "
            "fingerprint, state, created_at, expires_at) VALUES "
            "(%s, 'Old', 'h', '0.6.0', %s, %s, %s, now() - %s, now() - %s + interval '10 min')",
            (uuid.uuid4(), digest, joins.fingerprint(digest), state, age, age))
    conn.commit()


def _concurrent_creates(n: int) -> list[int]:
    barrier = threading.Barrier(n)
    statuses = []

    def attempt():
        with psycopg.connect(os.environ["WM_TEST_DSN"], row_factory=dict_row) as own:
            barrier.wait()
            statuses.append(call(own, "POST", JOIN, None, _body(_secret()[1]))[0])

    threads = [threading.Thread(target=attempt) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(statuses)


def test_ten_creates_an_hour_then_429_under_concurrent_creates(conn):
    # Denied rows are not open, so only the hourly cap can refuse here.
    _seed(conn, 8, state="denied", age=timedelta(minutes=50))
    _seed(conn, 5, state="denied", age=timedelta(minutes=61))
    assert _concurrent_creates(5) == [201, 201, 429, 429, 429]
    assert conn.execute("SELECT count(*) AS n FROM join_requests "
                        "WHERE state = 'pending'").fetchone()["n"] == 2


def test_three_open_requests_hold_under_concurrent_creates(conn):
    assert _concurrent_creates(6) == [201, 201, 201, 429, 429, 429]


def test_poll_pending_denied_cancelled_expired(conn):
    pending, secret = _ask(conn, "A")
    assert _poll(conn, pending, secret) == (200, {"state": "pending"})
    _shift(conn, pending, expires_at=timedelta(seconds=-1))
    assert _poll(conn, pending, secret) == (200, {"state": "expired"})
    assert _request_row(conn, pending)["state"] == "pending"

    denied, secret = _ask(conn, "B")
    assert _deny(conn, denied) == (200, {"ok": True})
    assert _poll(conn, denied, secret) == (200, {"state": "denied"})
    stored = _request_row(conn, denied)
    assert stored["decided_by"] == "panel" and stored["decided_at"] is not None

    cancelled, secret = _ask(conn, "C")
    assert call(conn, "POST", CANCEL, None, {"id": cancelled, "secret": secret}) == (
        200, {"ok": True})
    assert _poll(conn, cancelled, secret) == (200, {"state": "cancelled"})
    assert _approve(conn, cancelled, "C") == (404, {"detail": "The request has ended"})


def _non_canonical(secret: str) -> str:
    """The same 32 bytes spelled with the unused low bits of the last character set."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    spelled = secret[:-1] + alphabet[alphabet.index(secret[-1]) ^ 1]
    assert base64.urlsafe_b64decode(spelled + "=") == base64.urlsafe_b64decode(secret + "=")
    return spelled


def test_unknown_id_and_wrong_secret_are_the_same_404(conn):
    request_id, secret = _ask(conn)
    other, _ = _secret()
    for route in (POLL, CANCEL):
        for body in ({"id": request_id, "secret": other},
                     {"id": str(uuid.uuid4()), "secret": secret}):
            assert call(conn, "POST", route, None, body) == (404, {"detail": "not found"})
        for bad in ({"id": "nope", "secret": secret}, {"id": request_id, "secret": "short"},
                    {"id": request_id, "secret": ""},
                    {"id": request_id, "secret": secret + "A"},
                    {"id": request_id, "secret": _non_canonical(secret)},
                    {"id": request_id, "secret": "+" * 43}, {"id": request_id},
                    {"secret": secret}, {"id": request_id, "secret": "a\x00" * 21 + "a"}):
            assert call(conn, "POST", route, None, bad)[0] == 400, bad
    assert _poll(conn, request_id, secret) == (200, {"state": "pending"})


def test_approve_new_name(conn):
    request_id, _ = _ask(conn, "MacBook")
    status, body = _approve(conn, request_id, "  Work Mac  ")
    assert status == 200 and body["name"] == "Work Mac"
    stored = _request_row(conn, request_id)
    assert stored["state"] == "approved" and stored["machine_id"] == body["machine_id"]
    assert stored["decided_by"] == "panel"
    assert stored["claim_until"] - stored["decided_at"] == timedelta(minutes=10)
    machine = _machine(conn, body["machine_id"])
    assert machine["name"] == "Work Mac" and machine["state"] == "pairing"
    assert machine["pair_code_sha256"] is None and machine["token_sha256"] is None
    assert machine["pair_expires_at"] == stored["claim_until"]
    assert call(conn, "GET", LIST, PANEL_TOKEN) == (200, {"requests": []})
    for bad in ({}, {"name": ""}, {"name": 3}):
        assert call(conn, "POST", f"/api/join-requests/{request_id}/approve", PANEL_TOKEN,
                    bad)[0] == 400


def test_approve_and_deny_need_the_owner(conn):
    request_id, _ = _ask(conn)
    _, machine_token = make_machine(conn, "Other")
    for path in (f"/api/join-requests/{request_id}/approve",
                 f"/api/join-requests/{request_id}/deny"):
        assert call(conn, "POST", path, None, {"name": "x"})[0] == 401
        assert call(conn, "POST", path, machine_token, {"name": "x"})[0] == 403
    assert call(conn, "GET", LIST, None)[0] == 401
    assert call(conn, "GET", LIST, machine_token)[0] == 403
    assert _request_row(conn, request_id)["state"] == "pending"
    assert _approve(conn, str(uuid.uuid4())) == (404, {"detail": "not found"})
    assert _deny(conn, str(uuid.uuid4())) == (404, {"detail": "not found"})
    assert call(conn, "POST", "/api/join-requests/12/approve", PANEL_TOKEN,
                {"name": "x"})[0] == 404


def test_only_the_panel_approves_or_denies(conn):
    request_id, _ = _ask(conn)
    refused = (403, {"detail": "the panel must approve this"})
    for path in (f"/api/join-requests/{request_id}/approve",
                 f"/api/join-requests/{request_id}/deny",
                 f"/api/join-requests/{uuid.uuid4()}/approve",
                 f"/api/join-requests/{uuid.uuid4()}/deny"):
        for body in ({"name": "MacBook"}, {}):
            assert call(conn, "POST", path, TELEGRAM_TOKEN, body) == refused
    assert _request_row(conn, request_id)["state"] == "pending"
    assert conn.execute("SELECT count(*) AS n FROM machines").fetchone()["n"] == 0
    assert _approve(conn, request_id)[0] == 200
    assert _request_row(conn, request_id)["decided_by"] == "panel"


def test_approve_rearms_a_pairing_and_a_removed_row(conn):
    status, waiting = call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Spare"})
    assert status == 201
    request_id, _ = _ask(conn, "Spare")
    assert _approve(conn, request_id, "Spare") == (
        200, {"machine_id": waiting["machine_id"], "name": "Spare"})
    assert call(conn, "POST", "/api/machines/pair", None,
                {"code": waiting["code"], "hostname": "h", "agent_version": "0.6.0"})[0] == 403

    old_id, old_token = make_machine(conn, "Studio")
    conn.execute("INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
                 "VALUES (%s, 'platform', '/w', 'ended', 'panel')", (old_id,))
    conn.execute("UPDATE machines SET agent_version = '0.5.0', last_seen_at = now() "
                 "WHERE id = %s", (old_id,))
    conn.commit()
    assert call(conn, "DELETE", f"/api/machines/{old_id}", PANEL_TOKEN)[0] == 200
    request_id, secret = _ask(conn, "Studio")
    assert _approve(conn, request_id, "Studio") == (200, {"machine_id": old_id, "name": "Studio"})
    machine = _machine(conn, old_id)
    assert machine["state"] == "pairing" and machine["last_seen_at"] is None
    assert machine["agent_version"] is None and machine["token_sha256"] is None
    status, claimed = _poll(conn, request_id, secret)
    assert status == 200 and claimed["machine_id"] == old_id
    assert machines.machine_for_token(conn, old_token) is None
    assert conn.execute("SELECT count(*) AS n FROM sessions WHERE machine_id = %s",
                        (old_id,)).fetchone()["n"] == 1


def test_approve_active_name_is_409(conn):
    active_id, token = make_machine(conn, "MacBook")
    request_id, _ = _ask(conn, "MacBook")
    assert _approve(conn, request_id, "MacBook") == (
        409, {"detail": "A paired machine already has this name"})
    assert _request_row(conn, request_id)["state"] == "pending"
    assert machines.machine_for_token(conn, token) == active_id
    assert _approve(conn, request_id, "MacBook 2")[0] == 200


def test_a_repeat_approve_after_the_claim_ended_is_404(conn):
    removed, _ = _ask(conn, "A")
    machine_id = _approve(conn, removed, "A")[1]["machine_id"]
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN)[0] == 200
    assert _approve(conn, removed, "A") == (404, {"detail": "The request has ended"})
    lapsed, _ = _ask(conn, "B")
    _approve(conn, lapsed, "B")
    _shift(conn, lapsed, claim_until=timedelta(seconds=-1))
    assert _approve(conn, lapsed, "B") == (404, {"detail": "The request has ended"})


def test_repeat_approve_same_name_is_200(conn):
    request_id, secret = _ask(conn)
    first = _approve(conn, request_id, "MacBook")
    assert first[0] == 200
    assert _approve(conn, request_id, " MacBook ") == first
    assert _approve(conn, request_id, "Other") == (404, {"detail": "The request has ended"})
    assert _poll(conn, request_id, secret)[0] == 200
    assert _approve(conn, request_id, "MacBook") == first
    assert conn.execute("SELECT count(*) AS n FROM machines").fetchone()["n"] == 1


def test_approve_after_expiry_is_404(conn):
    request_id, secret = _ask(conn)
    _shift(conn, request_id, expires_at=timedelta(seconds=-1))
    assert _approve(conn, request_id) == (404, {"detail": "The request has ended"})
    assert conn.execute("SELECT count(*) AS n FROM machines").fetchone()["n"] == 0
    assert _poll(conn, request_id, secret) == (200, {"state": "expired"})


def test_two_racing_approves_one_wins(conn):
    request_id, _ = _ask(conn)
    barrier = threading.Barrier(2)
    answers = {}

    def attempt(name):
        with psycopg.connect(os.environ["WM_TEST_DSN"], row_factory=dict_row) as own:
            barrier.wait()
            answers[name] = _approve(own, request_id, name)

    threads = [threading.Thread(target=attempt, args=(n,)) for n in ("Alpha", "Bravo")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    statuses = sorted(status for status, _ in answers.values())
    assert statuses == [200, 404]
    winner = next(name for name, (status, _) in answers.items() if status == 200)
    names = [r["name"] for r in conn.execute("SELECT name FROM machines").fetchall()]
    assert names == [winner]
    assert _request_row(conn, request_id)["machine_id"] == answers[winner][1]["machine_id"]


def test_claim_mints_a_token_that_authenticates(conn):
    request_id, secret = _ask(conn)
    assert _poll(conn, request_id, secret) == (200, {"state": "pending"})
    machine_id = _approve(conn, request_id, "MacBook")[1]["machine_id"]
    status, body = _poll(conn, request_id, secret)
    assert status == 200
    assert set(body) == {"state", "machine_id", "name", "token"}
    assert (body["state"], body["machine_id"], body["name"]) == ("approved", machine_id, "MacBook")
    assert len(base64.urlsafe_b64decode(body["token"] + "==")) == 32
    assert call(conn, "GET", "/api/machine/whoami", body["token"]) == (
        200, {"machine_id": machine_id, "name": "MacBook"})
    machine = _machine(conn, machine_id)
    assert machine["state"] == "active" and machine["pair_expires_at"] is None
    assert machine["token_sha256"] == hashlib.sha256(body["token"].encode()).hexdigest()
    assert (machine["hostname"], machine["agent_version"]) == ("MacBook-Pro.local", "0.6.0")
    assert body["token"] not in json.dumps(machine, default=str)
    assert _request_row(conn, request_id)["state"] == "claimed"


def test_second_poll_rotates_the_token(conn):
    request_id, secret = _ask(conn)
    machine_id = _approve(conn, request_id)[1]["machine_id"]
    first = _poll(conn, request_id, secret)[1]["token"]
    second = _poll(conn, request_id, secret)[1]["token"]
    assert first != second
    assert call(conn, "GET", "/api/machine/whoami", first)[0] == 401
    assert call(conn, "GET", "/api/machine/whoami", second)[1]["machine_id"] == machine_id


def test_after_claim_until_is_expired(conn):
    approved, approved_secret = _ask(conn, "A")
    claimed, claimed_secret = _ask(conn, "B")
    approved_id = _approve(conn, approved, "A")[1]["machine_id"]
    _approve(conn, claimed, "B")
    token = _poll(conn, claimed, claimed_secret)[1]["token"]
    for request_id in (approved, claimed):
        _shift(conn, request_id, claim_until=timedelta(seconds=-1))
    assert _poll(conn, approved, approved_secret) == (200, {"state": "expired"})
    assert _poll(conn, claimed, claimed_secret) == (200, {"state": "expired"})
    assert _machine(conn, approved_id)["state"] == "pairing"
    assert call(conn, "GET", "/api/machine/whoami", token)[0] == 200


def test_a_removed_machine_is_never_revived_by_a_poll(conn):
    request_id, secret = _ask(conn)
    machine_id = _approve(conn, request_id)[1]["machine_id"]
    token = _poll(conn, request_id, secret)[1]["token"]
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN)[0] == 200
    assert _poll(conn, request_id, secret) == (200, {"state": "expired"})
    assert _machine(conn, machine_id)["state"] == "removed"
    assert call(conn, "GET", "/api/machine/whoami", token)[0] == 401


def _pair_by_code(conn, name: str) -> tuple[int, dict]:
    created = call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": name})[1]
    return call(conn, "POST", "/api/machines/pair", None,
                {"code": created["code"], "hostname": "real.local", "agent_version": "0.6.0"})


def test_a_claim_ends_when_its_machine_is_repaired_by_code(conn):
    claimed, claimed_secret = _ask(conn, "MacBook")
    machine_id = _approve(conn, claimed)[1]["machine_id"]
    old_token = _poll(conn, claimed, claimed_secret)[1]["token"]
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN)[0] == 200
    status, paired = _pair_by_code(conn, "MacBook")
    assert status == 200 and paired["machine_id"] == machine_id
    assert _poll(conn, claimed, claimed_secret) == (200, {"state": "expired"})
    assert call(conn, "GET", "/api/machine/whoami", paired["token"])[1]["machine_id"] == machine_id
    assert call(conn, "GET", "/api/machine/whoami", old_token)[0] == 401

    approved, approved_secret = _ask(conn, "Studio")
    studio_id = _approve(conn, approved, "Studio")[1]["machine_id"]
    assert call(conn, "DELETE", f"/api/machines/{studio_id}", PANEL_TOKEN)[0] == 200
    created = call(conn, "POST", "/api/machines", PANEL_TOKEN, {"name": "Studio"})[1]
    assert created["machine_id"] == studio_id
    assert _poll(conn, approved, approved_secret) == (200, {"state": "expired"})
    assert _machine(conn, studio_id)["state"] == "pairing"
    status, paired = call(conn, "POST", "/api/machines/pair", None,
                          {"code": created["code"], "hostname": "h", "agent_version": "0.6.0"})
    assert status == 200 and paired["machine_id"] == studio_id


def test_a_claim_ends_when_another_request_is_approved_for_its_machine(conn):
    first, first_secret = _ask(conn, "MacBook")
    machine_id = _approve(conn, first)[1]["machine_id"]
    _poll(conn, first, first_secret)
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN)[0] == 200
    again, again_secret = _ask(conn, "MacBook")
    assert _approve(conn, again)[1]["machine_id"] == machine_id
    token = _poll(conn, again, again_secret)[1]["token"]
    assert _poll(conn, first, first_secret) == (200, {"state": "expired"})
    assert call(conn, "GET", "/api/machine/whoami", token)[1]["machine_id"] == machine_id

    waiting, waiting_secret = _ask(conn, "Studio")
    _approve(conn, waiting, "Studio")
    newer, newer_secret = _ask(conn, "Studio 2")
    assert _approve(conn, newer, "Studio")[0] == 200
    assert _poll(conn, waiting, waiting_secret) == (200, {"state": "expired"})
    assert _poll(conn, newer, newer_secret)[1]["state"] == "approved"


def test_removing_a_joined_machine_ends_its_claim(conn):
    request_id, _ = _ask(conn)
    machine_id = _approve(conn, request_id)[1]["machine_id"]
    assert _request_row(conn, request_id)["claim_until"] > datetime.now(UTC)
    assert call(conn, "DELETE", f"/api/machines/{machine_id}", PANEL_TOKEN)[0] == 200
    assert _request_row(conn, request_id)["claim_until"] <= datetime.now(UTC)


def _while_a_poll_holds_the_request(request_id: str, machine_id: int, method: str, path: str,
                                    body: dict | None = None) -> tuple[int, dict]:
    """Send an owner call while another connection does what a poll does: lock the request
    row, then write the machine row."""
    holder = psycopg.connect(os.environ["WM_TEST_DSN"], row_factory=dict_row)
    answers = []

    def send():
        with psycopg.connect(os.environ["WM_TEST_DSN"], row_factory=dict_row) as own:
            answers.append(call(own, method, path, PANEL_TOKEN, body))

    try:
        holder.execute("SELECT 1 FROM join_requests WHERE id = %s FOR UPDATE", (request_id,))
        thread = threading.Thread(target=send)
        thread.start()
        time.sleep(0.3)
        holder.execute("UPDATE machines SET hostname = hostname WHERE id = %s", (machine_id,))
        holder.commit()
    finally:
        holder.close()
    thread.join()
    return answers[0]


def test_removing_a_machine_while_its_old_request_is_polled_does_not_deadlock(conn):
    request_id, secret = _ask(conn)
    machine_id = _approve(conn, request_id)[1]["machine_id"]
    token = _poll(conn, request_id, secret)[1]["token"]
    assert _while_a_poll_holds_the_request(
        request_id, machine_id, "DELETE", f"/api/machines/{machine_id}") == (200, {"ok": True})
    assert _poll(conn, request_id, secret) == (200, {"state": "expired"})
    assert call(conn, "GET", "/api/machine/whoami", token)[0] == 401


def test_rearming_a_machine_while_its_old_request_is_polled_does_not_deadlock(conn):
    request_id, secret = _ask(conn)
    machine_id = _approve(conn, request_id)[1]["machine_id"]
    status, created = _while_a_poll_holds_the_request(
        request_id, machine_id, "POST", "/api/machines", {"name": "MacBook"})
    assert status == 201 and created["machine_id"] == machine_id
    assert _poll(conn, request_id, secret) == (200, {"state": "expired"})


def test_list_never_carries_a_hash(conn):
    first, _ = _ask(conn, "A")
    second, _ = _ask(conn, "B")
    ended, _ = _ask(conn, "C")
    _shift(conn, ended, expires_at=timedelta(seconds=-1))
    status, body = call(conn, "GET", LIST, PANEL_TOKEN)
    assert status == 200
    assert [r["id"] for r in body["requests"]] == [uuid.UUID(first), uuid.UUID(second)]
    keys = {"id", "name", "hostname", "agent_version", "fingerprint", "created_at", "expires_at"}
    assert all(set(r) == keys for r in body["requests"])
    stored = [_request_row(conn, i)["secret_sha256"] for i in (first, second)]
    text = json.dumps(body, default=str)
    assert not any(digest in text for digest in stored)
    assert call(conn, "GET", LIST, TELEGRAM_TOKEN)[0] == 200


def test_rows_older_than_7_days_deleted_on_create(conn):
    _seed(conn, 2, state="claimed", age=timedelta(days=7, minutes=1))
    _seed(conn, 1, state="denied", age=timedelta(days=6, hours=23))
    _ask(conn)
    rows = conn.execute("SELECT state FROM join_requests ORDER BY created_at").fetchall()
    assert [r["state"] for r in rows] == ["denied", "pending"]


def test_fingerprint_vector():
    digest = hashlib.sha256(bytes(range(32))).hexdigest()
    assert digest == "630dcd2966c4336691125448bbb25b4ff412a49c732db2c8abc1b8581bd710dd"
    assert joins.fingerprint(digest) == "BRW6-K5HH"


def test_poll_body_and_token_never_logged(conn, caplog):
    secret, digest = _secret()
    with caplog.at_level(logging.DEBUG):
        request_id = str(call(conn, "POST", JOIN, None, _body(digest))[1]["id"])
        _poll(conn, request_id, secret)
        _approve(conn, request_id)
        tokens = [_poll(conn, request_id, secret)[1]["token"] for _ in range(2)]
        call(conn, "POST", CANCEL, None, {"id": request_id, "secret": secret})
        other, other_secret = _ask(conn, "Other")
        _deny(conn, other)
        _poll(conn, other, other_secret)
    logged = "\n".join(f"{r.getMessage()} {r.args!r}" for r in caplog.records)
    assert caplog.records, "the flow logs its steps"
    for value in (secret, digest, other_secret, *tokens,
                  *(hashlib.sha256(t.encode()).hexdigest() for t in tokens)):
        assert value not in logged
    assert "MacBook" not in logged


def test_cancel_is_idempotent(conn):
    request_id, secret = _ask(conn)
    for _ in range(2):
        assert call(conn, "POST", CANCEL, None, {"id": request_id, "secret": secret}) == (
            200, {"ok": True})
    assert _request_row(conn, request_id)["state"] == "cancelled"
    assert _deny(conn, request_id) == (200, {"ok": True})
    assert _request_row(conn, request_id)["state"] == "cancelled"

    claimed, claimed_secret = _ask(conn, "Claimed")
    _approve(conn, claimed, "Claimed")
    token = _poll(conn, claimed, claimed_secret)[1]["token"]
    assert call(conn, "POST", CANCEL, None, {"id": claimed, "secret": claimed_secret}) == (
        200, {"ok": True})
    assert _request_row(conn, claimed)["state"] == "claimed"
    assert call(conn, "GET", "/api/machine/whoami", token)[0] == 200


def test_deny_is_idempotent_and_leaves_an_approved_request(conn):
    request_id, _ = _ask(conn)
    for _ in range(2):
        assert _deny(conn, request_id) == (200, {"ok": True})
    approved, _ = _ask(conn, "Approved")
    _approve(conn, approved, "Approved")
    assert _deny(conn, approved) == (200, {"ok": True})
    assert _request_row(conn, approved)["state"] == "approved"


def test_the_constants():
    assert (joins.OPEN_CAP, joins.HOURLY_CAP, joins.PENDING_MINUTES, joins.CLAIM_MINUTES,
            joins.KEEP_DAYS) == (3, 10, 10, 10, 7)
