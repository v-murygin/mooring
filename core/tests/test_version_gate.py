"""The agent version gate: fork, worktree and worktree removal need agent 0.4.0, a fork cut
at a prompt (`fork_at`) needs 0.8.0; everything else works with any agent."""

import pytest
from helpers import PANEL_TOKEN, call
from test_fork import current_agent, fork
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    commands_for,
    fresh_absences,
    machine,
    start,
)

from wm_core import machines


@pytest.mark.parametrize(("version", "supported"), [
    ("0.4.0", True), ("0.10.1", True), ("1.0.0", True), ("0.4.1-dev", True),
    ("0.3.9", False), ("0.3.1", False), (None, False), ("x", False), ("", False), ("0.4", False),
])
def test_supports_features_parsing(version, supported):
    assert machines.supports_features(version) is supported
    assert machines.AGENT_FEATURES_VERSION == "0.4.0"


def test_fork_and_worktree_refused_below_agent_040(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid, "0.3.1")
    src = add_session(conn, mid, state="ended")
    tree = add_session(conn, mid, state="ended")
    conn.execute("UPDATE sessions SET worktree = %s WHERE id = %s",
                 ('{"path": "/r/.claude/worktrees/cs-2", "branch": "wm/cs-2", "repo": "/r"}', tree))
    conn.commit()
    refused = "studio runs agent 0.3.1; update it to 0.4.0 first"
    before = commands_for(conn, src) + commands_for(conn, tree)
    status, out = fork(conn, mid, src)
    assert (status, out["detail"]) == (409, refused)
    status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, {
        "machine_id": mid, "cwd": "/r", "agent": "claude", "model": "opus", "effort": "high",
        "permission_mode": "auto", "worktree": True})
    assert (status, out["detail"]) == (409, refused)
    status, out = call(conn, "POST", f"/api/sessions/{tree}/worktree/remove", PANEL_TOKEN)
    assert (status, out["detail"]) == (409, refused)
    assert commands_for(conn, src) + commands_for(conn, tree) == before
    # a plain start, an archive and a resume still work with any agent
    sid, _ = start(conn, mid)
    assert commands_for(conn, sid)[0]["type"] == "start"
    assert call(conn, "POST", f"/api/sessions/{src}/archive", PANEL_TOKEN)[0] == 200
    assert call(conn, "POST", f"/api/sessions/{src}/resume", PANEL_TOKEN, {})[0] == 201
    # an agent that never said its version is refused too
    current_agent(conn, mid, None)
    status, out = fork(conn, mid, tree)
    assert (status, out["detail"]) == (409, "studio runs agent unknown; update it to 0.4.0 first")


@pytest.mark.parametrize(("version", "supported"), [
    ("0.8.0", True), ("0.8.1", True), ("1.0.0", True), ("0.10.0", True),
    ("0.7.9", False), ("0.7.0", False), ("0.4.0", False), (None, False),
])
def test_fork_at_version_parsing(version, supported):
    assert machines.FORK_AT_VERSION == "0.8.0"
    assert machines.supports_features(version, machines.FORK_AT_VERSION) is supported


def test_fork_at_refused_below_agent_080_and_a_whole_fork_still_starts(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid, "0.7.0")
    src = add_session(conn, mid, state="ended")
    at = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"
    status, out = fork(conn, mid, src, fork_at=at)
    assert (status, out["detail"]) == (409, "studio runs agent 0.7.0; update it to 0.8.0 first")
    assert commands_for(conn, src) == []
    status, out = fork(conn, mid, src)
    assert status == 201, out
    assert "fork_at" not in commands_for(conn, out["session_id"])[0]["args"]
    current_agent(conn, mid, None)
    status, out = fork(conn, mid, src, fork_at=at)
    assert (status, out["detail"]) == (409, "studio runs agent unknown; update it to 0.8.0 first")
    current_agent(conn, mid, "0.8.0")
    status, out = fork(conn, mid, src, fork_at=at)
    assert status == 201, out
    assert commands_for(conn, out["session_id"])[0]["args"]["fork_at"] == at
