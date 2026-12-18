"""The jobs started through Mooring's signed launcher, end to end: `mooring install`, `mooring
status`, `mooring doctor` and the watchdog's passes against a real core, with a launchd fake that
keeps its jobs between calls and a `codesign` fake that passes only the files the test signed."""
import json
import os
import plistlib
import shutil
import stat
import sys
from pathlib import Path

from tests import contract, fakes
from wm_agent import cli, install, launcher, paths, watchdog
from wm_agent.http import CoreClient

UID = os.getuid()
SIGNED = b"#!/bin/sh\n# signed with the Developer ID of the test team\n"
UNSIGNED = b"#!/bin/sh\n"
REFUSED = "test-requirement: code failed to satisfy specified code requirement(s)"

# launchd as `mooring` drives it: bootstrap loads the plist's job with a new pid, bootout
# removes it, print answers the loaded ones. The jobs live in WM_FAKE_LAUNCHD between calls.
_LAUNCHD = '''#!{python}
import json, os, plistlib, sys
with open(os.environ["WM_FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"name": "launchctl", "argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
path = os.environ["WM_FAKE_LAUNCHD"]
try:
    with open(path) as handle:
        state = json.load(handle)
except FileNotFoundError:
    state = {{"jobs": {{}}, "next_pid": 5001}}
verb, args = sys.argv[1], sys.argv[2:]
label = args[0].rsplit("/", 1)[1] if args and verb in ("print", "bootout") else None
if verb == "print":
    if label not in state["jobs"]:
        print(f'Could not find service "{{label}}" in domain for user gui: {uid}')
        sys.exit(113)
    pid = state["jobs"][label]["pid"]
    print(f"{{args[0]}} = {{{{\\n\\tactive count = 1\\n\\tpid = {{pid}}\\n}}}}")
elif verb == "print-disabled":
    print("disabled services = {{\\n}}")
elif verb == "bootstrap":
    with open(args[1], "rb") as handle:
        job = plistlib.load(handle)
    state["jobs"][job["Label"]] = {{"pid": state["next_pid"], "argv": job["ProgramArguments"]}}
    state["next_pid"] += 1
elif verb == "bootout":
    state["jobs"].pop(label, None)
elif verb == "managername":
    print("Aqua")
elif verb not in ("enable", "kickstart"):
    sys.exit(f"launchctl {{verb}} is not faked here")
with open(path, "w") as handle:
    json.dump(state, handle)
'''

# codesign as the launcher check runs it: only the exact requirement, and only a signed file.
_CODESIGN = '''#!{python}
import json, os, sys
with open(os.environ["WM_FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"name": "codesign", "argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
argv = sys.argv[1:]
if len(argv) != 4 or argv[:3] != ["--verify", "--strict", "-R=" + {requirement!r}]:
    sys.exit("codesign: unexpected arguments")
try:
    with open(argv[3], "rb") as handle:
        signed = handle.read() == {signed!r}
except OSError as error:
    sys.exit(f"{{argv[3]}}: {{error.strerror}}")
if not signed:
    print({refused!r}, file=sys.stderr)
    sys.exit(3)
'''


class Launchd:
    def __init__(self, path: Path):
        self.path = path

    def jobs(self) -> dict[str, dict]:
        return json.loads(self.path.read_text())["jobs"] if self.path.exists() else {}


def _script(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _fake_launchd(agent_env, monkeypatch, tmp_path) -> Launchd:
    _script(agent_env.bin_dir / "launchctl", _LAUNCHD.format(python=sys.executable, uid=UID))
    _script(agent_env.bin_dir / "codesign", _CODESIGN.format(
        python=sys.executable, requirement=launcher.REQUIREMENT, signed=SIGNED, refused=REFUSED))
    _script(agent_env.bin_dir / "mooring", "#!/bin/sh\nexit 0\n")
    state = tmp_path / "launchd.json"
    monkeypatch.setenv("WM_FAKE_LAUNCHD", str(state))
    return Launchd(state)


def _app(applications: Path, content: bytes) -> Path:
    path = Path(str(applications / "Mooring.app") + launcher.SUFFIX)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(0o755)
    return path


def _program(label: str) -> list[str]:
    return plistlib.loads(install.plist_path(label).read_bytes())["ProgramArguments"]


def _json(capsys, *argv: str) -> dict:
    code = cli.main([*argv, "--json"])
    answer = json.loads(capsys.readouterr().out)
    assert code == (0 if answer["ok"] else 1), answer
    return answer


def _check(capsys, check_id: str) -> dict:
    return next(c for c in _json(capsys, "doctor")["checks"] if c["id"] == check_id)


def _launchctl_calls(agent_env) -> list[list[str]]:
    return fakes.calls(agent_env.fake_log, "launchctl")


def test_the_jobs_start_through_a_signed_launcher_and_fall_back_when_the_app_is_gone(
        agent_env, paired, monkeypatch, tmp_path, capsys):
    launchd = _fake_launchd(agent_env, monkeypatch, tmp_path)
    mooring = str(agent_env.bin_dir / "mooring")
    agent_label, watchdog_label = install.AGENT_LABEL, install.WATCHDOG_LABEL

    # A copy that is not signed by the team is refused, and nothing is written.
    unsigned = _app(agent_env.home / "Applications", UNSIGNED)
    assert cli.main(["install", "--watchdog", "--launcher", str(unsigned)]) == 1
    assert capsys.readouterr().err.strip() == (
        f"Not a Mooring launcher: {unsigned} (signature check failed: {REFUSED})")
    assert not install.plist_path(agent_label).exists() and launchd.jobs() == {}

    signed = _app(launcher.SYSTEM_APPLICATIONS, SIGNED)
    assert cli.main(["install", "--watchdog", "--launcher", str(signed)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert f"agent: starts through {signed}" in out
    assert f"watchdog: starts through {signed}" in out
    assert _program(agent_label) == [str(signed), mooring, "agent"]
    assert _program(watchdog_label) == [str(signed), mooring, "watchdog"]
    assert {label: job["argv"] for label, job in launchd.jobs().items()} == {
        agent_label: [str(signed), mooring, "agent"],
        watchdog_label: [str(signed), mooring, "watchdog"]}

    status = _json(capsys, "status")
    contract.assert_shape(status, contract.load("wm-status-v1.json"))
    assert "install --launcher" in status["commands"]
    assert status["launcher_off"] is False
    for name in ("agent", "watchdog"):
        job = status["jobs"][name]
        assert (job["program"], job["launcher"], job["launcher_ok"]) == (
            "launcher", str(signed), True), name
        assert (job["plist_current"], job["loaded"], job["running"]) == (True, True, True), name
    check = _check(capsys, "launcher")
    fixture = next(c for c in contract.load("wm-doctor-v1.json")["checks"]
                   if c["id"] == "launcher")
    contract.assert_shape(check, fixture)
    assert (check["ok"], check["detail"], check["fix"]) == (True, str(signed), None)

    dog = watchdog.Watchdog(CoreClient(paired.creds.server, paired.creds.token), agent_label,
                            paths.state_dir())
    assert dog.run_pass() is True
    assert _program(agent_label) == [str(signed), mooring, "agent"]

    # The app is deleted: launchd cannot start the jobs again, so the watchdog falls back once
    # two passes in a row found the launcher gone.
    shutil.rmtree(launcher.SYSTEM_APPLICATIONS / "Mooring.app")
    status = _json(capsys, "status")
    assert status["jobs"]["agent"]["launcher_ok"] is False
    assert status["jobs"]["agent"]["plist_current"] is False
    check = _check(capsys, "launcher")
    assert (check["ok"], check["detail"]) == (False, f"Not a Mooring launcher: {signed} (not found)")
    assert check["fix"] == {"kind": "action", "action": "repair", "label": "Repair Install",
                            "text": None}
    agent_pid = launchd.jobs()[agent_label]["pid"]
    agent_env.fake_log.write_text("")
    assert dog.run_pass() is True
    assert _program(agent_label) == [str(signed), mooring, "agent"]
    assert not any(call[0] in ("bootout", "bootstrap") for call in _launchctl_calls(agent_env))

    assert dog.run_pass() is True
    assert _program(agent_label) == [mooring, "agent"]
    assert _program(watchdog_label) == [mooring, "watchdog"]
    service = f"gui/{UID}/{agent_label}"
    reloads = [call for call in _launchctl_calls(agent_env) if call[0] in ("bootout", "bootstrap")]
    assert reloads == [["bootout", service],
                       ["bootstrap", f"gui/{UID}", str(install.plist_path(agent_label))]]
    jobs = launchd.jobs()
    assert jobs[agent_label]["argv"] == [mooring, "agent"]
    assert jobs[agent_label]["pid"] != agent_pid
    # Its own job keeps running; the rewritten plist takes effect at its next load.
    assert jobs[watchdog_label]["argv"] == [str(signed), mooring, "watchdog"]
    status = _json(capsys, "status")
    for name in ("agent", "watchdog"):
        job = status["jobs"][name]
        assert (job["program"], job["launcher"], job["launcher_ok"], job["plist_current"]) == (
            "wm", None, None, True), name
    assert status["launcher_off"] is False
    assert status["watchdog"]["last_action"] == {
        "at": status["watchdog"]["last_action"]["at"], "action": "launcher_fallback", "ok": True,
        "actor": "watchdog", "detail": f"{signed} is gone; the jobs start mooring directly"}
    assert _check(capsys, "launcher")["detail"] == "Starts mooring directly"
    assert dog.run_pass() is True
    assert _program(agent_label) == [mooring, "agent"]

    # The fallback was not the owner's choice: a reinstalled Mooring is taken up again.
    _app(launcher.SYSTEM_APPLICATIONS, SIGNED)
    assert _json(capsys, "status")["jobs"]["agent"]["plist_current"] is False
    assert cli.main(["install", "--watchdog"]) == 0
    capsys.readouterr()
    assert _program(agent_label) == [str(signed), mooring, "agent"]
    assert _program(watchdog_label) == [str(signed), mooring, "watchdog"]

    # The owner's --no-launcher reaches both jobs, and a plain install and status keep it.
    assert cli.main(["install", "--no-launcher"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "agent: starts mooring directly" in out and "watchdog: starts mooring directly" in out
    assert _program(watchdog_label) == [mooring, "watchdog"]
    assert launchd.jobs()[watchdog_label]["argv"] == [str(signed), mooring, "watchdog"]
    for argv in (["install"], ["install", "--watchdog"]):
        assert cli.main(argv) == 0
        out = capsys.readouterr().out.splitlines()
        assert "agent: starts mooring directly" in out
        assert "watchdog: starts mooring directly" in out
        assert _program(agent_label) == [mooring, "agent"]
        assert _program(watchdog_label) == [mooring, "watchdog"]
    agent_env.fake_log.write_text("")
    status = _json(capsys, "status")
    assert status["launcher_off"] is True
    assert [status["jobs"][name]["plist_current"] for name in ("agent", "watchdog")] == [
        True, True]
    assert fakes.calls(agent_env.fake_log, "codesign") == []
    assert {label: job["argv"] for label, job in launchd.jobs().items()} == {
        agent_label: [mooring, "agent"], watchdog_label: [mooring, "watchdog"]}

    # Only --launcher ends it.
    assert cli.main(["install", "--watchdog", "--launcher", str(signed)]) == 0
    capsys.readouterr()
    assert _json(capsys, "status")["launcher_off"] is False
    assert _program(watchdog_label) == [str(signed), mooring, "watchdog"]
