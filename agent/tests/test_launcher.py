"""The launcher check against scratch Applications folders and a fake `codesign`."""
import os
from pathlib import Path

import pytest

from tests import fakes
from wm_agent import install, launcher, watchdog

DEVELOPER_ID = (
    'anchor apple generic and identifier "com.murygin.workflow-murygin.app.agent-launcher" and '
    "certificate 1[field.1.2.840.113635.100.6.2.6] exists and "
    "certificate leaf[field.1.2.840.113635.100.6.1.13] exists and "
    'certificate leaf[subject.OU] = "S5W3985ZD8"')


def make_launcher(folder: Path, app: str = "Tether.app", *, executable: bool = True) -> Path:
    path = folder / app / "Contents" / "MacOS" / "agent-launcher"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755 if executable else 0o644)
    return path


def codesign_calls(agent_env) -> list[list[str]]:
    return fakes.calls(agent_env.fake_log, "codesign")


def test_verify_good_path_passes(agent_env):
    system = make_launcher(launcher.SYSTEM_APPLICATIONS)
    personal = make_launcher(agent_env.home / "Applications", "Tether Beta.app")
    assert launcher.verify(system) is None
    assert launcher.verify(personal) is None
    assert len(codesign_calls(agent_env)) == 2


@pytest.mark.parametrize("place", [
    pytest.param(lambda home: make_launcher(
        home / "Library/Developer/Xcode/DerivedData/Tether-abc/Build/Products/Debug"),
        id="derived-data"),
    pytest.param(lambda home: Path("/Volumes/X/Tether.app" + launcher.SUFFIX), id="volume"),
    pytest.param(lambda home: make_launcher(launcher.SYSTEM_APPLICATIONS / "A"), id="nested"),
    pytest.param(lambda home: make_launcher(home / "Desktop"), id="desktop"),
])
def test_verify_wrong_folder(agent_env, place):
    assert launcher.verify(place(agent_env.home)) == (
        "not inside an app in /Applications or ~/Applications")
    assert codesign_calls(agent_env) == []


def test_verify_a_folder_that_is_not_an_app(agent_env):
    path = launcher.SYSTEM_APPLICATIONS / "Tether" / "Contents" / "MacOS" / "agent-launcher"
    path.parent.mkdir(parents=True)
    path.write_text("")
    path.chmod(0o755)
    assert launcher.verify(path) == launcher.NOT_IN_APPLICATIONS


def test_verify_not_executable_or_missing(agent_env):
    plain = make_launcher(launcher.SYSTEM_APPLICATIONS, executable=False)
    assert launcher.verify(plain) == "not found"
    missing = Path(str(agent_env.home / "Applications" / "Tether.app") + launcher.SUFFIX)
    assert launcher.verify(missing) == "not found"
    folder = launcher.SYSTEM_APPLICATIONS / "Other.app" / "Contents" / "MacOS" / "agent-launcher"
    folder.mkdir(parents=True)
    assert launcher.verify(folder) == "not found"
    assert codesign_calls(agent_env) == []


def test_verify_signature_exit_1(agent_env, monkeypatch, tmp_path):
    path = make_launcher(launcher.SYSTEM_APPLICATIONS)
    answer = tmp_path / "codesign.out"
    answer.write_text(f"{path}: valid on disk\n"
                      "test-requirement: code failed to satisfy specified code requirement(s)\n")
    monkeypatch.setenv("WM_FAKE_CODESIGN_EXIT", "1")
    monkeypatch.setenv("WM_FAKE_CODESIGN_STDOUT", str(answer))
    assert launcher.verify(path) == ("signature check failed: test-requirement: code failed to "
                                     "satisfy specified code requirement(s)")
    answer.write_text("")
    monkeypatch.setenv("WM_FAKE_CODESIGN_EXIT", "3")
    assert launcher.verify(path) == "signature check failed"


def test_verify_timeout_5s(agent_env):
    path = make_launcher(launcher.SYSTEM_APPLICATIONS)
    seen = []

    def hung(argv, timeout=None, env=None):
        seen.append(timeout)
        return watchdog.TIMED_OUT, f"timed out after {timeout}s"

    assert launcher.verify(path, run=hung) == "signature check failed: timed out after 5s"
    assert seen == [5]


def test_requirement_is_the_developer_id_literal(agent_env):
    assert launcher.REQUIREMENT == DEVELOPER_ID
    assert launcher.REQUIREMENT.count(install.APP_BUNDLE_ID + ".agent-launcher") == 1
    path = make_launcher(launcher.SYSTEM_APPLICATIONS)
    launcher.verify(path)
    assert codesign_calls(agent_env) == [
        ["--verify", "--strict", "-R=" + DEVELOPER_ID, str(path)]]


def test_shape_of_reads_the_plist(agent_env, tmp_path):
    plist = tmp_path / "agent.plist"
    assert launcher.shape_of(plist) == (None, None)
    plist.write_text("not a plist")
    assert launcher.shape_of(plist) == (None, None)
    argv = install.job_argv(install.AGENT_LABEL, "/x/tether", None)
    plist.write_bytes(install.render_plist(install.AGENT_LABEL, argv, "/usr/bin"))
    assert launcher.shape_of(plist) == ("wm", None)
    path = "/Applications/Tether.app/Contents/MacOS/agent-launcher"
    argv = install.job_argv(install.AGENT_LABEL, "/x/tether", Path(path))
    plist.write_bytes(install.render_plist(install.AGENT_LABEL, argv, "/usr/bin"))
    assert launcher.shape_of(plist) == ("launcher", path)


@pytest.mark.parametrize(("environ", "ppid", "orphaned"), [
    ({}, 1, False),
    ({"WM_LAUNCHER_PID": "4320"}, 4320, False),
    ({"WM_LAUNCHER_PID": "4320"}, 1, True),
    ({"WM_LAUNCHER_PID": "4320"}, 4999, True),
    ({"WM_LAUNCHER_PID": "x"}, 1, False),
])
def test_orphaned_only_when_ppid_differs(environ, ppid, orphaned):
    assert launcher.orphaned(environ=environ, getppid=lambda: ppid) is orphaned


def test_the_launcher_pid_comes_from_the_environment(monkeypatch):
    assert launcher.launcher_pid({"WM_LAUNCHER_PID": "4320"}) == 4320
    assert launcher.launcher_pid({}) is None
    monkeypatch.setenv("WM_LAUNCHER_PID", str(os.getppid()))
    assert launcher.orphaned() is False
