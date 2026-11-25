"""Web push subscription routes, for the panel only. The outbox lane lives in `outbox.py`."""

import re
from urllib.parse import urlsplit

from . import auth, http

_B64URL = re.compile(r"[A-Za-z0-9_-]+")
ENDPOINT_MAX = 1024
P256DH_LEN = 87
AUTH_LEN = 22
LABEL_MAX = 100


def _b64(value, name: str, length: int) -> str:
    if not isinstance(value, str) or len(value) != length or not _B64URL.fullmatch(value):
        raise http.HttpError(400, f"{name} must be {length} base64url characters")
    return value


def upsert_subscription(conn, body: dict) -> int:
    """Store one browser subscription, keyed by its endpoint: the same endpoint again replaces
    its keys and label and keeps its row. 400 for a bad body."""
    http.refuse_nul(body)
    endpoint = body.get("endpoint")
    if (
        not isinstance(endpoint, str)
        or len(endpoint) > ENDPOINT_MAX
        or not endpoint.startswith("https://")
        or not urlsplit(endpoint).hostname
    ):
        raise http.HttpError(400, f"endpoint must be an https URL of at most {ENDPOINT_MAX} chars")
    keys = body.get("keys")
    if not isinstance(keys, dict):
        raise http.HttpError(400, "keys must be an object")
    p256dh = _b64(keys.get("p256dh"), "keys.p256dh", P256DH_LEN)
    auth = _b64(keys.get("auth"), "keys.auth", AUTH_LEN)
    label = body.get("label")
    if label is not None and (not isinstance(label, str) or len(label) > LABEL_MAX):
        raise http.HttpError(400, f"label must be a string of at most {LABEL_MAX} chars")
    row = conn.execute(
        "INSERT INTO push_subscriptions (endpoint, p256dh, auth, label) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (endpoint) DO UPDATE SET p256dh = EXCLUDED.p256dh, auth = EXCLUDED.auth, "
        "label = EXCLUDED.label RETURNING id",
        (endpoint, p256dh, auth, label),
    ).fetchone()
    return row["id"]


def delete_subscription(conn, sub_id: int) -> bool:
    return conn.execute(
        "DELETE FROM push_subscriptions WHERE id = %s RETURNING id", (sub_id,)
    ).fetchone() is not None


def list_subscriptions(conn) -> list[dict]:
    """Every subscription without its keys and with only the endpoint's host."""
    rows = conn.execute(
        "SELECT id, endpoint, label, created_at, last_ok_at, failures "
        "FROM push_subscriptions ORDER BY id"
    ).fetchall()
    return [
        {
            "id": r["id"],
            "endpoint_host": urlsplit(r["endpoint"]).hostname,
            "label": r["label"],
            "created_at": r["created_at"],
            "last_ok_at": r["last_ok_at"],
            "failures": r["failures"],
        }
        for r in rows
    ]


def lookup_subscription(conn, body: dict) -> dict | None:
    """The stored subscription (with its keys) for an endpoint, or None. 400 for an endpoint
    that is not a string, holds a NUL or is over ENDPOINT_MAX."""
    http.refuse_nul(body)
    endpoint = body.get("endpoint")
    if not isinstance(endpoint, str) or not endpoint or len(endpoint) > ENDPOINT_MAX:
        raise http.HttpError(400, f"endpoint must be a string of at most {ENDPOINT_MAX} chars")
    return conn.execute(
        "SELECT id, endpoint, p256dh, auth FROM push_subscriptions WHERE endpoint = %s",
        (endpoint,),
    ).fetchone()


def _lookup_route(ctx):
    auth.require_panel(ctx.principal)
    found = lookup_subscription(ctx.conn, ctx.body)
    if found is None:
        raise http.HttpError(404, "not found")
    return 200, {"subscription": found}


def _list_route(ctx):
    auth.require_panel(ctx.principal)
    return 200, {"subscriptions": list_subscriptions(ctx.conn)}


def _create_route(ctx):
    auth.require_panel(ctx.principal)
    return 201, {"id": upsert_subscription(ctx.conn, ctx.body)}


def _delete_route(ctx):
    auth.require_panel(ctx.principal)
    if not delete_subscription(ctx.conn, http.path_id(ctx.params["id"])):
        raise http.HttpError(404, "not found")
    return 204, {}


ROUTES = [
    http.Route("GET", re.compile(r"/api/push/subscriptions"), "read", _list_route),
    http.Route("POST", re.compile(r"/api/push/subscriptions/lookup"), "read", _lookup_route),
    http.Route("POST", re.compile(r"/api/push/subscriptions"), "owner", _create_route),
    http.Route(
        "DELETE", re.compile(r"/api/push/subscriptions/(?P<id>\d+)"), "owner", _delete_route
    ),
]
