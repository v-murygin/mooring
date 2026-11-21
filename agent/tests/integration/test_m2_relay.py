"""M2 end to end: Telegram's input route through the real panel launcher, its relay, the
agent's real channel and terminal service, into a real tmux pane running `cat`.

Nothing is faked between those pieces. Only core is: a stdlib HTTP server in this process
that answers the two lookups the panel makes (`whoami` for the agent socket, and
`GET /api/sessions/<id>` for the route). The panel runs as a subprocess with its own
interpreter (`<repo>/panel/.venv/bin/python -m wm_panel.main`, as the image runs it), so
both of its listeners come from the real launcher.

Knobs, so a reviewer or V1 runs this on their own resources:
- `WM_IT_PANEL_PORT` (default 58150) and `WM_IT_PANEL_INTERNAL_PORT` (default 58151);
- `WM_IT_TMUX_SOCKET` (read by `tests/integration/conftest.py`; `wm-test-*` only).
"""
import json
import os
import re
import signal
import socket
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.integration.conftest import PANEL_TOKEN, REPO, TELEGRAM_TOKEN, Api
from tests.realtmux import wait_for
from wm_agent import assemble, spool, tmux
from wm_agent.channel import Channel
from wm_agent.session_map import Entry, SessionMap
from wm_agent.terminal import TerminalService

PANEL_DIR = REPO / "panel"
PANEL_PYTHON = PANEL_DIR / ".venv" / "bin" / "python"
PANEL_PORT = int(os.environ.get("WM_IT_PANEL_PORT", "58150"))
PANEL_INTERNAL_PORT = int(os.environ.get("WM_IT_PANEL_INTERNAL_PORT", "58151"))
MACHINE_TOKEN = "it-machine-token"
MACHINE_ID = 1
# The panel's wait for an agent ack (`wm_panel.internal.ACK_TIMEOUT_SECONDS`).
PANEL_ACK_TIMEOUT_SECONDS = 10.0
PLATFORM, EXTERNAL, UNMAPPED = 7, 8, 9


# --- the fake core ------------------------------------------------------------------------

def _session_row(session_id: int, origin: str, tmux_name: str | None) -> dict:
    return {"session": {"id": session_id, "machine_id": MACHINE_ID, "origin": origin,
                        "tmux_name": tmux_name, "state": "running", "generation": 0},
            "events": [], "answer": None}


SESSIONS = {
    PLATFORM: _session_row(PLATFORM, "platform", "cs-7"),
    EXTERNAL: _session_row(EXTERNAL, "external", None),
    UNMAPPED: _session_row(UNMAPPED, "platform", "cs-9"),
}
_SESSION_PATH = re.compile(r"/api/sessions/([0-9]+)")


class _CoreHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        if self.path == "/api/machine/whoami":
            if auth != f"Bearer {MACHINE_TOKEN}":
                return self._answer(401, {"detail": "unauthorized"})
            return self._answer(200, {"machine_id": MACHINE_ID, "name": "it-mac"})
        found = _SESSION_PATH.fullmatch(self.path)
        if found is not None:
            if auth != f"Bearer {PANEL_TOKEN}":
                return self._answer(401, {"detail": "unauthorized"})
            row = SESSIONS.get(int(found.group(1)))
            if row is None:
                return self._answer(404, {"detail": "not found"})
            return self._answer(200, row)
        return self._answer(404, {"detail": "not found"})

    def _answer(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_core():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _CoreHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="it-fake-core", daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


# --- the panel subprocess -----------------------------------------------------------------

@dataclass(frozen=True)
class Panel:
    agent_url: str
    internal: Api
    log: Path


def _port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


@pytest.fixture
def panel(fake_core, tmp_path) -> Panel:
    if not PANEL_PYTHON.exists():
        raise RuntimeError(f"{PANEL_PYTHON} is missing: run cd {PANEL_DIR} && uv sync")
    for port, knob in ((PANEL_PORT, "WM_IT_PANEL_PORT"),
                       (PANEL_INTERNAL_PORT, "WM_IT_PANEL_INTERNAL_PORT")):
        if not _port_is_free(port):
            raise RuntimeError(f"127.0.0.1:{port} is taken; set {knob}")
    log = tmp_path / "panel.log"
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "WM_CORE_URL": fake_core,
           "WM_PANEL_TOKEN": PANEL_TOKEN, "WM_TELEGRAM_TOKEN": TELEGRAM_TOKEN,
           "WM_PANEL_PORT": str(PANEL_PORT), "WM_PANEL_INTERNAL_PORT": str(PANEL_INTERNAL_PORT)}
    with open(log, "wb") as out:
        proc = subprocess.Popen([str(PANEL_PYTHON), "-m", "wm_panel.main"], cwd=PANEL_DIR,
                                env=env, stdout=out, stderr=subprocess.STDOUT)
    public = f"http://127.0.0.1:{PANEL_PORT}"
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                with urllib.request.urlopen(public + "/healthz", timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                pass
            if proc.poll() is not None:
                raise RuntimeError(f"the panel exited during boot; see {log}")
            if time.monotonic() > deadline:
                raise RuntimeError(f"the panel did not answer /healthz in 20 s; see {log}")
            time.sleep(0.1)
        yield Panel(f"ws://127.0.0.1:{PANEL_PORT}/ws/agent",
                    Api(f"http://127.0.0.1:{PANEL_INTERNAL_PORT}", TELEGRAM_TOKEN), log)
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


# --- the agent side -----------------------------------------------------------------------

@dataclass
class AgentSide:
    channel: Channel
    session_map: SessionMap
    cat_pid: int
    # Every down frame the channel handed the terminal service, in arrival order.
    frames: list[dict]
    # (what, monotonic time) for each `send_keys` return and each ack queued.
    timeline: list[tuple[str, float]]


def _command_of(pid: int) -> str:
    result = subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True,
                            text=True, check=False)
    return result.stdout.strip()


@pytest.fixture
def agent_side(panel, real_tmux, tmp_path, monkeypatch) -> AgentSide:
    monkeypatch.delenv("WM_SPOOL", raising=False)
    work = tmp_path / "work"
    work.mkdir()
    cat_pid = tmux.new_session(PLATFORM, work, ["cat"], {}, generation=0)
    wait_for(lambda: Path(_command_of(cat_pid)).name == "cat", timeout=5)
    session_map = SessionMap()
    session_map.put(Entry(session_id=PLATFORM, generation=0, pane_pid=cat_pid,
                          origin="platform", started_at=datetime.now(UTC), prompted=True,
                          saw_hook=True, claude_session_id=None, transcript_path=None))

    timeline: list[tuple[str, float]] = []
    real_send_keys = tmux.send_keys

    def send_keys(session, text):
        ok = real_send_keys(session, text)
        timeline.append((f"send_keys {text!r}", time.monotonic()))
        return ok

    monkeypatch.setattr(tmux, "send_keys", send_keys)

    channel = Channel(panel.agent_url, MACHINE_TOKEN)
    real_send_control = channel.send_control

    def send_control(frame):
        timeline.append((f"ack {frame.get('ok')}", time.monotonic()))
        real_send_control(frame)

    channel.send_control = send_control
    terminal = TerminalService(channel, session_map)
    frames: list[dict] = []

    def on_frame(frame: dict) -> None:
        frames.append(frame)
        terminal.on_frame(frame)

    for kind in assemble.TERMINAL_FRAMES:
        channel.handle(kind, on_frame)
    assert channel.start()
    wait_for(channel.is_open, timeout=10)
    try:
        yield AgentSide(channel, session_map, cat_pid, frames, timeline)
    finally:
        channel.stop(timeout=10)
        alive = [t.name for t in threading.enumerate() if t.name == "wm-agent-channel"]
        assert not alive, f"agent threads still alive: {alive}"


# --- helpers ------------------------------------------------------------------------------

def post_input(panel: Panel, session_id: int, body: dict) -> tuple[int, dict]:
    return panel.internal.call("POST", f"/internal/sessions/{session_id}/input", body)


def screen(session_id: int) -> list[str]:
    """The pane's visible lines, trailing blanks dropped."""
    result = subprocess.run(tmux.tmux_argv("capture-pane", "-p", "-t", tmux.target(session_id)),
                            capture_output=True, text=True, check=True)
    lines = [line.rstrip() for line in result.stdout.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def entered(session_id: int, text: str) -> list[str]:
    """The screen once `text` shows on two lines of its own: the tty's echo, then `cat`'s
    copy, which `cat` prints only after Enter reached it."""
    return wait_for(lambda: (lines := screen(session_id)).count(text) == 2 and lines,
                    timeout=2)


def keys_frames(agent: AgentSide, session: str) -> list[dict]:
    return [f for f in agent.frames if f.get("t") == "keys" and f.get("session") == session]


# --- tests --------------------------------------------------------------------------------

def test_route_text_reaches_the_pane_and_is_sent_only_after_the_ack(panel, agent_side):
    status, body = post_input(panel, PLATFORM, {"text": "hello; world"})
    answered = time.monotonic()

    assert (status, body) == (200, {"sent": True})
    entered(PLATFORM, "hello; world")
    (frame,) = keys_frames(agent_side, "7")
    assert {k: v for k, v in frame.items() if k != "ack"} == {
        "t": "keys", "session": "7", "text": "hello; world", "enter": True, "guard": "prompt"}
    assert isinstance(frame["ack"], str)
    # The text, then Enter, then the ack, and the route answered only after it.
    steps = [what for what, _ in agent_side.timeline]
    assert steps == ["send_keys 'hello; world'", "send_keys '\\r'", "ack True"]
    assert agent_side.timeline[-1][1] < answered


def test_a_dialog_marker_refuses_route_text(panel, agent_side):
    spool.set_marker(agent_side.cat_pid, "permission", "k")
    before = screen(PLATFORM)

    assert post_input(panel, PLATFORM, {"text": "yes please"}) == (409, {"reason": "dialog_open"})
    time.sleep(0.3)
    assert screen(PLATFORM) == before
    assert not [what for what, _ in agent_side.timeline if what.startswith("send_keys")]

    assert post_input(panel, PLATFORM, {"keys": "1"}) == (200, {"sent": True})
    wait_for(lambda: screen(PLATFORM)[-1:] == ["1"], timeout=2)


def test_a_deny_answer_then_route_text_is_sent(panel, agent_side):
    # a Bash dialog as the hook leaves it: its marker and its permission_prompt's
    spool.set_marker(agent_side.cat_pid, "permission", "k")
    spool.set_marker(agent_side.cat_pid, "notify", "notify")
    assert post_input(panel, PLATFORM, {"keys": "4. No", "enter": True}) == (200, {"sent": True})
    entered(PLATFORM, "4. No")
    assert post_input(panel, PLATFORM, {"text": "early"}) == (409, {"reason": "dialog_open"})

    # No fires no hook (spike row 6): the agent closes the markers once the keys are typed
    assert post_input(panel, PLATFORM, {"keys": "4", "expect": "No"}) == (200, {"sent": True})
    assert list(spool.default_dir().glob(f"{agent_side.cat_pid}.waiting.*")) == []
    assert post_input(panel, PLATFORM, {"text": "use rg instead"}) == (200, {"sent": True})
    # `cat` holds the `4` on its line until the route's Enter
    entered(PLATFORM, "4use rg instead")


def test_other_free_text_is_typed_while_the_question_marker_is_open(panel, agent_side):
    spool.set_marker(agent_side.cat_pid, "question", "k")
    before = screen(PLATFORM)

    assert post_input(panel, PLATFORM, {"text": "blue"}) == (409, {"reason": "dialog_open"})
    time.sleep(0.3)
    assert screen(PLATFORM) == before

    assert post_input(panel, PLATFORM, {"keys": "blue", "enter": True}) == (200, {"sent": True})
    entered(PLATFORM, "blue")
    frame = keys_frames(agent_side, "7")[-1]
    assert {k: v for k, v in frame.items() if k != "ack"} == {
        "t": "keys", "session": "7", "text": "blue", "enter": True}


def test_an_external_or_unmapped_session_is_not_typable(panel, agent_side):
    assert post_input(panel, EXTERNAL, {"text": "hi"}) == (404, {"reason": "not_typable"})
    assert post_input(panel, UNMAPPED, {"text": "hi"}) == (404, {"reason": "not_typable"})

    # Session 9's frame came back as a `not_mapped` ack; one socket keeps order, so a
    # frame for session 8 would have arrived before it.
    (frame,) = keys_frames(agent_side, "9")
    assert frame["text"] == "hi"
    assert keys_frames(agent_side, "8") == []
    assert [what for what, _ in agent_side.timeline] == ["ack False"]


def test_no_agent_is_offline_and_a_reconnect_recovers(panel, agent_side):
    agent_side.channel.stop(timeout=10)
    assert not agent_side.channel.is_running()

    started = time.monotonic()
    assert post_input(panel, PLATFORM, {"text": "lost"}) == (503, {"reason": "offline"})
    assert time.monotonic() - started < PANEL_ACK_TIMEOUT_SECONDS
    assert "lost" not in screen(PLATFORM)

    assert agent_side.channel.start()
    wait_for(agent_side.channel.is_open, timeout=10)
    assert post_input(panel, PLATFORM, {"text": "back"}) == (200, {"sent": True})
    entered(PLATFORM, "back")
