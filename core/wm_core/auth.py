"""Credentials: two front bearer tokens from the environment, machine tokens from the table."""

import hmac
import os
from dataclasses import dataclass

SCOPES = frozenset({"public", "read", "owner", "machine", "watchdog", "bot"})


@dataclass(frozen=True)
class Principal:
    actor: str
    scopes: frozenset[str]
    machine_id: int | None


PUBLIC = Principal("anonymous", frozenset({"public"}), None)
PANEL_ONLY = "Only the panel can do this"

# Only the telegram front reads the bot token and reports on the bot (scope `bot`).
_FRONTS = (
    ("WM_PANEL_TOKEN", "panel", frozenset({"owner", "read"})),
    ("WM_TELEGRAM_TOKEN", "telegram", frozenset({"owner", "read", "bot"})),
)


def require_panel(principal: Principal) -> None:
    """403 unless the caller is the panel. The telegram front holds `owner` too, but what the
    owner decides on the panel's screen behind Cloudflare Access (approving a Mac, the bot and
    its chats) must never be done with another token."""
    if principal.actor != "panel":
        # Imported here: http imports this module.
        from . import http

        raise http.HttpError(403, PANEL_ONLY)


def resolve(conn, authorization: str | None) -> Principal | None:
    """The principal this Authorization header proves, or None.

    An unset or empty front token never matches: compare_digest("", "") is True, so a
    deploy that lost a token must reject every request, not accept a header-less one.
    """
    if not authorization:
        return None
    for env, actor, scopes in _FRONTS:
        token = os.environ.get(env, "")
        if not token:
            continue
        try:
            if hmac.compare_digest(authorization, f"Bearer {token}"):
                return Principal(actor, scopes, None)
        except TypeError:
            # http.server decodes headers as latin-1; a non-ASCII header makes
            # compare_digest raise. Unauthorized, not a 500.
            return None
    prefix = "Bearer "
    if not authorization.startswith(prefix) or len(authorization) == len(prefix):
        return None
    # Imported here: http imports this module, and machines (and everything it imports)
    # builds http.Route objects at import time, so a top-level import would run them while
    # http is half-loaded.
    from . import machines

    machine_id = machines.machine_for_token(conn, authorization[len(prefix):])
    if machine_id is None:
        return None
    row = conn.execute("SELECT has_watchdog FROM machines WHERE id = %s", (machine_id,)).fetchone()
    scopes = {"machine"} | ({"watchdog"} if row and row["has_watchdog"] else set())
    return Principal(f"machine:{machine_id}", frozenset(scopes), machine_id)
