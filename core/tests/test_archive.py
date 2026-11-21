"""Archive (spec P9): only ended sessions, hidden from the ended and all lists, back by unarchive
or a resume."""

from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    events_of,
    fresh_absences,
    machine,
    session_row,
)


def archive(conn, sid: int, action: str = "archive") -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/{action}", PANEL_TOKEN)


def listed(conn, query: str) -> dict:
    status, out = call(conn, "GET", f"/api/sessions{query}", PANEL_TOKEN)
    assert status == 200, out
    return out


def ids(conn, query: str) -> list[int]:
    return sorted(s["id"] for s in listed(conn, query)["sessions"])


def test_archive_refuses_live_session(conn):
    mid, _ = machine(conn)
    for state in ("starting", "running", "needs_input", "idle"):
        sid = add_session(conn, mid, state=state)
        status, out = archive(conn, sid)
        assert status == 409 and out["detail"] == "A running session cannot be archived", state
        assert session_row(conn, sid)["archived_at"] is None


def test_archive_hides_from_ended_and_all(conn):
    mid, _ = machine(conn)
    live = add_session(conn, mid)
    gone = add_session(conn, mid, state="ended")
    kept = add_session(conn, mid, state="ended")
    status, out = archive(conn, gone)
    assert status == 200 and out["session"]["id"] == gone
    assert out["session"]["archived_at"] is not None
    assert ids(conn, "?view=ended") == [kept]
    assert ids(conn, "?view=all") == [live, kept]
    assert ids(conn, "?view=active") == [live]
    assert ids(conn, "?view=archived") == [gone]
    assert listed(conn, "?view=ended")["archived_count"] == 1
    assert listed(conn, "")["archived_count"] == 1


def test_archived_count_honours_machine(conn):
    a, _ = machine(conn, "studio")
    b, _ = machine(conn, "book")
    for mid, n in ((a, 2), (b, 1)):
        for _ in range(n):
            assert archive(conn, add_session(conn, mid, state="ended"))[0] == 200
    add_session(conn, a, state="ended", origin="external")
    assert listed(conn, f"?machine_id={a}")["archived_count"] == 2
    assert listed(conn, f"?machine_id={b}&view=archived")["archived_count"] == 1
    # the other filters do not narrow it
    assert listed(conn, f"?machine_id={a}&origin=external&state=running")["archived_count"] == 2
    assert listed(conn, "?view=active")["archived_count"] == 3
    assert listed(conn, "?machine_id=99999999999")["archived_count"] == 0


def test_archive_is_idempotent_keeps_first_time(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    assert archive(conn, sid)[0] == 200
    first = session_row(conn, sid)["archived_at"]
    status, out = archive(conn, sid)
    assert status == 200 and out["session"]["archived_at"] == first
    assert session_row(conn, sid)["archived_at"] == first
    assert [e["type"] for e in events_of(conn, sid)] == ["core.archived"]


def test_unarchive_returns_it(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    archive(conn, sid)
    status, out = archive(conn, sid, "unarchive")
    assert status == 200 and out["session"]["archived_at"] is None
    assert ids(conn, "?view=ended") == [sid] and ids(conn, "?view=archived") == []
    # unarchiving a row that is not archived changes nothing
    assert archive(conn, sid, "unarchive")[0] == 200
    assert [e["type"] for e in events_of(conn, sid)] == ["core.archived", "core.unarchived"]


def test_resume_clears_archived_at(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    assert archive(conn, sid)[0] == 200 and session_row(conn, sid)["archived_at"] is not None
    status, out = call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})
    assert status == 201, out
    assert session_row(conn, sid)["archived_at"] is None
    assert ids(conn, "?view=active") == [sid]


def test_archive_ended_counts_and_skips_live(conn):
    a, _ = machine(conn, "studio")
    b, _ = machine(conn, "book")
    live = add_session(conn, a)
    one, two = add_session(conn, a, state="ended"), add_session(conn, a, state="ended")
    other = add_session(conn, b, state="ended")
    url = "/api/sessions/archive-ended"
    assert call(conn, "POST", url, PANEL_TOKEN, {"machine_id": a}) == (200, {"archived": 2})
    assert call(conn, "POST", url, PANEL_TOKEN, {"machine_id": a}) == (200, {"archived": 0})
    assert session_row(conn, live)["archived_at"] is None
    assert session_row(conn, other)["archived_at"] is None
    assert ids(conn, "?view=archived") == [one, two]
    assert call(conn, "POST", url, PANEL_TOKEN, {}) == (200, {"archived": 1})
    assert call(conn, "POST", url, PANEL_TOKEN, {"machine_id": "x"})[0] == 400
    assert call(conn, "POST", url, PANEL_TOKEN, {"machine_id": 2**40}) == (200, {"archived": 0})


def test_archive_records_events(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid, state="ended")
    bulk = add_session(conn, mid, state="ended")
    archive(conn, sid)
    archive(conn, sid, "unarchive")
    call(conn, "POST", "/api/sessions/archive-ended", PANEL_TOKEN, {})
    assert [e["type"] for e in events_of(conn, sid)] == [
        "core.archived", "core.unarchived", "core.archived"]
    assert [e["type"] for e in events_of(conn, bulk)] == ["core.archived"]


def test_archive_unknown_404(conn):
    mid, _ = machine(conn)
    assert archive(conn, add_session(conn, mid, state="ended"))[0] == 200
    for action in ("archive", "unarchive"):
        assert archive(conn, 9999, action)[0] == 404
        assert archive(conn, 2**40, action)[0] == 404


def test_archive_routes_refuse_a_machine_token(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="ended")
    for path, body in ((f"/api/sessions/{sid}/archive", None),
                       (f"/api/sessions/{sid}/unarchive", None),
                       ("/api/sessions/archive-ended", {})):
        assert call(conn, "POST", path, token, body)[0] == 403, path
    assert session_row(conn, sid)["archived_at"] is None
    assert call(conn, "POST", f"/api/sessions/{sid}/archive", TELEGRAM_TOKEN)[0] == 200
