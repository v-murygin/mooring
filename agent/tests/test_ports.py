import re
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests.ports import CORE_STARTED, free_port, logged_port, uvicorn_says, wait_serving


def test_free_port_never_hands_out_a_port_that_is_in_use():
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        taken = held.getsockname()[1]
        ports = {free_port() for _ in range(20)}
    assert taken not in ports
    assert all(p > 1023 for p in ports)


class _Ok(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def other_server():
    """Another run's server: it answers 200 on its port."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Ok)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _process(code: str = "import time; time.sleep(30)"):
    return subprocess.Popen([sys.executable, "-c", code])


@pytest.fixture
def alive():
    proc = _process()
    yield proc
    proc.kill()
    proc.wait()


def test_a_200_from_another_server_is_not_this_process(alive, other_server, tmp_path):
    # this process failed to bind the port and logged no line naming it
    log = tmp_path / "panel.log"
    log.write_text("ERROR: [Errno 48] address already in use\n")
    with pytest.raises(RuntimeError, match="did not come up"):
        wait_serving(alive, log, f"http://127.0.0.1:{other_server}/healthz", "the panel",
                     says=(uvicorn_says(other_server),), seconds=0.5)


def test_serving_once_its_own_log_names_the_port(alive, other_server, tmp_path):
    log = tmp_path / "panel.log"
    log.write_text(f"INFO:     Uvicorn running on http://0.0.0.0:{other_server}"
                   " (Press CTRL+C to quit)\n")
    wait_serving(alive, log, f"http://127.0.0.1:{other_server}/healthz", "the panel",
                 says=(uvicorn_says(other_server),), seconds=5)


def test_uvicorn_line_names_the_whole_port():
    assert re.search(uvicorn_says(808), "Uvicorn running on http://0.0.0.0:8080 (Press") is None


def test_a_process_that_exited_is_refused_although_the_port_answers(other_server, tmp_path):
    proc = _process("pass")
    proc.wait()
    log = tmp_path / "core.log"
    log.write_text("")
    with pytest.raises(RuntimeError, match="exited during boot"):
        wait_serving(proc, log, f"http://127.0.0.1:{other_server}/api/health", "core",
                     seconds=5)


def test_logged_port_reads_cores_startup_line(alive, tmp_path):
    log = tmp_path / "core.log"
    log.write_text("2026-11-24 10:00:00,000 INFO schema applied\n"
                   "2026-11-24 10:00:00,100 INFO wm-core starting: api on 127.0.0.1:54321"
                   " + scheduler\n")
    assert logged_port(alive, log, CORE_STARTED, "core", seconds=1) == 54321


def test_logged_port_fails_when_the_process_exits_first(tmp_path):
    proc = _process("pass")
    proc.wait()
    with pytest.raises(RuntimeError, match="exited during boot"):
        logged_port(proc, tmp_path / "core.log", CORE_STARTED, "core", seconds=5)
