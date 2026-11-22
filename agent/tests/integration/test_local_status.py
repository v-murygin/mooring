"""The Mac app's local contract end to end: the assembled agent against a real core, the real
panel and a private tmux, read back through `status.json`, `wm status` and `wm doctor`, with a
fake `claude`, a fake `caffeinate` and a fake `launchctl`."""
import json
import os
import stat
import sys
import time
from datetime import datetime

import psutil

from tests import contract, fakes
from tests.integration.conftest import PANEL_PORT
from wm_agent import assemble, cli, cliout, install, keepawake, paths, statefile

SENTINEL = "STATUS-SENTINEL-5d1e"
START = {"model": "opus", "effort": "high", "permission_mode": "auto",
         "prompt": f"{SENTINEL} prompt", "title": f"{SENTINEL} title"}
UID = os.getuid()

_LAUNCHCTL = '''#!{python}
import json, os, sys
with open(os.environ["WM_FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"name": "launchctl", "argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
jobs = {jobs!r}
verb = sys.argv[1]
if verb == "managername":
    print("Aqua")
elif verb == "print-disabled":
    print("disabled services = {{")
    for label in jobs:
        print(f'\\t"{{label}}" => enabled')
    print("}}")
elif verb == "print":
    label = sys.argv[2].rsplit("/", 1)[1]
    pid = jobs.get(label)
    if pid is None:
        print(f'Could not find service "{{label}}" in domain for user gui: {uid}')
        sys.exit(113)
    print(f"{{sys.argv[2]}} = {{{{\\n\\tactive count = 1\\n\\tpid = {{pid}}\\n}}}}")
else:
    sys.exit(f"launchctl {{verb}} is not faked here")
'''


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


def status_file() -> dict | None:
    return statefile.read_json(paths.status_path())


def wait_status(predicate, what: str, timeout: float = 20) -> dict:
    return wait_for(lambda: (s := status_file()) is not None and predicate(s) and s, timeout,
                    f"status.json: {what}")


def start_session(owner, paired, work) -> int:
    body = {"machine_id": paired.machine_id, "cwd": str(work), **START}
    return owner.post("/api/sessions", body)["session_id"]


def fake_launchctl(agent_env, jobs: dict[str, int | None]) -> None:
    """launchd as `wm status` and `wm doctor` read it: each label's pid, or None when the
    job is not loaded."""
    path = agent_env.bin_dir / "launchctl"
    path.write_text(_LAUNCHCTL.format(python=sys.executable, jobs=jobs, uid=UID))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def wm_json(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


# --- the tests ----------------------------------------------------------------------------

def test_status_file_reports_core_ok_and_panel_open(panel, agent, paired, work, monkeypatch):
    monkeypatch.setattr(assemble, "panel_ws_url",
                        lambda server: f"ws://127.0.0.1:{PANEL_PORT}/ws/agent")
    agent()
    status = wait_status(lambda s: s["core"]["last_ok_at"] and s["panel"]["open"],
                         "core answered and the panel link is open")
    contract.assert_shape(status, contract.load("status-v1.json"))
    assert next(iter(status)) == "v" and status["v"] == 1
    assert (status["pid"], status["agent_version"]) == (os.getpid(), cli.agent_version())
    assert (status["machine_id"], status["server"]) == (paired.machine_id, paired.creds.server)
    assert status["roots"] == [str(work)] and status["stuck"] == []
    assert status["core"] == {"last_ok_at": status["core"]["last_ok_at"], "failing_since": None,
                              "reason": None, "detail": None}
    assert status["panel"]["last_error"] is None and status["panel"]["since"] is not None
    assert status["sessions"] == [] and status["sessions_live"] == 0
    assert stat.S_IMODE(paths.status_path().stat().st_mode) == 0o600
    written = status["written_at"]
    wait_status(lambda s: s["written_at"] != written, "written again by the alive loop")


def test_status_lists_a_waiting_session(owner, paired, agent, work, scenario):
    agent()
    scenario([
        {"hook": "SessionStart", "payload": {"source": "startup"}},
        {"hook": "PermissionRequest", "payload": {"tool_name": "Bash",
                                                  "tool_input": {"command": "ls"}}},
        {"hook": "Notification", "payload": {"notification_type": "permission_prompt",
                                             "message": "Claude needs your permission"}},
        {"wait_for": str(work / "allow")},
        {"hook": "PostToolUse", "payload": {"tool_name": "Bash", "tool_input": {"command": "ls"},
                                            "tool_response": {}}},
        {"hook": "Stop", "payload": {}},
    ])
    sid = start_session(owner, paired, work)
    status = wait_status(lambda s: s["sessions_waiting"] == 1, "one session waits")
    [row] = status["sessions"]
    assert row == {"id": sid, "generation": row["generation"], "alive": True, "waiting": True,
                   "created_at": row["created_at"]}
    assert row["created_at"] is not None
    assert status["sessions_live"] == 1
    contract.assert_shape(status, contract.load("status-v1.json"))
    (work / "allow").touch()
    status = wait_status(lambda s: s["sessions_waiting"] == 0, "the permission was answered")
    assert [r["waiting"] for r in status["sessions"]] == [False]
    assert SENTINEL not in paths.status_path().read_text()


def test_wm_status_and_doctor_read_the_live_state(agent_env, owner, paired, agent, work,
                                                  capsys):
    paths.config_dir().mkdir(parents=True, exist_ok=True)
    paths.config_path().write_text(f"roots = [{json.dumps(str(work))}]\n")
    fake_launchctl(agent_env, {install.AGENT_LABEL: os.getpid(), install.WATCHDOG_LABEL: None})
    agent()
    wait_status(lambda s: s["core"]["last_ok_at"], "core answered")
    wait_for(lambda: paths.alive_path().exists(), 10, "agent.alive")

    code, status = wm_json(capsys, "status")
    assert code == 0
    contract.assert_shape(status, contract.load("wm-status-v1.json"))
    assert (status["paired"], status["machine_id"], status["server"]) == (
        True, paired.machine_id, paired.creds.server)
    agent_job, watchdog_job = status["jobs"]["agent"], status["jobs"]["watchdog"]
    assert (agent_job["loaded"], agent_job["running"], agent_job["pid"]) == (
        True, True, os.getpid())
    assert (watchdog_job["loaded"], watchdog_job["plist"], watchdog_job["plist_current"]) == (
        False, False, None)
    assert status["agent"]["pid"] == os.getpid() and status["agent"]["roots"] == [str(work)]
    assert status["agent_age_seconds"] < 5 and status["alive_age_seconds"] < 5
    assert status["restart_needed"] is False and status["busy"] is None
    assert status["watchdog"] is None and status["fuse"]["tripped"] is False

    code, report = wm_json(capsys, "doctor")
    contract.assert_shape(report, contract.load("wm-doctor-v1.json"))
    checks = {check["id"]: check for check in report["checks"]}
    for check_id in ("paired", "agent_loaded", "agent_running", "agent_alive", "agent_status",
                     "stuck_threads", "version_match", "core_health", "core_token", "console"):
        assert checks[check_id]["ok"] is True, checks[check_id]
    assert checks["agent_running"]["detail"] == f"pid {os.getpid()}"
    assert checks["core_health"]["detail"] == f"{paired.creds.server}: 200"
    assert checks["agent_plist"]["ok"] is False, "this scratch Mac has no LaunchAgent"
    assert code == 1 and report["ok"] is False
    verbs = {argv[0] for argv in fakes.calls(agent_env.fake_log, "launchctl")}
    assert verbs <= {"print", "print-disabled", "managername"}


def test_keep_awake_spawns_the_fake_caffeinate_with_the_agent_pid(agent_env, owner, paired,
                                                                   agent, work, scenario):
    handle = agent()
    off = wait_status(lambda s: s["keep_awake"] is not None, "keep-awake reported")["keep_awake"]
    assert (off["active"], off["pid"], off["reason"]) == (False, None, "off: no live session")
    scenario([{"hook": "SessionStart", "payload": {"source": "startup"}}])
    start_session(owner, paired, work)
    awake = wait_status(lambda s: s["keep_awake"]["active"], "keep-awake on")["keep_awake"]
    assert awake["reason"] == "1 live session, on power"
    assert (awake["when"], awake["power"], awake["display"]) == ("sessions", "ac", "allow")
    child = psutil.Process(awake["pid"])
    assert child.ppid() == os.getpid()
    assert child.cmdline()[-4:] == [keepawake.CAFFEINATE, "-i", "-w", str(os.getpid())]
    started = wait_for(lambda: fakes.calls(agent_env.fake_log, "caffeinate"), 10,
                       "the fake caffeinate's own log line")
    assert started == [["-i", "-w", str(os.getpid())]]
    handle.stop()
    assert not child.is_running() or child.status() == psutil.STATUS_ZOMBIE
    assert not paths.status_path().exists(), "a clean stop removes status.json"


def test_core_stopped_shows_failing_since(core_server, agent, paired):
    agent()
    ok = wait_status(lambda s: s["core"]["last_ok_at"], "core answered")["core"]["last_ok_at"]
    before = time.time()
    core_server.stop()
    status = wait_status(lambda s: s["core"]["reason"] == "unreachable", "core failing")
    after = time.time()
    core = status["core"]
    assert core["last_ok_at"] == ok
    since = datetime.fromisoformat(core["failing_since"]).timestamp()
    assert int(before) <= since <= after + 1, "failing since the stop"
    assert cliout.ago(core["failing_since"], time.time()) < 20
    assert core["detail"] and "?" not in core["detail"] and paired.creds.token not in core["detail"]
    written = status["written_at"]
    later = wait_status(lambda s: s["written_at"] != written, "still written while core is down")
    assert later["core"]["failing_since"] == core["failing_since"]
