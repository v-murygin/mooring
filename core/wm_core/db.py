"""Postgres access: one connection factory, the schema apply, the outbox insert."""

import os
from collections.abc import Sequence
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

_DSN_ENV = "WM_DATABASE_URL"
_SCHEMA_ENV = "WM_SCHEMA_PATH"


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
) -> tuple[int, bool]:
    """Queue one outbox row; return `(id, created)`.

    With a `dedupe_key` that is already stored nothing is inserted and the existing
    row's id comes back with `created` False. ON CONFLICT rather than a SELECT first:
    two senders racing on one key would both see no row and both insert.
    Never commits - the caller owns the transaction.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "INSERT INTO notifications "
            "(session_id, title, text, facts, buttons, callbacks, silent, dedupe_key, source) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING "
            "RETURNING id",
            (
                session_id, title, text, Jsonb(list(facts)), Jsonb(list(buttons)),
                Jsonb(list(callbacks)), silent, dedupe_key, source,
            ),
        ).fetchone()
        if row is not None:
            return row["id"], True
        row = cur.execute(
            "SELECT id FROM notifications WHERE dedupe_key = %s", (dedupe_key,)
        ).fetchone()
    return row["id"], False
