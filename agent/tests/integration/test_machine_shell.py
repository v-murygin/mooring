"""The machine shell end to end: a browser socket on the real panel, real core on Postgres, the
assembled agent and a real tmux on the run's private socket. The shell is `/bin/sh -l` in the
scratch HOME; no `claude` or `cswap` runs."""
import base64
import contextlib
import json
import logging
import subprocess
import time

import pytest
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from tests.integration.conftest import TMUX_SOCKET, Panel, sql
from wm_agent import assemble, paths

SESSION = "machine-shell"
# Typed into the shell. The echo of a typed line never contains what the command prints, so a
# printed result proves the command ran.
OUT_MARKER = "mooring-shell-42"
KEPT = "kept-7c1e"
COLS, ROWS = 80, 24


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


class Browser:
    """One shell tab: the frames it received, and the decoded bytes of its `out` frames."""

    def __init__(self, panel: Panel, machine_id: int):
        self.ws = connect(f"ws://127.0.0.1:{panel.port}/ws/shell/{machine_id}",
                          origin=panel.public_url,
                          additional_headers={"cf-access-jwt-assertion": panel.assertion},
                          open_timeout=10)
        self.output = ""
        self.frames: list[dict] = []
        self.closed = False

    def send(self, frame: dict) -> None:
        self.ws.send(json.dumps(frame))

    def open(self) -> None:
        self.send({"t": "open", "cols": COLS, "rows": ROWS})
        self.wait_frame("opened")

    def _pump(self, timeout: float) -> dict | None:
        try:
            raw = self.ws.recv(timeout=timeout)
        except TimeoutError:
            return None
        except (WebSocketException, OSError):
            self.closed = True
            return None
        frame = json.loads(raw)
        self.frames.append(frame)
        if frame["t"] == "out":
            self.output += base64.b64decode(frame["b64"]).decode("utf-8", "replace")
        return frame

    def wait_frame(self, kind: str, timeout: float = 20) -> dict:
        seen = len(self.frames)
        for frame in self.frames:
            if frame["t"] == kind:
                return frame
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.closed:
            frame = self._pump(0.5)
            if frame is not None and frame["t"] == kind:
                return frame
        raise AssertionError(f"no {kind} frame in {timeout} s; frames "
                             f"{[f['t'] for f in self.frames[:seen] + self.frames[seen:]]}")

    def wait_output(self, text: str, timeout: float = 20) -> None:
        deadline = time.monotonic() + timeout
        while text not in self.output:
            if time.monotonic() > deadline or self.closed:
                raise AssertionError(f"{text!r} not in the output within {timeout} s: "
                                     f"{self.output[-400:]!r}")
            self._pump(0.5)

    def wait_ended(self, timeout: float = 20) -> None:
        """The panel closes the socket after a `close` frame, with no `closed` frame."""
        deadline = time.monotonic() + timeout
        while not self.closed:
            if time.monotonic() > deadline:
                raise AssertionError(f"the socket stayed open for {timeout} s")
            self._pump(0.5)

    def type_line(self, line: str) -> None:
        self.send({"t": "in", "data": line + "\r"})

    def drop(self) -> None:
        """The page goes away without a `close` frame."""
        self.ws.close()
        self.closed = True


def session_alive() -> bool:
    done = subprocess.run(["tmux", "-L", TMUX_SOCKET, "has-session", "-t", f"={SESSION}"],
                          capture_output=True, check=False)
    return done.returncode == 0


@pytest.fixture
def agent_log(agent_env, short_state):
    """The agent's own log setup (stderr and `agent.log` in the state folder) on the root
    logger, as `mooring agent` installs it; removed at teardown."""
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    assemble._setup_logging()
    yield paths.state_dir() / "agent.log"
    for handler in root.handlers[:]:
        if handler not in before:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


@pytest.fixture
def shell_agent(panel, agent, agent_log, paired, monkeypatch):
    """The agent with its channel on the test panel and `/bin/sh` as its `$SHELL`; returns
    once the relay has the agent's socket."""
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setattr(assemble, "panel_ws_url", lambda server: panel.agent_url)
    handle = agent()
    wait_for(lambda: panel.call("GET", f"machines/{paired.machine_id}/history")[0] == 200,
             20, "the agent socket on the relay")
    return handle


@pytest.fixture
def tabs(panel, paired):
    opened: list[Browser] = []

    def make() -> Browser:
        tab = Browser(panel, paired.machine_id)
        opened.append(tab)
        return tab

    yield make
    for tab in opened:
        with contextlib.suppress(WebSocketException, OSError):
            tab.ws.close()


def shell_notices() -> list[dict]:
    return sql("SELECT title, text, dedupe_key, kind, silent FROM notifications "
               "WHERE dedupe_key LIKE 'remote:shell:%'")


# --- tests --------------------------------------------------------------------------------

def test_shell_round_trip(shell_agent, tabs):
    tab = tabs()
    tab.open()
    tab.type_line("echo mooring-shell-$((40+2))")
    tab.wait_output(OUT_MARKER)
    assert session_alive()
    notices = shell_notices()
    assert len(notices) == 1
    assert "Shell opened from the panel" in notices[0]["title"]
    assert notices[0]["text"] == "On it-mac."
    assert notices[0]["kind"] == "remote_action"
    assert notices[0]["silent"] is False


def test_reload_reattaches_then_close_kills(shell_agent, tabs):
    first = tabs()
    first.open()
    first.type_line(f"X={KEPT}")
    first.type_line("echo set-$((1+1))")
    first.wait_output("set-2")
    first.drop()

    second = tabs()
    second.open()
    second.type_line("echo got-$X")
    second.wait_output(f"got-{KEPT}")
    assert len(shell_notices()) == 2

    second.send({"t": "close"})
    second.wait_ended()
    wait_for(lambda: not session_alive(), 15, f"{SESSION} gone from the test socket")


def test_two_tabs(shell_agent, tabs):
    first = tabs()
    first.open()
    second = tabs()
    second.open()
    assert first.wait_frame("closed")["reason"] == "taken"
    second.type_line("echo second-$((6*7))")
    second.wait_output("second-42")
    # The old tab's socket ends after `closed {taken}`: that frame is the last it ever gets,
    # so no byte of the new tab's shell follows it, and none came before it either.
    first.wait_ended()
    kinds = [f["t"] for f in first.frames]
    assert kinds[-1] == "closed" and kinds.count("closed") == 1
    assert set(kinds[:-1]) <= {"opened", "out"}
    assert "second-" not in first.output
    # The new tab keeps its shell: it was never told it was taken.
    assert "closed" not in [f["t"] for f in second.frames]


def test_marker_absent_from_logs(shell_agent, agent_log, panel, core_server, tabs):
    tab = tabs()
    tab.open()
    tab.type_line("echo mooring-shell-$((40+2))")
    tab.type_line(f"X={KEPT}")
    tab.type_line("echo got-$X")
    tab.wait_output(OUT_MARKER)
    tab.wait_output(f"got-{KEPT}")
    tab.send({"t": "close"})
    tab.wait_ended()
    wait_for(lambda: not session_alive(), 15, f"{SESSION} gone from the test socket")
    shell_agent.stop()

    needles = ("mooring-shell", KEPT)
    where = [panel.log, core_server.log, agent_log]
    where += [p for p in paths.state_dir().rglob("*") if p.is_file() and p not in where]
    scanned = 0
    for path in where:
        try:
            data = path.read_bytes()
        except OSError:
            continue
        scanned += 1
        for needle in needles:
            assert needle.encode() not in data, f"{needle!r} found in {path}"
    assert agent_log.read_text().strip(), "the agent wrote no log, so the search proves nothing"
    assert scanned >= 3

    tables = [row["table_name"] for row in sql(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
        "AND table_type = 'BASE TABLE'")]
    assert "notifications" in tables and "session_events" in tables
    for table in tables:
        for needle in needles:
            found = sql(f'SELECT count(*) AS n FROM "{table}" t WHERE t::text LIKE %s',
                        [f"%{needle}%"])
            assert found[0]["n"] == 0, f"{needle!r} found in table {table}"
