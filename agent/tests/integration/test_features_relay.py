"""0.4.0 waves 0-1 end to end: a real core on Postgres, the real panel (both listeners, behind
a test Access key) with its relay and shim, and the assembled agent on a private tmux socket
whose channel goes to that panel, driving the fake `claude`.

What crosses a lane boundary is what these pin: the `query`/`answer`, `mode` and `upload-*`
frames between the relay and the agent, the `fork_from` / `worktree` start args and results
between core and the agent, the D3 `worktree_remove` args and its `has_changes` answer, and
the version gate.

Knobs (beside `tests/integration/conftest.py`'s): `WM_IT_PANEL_PORT` (default 58150) and
`WM_IT_PANEL_INTERNAL_PORT` (default 58151), the panel's two listeners.
"""
import json
import os
import signal
import socket
import stat
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import pytest
from websockets.sync.client import connect

from tests.integration.conftest import PANEL_TOKEN, REPO, TELEGRAM_TOKEN, sql
from wm_agent import assemble, cli, paths, worktrees
from wm_agent.claude_paths import project_dir_for

PANEL_DIR = REPO / "panel"
PANEL_PYTHON = PANEL_DIR / ".venv" / "bin" / "python"
PANEL_PORT = int(os.environ.get("WM_IT_PANEL_PORT", "58150"))
PANEL_INTERNAL_PORT = int(os.environ.get("WM_IT_PANEL_INTERNAL_PORT", "58151"))
PUBLIC_URL = f"http://127.0.0.1:{PANEL_PORT}"
LAUNCHER = Path(__file__).resolve().parent / "panel_launcher.py"
FEATURES_VERSION = "0.4.0"
START = {"model": "opus", "effort": "high", "permission_mode": "manual", "title": "it"}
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


@dataclass(frozen=True)
class Panel:
    log: Path
    assertion: str

    def call(self, method: str, path: str, body: dict | bytes | None = None,
             headers: dict | None = None) -> tuple[int, dict]:
        """A browser request through Access to `/_api/<path>`."""
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        sent = {"cf-access-jwt-assertion": self.assertion, "Origin": PUBLIC_URL,
                "Content-Type": "application/json", **(headers or {})}
        request = urllib.request.Request(f"{PUBLIC_URL}/_api/{path}", data=data, method=method,
                                         headers=sent)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read() or b"{}")

    def post(self, path: str, body: dict) -> dict:
        status, answer = self.call("POST", path, body)
        assert 200 <= status < 300, f"POST {path}: HTTP {status} {answer}"
        return answer

    def session_socket(self, session_id: int):
        return connect(f"ws://127.0.0.1:{PANEL_PORT}/ws/session/{session_id}",
                       origin=PUBLIC_URL,
                       additional_headers={"cf-access-jwt-assertion": self.assertion},
                       open_timeout=10)


def _port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


@pytest.fixture
def panel(core_server, tmp_path) -> Panel:
    if not PANEL_PYTHON.exists():
        raise RuntimeError(f"{PANEL_PYTHON} is missing: run cd {PANEL_DIR} && uv sync")
    for port, knob in ((PANEL_PORT, "WM_IT_PANEL_PORT"),
                       (PANEL_INTERNAL_PORT, "WM_IT_PANEL_INTERNAL_PORT")):
        if not _port_is_free(port):
            raise RuntimeError(f"127.0.0.1:{port} is taken; set {knob}")
    log = tmp_path / "panel.log"
    assertion_file = tmp_path / "access-assertion"
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"],
           "PYTHONPATH": str(PANEL_DIR), "WM_CORE_URL": core_server.url,
           "WM_PANEL_TOKEN": PANEL_TOKEN, "WM_TELEGRAM_TOKEN": TELEGRAM_TOKEN,
           "WM_PANEL_PORT": str(PANEL_PORT), "WM_PANEL_INTERNAL_PORT": str(PANEL_INTERNAL_PORT),
           "WM_PANEL_PUBLIC_URL": PUBLIC_URL, "WM_ACCESS_TEAM_DOMAIN": "it.example.invalid",
           "WM_ACCESS_AUD": "it-aud"}
    with open(log, "wb") as out:
        proc = subprocess.Popen([str(PANEL_PYTHON), str(LAUNCHER), str(assertion_file)],
                                cwd=PANEL_DIR, env=env, stdout=out, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                with urllib.request.urlopen(PUBLIC_URL + "/healthz", timeout=2) as response:
                    if response.status == 200 and assertion_file.exists():
                        break
            except OSError:
                pass
            if proc.poll() is not None:
                raise RuntimeError(f"the panel exited during boot; see {log}")
            if time.monotonic() > deadline:
                raise RuntimeError(f"the panel did not answer /healthz in 20 s; see {log}")
            time.sleep(0.1)
        yield Panel(log, assertion_file.read_text())
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


@pytest.fixture
def features(panel, agent, paired, owner, monkeypatch):
    """Start the assembled agent with its channel on the test panel, reporting `version`;
    returns once core has the version and the relay has the agent socket."""

    def start(version: str = FEATURES_VERSION):
        monkeypatch.setattr(assemble, "panel_ws_url",
                            lambda server: f"ws://127.0.0.1:{PANEL_PORT}/ws/agent")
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
    return wait_for(lambda: (s := session_of(owner, sid))["state"] == "running"
                    and s["pane_pid"] and s, 20, f"session {sid} running")


def _grant(folder: Path) -> str:
    """The `--settings` value that lets claude read `folder` unasked (spike S4b)."""
    return json.dumps({"permissions": {"additionalDirectories": [str(folder)]}},
                      separators=(",", ":"))


def fake_start(fake_claude, pid: int) -> dict:
    def found():
        for raw in fake_claude.log.read_text().splitlines():
            entry = json.loads(raw)
            if entry["pid"] == pid and entry["kind"] == "start":
                return entry
        return None
    return wait_for(found, 20, f"the fake claude start of pid {pid}")


def fake_modes(fake_claude, pid: int) -> list[str]:
    return [e["mode"] for e in map(json.loads, fake_claude.log.read_text().splitlines())
            if e["pid"] == pid and e["kind"] == "footer"]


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
    (work / ".claude" / "commands").mkdir(parents=True)
    (work / ".claude" / "commands" / "ship.md").write_text(
        "---\ndescription: Ship the branch\n---\nBODY-SENTINEL-77 never leaves the Mac\n")
    (agent_env.home / ".claude" / "skills" / "tidy").mkdir(parents=True)
    (agent_env.home / ".claude" / "skills" / "tidy" / "SKILL.md").write_text(
        "---\ndescription: Tidy up\n---\n")
    (work / "src").mkdir()
    (work / "src" / "parser.py").write_text("x = 1\n")
    (work / "notes.md").write_text("n\n")
    scenario([])
    features()
    sid = start_session(panel, paired, work)
    running(owner, sid)

    status, body = panel.call("GET", f"sessions/{sid}/commands")
    assert status == 200, body
    by_name = {item["name"]: item for item in body["items"]}
    assert by_name["ship"] == {"name": "ship", "kind": "command", "source": "project",
                               "plugin": None, "description": "Ship the branch"}
    assert by_name["tidy"]["kind"] == "skill" and by_name["tidy"]["source"] == "user"
    assert "BODY-SENTINEL-77" not in json.dumps(body)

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
        assert "BODY-SENTINEL-77" not in text and "parser.py" not in text, log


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

    # The folder claude was started with (spike S4b), so it reads the file unasked.
    argv = fake_start(fake_claude, pane_pid)["argv"]
    assert argv[-2:] == ["--settings", _grant(folder)] and "--add-dir" not in argv

    status, body = panel.call("POST", f"sessions/{sid}/attachments", b"x",
                              {"Content-Type": "image/png", "X-WM-Filename": "a.png"})
    assert status == 415                                     # not a PNG by its magic bytes
    status, body = panel.call("POST", f"sessions/{sid}/attachments", b"text\n",
                              {"Content-Type": "text/plain", "X-WM-Filename": "noext"})
    assert (status, body) == (409, {"detail": "bad_name"})   # the agent's allowlist


# --- the mode switch ----------------------------------------------------------------------

def frames_until(ws, predicate, timeout: float = 15) -> dict:
    """The first frame from the relay that `predicate` takes; terminal bytes are skipped."""
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        assert left > 0, "no such frame from the relay"
        frame = json.loads(ws.recv(timeout=left))
        if predicate(frame):
            return frame


def test_mode_switch_cycles_fake_footer_to_plan(panel, features, paired, owner, work, scenario,
                                               fake_claude):
    scenario([{"footer": True}])
    features()
    sid = start_session(panel, paired, work)
    pane_pid = running(owner, sid)["pane_pid"]
    wait_for(lambda: fake_modes(fake_claude, pane_pid) == ["manual"], 10, "the first footer")

    with panel.session_socket(sid) as ws:
        ws.send(json.dumps({"t": "streams", "terminal": True, "chat": False}))
        # Without the writer claim the relay drops the frame: nothing is pressed.
        ws.send(json.dumps({"t": "mode", "target": "plan", "ack": "b-early"}))
        ws.send(json.dumps({"t": "claim"}))
        assert frames_until(ws, lambda f: f["t"] == "claim")["writer"] is True
        ws.send(json.dumps({"t": "mode", "target": "plan", "ack": "b-1"}))
        ack = frames_until(ws, lambda f: f["t"] == "ack")
        assert ack == {"t": "ack", "ack": "b-1", "ok": True, "mode": "plan"}
        # Two presses along the S1 cycle, never the early one.
        assert fake_modes(fake_claude, pane_pid) == ["manual", "acceptEdits", "plan"]

        ws.send(json.dumps({"t": "mode", "target": "plan", "ack": "b-2"}))
        assert frames_until(ws, lambda f: f["t"] == "ack") == {
            "t": "ack", "ack": "b-2", "ok": True, "mode": "plan"}             # already there
        ws.send(json.dumps({"t": "mode", "target": "bypassPermissions", "ack": "b-3"}))
        refused = frames_until(ws, lambda f: f["t"] == "ack")
        # Not in this session's cycle (no --allow-dangerously-skip-permissions): the switch
        # goes round once, says so, and leaves the footer where the cycle stopped.
        assert (refused["ack"], refused["ok"], refused["reason"]) == (
            "b-3", False, "mode_unreachable")
        assert refused["mode"] == fake_modes(fake_claude, pane_pid)[-1]


# --- fork, worktree and the version gate --------------------------------------------------

def test_fork_start_argv_reaches_fake_claude(panel, features, paired, owner, work, scenario,
                                             fake_claude):
    scenario([])
    features()
    source = start_session(panel, paired, work, title="source")
    row = running(owner, source)
    source_uuid = row["claude_session_id"]
    wait_for((project_dir_for(str(work)) / f"{source_uuid}.jsonl").exists, 10,
             "the source's transcript")

    fork = start_session(panel, paired, None, fork_from=source, prompt="carry on", title=None)
    forked = running(owner, fork)
    new_uuid = forked["claude_session_id"]
    assert new_uuid != source_uuid
    assert (forked["forked_from"], forked["cwd"], forked["title"]) == (
        source, str(work), "source (fork)")
    argv = fake_start(fake_claude, forked["pane_pid"])["argv"]
    at = argv.index("--resume")
    assert argv[at:at + 5] == ["--resume", source_uuid, "--fork-session",
                               "--session-id", new_uuid]
    assert argv[0] == "carry on"
    assert argv[-2:] == ["--settings", _grant(paths.attachments_dir(fork))]
    # The source runs on, untouched.
    assert session_of(owner, source)["state"] == "running"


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
    row = running(owner, sid)
    tree = worktrees.path_for(work, sid)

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
    # D3: ended a day ago; core's scheduler offers both on its next tick (every 15 s).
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
