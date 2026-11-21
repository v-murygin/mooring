"""The agent version gate (spec 2.3): fork, worktree and worktree removal need agent 0.4.0;
everything else works with any agent."""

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
        "machine_id": mid, "cwd": "/r", "model": "opus", "effort": "high",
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
