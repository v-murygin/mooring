"""A session's pull request from the heartbeat: what is stored, the status served, and the
notices on a change. Postgres from WM_TEST_DSN."""
from datetime import UTC, datetime, timedelta

import pytest
from helpers import PANEL_TOKEN, call, make_machine

from wm_core import prs

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
URL = "https://github.com/o/r/pull/7"
OPEN = {"number": 7, "url": URL, "state": "open", "checks": "passing", "conflict": False,
        "review": "none"}
BEAT = {"agent_version": "0.13.0", "cswap_version": None, "pid": 1,
        "boot_time": "2026-12-04T08:00:00+00:00", "roots": [], "sessions": None}


def pr(**over) -> dict:
    return {**OPEN, **over}


def _session(conn, machine_id: int, *, state: str = "running", title: str | None = None,
             value: dict | None = None) -> int:
    from psycopg.types.json import Jsonb
    sid = conn.execute(
        "INSERT INTO sessions (machine_id, origin, cwd, state, created_by, title, pr) "
        "VALUES (%s, 'platform', '/w', %s, 'test', %s, %s) RETURNING id",
        (machine_id, state, title, None if value is None else Jsonb(value)),
    ).fetchone()["id"]
    conn.commit()
    return sid


def _stored(conn, sid: int):
    return conn.execute("SELECT pr FROM sessions WHERE id = %s", (sid,)).fetchone()["pr"]


def _notices(conn) -> list[dict]:
    return conn.execute(
        "SELECT kind, title, text, facts, buttons, session_id, dedupe_key FROM notifications "
        "WHERE kind = 'pr' ORDER BY id").fetchall()


@pytest.mark.parametrize("value, status", [
    (pr(state="merged", conflict=True, checks="failing"), "merged"),
    (pr(state="closed", checks="failing"), "closed"),
    (pr(conflict=True, checks="failing"), "conflict"),
    (pr(checks="failing", review="changes_requested"), "checks_failing"),
    (pr(review="changes_requested", checks="pending"), "changes_requested"),
    (pr(checks="pending", review="approved"), "checks_pending"),
    (pr(review="approved"), "approved"),
    (pr(), "open"),
    (pr(checks="none", review="required"), "open"),
    (pr(state="draft"), "draft"),
    (pr(state="draft", checks="failing"), "checks_failing"),
    (None, None),
])
def test_status_priority(value, status):
    assert prs.status(value) == status


@pytest.mark.parametrize("value", [
    {k: v for k, v in OPEN.items() if k != "review"}, {**OPEN, "title": "x"},
    pr(state="weird"), pr(checks="red"), pr(review="yes"), pr(number=0), pr(number="7"),
    pr(number=True), pr(url="http://github.com/o/r/pull/7"),
    pr(url="https://github.com/" + "x" * 282), pr(conflict="no"), "open", 7, [],
])
def test_clean_refuses_bad_values(value):
    assert prs.clean(value) is prs.INVALID


def test_clean_keeps_good_values():
    assert prs.clean(None) is None
    assert prs.clean(pr()) == OPEN


def test_apply_stores_and_skips_alone(conn):
    mine, _ = make_machine(conn, "Mine")
    other, _ = make_machine(conn, "Other")
    live = _session(conn, mine)
    ended = _session(conn, mine, state="ended")
    foreign = _session(conn, other)
    bad = _session(conn, mine)
    prs.apply(conn, mine, {str(live): OPEN, str(ended): OPEN, str(foreign): OPEN,
                           str(bad): pr(state="weird"), "abc": OPEN, "999999": OPEN}, NOW)
    assert _stored(conn, live) == OPEN
    assert [_stored(conn, s) for s in (ended, foreign, bad)] == [None, None, None]
    prs.apply(conn, mine, [OPEN], NOW)                       # not an object: ignored
    prs.apply(conn, mine, {str(live): None}, NOW)
    assert _stored(conn, live) is None


def test_first_value_sends_no_notice(conn):
    mine, _ = make_machine(conn, "Mine")
    sid = _session(conn, mine)
    prs.apply(conn, mine, {str(sid): pr(checks="failing")}, NOW)
    assert _notices(conn) == []


@pytest.mark.parametrize("new, title", [
    (pr(checks="failing"), "❌ CI failing · Fix login"),
    (pr(conflict=True), "⚠️ Conflict · Fix login"),
    (pr(review="changes_requested"), "✏️ Changes requested · Fix login"),
    (pr(state="merged"), "\U0001f7e3 Merged · Fix login"),
])
def test_notice_on_each_trigger(conn, new, title):
    mine, _ = make_machine(conn, "Mine")
    sid = _session(conn, mine, title="Fix login", value=OPEN)
    prs.apply(conn, mine, {str(sid): new}, NOW)
    [notice] = _notices(conn)
    assert notice["title"] == title and notice["session_id"] == sid
    assert "PR #7" in notice["facts"]
    assert {"text": "Pull request", "url": URL} in notice["buttons"]
    assert notice["buttons"][-1]["text"] == "Open in panel"
    prs.apply(conn, mine, {str(sid): new}, NOW + timedelta(minutes=2))
    assert len(_notices(conn)) == 1                          # same status again: nothing


def test_ci_passing_again_after_a_run_in_between(conn):
    mine, _ = make_machine(conn, "Mine")
    sid = _session(conn, mine, value=OPEN)
    prs.apply(conn, mine, {str(sid): pr(checks="failing")}, NOW)
    prs.apply(conn, mine, {str(sid): pr(checks="pending")}, NOW + timedelta(minutes=2))
    assert len(_notices(conn)) == 1                          # CI failing
    prs.apply(conn, mine, {str(sid): pr(checks="passing")}, NOW + timedelta(minutes=4))
    assert [n["title"] for n in _notices(conn)][1] == f"\u2705 CI passing again · Session {sid}"
    prs.apply(conn, mine, {str(sid): pr(checks="pending")}, NOW + timedelta(minutes=6))
    prs.apply(conn, mine, {str(sid): pr(checks="passing")}, NOW + timedelta(minutes=8))
    assert len(_notices(conn)) == 2                          # passing again only once


def test_ci_passing_again_is_about_the_same_pull_request(conn):
    mine, _ = make_machine(conn, "Mine")
    sid = _session(conn, mine, value=OPEN)
    prs.apply(conn, mine, {str(sid): pr(checks="failing")}, NOW)
    other = pr(number=8, url="https://github.com/o/r/pull/8", checks="passing")
    prs.apply(conn, mine, {str(sid): other}, NOW + timedelta(minutes=2))
    assert len(_notices(conn)) == 1
    assert _stored(conn, sid)["url"] == other["url"]


def _session_pr(conn, sid: int, value: dict) -> None:
    from psycopg.types.json import Jsonb
    conn.execute("UPDATE sessions SET pr = %s WHERE id = %s", (Jsonb(value), sid))
    conn.commit()


@pytest.mark.parametrize("new", [pr(checks="pending"), pr(review="approved"), pr(state="draft"),
                                 pr(state="closed")])
def test_no_notice_for_quiet_changes(conn, new):
    mine, _ = make_machine(conn, "Mine")
    sid = _session(conn, mine, value=OPEN)
    prs.apply(conn, mine, {str(sid): new}, NOW)
    assert _notices(conn) == []
    assert _stored(conn, sid) == new


def test_one_notice_per_pr(conn):
    mine, _ = make_machine(conn, "Mine")
    sids = [_session(conn, mine, value=OPEN) for _ in range(3)]
    prs.apply(conn, mine, {str(s): pr(state="merged") for s in reversed(sids)}, NOW)
    [notice] = _notices(conn)
    assert notice["session_id"] == min(sids)


def test_heartbeat_with_prs_stores_and_bad_entries_never_fail_it(conn):
    mine, token = make_machine(conn, "Mine")
    sid = _session(conn, mine)
    beat = {**BEAT, "prs": {str(sid): OPEN, "x": OPEN, str(sid + 1000): pr(state="weird")}}
    assert call(conn, "POST", "/api/machine/heartbeat", token, beat)[0] == 200
    assert _stored(conn, sid) == OPEN
    for odd in ([], "x", None, {str(sid): "open"}):
        assert call(conn, "POST", "/api/machine/heartbeat", token, {**BEAT, "prs": odd})[0] == 200
    assert _stored(conn, sid) == OPEN


def test_session_json_serves_pr_and_status(conn):
    mine, _ = make_machine(conn, "Mine")
    with_pr = _session(conn, mine, value=pr(checks="failing"))
    without = _session(conn, mine)
    status, body = call(conn, "GET", "/api/sessions?view=all", PANEL_TOKEN)
    assert status == 200
    shown = {s["id"]: s for s in body["sessions"]}
    assert shown[with_pr]["pr"] == pr(checks="failing")
    assert shown[with_pr]["pr_status"] == "checks_failing"
    assert shown[without]["pr"] is None and shown[without]["pr_status"] is None
