import os

# Before wm_core is imported: core reads its zone once, and refuses to start without a public URL.
os.environ.setdefault("WM_TZ", "America/New_York")
os.environ.setdefault("WM_PANEL_PUBLIC_URL", "https://panel.example.test")

import helpers
import psycopg
import pytest
from psycopg.rows import dict_row

from wm_core import db, presence

TEST_DSN = os.environ.get("WM_TEST_DSN")


@pytest.fixture(scope="session")
def _database():
    """The test database, or an error. Never a skip: a skipped suite reads green."""
    hint = "start scripts/test_db.sh start wm-<task>-pg <port> and set WM_TEST_DSN"
    if not TEST_DSN:
        raise RuntimeError(f"WM_TEST_DSN unreachable: unset; {hint}")
    try:
        with psycopg.connect(TEST_DSN, connect_timeout=2) as probe:
            probe.execute("SELECT 1")
    except Exception as exc:
        raise RuntimeError(f"WM_TEST_DSN unreachable: {type(exc).__name__}; {hint}") from exc
    return TEST_DSN


@pytest.fixture(autouse=True)
def no_presence():
    """Presence is process memory: a watched session must not leak into the next test."""
    presence.clear()
    yield
    presence.clear()


@pytest.fixture(autouse=True)
def core_env(monkeypatch):
    if TEST_DSN:
        monkeypatch.setenv("WM_DATABASE_URL", TEST_DSN)
    monkeypatch.setenv("WM_PANEL_TOKEN", helpers.PANEL_TOKEN)
    monkeypatch.setenv("WM_TELEGRAM_TOKEN", helpers.TELEGRAM_TOKEN)


@pytest.fixture
def conn(_database):
    """A connection on a schema rebuilt for this test, so tables appended later are covered."""
    with psycopg.connect(_database, autocommit=True) as admin:
        admin.execute("DROP SCHEMA public CASCADE")
        admin.execute("CREATE SCHEMA public")
    with psycopg.connect(_database) as setup:
        db.apply_schema(setup)
    c = psycopg.connect(_database, row_factory=dict_row)
    try:
        yield c
    finally:
        c.close()
