"""GET /api/health: open, so counts only - never a notification's content."""

import re

from . import http


def _health(ctx):
    row = ctx.conn.execute(
        "SELECT count(*) AS n, "
        "EXTRACT(EPOCH FROM (now() - min(created_at)))::int AS age "
        "FROM notifications WHERE delivered_at IS NULL"
    ).fetchone()
    return 200, {
        "ok": True,
        "db": "ok",
        "outbox_undelivered": row["n"],
        "outbox_oldest_age_seconds": row["age"],
    }


ROUTES = [http.Route("GET", re.compile(r"/api/health"), "public", _health)]
