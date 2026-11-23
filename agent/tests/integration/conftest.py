"""The integration harness: a real core on a real Postgres, the real panel behind a test Access
key, a real tmux on a private socket, the assembled agent in a thread, and a fake `claude` that
fires hooks through `wm hook`.

Knobs: `WM_TEST_DSN` (default port 56129; unreachable is an ERROR, never a skip),
`WM_IT_CORE_PORT` (default 58129), `WM_IT_PANEL_PORT` (default 58150),
`WM_IT_PANEL_INTERNAL_PORT` (default 58151) and `WM_IT_TMUX_SOCKET` (required, `wm-test-*`
only).
Core and every SQL here run with core's interpreter: the agent's venv has no psycopg.
"""
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import psutil
import pytest
from websockets.sync.client import connect

from tests import realtmux
from wm_agent import assemble, install, keepawake, pairing, paths
from wm_agent.config import DEFAULT_MODELS, AgentConfig, Credentials, load_credentials
from wm_agent.daemon import Timings

REPO = Path(__file__).resolve().parents[3]
CORE_DIR = REPO / "core"
CORE_PYTHON = CORE_DIR / ".venv" / "bin" / "python"
INTEGRATION_DIR = Path(__file__).resolve().parent

DSN = os.environ.get("WM_TEST_DSN", "postgresql://postgres:test@127.0.0.1:56129/postgres")
CORE_PORT = int(os.environ.get("WM_IT_CORE_PORT", "58129"))
TMUX_SOCKET = os.environ.get("WM_IT_TMUX_SOCKET", "")
PANEL_TOKEN = "it-panel-token"
TELEGRAM_TOKEN = "it-telegram-token"
WM = Path(sys.executable).parent / "wm"
PANEL_DIR = REPO / "panel"
PANEL_PYTHON = PANEL_DIR / ".venv" / "bin" / "python"
PANEL_PORT = int(os.environ.get("WM_IT_PANEL_PORT", "58150"))
PANEL_INTERNAL_PORT = int(os.environ.get("WM_IT_PANEL_INTERNAL_PORT", "58151"))
PUBLIC_URL = f"http://127.0.0.1:{PANEL_PORT}"
LAUNCHER = INTEGRATION_DIR / "panel_launcher.py"

IT_TIMINGS = Timings(heartbeat=1, panes=0.5, claim_wait=2, claim_timeout=5, ack_linger=2,
                     alive=0.5)
# Every long-lived thread a Daemon starts; an agent counts as stopped once none is alive.
DAEMON_THREADS = ("wm-claim", "wm-heartbeat", "wm-panes", "wm-alive", "wm-forwarder",
                  "wm-external", "wm-channel", "wm-agent-channel", "wm-terminal")

_SQL = """
import json, os, sys
import psycopg
from psycopg.rows import dict_row
params = json.loads(sys.argv[2])
with psycopg.connect(os.environ["WM_IT_DSN"], row_factory=dict_row, autocommit=True,
                     connect_timeout=3) as conn:
    cur = conn.execute(sys.argv[1], params if params else None)
    rows = cur.fetchall() if cur.description else []
print(json.dumps(rows, default=str))
"""


def sql(query: str, params: list | tuple = ()) -> list[dict]:
    """Rows of `query` on the test database, through core's interpreter."""
    result = subprocess.run(
        [str(CORE_PYTHON), "-c", _SQL, query, json.dumps(list(params))], cwd=CORE_DIR,
        env={"PATH": os.environ["PATH"], "WM_IT_DSN": DSN}, capture_output=True, text=True,
        timeout=30, check=False)
    if result.returncode != 0:
        tail = (result.stderr.strip().splitlines() or ["(no output)"])[-1]
        raise RuntimeError(f"sql failed: {tail}")
    return json.loads(result.stdout)


@pytest.fixture(scope="session")
def _database():
    if not CORE_PYTHON.exists():
        raise RuntimeError(f"{CORE_PYTHON} is missing: run cd {CORE_DIR} && uv sync")
    try:
        sql("SELECT 1 AS ok")
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"WM_TEST_DSN unreachable ({error}); start "
                           f"scripts/test_db.sh start wm-<task>-pg <port> and set WM_TEST_DSN"
                           ) from None
    return DSN


class Api:
    """JSON over HTTP to core with one bearer token; a non-2xx answer fails the test."""

    def __init__(self, base: str, token: str):
        self.base = base
        self._token = token

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Authorization": "Bearer " + self._token,
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read() or b"{}")

    def get(self, path: str) -> dict:
        status, body = self.call("GET", path)
        assert 200 <= status < 300, f"GET {path}: HTTP {status} {body}"
        return body

    def post(self, path: str, body: dict | None = None) -> dict:
        status, answer = self.call("POST", path, body if body is not None else {})
        assert 200 <= status < 300, f"POST {path}: HTTP {status} {answer}"
        return answer


@dataclass(frozen=True)
class Core:
    url: str
    log: Path
    process: subprocess.Popen

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


def _port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


@pytest.fixture
def core_server(_database, tmp_path):
    """Core on a fresh `public` schema (core applies it on boot)."""
    sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    if not _port_is_free(CORE_PORT):
        raise RuntimeError(f"127.0.0.1:{CORE_PORT} is taken; set WM_IT_CORE_PORT")
    log = tmp_path / "core.log"
    env = {"PATH": os.environ["PATH"], "WM_DATABASE_URL": DSN, "WM_PANEL_TOKEN": PANEL_TOKEN,
           "WM_TELEGRAM_TOKEN": TELEGRAM_TOKEN, "WM_CORE_HOST": "127.0.0.1",
           "WM_CORE_PORT": str(CORE_PORT)}
    with open(log, "wb") as out:
        proc = subprocess.Popen([str(CORE_PYTHON), "-m", "wm_core.main"], cwd=CORE_DIR, env=env,
                                stdout=out, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{CORE_PORT}"
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                with urllib.request.urlopen(url + "/api/health", timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                pass
            if proc.poll() is not None:
                raise RuntimeError(f"core exited during boot; see {log}")
            if time.monotonic() > deadline:
                raise RuntimeError(f"core did not answer /api/health in 20 s; see {log}")
            time.sleep(0.2)
        yield Core(url, log, proc)
    finally:
        Core(url, log, proc).stop()


@pytest.fixture
def owner(core_server) -> Api:
    return Api(core_server.url, PANEL_TOKEN)


@pytest.fixture
def telegram(core_server) -> Api:
    return Api(core_server.url, TELEGRAM_TOKEN)


@pytest.fixture
def outbox(telegram):
    """Drain the outbox as Telegram would (claim, then delivered) for one linked chat; the rows
    drained."""
    sql("INSERT INTO telegram_chats (chat_id, title, linked_by) VALUES (1001, 'Owner', 'panel')")
    sent = iter(range(1, 1_000_000))

    def drain() -> list[dict]:
        rows = []
        while True:
            row = telegram.post("/api/outbox/claim")["notification"]
            if row is None:
                return rows
            telegram.post(f"/api/outbox/{row['id']}/delivered",
                          {"chat_id": row["chat_id"], "telegram_message_id": next(sent)})
            rows.append(row)

    return drain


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


@dataclass(frozen=True)
class Paired:
    machine_id: int
    creds: Credentials


@pytest.fixture
def paired(owner, core_server) -> Paired:
    code = owner.post("/api/machines", {"name": "it-mac"})["code"]
    assert pairing.main([code, "--server", core_server.url]) == 0
    creds = load_credentials()
    assert creds is not None
    return Paired(creds.machine_id, creds)


@pytest.fixture
def real_tmux(monkeypatch) -> str:
    if not TMUX_SOCKET:
        pytest.fail("WM_IT_TMUX_SOCKET is not set: name this run's own tmux socket")
    monkeypatch.setenv("WM_TEST_TMUX_SOCKET", TMUX_SOCKET)
    name = realtmux.use_real_tmux(monkeypatch)
    # A server left by a run that died would hand the old environment to new panes.
    subprocess.run(["tmux", "-L", name, "kill-server"], check=False, capture_output=True)
    return name


@pytest.fixture
def work(tmp_path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path.resolve()


@dataclass(frozen=True)
class FakeClaude:
    path: Path
    log: Path
    scenario_file: Path


def _install_fake_claude(target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fast = paths.state_dir() / "bin" / "wm-hook-fast"
    target.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"sys.path.insert(0, {str(INTEGRATION_DIR)!r})\n"
        "import fake_claude\n"
        f"sys.exit(fake_claude.main(wm={str(WM)!r}, fast_hook={str(fast)!r}))\n")
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _write_fast_hook() -> Path:
    """The fast-path script exactly as `wm install` renders it."""
    fast = paths.state_dir() / "bin" / "wm-hook-fast"
    fast.parent.mkdir(parents=True, exist_ok=True)
    text = install.render_fast_hook(install.fast_hook_source().read_text(), str(WM),
                                    str(paths.spool_dir()))
    fast.write_text(text)
    fast.chmod(0o755)
    return fast


@pytest.fixture
def fake_claude(agent_env, monkeypatch, tmp_path) -> FakeClaude:
    """`claude` on `$HOME/.local/bin`, the first entry of the PATH a pane gets
    (`install.launchd_path_env`), and first on this process's PATH."""
    assert WM.exists(), f"{WM} is missing: run uv sync in agent/"
    target = agent_env.home / ".local" / "bin" / "claude"
    _install_fake_claude(target)
    _write_fast_hook()
    log = tmp_path / "fake-claude.jsonl"
    log.touch()
    scenario_file = tmp_path / "scenario.json"
    monkeypatch.setenv("PATH", str(target.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("WM_FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("WM_FAKE_SCENARIO", str(scenario_file))
    monkeypatch.delenv("WM_SESSION_ID", raising=False)
    monkeypatch.delenv("WM_SPOOL", raising=False)
    return FakeClaude(target, log, scenario_file)


@pytest.fixture
def scenario(fake_claude):
    """Write the steps the next fake claude reads; `name` writes another file instead,
    for a fake claude started by hand."""

    def write(steps: list[dict], name: str | None = None) -> Path:
        target = (fake_claude.scenario_file if name is None
                  else fake_claude.scenario_file.with_name(f"scenario-{name}.json"))
        target.write_text(json.dumps(steps))
        return target

    return write


@pytest.fixture
def spawn_claude(fake_claude, work):
    """Start a fake claude by hand (an external session); killed at teardown."""
    procs: list[subprocess.Popen] = []

    def spawn(scenario_file: Path, session_id: str) -> subprocess.Popen:
        env = {**os.environ, "WM_FAKE_SCENARIO": str(scenario_file)}
        proc = subprocess.Popen([str(fake_claude.path), "--session-id", session_id], cwd=work,
                                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        procs.append(proc)
        return proc

    yield spawn
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


class AgentHandle:
    def __init__(self, daemon, stop: threading.Event, thread: threading.Thread):
        self.daemon = daemon
        self._stop = stop
        self._thread = thread

    def stop(self) -> None:
        """Stop the daemon and wait until none of its threads runs any more, so a next
        agent never overlaps this one."""
        self._stop.set()
        self._thread.join(30)
        assert not self._thread.is_alive(), "the agent did not stop in 30 s"
        deadline = time.monotonic() + 15
        while True:
            alive = [t.name for t in threading.enumerate()
                     if t.name in DAEMON_THREADS or t.name.startswith("wm-command-")]
            if not alive:
                break
            assert time.monotonic() < deadline, f"agent threads still alive: {alive}"
            time.sleep(0.05)
        left = [child.pid for child in psutil.Process().children()
                if keepawake.CAFFEINATE in _cmdline(child)]
        assert not left, f"keep-awake children outlived the agent: {left}"


def _cmdline(process: psutil.Process) -> list[str]:
    try:
        return process.cmdline()
    except psutil.Error:
        return []


# What the agent and wm run by name; each must be the suite's fake, never this Mac's own.
FAKED = ("launchctl", "uv", "brew", "gh", "cswap", "caffeinate", "xcode-select")


@pytest.fixture
def agent(agent_env, paired, real_tmux, core_server, fake_claude, work):
    """A factory: build the agent with the test timings and run it in a thread."""
    running: list[AgentHandle] = []
    config = AgentConfig(roots=(work,), models=DEFAULT_MODELS, forbidden_modes=())
    assert keepawake.CAFFEINATE != "/usr/bin/caffeinate", "the agent must get the fake caffeinate"
    for name in FAKED:
        found = shutil.which(name)
        assert found is not None and Path(found).parent == agent_env.bin_dir, \
            f"{name} resolves to {found}, not the fake"

    def start() -> AgentHandle:
        daemon = assemble.build(config, paired.creds, timings=IT_TIMINGS)
        stop = threading.Event()
        thread = threading.Thread(target=daemon.run, args=(stop,), name="it-agent", daemon=True)
        thread.start()
        handle = AgentHandle(daemon, stop, thread)
        running.append(handle)
        return handle

    yield start
    # Newest first: `stop` waits until no daemon thread of any agent runs.
    for handle in reversed(running):
        handle.stop()
