"""The Telegram topic of each session per chat: ids only.

The telegram service makes a topic in Telegram, then binds it here; the first binding of a
session in a chat wins. Core also decides at claim time which notices route to a topic and what
the topic is called.
"""

import re

from . import answers, http, notify, redact

# The notice kinds that belong to one session; every other notice goes to the main chat.
TOPIC_KINDS = frozenset(
    {"needs_input", "failed", "report", "paused", "schedule", "command_not_done", "live", "pr"}
)
# Kinds that go to a topic only when one is bound: each run of a schedule is a new session, so
# its "started" line alone never makes a topic.
BOUND_ONLY_KINDS = frozenset({"schedule"})
NAME_CHARS = 100
_BIGINT_MAX = 2**63 - 1
_ARCHIVED = "Archived sessions have no topic"


def name_of(title: str | None, session_id: int) -> str:
    """The topic name: the title's first line without secrets, else `Session <id>`."""
    return notify.first_line(redact.text(title or ""), NAME_CHARS) or f"Session {session_id}"


def for_claim(conn, row: dict) -> dict | None:
    """The `topic` of one claim row (its `chat_id` is the delivery's chat): None for a notice
    that is no session's or whose session is archived, else the bound topic id (or None) and
    the name to make one with. A BOUND_ONLY_KINDS notice of a session with no topic in the chat
    is None too."""
    if row.get("session_id") is None or row.get("kind") not in TOPIC_KINDS:
        return None
    found = conn.execute(
        "SELECT COALESCE(s.title, s.agent_title) AS title, s.archived_at, t.message_thread_id "
        "FROM sessions s "
        "LEFT JOIN telegram_topics t ON t.session_id = s.id AND t.chat_id = %s "
        "WHERE s.id = %s",
        (row["chat_id"], row["session_id"]),
    ).fetchone()
    if found is None or found["archived_at"] is not None:
        return None
    if row["kind"] in BOUND_ONLY_KINDS and found["message_thread_id"] is None:
        return None
    return {
        "message_thread_id": found["message_thread_id"],
        "name": name_of(found["title"], row["session_id"]),
    }


def _chat(ctx) -> int:
    chat_id = int(ctx.params["chat"])
    if not -(2**63) <= chat_id <= _BIGINT_MAX:
        raise http.HttpError(404, "not found")
    return chat_id


def _topic_id(value) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= _BIGINT_MAX:
        raise http.HttpError(400, "message_thread_id must be an integer")
    return value


def _open_session(conn, session_id: int) -> dict:
    """The session row, 404 when unknown and 409 when archived."""
    row = conn.execute(
        "SELECT COALESCE(title, agent_title) AS title, archived_at FROM sessions WHERE id = %s",
        (session_id,)
    ).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    if row["archived_at"] is not None:
        raise http.HttpError(409, _ARCHIVED)
    return row


def _lookup_route(ctx):
    chat_id, session_id = _chat(ctx), http.path_id(ctx.params["session_id"])
    session = _open_session(ctx.conn, session_id)
    bound = ctx.conn.execute(
        "SELECT message_thread_id FROM telegram_topics WHERE chat_id = %s AND session_id = %s",
        (chat_id, session_id),
    ).fetchone()
    return 200, {
        "session_id": session_id,
        "message_thread_id": bound["message_thread_id"] if bound else None,
        "name": name_of(session["title"], session_id),
    }


def _bind_route(ctx):
    chat_id, session_id = _chat(ctx), http.path_id(ctx.params["session_id"])
    topic_id = _topic_id(ctx.body.get("message_thread_id"))
    conn = ctx.conn
    if conn.execute(
        "SELECT 1 FROM telegram_chats WHERE chat_id = %s FOR SHARE", (chat_id,)
    ).fetchone() is None:
        raise http.HttpError(404, "chat not linked")
    _open_session(conn, session_id)
    made = conn.execute(
        "INSERT INTO telegram_topics (chat_id, session_id, message_thread_id) "
        "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING RETURNING message_thread_id",
        (chat_id, session_id, topic_id),
    ).fetchone()
    if made is not None:
        return 200, {"session_id": session_id, "message_thread_id": topic_id, "created": True}
    stored = conn.execute(
        "SELECT message_thread_id FROM telegram_topics WHERE chat_id = %s AND session_id = %s",
        (chat_id, session_id),
    ).fetchone()
    if stored is None:  # the topic id is another session's
        raise http.HttpError(409, "That topic belongs to another session")
    return 200, {
        "session_id": session_id,
        "message_thread_id": stored["message_thread_id"],
        "created": False,
    }


def _drop_route(ctx):
    chat_id, session_id = _chat(ctx), http.path_id(ctx.params["session_id"])
    topic_id = _topic_id(ctx.body.get("message_thread_id"))
    dropped = ctx.conn.execute(
        "DELETE FROM telegram_topics WHERE chat_id = %s AND session_id = %s "
        "AND message_thread_id = %s RETURNING 1",
        (chat_id, session_id, topic_id),
    ).fetchone()
    return 200, {"dropped": dropped is not None}


def _by_id_route(ctx):
    chat_id = _chat(ctx)
    topic_id = int(ctx.params["topic_id"])
    if topic_id > _BIGINT_MAX:
        raise http.HttpError(404, "not found")
    bound = ctx.conn.execute(
        "SELECT session_id FROM telegram_topics WHERE chat_id = %s AND message_thread_id = %s",
        (chat_id, topic_id),
    ).fetchone()
    if bound is None:
        raise http.HttpError(404, "not found")
    return 200, answers.session_target(ctx.conn, bound["session_id"], None)


def _archived_route(ctx):
    raw = ctx.query.get("limit", "10")
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 50:
        raise http.HttpError(400, "limit must be 1 to 50")
    rows = ctx.conn.execute(
        "SELECT t.chat_id, t.session_id, t.message_thread_id FROM telegram_topics t "
        "JOIN sessions s ON s.id = t.session_id WHERE s.archived_at IS NOT NULL "
        "ORDER BY t.session_id, t.chat_id LIMIT %s",
        (int(raw),),
    ).fetchall()
    return 200, {"topics": [dict(r) for r in rows]}


_BASE = r"/api/telegram/topics"
_SESSION = _BASE + r"/(?P<chat>-?\d{1,19})/sessions/(?P<session_id>\d+)"

ROUTES = [
    http.Route("GET", re.compile(_BASE + r"/archived"), "bot", _archived_route),
    http.Route("GET", re.compile(_SESSION), "bot", _lookup_route),
    http.Route("PUT", re.compile(_SESSION), "bot", _bind_route),
    http.Route("POST", re.compile(_SESSION + r"/drop"), "bot", _drop_route),
    http.Route(
        "GET", re.compile(_BASE + r"/(?P<chat>-?\d{1,19})/by-id/(?P<topic_id>\d{1,19})"),
        "bot", _by_id_route,
    ),
]
