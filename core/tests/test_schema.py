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
    assert {"machines", "notifications", "join_requests"} <= set(before)


def _origin_check(conn):
    return conn.execute(
        "SELECT oid, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
        "WHERE conrelid = 'sessions'::regclass AND conname = 'sessions_origin_check'"
    ).fetchone()


def test_a_second_apply_does_not_rebuild_the_origin_check(conn):
    # dropping and adding the constraint rescans the table: a constraint already right stays
    before = _origin_check(conn)
    assert "'local'" not in before["definition"] and "'external'" in before["definition"]
    db.apply_schema(conn)
    conn.commit()
    assert _origin_check(conn) == before


def test_an_old_origin_check_is_rebuilt_once(conn):
    conn.execute("ALTER TABLE sessions DROP CONSTRAINT sessions_origin_check")
    conn.execute("ALTER TABLE sessions ADD CONSTRAINT sessions_origin_check "
                 "CHECK (origin IN ('platform','local','external'))")
    conn.commit()
    old = _origin_check(conn)
    db.apply_schema(conn)
    conn.commit()
    rebuilt = _origin_check(conn)
    assert rebuilt["oid"] != old["oid"] and "'local'" not in rebuilt["definition"]
    db.apply_schema(conn)
    conn.commit()
    assert _origin_check(conn) == rebuilt


def _machine(conn):
    mid = conn.execute(
        "INSERT INTO machines (name, state) VALUES ('m', 'active') RETURNING id"
    ).fetchone()["id"]
    conn.commit()
    return mid


def _session(conn, mid, origin):
    conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by, agent_pid, "
        "agent_pid_start) VALUES (%s, %s, '/x', 'running', 't', 42, '2026-01-01T00:00:00Z')",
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
    # the 0.4.0 CHECK swap is one idempotent DO block; its inner semicolons are not statements
    code = re.sub(r"DO \$\$ BEGIN.*?END \$\$", "DO_BLOCK", code, flags=re.DOTALL)
    statements = [s.strip() for s in code.split(";") if s.strip()]
    creates = ("CREATE TABLE IF NOT EXISTS ", "CREATE INDEX IF NOT EXISTS ",
               "CREATE UNIQUE INDEX IF NOT EXISTS ")
    first_alter = next((i for i, s in enumerate(statements) if not s.startswith(creates)),
                       len(statements))
    assert first_alter > 0
    assert all(s.startswith(creates) for s in statements[:first_alter])
    add_column = re.compile(r"ALTER TABLE \w+ ADD COLUMN IF NOT EXISTS \w+ [^;]+")
    # after the first ALTER only idempotent additions: a column, a table or an index, or the
    # one DO block
    additive = [s for s in statements[first_alter:] if s != "DO_BLOCK" and not s.startswith(creates)]
    assert all(add_column.fullmatch(s) for s in additive), additive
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


def test_feature_columns_exist(conn):
    rows = conn.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public'"
    ).fetchall()
    types = {(r["table_name"], r["column_name"]): r["data_type"] for r in rows}
    assert types[("sessions", "archived_at")] == "timestamp with time zone"
    assert types[("sessions", "forked_from")] == "integer"
    assert types[("sessions", "worktree")] == "jsonb"
    assert types[("notifications", "push_claimed_at")] == "timestamp with time zone"
    assert types[("notifications", "push_done_at")] == "timestamp with time zone"
    idx = {r["indexname"] for r in conn.execute("SELECT indexname FROM pg_indexes").fetchall()}
    assert {"idx_sessions_archived", "idx_notifications_push_due"} <= idx


def test_push_subscriptions_table(conn):
    sql = "INSERT INTO push_subscriptions (endpoint, p256dh, auth, label) VALUES (%s, 'k', 'a', %s)"
    conn.execute(sql, ("https://push.example/1", "iPhone"))
    conn.execute(sql, ("https://push.example/2", "Mac Safari"))
    conn.commit()
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(sql, ("https://push.example/1", "again"))
    conn.rollback()
    n = conn.execute("SELECT count(*) AS n FROM push_subscriptions").fetchone()["n"]
    assert n == 2


def _platform_session(conn, mid):
    return conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
        "VALUES (%s, 'platform', '/x', 'running', 't') RETURNING id", (mid,)).fetchone()["id"]


def test_telegram_topics_table(conn):
    mid = _machine(conn)
    sid, other = _platform_session(conn, mid), _platform_session(conn, mid)
    sql = "INSERT INTO telegram_topics (chat_id, session_id, message_thread_id) VALUES (%s, %s, %s)"
    conn.execute(sql, (1001, sid, 7))
    conn.commit()
    with pytest.raises(psycopg.errors.UniqueViolation):  # one topic id per chat
        conn.execute(sql, (1001, other, 7))
    conn.rollback()
    with pytest.raises(psycopg.errors.UniqueViolation):  # one topic per session per chat
        conn.execute(sql, (1001, sid, 8))
    conn.rollback()
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute(sql, (1001, 999999, 9))
    conn.rollback()
    conn.execute(sql, (2002, other, 7))  # another chat may reuse the id
    row = conn.execute("SELECT created_at FROM telegram_topics WHERE chat_id = 2002").fetchone()
    assert row["created_at"] is not None


def _command(conn, mid, type_):
    conn.execute(
        "INSERT INTO machine_commands (id, machine_id, type, args, requested_by) "
        "VALUES (gen_random_uuid(), %s, %s, '{}', 't')",
        (mid, type_),
    )


def test_command_type_check_accepts_worktree_remove(conn):
    mid = _machine(conn)
    _command(conn, mid, "worktree_remove")
    conn.commit()
    with pytest.raises(psycopg.errors.CheckViolation):
        _command(conn, mid, "bogus")
    conn.rollback()


def test_command_check_block_is_idempotent(conn):
    db.apply_schema(conn)
    db.apply_schema(conn)
    conn.commit()
    defs = conn.execute(
        "SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint "
        "WHERE conname = 'machine_commands_type_check'"
    ).fetchall()
    assert len(defs) == 1
    assert defs[0]["d"].count("worktree_remove") == 1


def test_schedule_tables_and_session_column(conn):
    db.apply_schema(conn)
    rows = conn.execute(
        "SELECT table_name, column_name, data_type, column_default FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name IN ('schedules', 'schedule_runs', 'sessions')"
    ).fetchall()
    cols = {(r["table_name"], r["column_name"]): r for r in rows}
    assert cols[("sessions", "schedule_id")]["data_type"] == "integer"
    assert cols[("schedules", "recurrence")]["data_type"] == "jsonb"
    assert cols[("schedules", "tz")]["column_default"] == "'America/New_York'::text"
    assert cols[("schedules", "catch_up_minutes")]["column_default"] == "720"
    assert cols[("schedules", "overlap")]["column_default"] == "'skip'::text"
    assert {c for t, c in cols if t == "schedule_runs"} == {
        "id", "schedule_id", "due_at", "manual", "status", "reason", "session_id", "created_at",
        "updated_at"}
    idx = {r["indexname"] for r in conn.execute("SELECT indexname FROM pg_indexes").fetchall()}
    assert {"idx_schedules_due", "uq_schedule_runs_waiting", "idx_schedule_runs_schedule"} <= idx
    mid = _machine(conn)
    sql = ("INSERT INTO schedules (name, machine_id, cwd, prompt, model, effort, permission_mode, "
           "recurrence, created_by, overlap, catch_up_minutes) VALUES ('n', %s, '/x', 'p', 'm', "
           "'high', 'auto', '{}', 't', %s, %s) RETURNING id")
    sid = conn.execute(sql, (mid, "skip", 720)).fetchone()["id"]
    conn.commit()
    for overlap, catch_up in (("queue", 720), ("skip", 2881), ("skip", -1)):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(sql, (mid, overlap, catch_up))
        conn.rollback()
    run = "INSERT INTO schedule_runs (schedule_id, due_at, status) VALUES (%s, %s, %s)"
    conn.execute(run, (sid, "2030-01-01T00:00:00Z", "waiting"))
    conn.commit()
    # one waiting run per schedule, one run per due
    for due, status in (("2030-01-02T00:00:00Z", "waiting"), ("2030-01-01T00:00:00Z", "missed")):
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(run, (sid, due, status))
        conn.rollback()
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(run, (sid, "2030-01-03T00:00:00Z", "done"))
    conn.rollback()
    conn.execute("INSERT INTO sessions (machine_id, origin, cwd, state, created_by, schedule_id) "
                 "VALUES (%s, 'platform', '/x', 'starting', 't', %s)", (mid, sid))
    conn.commit()


def _prompts_key(conn) -> str:
    row = conn.execute(
        "SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint "
        "WHERE conrelid = 'telegram_prompts'::regclass AND contype = 'p'"
    ).fetchone()
    conn.rollback()
    return row["d"]


def test_schema_applies_twice_and_moves_the_prompts_key(conn):
    # a database as deployed before deliveries: prompts keyed on the message alone, with rows
    conn.execute("DROP TABLE notification_deliveries")
    conn.execute("ALTER TABLE telegram_prompts DROP CONSTRAINT telegram_prompts_pkey")
    conn.execute("ALTER TABLE telegram_prompts DROP COLUMN chat_id")
    conn.execute("ALTER TABLE telegram_prompts ADD PRIMARY KEY (telegram_message_id)")
    mid = _machine(conn)
    sid = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by) "
        "VALUES (%s, 'platform', '/x', 'running', 't') RETURNING id", (mid,)
    ).fetchone()["id"]
    for message_id in (500, 501):
        conn.execute("INSERT INTO telegram_prompts (telegram_message_id, session_id, marker_id) "
                     "VALUES (%s, %s, 1)", (message_id, sid))
    nid, _ = db.insert_notification(conn, "T", "x")
    conn.commit()

    for _ in range(2):
        db.apply_schema(conn)
        # rows without their chat keep the old key: nothing is lost, nothing fails
        assert _prompts_key(conn) == "PRIMARY KEY (telegram_message_id)"
    assert "notification_deliveries" in _tables(conn)
    assert conn.execute("SELECT count(*) AS n FROM telegram_prompts").fetchone()["n"] == 2
    conn.rollback()

    conn.execute("UPDATE telegram_prompts SET chat_id = 5550001")
    conn.commit()
    for _ in range(2):
        db.apply_schema(conn)
        assert _prompts_key(conn) == "PRIMARY KEY (chat_id, telegram_message_id)"
    rows = conn.execute(
        "SELECT chat_id, telegram_message_id FROM telegram_prompts ORDER BY 2").fetchall()
    assert [tuple(r.values()) for r in rows] == [(5550001, 500), (5550001, 501)]
    # the same message id in another chat is another prompt
    conn.execute("INSERT INTO telegram_prompts (chat_id, telegram_message_id, session_id, "
                 "marker_id) VALUES (5550002, 500, %s, 1)", (sid,))
    conn.commit()
    with pytest.raises(psycopg.errors.NotNullViolation):
        conn.execute("INSERT INTO telegram_prompts (telegram_message_id, session_id, marker_id) "
                     "VALUES (900, %s, 1)", (sid,))
    conn.rollback()
    assert conn.execute("SELECT id FROM notifications").fetchone()["id"] == nid
    conn.rollback()


def test_a_fresh_database_keys_prompts_on_chat_and_message(conn):
    assert _prompts_key(conn) == "PRIMARY KEY (chat_id, telegram_message_id)"


def test_deliveries_are_indexed_by_chat(conn):
    index = conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_deliveries_chat'"
    ).fetchone()
    assert index is not None and "(chat_id, notification_id)" in index["indexdef"]


def test_old_database_is_renamed(conn):
    # a database as deployed before the neutral names: old columns, the `local` origin and
    # Claude's mode names in both tables
    conn.execute("ALTER TABLE sessions DROP COLUMN agent")
    conn.execute("ALTER TABLE sessions DROP COLUMN capabilities")
    conn.execute("ALTER TABLE schedules DROP COLUMN agent")
    conn.execute("ALTER TABLE sessions RENAME COLUMN agent_session_id TO claude_session_id")
    conn.execute("ALTER TABLE sessions RENAME COLUMN agent_pid TO claude_pid")
    conn.execute("ALTER TABLE sessions RENAME COLUMN agent_pid_start TO claude_pid_start")
    conn.execute("ALTER TABLE sessions DROP CONSTRAINT sessions_origin_check")
    conn.execute("ALTER TABLE sessions ADD CONSTRAINT sessions_origin_check "
                 "CHECK (origin IN ('platform','local','external'))")
    mid = _machine(conn)
    modes = ("manual", "acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions")
    origins = ("local", "external", "platform", "platform", "platform", "platform")
    for origin, mode in zip(origins, modes, strict=True):
        conn.execute(
            "INSERT INTO sessions (machine_id, origin, cwd, state, created_by, permission_mode) "
            "VALUES (%s, %s, '/x', 'running', 't', %s)", (mid, origin, mode))
        conn.execute(
            "INSERT INTO schedules (name, machine_id, cwd, prompt, model, effort, "
            "permission_mode, recurrence, created_by) "
            "VALUES ('n', %s, '/x', 'p', 'm', 'high', %s, '{}', 't')", (mid, mode))
    conn.commit()

    for _ in range(2):
        db.apply_schema(conn)
        conn.commit()

    columns = {
        (r["table_name"], r["column_name"]): r for r in conn.execute(
            "SELECT table_name, column_name, column_default FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name IN ('sessions', 'schedules')"
        ).fetchall()
    }
    for name in ("agent_session_id", "agent_pid", "agent_pid_start", "capabilities"):
        assert ("sessions", name) in columns
    for name in ("claude_session_id", "claude_pid", "claude_pid_start"):
        assert ("sessions", name) not in columns
    assert columns[("sessions", "agent")]["column_default"] == "'claude'::text"
    assert columns[("schedules", "agent")]["column_default"] == "'claude'::text"
    rows = conn.execute("SELECT origin, permission_mode FROM sessions ORDER BY id").fetchall()
    assert [(r["origin"], r["permission_mode"]) for r in rows] == [
        ("external", "ask"), ("external", "auto_edit"), ("platform", "plan"),
        ("platform", "auto"), ("platform", "allowed_only"), ("platform", "full")]
    modes_now = conn.execute("SELECT permission_mode FROM schedules ORDER BY id").fetchall()
    assert [r["permission_mode"] for r in modes_now] == [
        "ask", "auto_edit", "plan", "auto", "allowed_only", "full"]
    agents = conn.execute("SELECT DISTINCT agent FROM sessions").fetchall()
    assert [r["agent"] for r in agents] == ["claude"]
    with pytest.raises(psycopg.errors.CheckViolation):
        _session(conn, mid, "local")
    conn.rollback()


def test_schedule_account_renamed(conn):
    # an old database holds `switch_to`; applying the schema renames it once and keeps the value
    mid = _machine(conn)
    conn.execute("ALTER TABLE schedules RENAME COLUMN account TO switch_to")
    conn.execute(
        "INSERT INTO schedules (name, machine_id, cwd, prompt, model, effort, permission_mode, "
        "switch_to, recurrence, created_by) VALUES ('s', %s, '/w', 'p', 'opus', 'high', 'ask', 3, "
        "'{}', 't')", (mid,))
    conn.commit()
    for _ in range(2):
        db.apply_schema(conn)
        conn.commit()
        columns = {r["column_name"] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'schedules'").fetchall()}
        assert "account" in columns and "switch_to" not in columns
        assert conn.execute("SELECT account FROM schedules").fetchone()["account"] == 3


def test_agents_and_account_columns(conn):
    types = {(r["table_name"], r["column_name"]): r["data_type"] for r in conn.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public'").fetchall()}
    assert types[("machines", "agents")] == "jsonb"
    assert types[("sessions", "account")] == "integer"
    assert types[("schedules", "account")] == "integer"
