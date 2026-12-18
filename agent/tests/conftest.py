"""Every agent test runs inside a scratch HOME with fake executables first on PATH,
so nothing here reaches the real config, state, tmux or `claude`."""
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from tests import fakes
from wm_agent import launcher, power, tools


@dataclass(frozen=True)
class AgentEnv:
    home: Path
    config_dir: Path
    state_dir: Path
    bin_dir: Path
    fake_log: Path


@pytest.fixture(autouse=True)
def agent_env(tmp_path, monkeypatch) -> AgentEnv:
    home = tmp_path / "home"
    home.mkdir()
    env = AgentEnv(home=home, config_dir=tmp_path / "config", state_dir=tmp_path / "state",
                   bin_dir=tmp_path / "bin", fake_log=tmp_path / "fake.log")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WM_CONFIG_DIR", str(env.config_dir))
    monkeypatch.setenv("WM_STATE_DIR", str(env.state_dir))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.delenv("WM_TMUX_SOCKET", raising=False)
    fakes.install(env.bin_dir, env.fake_log)
    monkeypatch.setenv("PATH", str(env.bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("WM_FAKE_LOG", str(env.fake_log))
    # Tool discovery looks only at scratch places: an empty launchd PATH, an empty Homebrew
    # bin, a fake xcode-select and a fake git.
    launchd_bin = tmp_path / "launchd-bin"
    launchd_bin.mkdir()
    monkeypatch.setattr(tools, "launchd_path_env", lambda: str(launchd_bin))
    monkeypatch.setattr(tools, "HOMEBREW_BINS", (str(tmp_path / "homebrew" / "bin"),))
    monkeypatch.setattr(tools, "XCODE_SELECT", str(env.bin_dir / "xcode-select"))
    fakes.install(tmp_path / "xcode", env.fake_log, names=("git",))
    monkeypatch.setattr(tools, "GIT", str(tmp_path / "xcode" / "git"))
    monkeypatch.setattr(power, "PMSET", str(env.bin_dir / "pmset"))
    return env


@pytest.fixture
def short_state(agent_env, monkeypatch):
    """A state folder short enough for a bridge socket path under macOS's 104-byte limit."""
    path = Path(tempfile.mkdtemp(prefix="wmb-", dir="/tmp"))
    monkeypatch.setenv("WM_STATE_DIR", str(path))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def real_tmux(agent_env, monkeypatch):
    """The name of a real, private tmux socket. Each run names its own through
    `WM_TEST_TMUX_SOCKET`; the fixture fails without it, or with a name outside
    `wm-test-*` (teardown kills that server, so it must never be a live one), and
    kills the server at teardown."""
    socket = os.environ.get("WM_TEST_TMUX_SOCKET")
    if not socket:
        pytest.fail("WM_TEST_TMUX_SOCKET is not set: name this run's own tmux socket")
    if not socket.startswith("wm-test-"):
        pytest.fail(f"WM_TEST_TMUX_SOCKET must start with wm-test-, got {socket!r}")
    path = os.pathsep.join(p for p in os.environ["PATH"].split(os.pathsep)
                           if p != str(agent_env.bin_dir))
    monkeypatch.setenv("PATH", path)
    monkeypatch.setenv("WM_TMUX_SOCKET", socket)
    try:
        yield socket
    finally:
        subprocess.run(["tmux", "-L", socket, "kill-server"], check=False, capture_output=True)


@pytest.fixture(autouse=True)
def fake_caffeinate(agent_env, monkeypatch) -> Path:
    """The agent's keep-awake child is the fake: no test holds a real power assertion."""
    from wm_agent import keepawake

    path = fakes.install_caffeinate(agent_env.bin_dir, agent_env.fake_log)
    monkeypatch.setattr(keepawake, "CAFFEINATE", str(path))
    return path


@pytest.fixture(autouse=True)
def fake_battery(monkeypatch):
    """No test reads this Mac's own battery: a laptop on power, unless a test says otherwise."""
    reading = SimpleNamespace(percent=100, secsleft=-2, power_plugged=True)
    monkeypatch.setattr(psutil, "sensors_battery", lambda: reading)
    return reading


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """No test asks the internet for a version: a test that checks installs its own fetcher."""
    def refuse(url, **_):
        raise AssertionError(f"network refused in tests: {url}")

    monkeypatch.setattr(tools, "_http_get", refuse)


@pytest.fixture(autouse=True)
def fake_codesign(agent_env, monkeypatch, tmp_path) -> Path:
    """Launcher checks run a fake `codesign` and look for Mooring in scratch Applications folders
    only; no test runs as a child of a launcher."""
    fakes.install(agent_env.bin_dir, agent_env.fake_log, names=("codesign",))
    monkeypatch.setattr(launcher, "CODESIGN", str(agent_env.bin_dir / "codesign"))
    monkeypatch.setattr(launcher, "SYSTEM_APPLICATIONS", tmp_path / "Applications")
    monkeypatch.delenv(launcher.PID_ENV, raising=False)
    return agent_env.bin_dir / "codesign"
