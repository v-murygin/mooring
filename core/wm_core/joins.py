"""Connect requests: a Mac asks to connect, the owner approves it in the panel, and the Mac's
next poll with its secret receives a machine token. Only the secret's sha256 is stored; the
token is minted at that poll, stored only as sha256 and never logged, nor is a poll body."""

import base64
import hashlib
import hmac
import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta

from . import http, machines

log = logging.getLogger("wm-core")

OPEN_CAP = 3
HOURLY_CAP = 10
PENDING_MINUTES = 10
CLAIM_MINUTES = 10
KEEP_DAYS = 7
POLL_SECONDS = 3
HOSTNAME_MAX = 255

BUSY = ("Too many Macs are waiting to connect. Approve or deny them in the panel, "
        "or pair with a code.")
ENDED = "The request has ended"
PANEL_ONLY = "the panel must approve this"
_NOT_FOUND = "not found"
_FP_PREFIX = b"tether-join-fp:"
_VERSION = re.compile(r"\d+\.\d+\.\d+")
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_SECRET = re.compile(r"[A-Za-z0-9_-]{43}")
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_LISTED = ("id", "name", "hostname", "agent_version", "fingerprint", "created_at", "expires_at")


def fingerprint(secret_sha256: str) -> str:
    """The first 40 bits of sha256(prefix + hash), most significant first, as 8 symbols of
    PAIR_ALPHABET: `XXXX-XXXX`."""
    digest = hashlib.sha256(_FP_PREFIX + bytes.fromhex(secret_sha256)).digest()
    bits = int.from_bytes(digest[:5], "big")
    symbols = "".join(machines.PAIR_ALPHABET[(bits >> (35 - 5 * i)) & 31] for i in range(8))
    return f"{symbols[:4]}-{symbols[4:]}"


def _string(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise http.HttpError(400, f"{key} must be a string")
    return value


def _create_fields(body: dict) -> tuple[str, str, str, str]:
    http.refuse_nul(body)
    name = machines._name(body)
    hostname = _string(body, "hostname")
    if not 1 <= len(hostname) <= HOSTNAME_MAX:
        raise http.HttpError(400, f"hostname must be 1-{HOSTNAME_MAX} characters")
    agent_version = _string(body, "agent_version")
    if not _VERSION.match(agent_version):
        raise http.HttpError(400, "agent_version must start with a version like 0.6.0")
    secret_sha256 = _string(body, "secret_sha256")
    if not _SHA256_HEX.fullmatch(secret_sha256):
        raise http.HttpError(400, "secret_sha256 must be 64 lower-case hex characters")
    return name, hostname, agent_version, secret_sha256


def create(conn, body: dict, now: datetime) -> dict:
    """A pending request. The caps are counted under one advisory lock, so they hold across
    workers; core has no client address it could trust, so they are global."""
    name, hostname, agent_version, secret_sha256 = _create_fields(body)
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('join_requests'))")
    conn.execute("DELETE FROM join_requests WHERE created_at < %s",
                 (now - timedelta(days=KEEP_DAYS),))
    counts = conn.execute(
        "SELECT count(*) FILTER (WHERE state = 'pending' AND expires_at > %(now)s) AS open, "
        "count(*) FILTER (WHERE created_at > %(hour)s) AS hourly FROM join_requests",
        {"now": now, "hour": now - timedelta(hours=1)},
    ).fetchone()
    if counts["open"] >= OPEN_CAP or counts["hourly"] >= HOURLY_CAP:
        raise http.HttpError(429, BUSY)
    request_id = uuid.uuid4()
    expires_at = now + timedelta(minutes=PENDING_MINUTES)
    fp = fingerprint(secret_sha256)
    inserted = conn.execute(
        "INSERT INTO join_requests (id, name, hostname, agent_version, secret_sha256, "
        "fingerprint, state, created_at, expires_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s, %s) "
        "ON CONFLICT (secret_sha256) DO NOTHING RETURNING id",
        (request_id, name, hostname, agent_version, secret_sha256, fp, now, expires_at),
    ).fetchone()
    if inserted is None:
        raise http.HttpError(409, "secret_sha256 is already in use")
    log.info("join request %s made", request_id)
    return {"id": request_id, "fingerprint": fp, "expires_at": expires_at,
            "poll_seconds": POLL_SECONDS}


def _proven(conn, body: dict) -> dict:
    """The request row, locked, when the body's secret matches its hash; else the same 404
    for an unknown id and a wrong secret."""
    http.refuse_nul(body)
    raw_id = _string(body, "id")
    try:
        request_id = uuid.UUID(raw_id)
    except ValueError:
        raise http.HttpError(400, "id must be a UUID") from None
    secret = _string(body, "secret")
    raw = base64.urlsafe_b64decode(secret + "=") if _SECRET.fullmatch(secret) else None
    # One spelling per secret: the last character's two unused bits must be zero.
    if raw is None or base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != secret:
        raise http.HttpError(400, "secret must be 43 characters of urlsafe base64")
    digest = hashlib.sha256(raw).hexdigest()
    row = conn.execute(
        "SELECT * FROM join_requests WHERE id = %s FOR UPDATE", (request_id,)
    ).fetchone()
    if row is None or not hmac.compare_digest(row["secret_sha256"], digest):
        raise http.HttpError(404, _NOT_FOUND)
    return row


def _claim(conn, row: dict) -> dict | None:
    """A fresh token for the approved machine, replacing any earlier one; None when the
    machine no longer waits for this request (removed, or claimed through another one)."""
    wanted = "pairing" if row["state"] == "approved" else "active"
    token = secrets.token_urlsafe(32)
    machine = conn.execute(
        "UPDATE machines SET state = 'active', token_sha256 = %s, pair_code_sha256 = NULL, "
        "pair_expires_at = NULL, hostname = %s, agent_version = %s "
        "WHERE id = %s AND state = %s RETURNING id, name",
        (hashlib.sha256(token.encode()).hexdigest(), row["hostname"], row["agent_version"],
         row["machine_id"], wanted),
    ).fetchone()
    if machine is None:
        return None
    conn.execute("UPDATE join_requests SET state = 'claimed' WHERE id = %s", (row["id"],))
    log.info("join request %s claimed by machine %s", row["id"], machine["id"])
    return {"state": "approved", "machine_id": machine["id"], "name": machine["name"],
            "token": token}


def poll(conn, body: dict, now: datetime) -> dict:
    row = _proven(conn, body)
    state = row["state"]
    if state == "pending":
        return {"state": "pending" if row["expires_at"] > now else "expired"}
    if state in ("denied", "cancelled"):
        return {"state": state}
    if row["claim_until"] > now:
        claimed = _claim(conn, row)
        if claimed is not None:
            return claimed
    return {"state": "expired"}


def cancel(conn, body: dict) -> dict:
    row = _proven(conn, body)
    conn.execute(
        "UPDATE join_requests SET state = 'cancelled' WHERE id = %s "
        "AND state IN ('pending', 'approved')",
        (row["id"],),
    )
    return {"ok": True}


def list_open(conn, now: datetime) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM join_requests WHERE state = 'pending' AND expires_at > %s "
        "ORDER BY created_at, id",
        (now,),
    ).fetchall()
    return [{k: r[k] for k in _LISTED} for r in rows]


def approve(conn, request_id: uuid.UUID, name: str, actor: str, now: datetime) -> dict:
    """One transaction: the request locked, then the machine created or re-armed for the name
    with no pair code, claimable until `claim_until`. Repeating an approve with the name it
    got answers the same while the claim lasts."""
    row = conn.execute(
        "SELECT * FROM join_requests WHERE id = %s FOR UPDATE", (request_id,)
    ).fetchone()
    if row is None:
        raise http.HttpError(404, _NOT_FOUND)
    if row["state"] in ("approved", "claimed") and row["claim_until"] > now:
        machine = conn.execute(
            "SELECT id, name FROM machines WHERE id = %s", (row["machine_id"],)
        ).fetchone()
        if machine["name"] == name:
            return {"machine_id": machine["id"], "name": machine["name"]}
        raise http.HttpError(404, ENDED)
    if row["state"] != "pending" or row["expires_at"] <= now:
        raise http.HttpError(404, ENDED)
    claim_until = now + timedelta(minutes=CLAIM_MINUTES)
    armed = machines.arm(conn, name, now, pair_code_sha256=None, pair_expires_at=claim_until)
    conn.execute(
        "UPDATE join_requests SET state = 'approved', machine_id = %s, decided_at = %s, "
        "decided_by = %s, claim_until = %s WHERE id = %s",
        (armed["machine_id"], now, actor, claim_until, request_id),
    )
    log.info("join request %s approved as machine %s by %s", request_id, armed["machine_id"],
             actor)
    return {"machine_id": armed["machine_id"], "name": name}


def deny(conn, request_id: uuid.UUID, actor: str, now: datetime) -> bool:
    """False for an unknown id; a request that is no longer pending stays as it is."""
    row = conn.execute(
        "SELECT id FROM join_requests WHERE id = %s FOR UPDATE", (request_id,)
    ).fetchone()
    if row is None:
        return False
    denied = conn.execute(
        "UPDATE join_requests SET state = 'denied', decided_at = %s, decided_by = %s "
        "WHERE id = %s AND state = 'pending' RETURNING id",
        (now, actor, request_id),
    ).fetchone()
    if denied is not None:
        log.info("join request %s denied by %s", request_id, actor)
    return True


def _create_route(ctx):
    return 201, create(ctx.conn, ctx.body, ctx.now)


def _poll_route(ctx):
    return 200, poll(ctx.conn, ctx.body, ctx.now)


def _cancel_route(ctx):
    return 200, cancel(ctx.conn, ctx.body)


def _list_route(ctx):
    return 200, {"requests": list_open(ctx.conn, ctx.now)}


def _require_panel(ctx) -> None:
    """The fingerprint is compared on the panel's screen behind Cloudflare Access; another
    owner token must not approve or deny without it."""
    if ctx.principal.actor != "panel":
        raise http.HttpError(403, PANEL_ONLY)


def _approve_route(ctx):
    _require_panel(ctx)
    name = machines._name(ctx.body)
    request_id = uuid.UUID(ctx.params["id"])
    return 200, approve(ctx.conn, request_id, name, ctx.principal.actor, ctx.now)


def _deny_route(ctx):
    _require_panel(ctx)
    if not deny(ctx.conn, uuid.UUID(ctx.params["id"]), ctx.principal.actor, ctx.now):
        raise http.HttpError(404, _NOT_FOUND)
    return 200, {"ok": True}


ROUTES = [
    http.Route("POST", re.compile(r"/api/machines/join"), "public", _create_route),
    http.Route("POST", re.compile(r"/api/machines/join/poll"), "public", _poll_route),
    http.Route("POST", re.compile(r"/api/machines/join/cancel"), "public", _cancel_route),
    http.Route("GET", re.compile(r"/api/join-requests"), "read", _list_route),
    http.Route("POST", re.compile(rf"/api/join-requests/(?P<id>{_UUID})/approve"), "owner",
               _approve_route),
    http.Route("POST", re.compile(rf"/api/join-requests/(?P<id>{_UUID})/deny"), "owner",
               _deny_route),
]
