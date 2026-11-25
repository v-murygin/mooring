"""Postgres access: one connection factory, the schema apply, the outbox insert, and the
scrub that keeps the DSN out of a logged exception."""

import os
import urllib.parse
from collections.abc import Sequence
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import deliveries, redact

_DSN_ENV = "WM_DATABASE_URL"
_SCHEMA_ENV = "WM_SCHEMA_PATH"


def _dsn_secrets(dsn: str) -> list[str]:
    """Strings that must never reach a log: the DSN and its password, raw and decoded."""
    if not dsn:
        return []
    found = [dsn]
    try:
        pw = urllib.parse.urlsplit(dsn).password
    except ValueError:
        pw = None
    if pw:
        found.append(pw)
        decoded = urllib.parse.unquote(pw)
        if decoded != pw:
            found.append(decoded)
    return found


def safe_exc(err: BaseException) -> str:
    """Render an exception with the DSN and its password scrubbed: a malformed conninfo can
    make the driver embed the whole connection string in its message."""
    msg = str(err)
    for secret in _dsn_secrets(os.environ.get(_DSN_ENV, "")):
        msg = msg.replace(secret, "***")
    return f"{type(err).__name__}: {msg[:200]}"


def _schema_path() -> Path:
    override = os.environ.get(_SCHEMA_ENV)
    if override:
        return Path(override)
    # this file is core/wm_core/db.py; the schema lives at repo-root db/schema.sql
    return Path(__file__).resolve().parents[2] / "db" / "schema.sql"


def connect(dsn: str | None = None) -> psycopg.Connection:
    dsn = dsn or os.environ.get(_DSN_ENV)
    if not dsn:
        raise RuntimeError(
            f"{_DSN_ENV} is not set; core needs a Postgres DSN, e.g. "
            "postgresql://user:pass@host:5432/dbname"
        )
    return psycopg.connect(dsn, row_factory=dict_row)


def apply_schema(conn: psycopg.Connection) -> None:
    sql = _schema_path().read_text()
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


def insert_notification(
    conn: psycopg.Connection,
    title: str,
    text: str,
    *,
    facts: Sequence[str] = (),
    buttons: Sequence[dict] = (),
    callbacks: Sequence[dict] = (),
    silent: bool = False,
    dedupe_key: str | None = None,
    source: str = "platform",
    session_id: int | None = None,
    kind: str | None = None,
    quote: str | None = None,
    chat_id: int | None = None,
    thread_key: str | None = None,
    thread_step: str | None = None,
) -> tuple[int, bool]:
    """Queue one outbox row with its deliveries; return `(id, created)`.

    `chat_id` names the one chat the notice is for; None is every linked chat that is not
    muted at this moment.
    Rows sharing a `thread_key` are the steps of one action (`thread_step` `first`,
    `progress`, `final_ok`, `final_fail`), delivered as one message.
    With a `dedupe_key` that is already stored nothing is inserted and the existing
    row's id comes back with `created` False. ON CONFLICT rather than a SELECT first:
    two senders racing on one key would both see no row and both insert.
    `title`, `text` and `quote` pass through `redact`; buttons and callbacks stay exact.
    Never commits - the caller owns the transaction.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "INSERT INTO notifications "
            "(session_id, title, text, facts, buttons, callbacks, silent, dedupe_key, source, kind, "
            "quote, chat_id, thread_key, thread_step) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING "
            "RETURNING id",
            (
                session_id, redact.text(title), redact.text(text), Jsonb(list(facts)),
                Jsonb(list(buttons)), Jsonb(list(callbacks)), silent, dedupe_key, source, kind,
                redact.text(quote), chat_id, thread_key, thread_step,
            ),
        ).fetchone()
        if row is not None:
            deliveries.make(conn, row["id"], chat_id)
            return row["id"], True
        row = cur.execute(
            "SELECT id FROM notifications WHERE dedupe_key = %s", (dedupe_key,)
        ).fetchone()
    return row["id"], False
