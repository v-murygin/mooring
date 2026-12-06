"""Session names: the agent's own title from `agent.title`, the owner's rename, and the shown
name that falls back from one to the other."""

from helpers import PANEL_TOKEN, call
from test_events import agent_item
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    events_of,
    fresh_absences,
    machine,
    notifications,
    post_events,
    session_row,
)

from wm_core import sessions, states


def rename(conn, sid: int, body: dict) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/title", PANEL_TOKEN, body)


def test_clean_title_is_one_line_and_cut():
    assert states.clean_title("  Fix\n the   login\tbug ") == "Fix the login bug"
    assert states.clean_title("x" * 500) == "x" * states.TITLE_MAX
    assert states.clean_title("   ") is None
    assert states.clean_title(None) is None


def test_agent_title_lands_without_activity(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid, state="idle")
    before = session_row(conn, sid)
    assert post_events(conn, token, agent_item(sid, "agent.title", 1, title="  Fix the\nlogin bug ")) == (
        200, {"accepted": 1, "duplicates": 0, "rejected": 0})
    after = session_row(conn, sid)
    assert after["agent_title"] == "Fix the login bug"
    assert after["title"] is None
    assert (after["state"], after["markers"], after["last_activity_at"]) == (
        before["state"], before["markers"], before["last_activity_at"])
    assert notifications(conn) == []
    # a later title replaces it
    post_events(conn, token, agent_item(sid, "agent.title", 2, title="Login bug, part two"))
    assert session_row(conn, sid)["agent_title"] == "Login bug, part two"


def test_a_blank_agent_title_is_rejected(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    status, out = post_events(conn, token, agent_item(sid, "agent.title", 1, title="   "))
    assert (status, out["accepted"], out["rejected"]) == (200, 0, 1)
    assert session_row(conn, sid)["agent_title"] is None


def test_shown_title_is_the_owners_then_the_agents(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    post_events(conn, token, agent_item(sid, "agent.title", 1, title="Agent name"))
    status, out = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)
    assert status == 200
    assert (out["session"]["title"], out["session"]["agent_title"]) == (None, "Agent name")

    status, out = rename(conn, sid, {"title": "  My   name "})
    assert status == 200
    assert (out["session"]["title"], out["session"]["agent_title"]) == ("My name", "Agent name")
    # the agent naming it again leaves the owner's name in place
    post_events(conn, token, agent_item(sid, "agent.title", 2, title="Agent again"))
    row = session_row(conn, sid)
    assert (row["title"], row["agent_title"]) == ("My name", "Agent again")

    status, out = rename(conn, sid, {"title": None})
    assert status == 200 and out["session"]["title"] is None
    assert rename(conn, sid, {"title": "  "})[1]["session"]["title"] is None
    assert [e["payload"] for e in events_of(conn, sid) if e["type"] == "core.renamed"] == [
        {"cleared": False}, {"cleared": True}, {"cleared": True}]


def test_rename_refuses_a_bad_body(conn):
    mid, _ = machine(conn)
    sid = add_session(conn, mid)
    assert rename(conn, sid, {})[0] == 400
    assert rename(conn, sid, {"title": 5})[0] == 400
    assert rename(conn, 999999, {"title": "x"})[0] == 404
    assert call(conn, "POST", f"/api/sessions/{sid}/title", None, {"title": "x"})[0] == 401


def test_notices_name_the_session_by_its_shown_title(conn):
    mid, token = machine(conn)
    sid = add_session(conn, mid)
    assert sessions._session_title(conn, sid) is None
    post_events(conn, token, agent_item(sid, "agent.title", 1, title="Agent name"))
    assert sessions._session_title(conn, sid) == "Agent name"
    assert sessions._view(session_row(conn, sid)).title == "Agent name"
    rename(conn, sid, {"title": "Mine"})
    assert sessions._session_title(conn, sid) == "Mine"
