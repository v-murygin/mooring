"""Features end to end: a real core on Postgres, the real panel (behind a test Access key) and
the assembled agent on a private tmux socket, driving the fake `claude -p`. These pin the
`query`/`answer` and `upload-*` frames, the `fork_from` / `fork_at` / `worktree` start args, the
automatic `worktree_remove` and its `has_changes` answer, and the version gates.
"""
import json
import os
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

from tests.integration.conftest import Panel, sql
from wm_agent import assemble, cli, paths, worktrees
from wm_agent.claude_paths import project_dir_for

FEATURES_VERSION = "0.4.0"
START = {"agent": "claude", "model": "opus", "effort": "high", "permission_mode": "ask",
         "title": "it"}
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8
GIT_IDENTITY = ["-c", "user.name=it", "-c", "user.email=it@example.invalid"]


# --- helpers ------------------------------------------------------------------------------

def wait_for(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"{what}: not within {timeout} s")
        time.sleep(0.1)


def git(cwd: Path, *args: str) -> str:
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"],
           "GIT_CONFIG_NOSYSTEM": "1"}
    done = subprocess.run(["git", *GIT_IDENTITY, *args], cwd=cwd, env=env, capture_output=True,
                          text=True, check=True, timeout=30)
    return done.stdout.strip()


def make_repo(path: Path) -> str:
    """A repository with one commit at `path`; its HEAD sha."""
    git(path, "init", "-q", "-b", "main")
    (path / "README.md").write_text("one\ntwo\n")
    git(path, "add", "README.md")
    git(path, "commit", "-q", "-m", "init")
    return git(path, "rev-parse", "HEAD")


@pytest.fixture
def features(panel, agent, paired, owner, monkeypatch):
    """Start the assembled agent with its channel on the test panel, reporting `version`;
    returns once core has the version and the relay has the agent socket."""

    def start(version: str = FEATURES_VERSION):
        monkeypatch.setattr(assemble, "panel_ws_url",
                            lambda server: panel.agent_url)
        monkeypatch.setattr(cli, "agent_version", lambda: version)
        handle = agent()
        wait_for(lambda: sql("SELECT agent_version FROM machines WHERE id = %s",
                             [paired.machine_id])[0]["agent_version"] == version, 20,
                 "the agent's version in core")
        # The history route answers 503 until the relay has this machine's socket.
        wait_for(lambda: panel.call("GET", f"machines/{paired.machine_id}/history")[0] == 200,
                 20, "the agent socket on the relay")
        return handle

    return start


def start_session(panel: Panel, paired, cwd: Path | None, **extra) -> int:
    body = {"machine_id": paired.machine_id, **START, **extra}
    if cwd is not None:
        body["cwd"] = str(cwd)
    return panel.post("sessions", body)["session_id"]


def session_of(owner, sid: int) -> dict:
    return owner.get(f"/api/sessions/{sid}")["session"]


def running(owner, sid: int) -> dict:
    """The session once Claude answered the agent (idle without a prompt, running with one) and
    its start's result is in: a heartbeat's pane list can make it live before the start, which
    waits for its first lines to reach the bridge, answers."""
    return wait_for(lambda: (s := session_of(owner, sid))["state"] in ("idle", "running")
                    and s["pane_pid"] and (command_of(sid, "start") or {}).get("status") == "done"
                    and s, 20, f"session {sid} live")


def _grant(folder: Path) -> str:
    """The `--settings` value that lets claude read `folder` unasked."""
    return json.dumps({"permissions": {"additionalDirectories": [str(folder)]}},
                      separators=(",", ":"))


def fake_start(fake_claude, pane_pid: int) -> dict:
    """The start of the fake claude whose parent, the bridge, is the pane's process."""
    def found():
        for raw in fake_claude.log.read_text().splitlines():
            entry = json.loads(raw)
            if entry["ppid"] == pane_pid and entry["kind"] == "start":
                return entry
        return None
    return wait_for(found, 20, f"the fake claude under pane pid {pane_pid}")


def ended(owner, sid: int, pane_pid: int) -> dict:
    os.kill(pane_pid, signal.SIGKILL)
    return wait_for(lambda: (s := session_of(owner, sid))["state"] == "ended" and s, 20,
                    f"session {sid} ended")


def command_of(sid: int, kind: str) -> dict | None:
    rows = sql("SELECT status, args, result, requested_by FROM machine_commands "
               "WHERE session_id = %s AND type = %s ORDER BY id DESC LIMIT 1", [sid, kind])
    return rows[0] if rows else None


# --- queries ------------------------------------------------------------------------------

def test_query_commands_and_files_through_relay(panel, features, paired, owner, work,
                                                scenario, agent_env, core_server):
    (work / "src").mkdir()
    (work / "src" / "parser.py").write_text("x = 1\n")
    (work / "notes.md").write_text("n\n")
    scenario([])
    features()
    sid = start_session(panel, paired, work)
    running(owner, sid)

    status, body = panel.call("GET", f"sessions/{sid}/commands")
    assert status == 200, body
    # the live session's commands, as the fake Claude answered `initialize`
    assert body["items"] == [
        {"name": "ship", "description": "Ship the branch", "argument_hint": "<branch>"},
        {"name": "tidy", "description": "Tidy up", "argument_hint": None}]

    status, body = panel.call("GET", f"sessions/{sid}/files?q=pars")
    assert (status, body["items"][0]) == (200, {"path": "src/parser.py", "dir": False})
    status, body = panel.call("GET", f"sessions/{sid}/files")
    assert status == 200
    assert {"path": "notes.md", "dir": False} in body["items"]
    assert {"path": "src", "dir": True} in body["items"]
    assert not [i for i in body["items"] if "/" in i["path"]]          # top level only

    # A folder that leaves the roots: the agent refuses, the shim says so as a 409.
    sql("UPDATE sessions SET cwd = %s WHERE id = %s", [str(work.parent), sid])
    assert panel.call("GET", f"sessions/{sid}/files?q=x") == (409, {"detail": "outside_roots"})
    # Neither the panel's log nor core's has a file's text or name.
    for log in (panel.log, core_server.log):
        text = log.read_text()
        assert "parser.py" not in text, log


def test_changes_and_diff_on_a_temp_repo(panel, features, paired, owner, work, scenario):
    make_repo(work)
    (work / "README.md").write_text("one\nTWO-CHANGED\nthree\n")
    (work / "new.txt").write_text("fresh\n")
    scenario([])
    features()
    sid = start_session(panel, paired, work)
    running(owner, sid)

    status, body = panel.call("GET", f"sessions/{sid}/changes")
    assert status == 200, body
    assert (body["repo"], body["branch"], body["truncated"]) == (str(work), "main", False)
    assert body["files"] == [
        {"path": "README.md", "status": "M", "added": 2, "removed": 1, "binary": False},
        {"path": "new.txt", "status": "?", "added": 1, "removed": 0, "binary": False}]

    status, body = panel.call("GET", f"sessions/{sid}/diff?path=README.md")
    assert status == 200, body
    assert "+TWO-CHANGED" in body["text"] and "-two" in body["text"]
    assert (body["path"], body["binary"], body["truncated"]) == ("README.md", False, False)
    status, body = panel.call("GET", f"sessions/{sid}/diff?path=new.txt")
    assert status == 200 and "+fresh" in body["text"]

    assert panel.call("GET", f"sessions/{sid}/diff?path=../escape") == (
        409, {"detail": "bad_path"})
    assert panel.call("GET", f"sessions/{sid}/diff")[0] == 400
    # Diff text never reaches core's rows.
    for table in ("sessions", "session_events", "machine_commands"):
        rows = sql(f"SELECT row_to_json(t)::text AS row FROM {table} t")
        assert not [r for r in rows if "TWO-CHANGED" in r["row"]], table


# --- uploads ------------------------------------------------------------------------------

def test_upload_lands_0600_and_returns_path(panel, features, paired, owner, work, scenario,
                                            fake_claude):
    scenario([])
    features()
    sid = start_session(panel, paired, work)
    pane_pid = running(owner, sid)["pane_pid"]

    status, body = panel.call("POST", f"sessions/{sid}/attachments", PNG,
                              {"Content-Type": "image/png", "X-WM-Filename": "my%20shot.png"})
    assert status == 201, body
    path = Path(body["path"])
    assert (body["name"], body["size"]) == ("my shot.png", len(PNG))
    folder = paths.attachments_dir(sid)
    assert path.parent == folder and path.name.endswith("-my_shot.png")
    assert path.read_bytes() == PNG
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert [p.name for p in folder.iterdir()] == [path.name]           # no part file left

    # The folder claude was started with, so it reads the file unasked.
    argv = fake_start(fake_claude, pane_pid)["argv"]
    assert argv[argv.index("--settings") + 1] == _grant(folder) and "--add-dir" not in argv

    status, body = panel.call("POST", f"sessions/{sid}/attachments", b"x",
                              {"Content-Type": "image/png", "X-WM-Filename": "a.png"})
    assert status == 415                                     # not a PNG by its magic bytes
    status, body = panel.call("POST", f"sessions/{sid}/attachments", b"text\n",
                              {"Content-Type": "text/plain", "X-WM-Filename": "noext"})
    assert (status, body) == (409, {"detail": "bad_name"})   # the agent's allowlist


# --- fork, worktree and the version gate --------------------------------------------------

def test_fork_start_argv_reaches_fake_claude(panel, features, paired, owner, work, scenario,
                                             fake_claude):
    scenario([])
    features()
    source = start_session(panel, paired, work, title="source")
    row = running(owner, source)
    source_uuid = row["agent_session_id"]
    wait_for((project_dir_for(str(work)) / f"{source_uuid}.jsonl").exists, 10,
             "the source's transcript")

    fork = start_session(panel, paired, None, fork_from=source, prompt="carry on", title=None)
    forked = running(owner, fork)
    new_uuid = forked["agent_session_id"]
    assert new_uuid != source_uuid
    assert (forked["forked_from"], forked["cwd"], forked["title"]) == (
        source, str(work), "source (fork)")
    argv = fake_start(fake_claude, forked["pane_pid"])["argv"]
    at = argv.index("--resume")
    assert argv[at:at + 5] == ["--resume", source_uuid, "--fork-session",
                               "--session-id", new_uuid]
    assert "carry on" not in argv
    assert argv[argv.index("--settings") + 1] == _grant(paths.attachments_dir(fork))
    # The source runs on, untouched.
    assert session_of(owner, source)["state"] == "idle"


FORK_AT_VERSION = "0.8.0"


def _prompt_lines(agent_session_id: str) -> tuple[list[str], list[str]]:
    """Two turns of a transcript, as Claude Code 2.1.332 lays them out; the prompts' uuids."""
    prompts = ["5f0c1d2e-0000-4000-8000-000000000001", "5f0c1d2e-0000-4000-8000-000000000002"]
    lines = []
    for n, at in enumerate(prompts):
        lines += [{"type": "queue-operation", "operation": "enqueue"},
                  {"type": "queue-operation", "operation": "dequeue"},
                  {"type": "user", "uuid": at, "message": {"role": "user", "content": f"p{n}"}},
                  {"type": "assistant", "uuid": f"5f0c1d2e-0000-4000-8000-00000000010{n}",
                   "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}}]
    return [json.dumps({**line, "sessionId": agent_session_id}) for line in lines], prompts


def test_fork_at_a_prompt_resumes_a_cut_copy(panel, features, paired, owner, work, scenario,
                                             fake_claude):
    features(FORK_AT_VERSION)
    scenario([])
    source = start_session(panel, paired, work, title="source")
    source_uuid = running(owner, source)["agent_session_id"]
    path = project_dir_for(str(work)) / f"{source_uuid}.jsonl"
    wait_for(path.exists, 10, "the source's transcript")
    lines, prompts = _prompt_lines(source_uuid)
    with path.open("a") as handle:
        handle.writelines(line + "\n" for line in lines)
    before = path.read_bytes()

    fork = start_session(panel, paired, None, fork_from=source, fork_at=prompts[0], title=None)
    forked = running(owner, fork)
    new_uuid = forked["agent_session_id"]
    assert forked["forked_from"] == source and new_uuid != source_uuid
    argv = fake_start(fake_claude, forked["pane_pid"])["argv"]
    at = argv.index("--resume")
    assert argv[at:at + 2] == ["--resume", new_uuid] and "--fork-session" not in argv
    assert "--session-id" not in argv
    copy = [json.loads(line) for line in
            (project_dir_for(str(work)) / f"{new_uuid}.jsonl").read_text().splitlines()]
    assert [line.get("uuid") for line in copy] == [None, None, prompts[0],
                                                   "5f0c1d2e-0000-4000-8000-000000000100"]
    assert {line["sessionId"] for line in copy} == {new_uuid}
    assert path.read_bytes() == before
    assert command_of(fork, "start")["args"]["fork_at"] == prompts[0]

    # a message the conversation does not hold: the start fails and says so
    missing = start_session(panel, paired, None, fork_from=source,
                            fork_at="5f0c1d2e-0000-4000-8000-0000000000ff", title=None)
    failed = wait_for(lambda: (s := session_of(owner, missing))["state"] == "ended" and s, 20,
                      "the refused fork ended")
    assert failed["end_reason"] == "start_failed"
    assert command_of(missing, "start")["result"]["detail"] == \
        "message not found in this conversation"


def test_old_agent_version_gets_409_for_fork_at(panel, features, paired, owner, work, scenario):
    scenario([])
    features("0.7.0")
    source = start_session(panel, paired, work)
    running(owner, source)
    assert panel.call("POST", "sessions", {
        "machine_id": paired.machine_id, "fork_from": source,
        "fork_at": "5f0c1d2e-0000-4000-8000-000000000001", **START}) == (
        409, {"detail": "it-mac runs agent 0.7.0; update it to 0.8.0 first"})
    assert sql("SELECT count(*) AS n FROM sessions")[0]["n"] == 1     # nothing started
    # a whole fork still works against that agent
    running(owner, start_session(panel, paired, None, fork_from=source, title=None))


def test_worktree_start_updates_core_cwd(panel, features, paired, owner, work, scenario,
                                         fake_claude):
    make_repo(work)
    (work / "pkg").mkdir()
    (work / "pkg" / "m.py").write_text("y = 2\n")
    git(work, "add", "pkg")
    git(work, "commit", "-q", "-m", "pkg")
    base = git(work, "rev-parse", "HEAD")
    scenario([])
    features()
    sid = start_session(panel, paired, work / "pkg", worktree=True)
    tree = worktrees.path_for(work, sid)
    # a heartbeat can mark the row running before the start result brings the worktree's cwd
    row = wait_for(lambda: (r := running(owner, sid))["cwd"] == str(tree / "pkg") and r, 20,
                   "core has the worktree's cwd")

    assert row["cwd"] == str(tree / "pkg")
    assert row["worktree"] == {"path": str(tree), "branch": f"wm/cs-{sid}", "repo": str(work),
                               "base": base}
    assert fake_start(fake_claude, row["pane_pid"])["cwd"] == str(tree / "pkg")
    assert git(tree, "rev-parse", "--abbrev-ref", "HEAD") == f"wm/cs-{sid}"
    assert git(work, "status", "--porcelain") == ""          # the exclude line keeps it clean
    # A query reads the worktree, not the main tree.
    (tree / "pkg" / "m.py").write_text("y = 3\n")
    status, body = panel.call("GET", f"sessions/{sid}/changes")
    assert (status, body["repo"], [f["path"] for f in body["files"]]) == (
        200, str(tree), ["pkg/m.py"])

    # The owner's removal after the end: the worktree goes, the branch stays.
    git(tree, "checkout", "--", "pkg/m.py")
    ended(owner, sid, row["pane_pid"])
    assert panel.post(f"sessions/{sid}/worktree/remove", {})["command_id"]
    removed = wait_for(lambda: "removed_at" in (session_of(owner, sid)["worktree"] or {})
                       and session_of(owner, sid)["worktree"], 20, "the worktree removed")
    assert removed["path"] == str(tree) and not tree.exists()
    assert git(work, "branch", "--list", f"wm/cs-{sid}") != ""
    status, body = panel.call("POST", f"sessions/{sid}/resume", {})
    assert (status, body) == (409, {"detail": "Its worktree was removed - Duplicate it instead"})


def test_automatic_cleanup_keeps_a_changed_worktree_and_removes_a_clean_one(
        panel, features, paired, owner, work, scenario):
    make_repo(work)
    scenario([])
    features()
    clean, dirty = (start_session(panel, paired, work, worktree=True) for _ in range(2))
    rows = {sid: running(owner, sid) for sid in (clean, dirty)}
    (worktrees.path_for(work, dirty) / "draft.txt").write_text("unsaved work\n")
    for sid, row in rows.items():
        ended(owner, sid, row["pane_pid"])
    # ended a day ago; core's scheduler offers both on its next tick (every 15 s)
    sql("UPDATE sessions SET ended_at = now() - interval '25 hours' WHERE id = ANY(%s)",
        [[clean, dirty]])

    def settled(sid):
        tree = session_of(owner, sid)["worktree"] or {}
        return tree if ("removed_at" in tree or "kept_at" in tree) else None

    kept = wait_for(lambda: settled(dirty), 45, "the changed worktree kept")
    gone = wait_for(lambda: settled(clean), 45, "the clean worktree removed")
    assert kept["has_changes"] is True and "removed_at" not in kept
    assert (worktrees.path_for(work, dirty) / "draft.txt").read_text() == "unsaved work\n"
    assert "kept_at" not in gone and not worktrees.path_for(work, clean).exists()
    command = command_of(dirty, "worktree_remove")
    assert command["requested_by"] == "scheduler"
    assert command["args"] == {"session_id": dirty, "path": kept["path"], "repo": str(work),
                               "auto": True, "branch": f"wm/cs-{dirty}", "base": kept["base"]}
    assert (command["status"], command["result"]["data"]) == ("failed", {"has_changes": True})
    # An automatic removal tells no one.
    assert not sql("SELECT 1 FROM notifications WHERE title LIKE 'Worktree removal%%'")


def test_old_agent_version_gets_409_for_fork(panel, features, paired, owner, work, scenario):
    scenario([])
    features("0.3.1")
    source = start_session(panel, paired, work)
    running(owner, source)
    refusal = (409, {"detail": "it-mac runs agent 0.3.1; update it to 0.4.0 first"})
    assert panel.call("POST", "sessions", {"machine_id": paired.machine_id, "fork_from": source,
                                           **START}) == refusal
    assert panel.call("POST", "sessions", {"machine_id": paired.machine_id, "cwd": str(work),
                                           "worktree": True, **START}) == refusal
    assert sql("SELECT count(*) AS n FROM sessions")[0]["n"] == 1     # nothing started
    # A plain start still works against the old agent.
    running(owner, start_session(panel, paired, work))
