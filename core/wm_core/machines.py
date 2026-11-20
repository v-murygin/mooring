"""Machines: token lookup. Pairing, heartbeat and the machine routes arrive with task C1."""

import hashlib

ROUTES = []


def machine_for_token(conn, token: str) -> int | None:
    digest = hashlib.sha256(token.encode()).hexdigest()
    row = conn.execute(
        "SELECT id FROM machines WHERE token_sha256 = %s AND state = 'active'", (digest,)
    ).fetchone()
    return row["id"] if row else None
