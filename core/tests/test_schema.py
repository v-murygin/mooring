import re

import psycopg
import pytest

from wm_core import db


def _tables(conn):
    return [
        r["table_name"]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY 1"
        ).fetchall()
    ]


def test_schema_applies_twice(conn):
    before = _tables(conn)
    db.apply_schema(conn)
    assert _tables(conn) == before
    assert "machines" in before and "notifications" in before


def _machine(conn):
    mid = conn.execute(
        "INSERT INTO machines (name, state) VALUES ('m', 'active') RETURNING id"
    ).fetchone()["id"]
    conn.commit()
    return mid


def _session(conn, mid, origin):
    conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by, claude_pid, "
        "claude_pid_start) VALUES (%s, %s, '/x', 'running', 't', 42, '2026-01-01T00:00:00Z')",
        (mid, origin),
    )


def test_external_rows_are_unique_by_pid_and_start(conn):
    mid = _machine(conn)
    _session(conn, mid, "external")
    conn.commit()
    with pytest.raises(psycopg.errors.UniqueViolation):
        _session(conn, mid, "external")
    conn.rollback()
    _session(conn, mid, "platform")
    _session(conn, mid, "platform")
    conn.commit()
    n = conn.execute("SELECT count(*) AS n FROM sessions WHERE origin = 'platform'").fetchone()
    assert n["n"] == 2


def test_dedupe_key_is_unique(conn):
    first, created = db.insert_notification(conn, "T", "x", dedupe_key="k")
    second, created_again = db.insert_notification(conn, "T", "y", dedupe_key="k")
    conn.commit()
    assert (created, created_again) == (True, False)
    assert first == second
    assert conn.execute("SELECT count(*) AS n FROM notifications").fetchone()["n"] == 1


def test_the_file_is_creates_then_appended_add_columns_and_carries_every_column(conn):
    # a deployed database never re-runs a CREATE body, so a later column is an appended ALTER
    text = db._schema_path().read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    statements = [s.strip() for s in code.split(";") if s.strip()]
    creates = ("CREATE TABLE IF NOT EXISTS ", "CREATE INDEX IF NOT EXISTS ",
               "CREATE UNIQUE INDEX IF NOT EXISTS ")
    first_alter = next((i for i, s in enumerate(statements) if not s.startswith(creates)),
                       len(statements))
    assert first_alter > 0
    assert all(s.startswith(creates) for s in statements[:first_alter])
    add_column = re.compile(r"ALTER TABLE \w+ ADD COLUMN IF NOT EXISTS \w+ [^;]+")
    assert all(add_column.fullmatch(s) for s in statements[first_alter:]), statements[first_alter:]
    columns = {
        (r["table_name"], r["column_name"]): r for r in conn.execute(
            "SELECT table_name, column_name, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = 'public'").fetchall()
    }
    assert ("notifications", "refused_at") in columns
    for name in ("kind", "suppressed_at"):
        column = columns[("notifications", name)]
        assert (column["is_nullable"], column["column_default"]) == ("YES", None)
    assert {c for t, c in columns if t == "telegram_settings"} == {"id", "settings", "updated_at"}
    assert columns[("telegram_settings", "settings")]["is_nullable"] == "NO"
    assert columns[("sessions", "marker_seq")]["column_default"] == "0"
    accounts = columns[("machines", "accounts")]
    assert (accounts["is_nullable"], accounts["column_default"]) == ("YES", None)
    assert ("machines", "cswap_auto") not in columns
    index = conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_machine_commands_session'"
    ).fetchone()
    assert index is not None and "(session_id, created_at)" in index["indexdef"]
