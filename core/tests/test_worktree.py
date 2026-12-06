"""Worktree sessions: the start arg, what a worktree start reports, the owner's removal, and the
automatic cleanup."""

from datetime import timedelta

from helpers import PANEL_TOKEN, call
from test_fork import current_agent, fork
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    answer,
    claim,
    commands_for,
    fresh_absences,
    machine,
    notifications,
    session_row,
    start,
)

from wm_core import commands, http, sessions

REPO = "/Users/owner/work"
TREE = {"path": f"{REPO}/.claude/worktrees/cs-1", "branch": "wm/cs-1", "repo": REPO}


def worktree_session(conn, mid: int, token: str, *, sub: str = "") -> int:
    """A worktree session through the start route and the agent's done result."""
    sid, cid = start(conn, mid, worktree=True)
    tree = {"path": f"{REPO}/.claude/worktrees/cs-{sid}", "branch": f"wm/cs-{sid}",
            "repo": REPO, "base": "a" * 40}
    assert claim(conn, mid)["id"] == cid
    status, out = answer(conn, token, cid, data={
        "pane_pid": 4321, "cwd": tree["path"] + sub, "worktree": tree})
    assert status == 200 and out["outcome"] == "applied", out
    return sid


def end(conn, sid: int, *, ago: timedelta = timedelta(minutes=1)) -> None:
    sessions.end_session(conn, sid, "exited", exit_status=0, now=http.utcnow() - ago)
    conn.commit()


def remove(conn, sid: int) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/worktree/remove", PANEL_TOKEN)


def resume(conn, sid: int) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})


def sweep(conn, now=None) -> int:
    queued = sessions.queue_worktree_cleanup(conn, now or http.utcnow())
    conn.commit()
    return queued


def removals(conn, sid: int) -> list[dict]:
    return [c for c in commands_for(conn, sid) if c["type"] == "worktree_remove"]


def test_create_passes_worktree_arg(conn):
    mid, _ = machine(conn)
    current_agent(conn, mid)
    sid, _ = start(conn, mid, worktree=True)
    [command] = commands_for(conn, sid)
    assert command["args"]["worktree"] is True
    plain, _ = start(conn, mid, worktree=False)
    assert "worktree" not in commands_for(conn, plain)[0]["args"]
    for bad in ("yes", 1, None):
        status, out = call(conn, "POST", "/api/sessions", PANEL_TOKEN, {
            "machine_id": mid, "cwd": REPO, "agent": "claude", "model": "opus", "effort": "high",
            "permission_mode": "auto", "worktree": bad})
        assert status == (201 if bad is None else 400), (bad, out)


def test_done_result_stores_cwd_and_worktree(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token, sub="/app")
    row = session_row(conn, sid)
    assert row["cwd"] == f"{REPO}/.claude/worktrees/cs-{sid}/app"
    assert row["worktree"] == {"path": f"{REPO}/.claude/worktrees/cs-{sid}",
                               "branch": f"wm/cs-{sid}", "repo": REPO, "base": "a" * 40}
    assert row["start_result_at"] is not None and row["state"] == "running"


def test_result_with_bad_types_is_ignored(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    bad_data = (
        {"cwd": 7, "worktree": {**TREE, "repo": 3}},
        {"cwd": "", "worktree": "a string"},
        {"cwd": "x" * 4097, "worktree": {"path": "p", "branch": "b"}},
        {"cwd": ["/a"], "worktree": {**TREE, "path": "y" * 4097}},
    )
    for data in bad_data:
        sid, cid = start(conn, mid, worktree=True)
        claim(conn, mid)
        status, _ = answer(conn, token, cid, data={"pane_pid": 1, **data})
        assert status == 200
        row = session_row(conn, sid)
        assert row["cwd"] == REPO and row["worktree"] is None, data
        assert row["state"] == "running"


def test_remove_only_for_ended_with_worktree(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    live = worktree_session(conn, mid, token)
    gone = worktree_session(conn, mid, token)
    status, out = remove(conn, live)
    assert status == 409 and out["detail"] == "The session is still running"
    plain = add_session(conn, mid, state="ended")
    status, out = remove(conn, plain)
    assert status == 409 and out["detail"] == "This session has no worktree"
    end(conn, live)
    status, out = remove(conn, live)
    assert status == 201, out
    status, out = remove(conn, live)
    assert status == 409 and out["detail"] == "Its worktree removal is already queued"
    end(conn, gone)
    conn.execute("UPDATE sessions SET worktree = worktree || '{\"removed_at\": \"x\"}' "
                 "WHERE id = %s", (gone,))
    conn.commit()
    status, out = remove(conn, gone)
    assert status == 409 and out["detail"] == "Its worktree was already removed"
    assert remove(conn, 9999)[0] == 404


def test_remove_done_sets_removed_at(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    end(conn, sid)
    status, out = remove(conn, sid)
    assert status == 201, out
    command = claim(conn, mid)
    assert command["id"] == out["command_id"] and command["type"] == "worktree_remove"
    assert command["args"] == {"session_id": sid, "repo": REPO,
                               "path": f"{REPO}/.claude/worktrees/cs-{sid}"}
    assert answer(conn, token, command["id"])[0] == 200
    worktree = session_row(conn, sid)["worktree"]
    assert worktree["path"] == f"{REPO}/.claude/worktrees/cs-{sid}"
    assert worktree["removed_at"] is not None
    assert notifications(conn) == []
    assert commands.CLAIMED_TIMEOUTS["worktree_remove"] == 60


def test_remove_failed_notifies_not_done(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    end(conn, sid)
    remove(conn, sid)
    command = claim(conn, mid)
    answer(conn, token, command["id"], "failed", detail="contains modified or untracked files")
    [note] = notifications(conn)
    assert note["title"] == "❌ Worktree not removed · build"
    assert note["text"] == "contains modified or untracked files"
    assert "removed_at" not in session_row(conn, sid)["worktree"]
    # one never claimed says the machine is unreachable
    remove(conn, sid)
    commands.expire_stale(conn, http.utcnow() + timedelta(minutes=5))
    conn.commit()
    assert notifications(conn)[-1]["title"] == "❌ Worktree not removed · build"


def test_resume_refused_after_removal(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    end(conn, sid)
    remove(conn, sid)
    status, out = resume(conn, sid)
    assert status == 409 and out["detail"] == "Its worktree is being removed - try again in a minute"
    answer(conn, token, claim(conn, mid)["id"])
    status, out = resume(conn, sid)
    assert status == 409 and out["detail"] == "Its worktree was removed - Duplicate it instead"


def test_a_fork_waits_while_its_worktree_is_being_removed(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    path = session_row(conn, sid)["worktree"]["path"]
    status, out = fork(conn, mid, sid)
    assert status == 201, out
    forked = out["session_id"]
    assert claim(conn, mid)["id"] == out["command_id"]
    answer(conn, token, out["command_id"], data={"pane_pid": 4322, "cwd": path + "/app"})
    for each in (sid, forked):
        end(conn, each)
    assert remove(conn, sid)[0] == 201
    waiting = (409, {"detail": "Its worktree is being removed - try again in a minute"})
    assert resume(conn, forked) == waiting
    assert fork(conn, mid, sid) == waiting
    assert fork(conn, mid, forked) == waiting
    assert [c["type"] for c in commands_for(conn, forked)] == ["start"]
    # the agent kept it: both resume again
    answer(conn, token, claim(conn, mid)["id"], "failed", detail="dirty")
    assert resume(conn, forked)[0] == 201


def test_a_fork_in_a_removed_worktree_is_refused_naming_the_worktree_session(conn):
    # the fork keeps the source's folder; a Duplicate of the fork would reuse the missing
    # folder, so the refusal names the session whose Duplicate makes a new worktree
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    path = session_row(conn, sid)["worktree"]["path"]
    status, out = fork(conn, mid, sid)
    assert status == 201, out
    forked = out["session_id"]
    assert claim(conn, mid)["id"] == out["command_id"]
    answer(conn, token, out["command_id"], data={"pane_pid": 4322, "cwd": path + "/app"})
    # a folder that only shares the string prefix, "cs-1x" beside "cs-1"
    beside = add_session(conn, mid)
    conn.execute("UPDATE sessions SET cwd = %s WHERE id = %s", (path + "x", beside))
    conn.commit()
    for each in (sid, forked, beside):
        end(conn, each)
    assert remove(conn, sid)[0] == 201
    answer(conn, token, claim(conn, mid)["id"])
    before = session_row(conn, forked)

    refused = (409, {"detail": f"Its worktree was removed - Duplicate cs-{sid} instead"})
    assert resume(conn, forked) == refused
    assert [c["type"] for c in commands_for(conn, forked)] == ["start"]
    after = session_row(conn, forked)
    assert (after["generation"], after["state"]) == (before["generation"], "ended")
    assert fork(conn, mid, forked) == refused
    assert fork(conn, mid, sid) == refused
    assert resume(conn, beside)[0] == 201


# --- automatic cleanup ------------------------------------------------------------------------


def test_cleanup_offers_worktrees_ended_a_day_ago(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    old = worktree_session(conn, mid, token)
    end(conn, old, ago=timedelta(hours=25))
    recent = worktree_session(conn, mid, token)
    end(conn, recent, ago=timedelta(hours=22))
    live = worktree_session(conn, mid, token)
    plain = add_session(conn, mid, state="ended")
    end(conn, plain, ago=timedelta(days=3))
    assert sweep(conn) == 1
    [command] = removals(conn, old)
    assert command["requested_by"] == "scheduler"
    assert command["args"] == {
        "session_id": old, "path": f"{REPO}/.claude/worktrees/cs-{old}", "repo": REPO,
        "auto": True, "branch": f"wm/cs-{old}", "base": "a" * 40}
    assert removals(conn, recent) == [] and removals(conn, live) == []
    # an open removal is not offered again, nor one asked within the hour
    assert sweep(conn) == 0
    commands.expire_stale(conn, http.utcnow() + timedelta(minutes=5))
    conn.commit()
    assert sweep(conn) == 0
    later = http.utcnow() + timedelta(minutes=61)
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s", (later, mid))
    conn.commit()
    assert sweep(conn, later) == 1
    # an expired automatic removal tells no one
    assert notifications(conn) == []


def test_cleanup_skips_offline_and_old_agents(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    end(conn, sid, ago=timedelta(days=2))
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s",
                 (http.utcnow() - timedelta(minutes=5), mid))
    conn.commit()
    assert sweep(conn) == 0
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s", (http.utcnow(), mid))
    conn.commit()
    current_agent(conn, mid, "0.3.1")
    assert sweep(conn) == 0
    current_agent(conn, mid, "0.4.0")
    assert sweep(conn) == 1


def test_cleanup_refused_marks_kept_with_changes_silently(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    end(conn, sid, ago=timedelta(days=2))
    sweep(conn)
    command = claim(conn, mid)
    answer(conn, token, command["id"], "failed", detail="has changes",
           data={"has_changes": True})
    worktree = session_row(conn, sid)["worktree"]
    assert worktree["has_changes"] is True and worktree["kept_at"] is not None
    assert "removed_at" not in worktree
    assert notifications(conn) == []
    assert sweep(conn, http.utcnow() + timedelta(days=5)) == 0
    # the owner's removal stays
    assert remove(conn, sid)[0] == 201
    # a resume clears the mark, so the next end is checked again
    answer(conn, token, claim(conn, mid)["id"], "failed", detail="dirty")
    assert resume(conn, sid)[0] == 201
    worktree = session_row(conn, sid)["worktree"]
    assert "kept_at" not in worktree and "has_changes" not in worktree


def test_cleanup_done_sets_removed_at(conn):
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    end(conn, sid, ago=timedelta(days=2))
    sweep(conn)
    answer(conn, token, claim(conn, mid)["id"])
    assert session_row(conn, sid)["worktree"]["removed_at"] is not None
    assert sweep(conn, http.utcnow() + timedelta(days=5)) == 0
    assert notifications(conn) == []


def test_a_worktree_another_session_works_in_stays(conn):
    # A fork of a worktree session runs in the same folder: removing it would pull the folder
    # out from under that session, so neither the owner nor the cleanup removes it then.
    mid, token = machine(conn)
    current_agent(conn, mid)
    sid = worktree_session(conn, mid, token)
    end(conn, sid, ago=timedelta(hours=25))
    path = session_row(conn, sid)["worktree"]["path"]
    fork = add_session(conn, mid)
    # a look-alike folder beside it is not inside it
    beside = add_session(conn, mid)
    conn.execute("UPDATE sessions SET cwd = %s WHERE id = %s", (path + "/app", fork))
    conn.execute("UPDATE sessions SET cwd = %s WHERE id = %s", (path + "0", beside))
    conn.commit()
    assert remove(conn, sid) == (409, {"detail": "Another session works in this worktree"})
    assert sweep(conn) == 0
    # ended, but within the day it could be resumed in: still kept by the cleanup
    end(conn, fork, ago=timedelta(hours=2))
    assert sweep(conn) == 0
    assert remove(conn, sid)[0] == 201
    answer(conn, token, claim(conn, mid)["id"], "failed", detail="dirty")
    later = http.utcnow() + timedelta(minutes=61)
    conn.execute("UPDATE sessions SET ended_at = %s WHERE id = %s",
                 (later - timedelta(hours=25), fork))
    conn.execute("UPDATE machines SET last_seen_at = %s WHERE id = %s", (later, mid))
    conn.commit()
    assert sweep(conn, later) == 1
