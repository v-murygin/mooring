"""The bridge in a real tmux pane on this run's socket, with a fake child the test writes: the
replay, the one client, the gap, the exit and its linger, the close, the socket and the child's
environment. Timers and limits are patched in the pane's process by a small wrapper script."""
import json
import os
import selectors
import signal
import socket
import stat
import subprocess
import sys
import threading
import time

import pytest

from tests.realtmux import wait_for
from wm_agent import argv as argv_mod
from wm_agent import bridge, tmux
from wm_agent.bridge import SESSION_SCOPED

# The fake child. Its one argument is a JSON object: `env_out` (a file it writes its environment
# to), `ignore_term`, `wait` (read one stdin line first), `print` (lines it prints then), `exit`
# (a status it exits with at once), `hang` (after stdin's EOF, sleep instead of exiting),
# `behind` (as `cswap run` does: start a grandchild that writes its pid to that file and sleeps,
# and wait for it). Otherwise it echoes each stdin line as `echo:<line>` and exits 0 at EOF.
CHILD = '''
import json, os, signal, subprocess, sys, time
opts = json.loads(sys.argv[1])
if opts.get("behind"):
    inner = subprocess.Popen([sys.executable, "-c",
        "import os, sys, time; open(sys.argv[1] + '.tmp', 'w').write(str(os.getpid())); "
        "os.replace(sys.argv[1] + '.tmp', sys.argv[1]); time.sleep(600)", opts["behind"]])
    sys.exit(inner.wait())
if opts.get("ignore_term"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if opts.get("env_out"):
    with open(opts["env_out"] + ".tmp", "w") as out:
        json.dump(dict(os.environ), out)
    os.replace(opts["env_out"] + ".tmp", opts["env_out"])
if opts.get("wait"):
    sys.stdin.readline()
for line in opts.get("print", []):
    sys.stdout.write(line + "\\n")
sys.stdout.flush()
if opts.get("exit") is not None:
    sys.exit(opts["exit"])
for line in sys.stdin:
    sys.stdout.write("echo:" + line)
    sys.stdout.flush()
while opts.get("hang"):
    time.sleep(1)
'''

WRAPPER = '''
import json, sys
from wm_agent import bridge
for name, value in json.loads(sys.argv[1]).items():
    setattr(bridge, name, value)
sys.exit(bridge.main(sys.argv[2:]))
'''


@pytest.fixture
def start(real_tmux, short_state, tmp_path):
    """Start the bridge for session `sid` in `cs-<sid>`; the spec's path."""
    child = tmp_path / "child.py"
    child.write_text(CHILD)
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(WRAPPER)

    def run(sid=1, overrides=None, env=None, unset=(), **opts):
        spec = short_state / f"spec-{sid}.json"
        fd = os.open(spec, os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump({"argv": [sys.executable, str(child), json.dumps(opts)],
                       "cwd": str(tmp_path), "env": env or {}, "session_id": sid,
                       "unset": list(unset)}, handle)
        target = tmux.target(sid)
        subprocess.run(tmux.tmux_argv(
            "new-session", "-d", "-s", tmux.session_name(sid), "--",
            sys.executable, "-I", str(wrapper), json.dumps(overrides or {}), str(spec),
            ";", "set-option", "-w", "-t", target, "remain-on-exit", "on"), check=True)
        wait_for(lambda: bridge.socket_path(sid).exists())
        return spec

    return run


@pytest.fixture(autouse=True)
def client_timeout(monkeypatch):
    """A message that never comes fails the test instead of hanging it."""
    connect = bridge.BridgeClient.connect.__func__

    def timed(cls, session_id):
        client = connect(cls, session_id)
        client.sock.settimeout(5)
        return client

    monkeypatch.setattr(bridge.BridgeClient, "connect", classmethod(timed))


def pane(sid):
    return next((p for p in tmux.list_panes() or [] if p.session_id == sid), None)


def take(lines, n):
    return [next(lines) for _ in range(n)]


def test_replay_after_disconnect(start):
    start(print=["one", "two", "three"])
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    assert "hello" in next(lines)
    got = take(lines, 3)
    assert got == [{"seq": 1, "line": "one"}, {"seq": 2, "line": "two"},
                   {"seq": 3, "line": "three"}]
    client.ack(1)
    client.close()

    again = bridge.BridgeClient.connect(1)
    lines = again.lines()
    hello = next(lines)["hello"]
    assert hello["next_seq"] == 4 and isinstance(hello["child_pid"], int)
    assert isinstance(hello["child_start"], float)
    assert take(lines, 2) == [{"seq": 2, "line": "two"}, {"seq": 3, "line": "three"}]
    again.close()


def test_second_client_is_dropped(start):
    start()
    first = bridge.BridgeClient.connect(1)
    lines = first.lines()
    assert "hello" in next(lines)
    second = bridge.BridgeClient.connect(1)
    assert list(second.lines()) == []
    first.write("hi")
    assert next(lines) == {"seq": 1, "line": "echo:hi"}
    first.close()


def test_overflow_sends_gap(start):
    start(overrides={"REPLAY_MAX_BYTES": 300}, wait=True,
          print=[f"line-{n:02}-xxxxxxxxxx" for n in range(1, 11)])
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    next(lines)
    client.write("go")
    assert [m["seq"] for m in take(lines, 10)] == list(range(1, 11))
    client.close()

    again = bridge.BridgeClient.connect(1)
    lines = again.lines()
    assert next(lines)["hello"]["next_seq"] == 11
    assert next(lines) == {"gap": {"lost_through": 7}}
    assert take(lines, 3) == [{"seq": n, "line": f"line-{n:02}-xxxxxxxxxx"} for n in (8, 9, 10)]
    again.close()


def test_a_line_over_the_limit_is_a_gap(start):
    start(overrides={"LINE_MAX_BYTES": 16}, wait=True, print=["short", "x" * 40, "after"])
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    next(lines)
    client.write("go")
    assert take(lines, 3) == [{"seq": 1, "line": "short"}, {"gap": {"lost_through": 2}},
                              {"seq": 3, "line": "after"}]
    client.close()


def test_child_exit_status_and_linger(start):
    start(print=["a"], exit=3)
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    next(lines)
    assert next(lines) == {"seq": 1, "line": "a"}
    assert next(lines) == {"exit": {"status": 3, "signal": None}}
    assert not pane(1).dead
    client.ack(1)
    assert wait_for(lambda: (p := pane(1)) and p.dead and p).dead_status == 3
    assert list(lines) == []
    assert not bridge.socket_path(1).exists()

    start(sid=2, overrides={"EXIT_LINGER_SECONDS": 1}, print=["a"], exit=3)
    began = time.monotonic()
    assert wait_for(lambda: (p := pane(2)) and p.dead and p, timeout=5).dead_status == 3
    assert time.monotonic() - began > 0.5


def test_close_escalates(start):
    start(overrides={"TERM_AFTER_SECONDS": 0.2, "KILL_AFTER_SECONDS": 0.4},
          print=["ready"], ignore_term=True, hang=True)
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    next(lines)
    assert next(lines) == {"seq": 1, "line": "ready"}
    client.ack(1)
    client.close_child()
    assert next(lines) == {"exit": {"status": 128 + signal.SIGKILL, "signal": signal.SIGKILL}}
    assert wait_for(lambda: (p := pane(1)) and p.dead and p).dead_status == 128 + signal.SIGKILL


def test_stop_reaches_child_behind_cswap(start, tmp_path):
    """The child runs `claude` as its own child, as `cswap run` does; a close ends both, since
    the bridge signals the child's process group."""
    behind = tmp_path / "behind.pid"
    start(overrides={"TERM_AFTER_SECONDS": 0.2, "KILL_AFTER_SECONDS": 5}, behind=str(behind))
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    child = next(lines)["hello"]["child_pid"]
    grandchild = int(wait_for(lambda: behind.exists() and behind.read_text()))
    assert os.getpgid(grandchild) == os.getpgid(child) == child
    client.close_child()
    assert next(lines) == {"exit": {"status": 128 + signal.SIGTERM, "signal": signal.SIGTERM}}
    wait_for(lambda: not _alive(grandchild))


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_signals_to_the_bridge_reach_the_child(start):
    start(print=["ready"])
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    pid = next(lines)["hello"]["child_pid"]
    next(lines)
    client.ack(1)
    os.kill(pane(1).pane_pid, signal.SIGTERM)
    assert next(lines) == {"exit": {"status": 128 + signal.SIGTERM, "signal": signal.SIGTERM}}
    assert wait_for(lambda: (p := pane(1)) and p.dead and p).dead_status == 128 + signal.SIGTERM
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_socket_modes(start):
    spec = start()
    path = bridge.socket_path(1)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_ISSOCK(path.stat().st_mode)
    assert not spec.exists()


def test_the_path_check_creates_nothing(short_state, monkeypatch):
    state = short_state / "fresh"
    monkeypatch.setenv("WM_STATE_DIR", str(state))
    bridge.check_socket_path(1)
    assert not state.exists()


def test_socket_path_limit(short_state, monkeypatch):
    tail = len("/b/1.sock")
    state = short_state / ("x" * (105 - tail - len(str(short_state)) - 1))
    monkeypatch.setenv("WM_STATE_DIR", str(state))
    assert len(str(bridge.socket_path(1))) == 105
    with pytest.raises(argv_mod.Refused) as refused:
        bridge.check_socket_path(1)
    assert refused.value.reason == "socket_path_too_long"

    monkeypatch.setenv("WM_STATE_DIR", str(state)[:-2])
    assert len(str(bridge.socket_path(1))) == 103
    bridge.check_socket_path(1)


def test_a_write_with_a_newline_never_reaches_the_child(start):
    start()
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    next(lines)
    client.write("bad\nline")
    client.write("bad\rline")
    client.write("ok")
    assert next(lines) == {"seq": 1, "line": "echo:ok"}
    client.close()


def test_a_client_that_ends_mid_line_leaves_no_message():
    near, far = socket.socketpair()
    far.sendall(b'{"seq": 1, "line": "a"}\n{"seq": 2, "li')
    far.close()
    assert list(bridge.BridgeClient(near).lines()) == [{"seq": 1, "line": "a"}]


def test_child_env(start, monkeypatch, tmp_path):
    for name in SESSION_SCOPED:
        monkeypatch.setenv(name, "outer")
    out = tmp_path / "env.json"
    start(env={"WM_SESSION_ID": "1"}, env_out=str(out))
    env = wait_for(lambda: out.exists() and json.loads(out.read_text()))
    assert env["WM_BRIDGED"] == "1" and env["WM_SESSION_ID"] == "1"
    assert not set(SESSION_SCOPED) & set(env)


def test_the_specs_unset_names_never_reach_the_child(start, monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-outer")
    monkeypatch.setenv("KEEP_ME", "1")
    out = tmp_path / "env.json"
    start(env={"ANTHROPIC_API_KEY": "sk-spec"}, unset=["ANTHROPIC_API_KEY"], env_out=str(out))
    env = wait_for(lambda: out.exists() and json.loads(out.read_text()))
    assert "ANTHROPIC_API_KEY" not in env and env["KEEP_ME"] == "1"


# The callbacks driven directly, in an order the test chooses, on a bridge in this process.

@pytest.fixture
def local(short_state, monkeypatch):
    """A `_Bridge` in this process over a child that waits on stdin, and a connect helper."""
    monkeypatch.setattr(bridge, "SEND_TIMEOUT_SECONDS", 0.5)
    path = bridge.socket_path(1)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(4)
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             start_new_session=True)
    made = bridge._Bridge(child, listener)

    def connect():
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(str(path))
        sock.settimeout(2)
        return sock

    yield made, connect
    child.kill()
    child.wait()
    made._drop_client()
    listener.close()


def key_of(made, fileobj):
    fd = fileobj if isinstance(fileobj, int) else fileobj.fileno()
    return made.sel.get_map()[fd]


def first_message(sock):
    return json.loads(sock.makefile("rb").readline())


def trigger(made, callback):
    """A registered pipe whose key runs `callback`: the batch's first ready key."""
    read_end, write_end = os.pipe()
    made.sel.register(read_end, selectors.EVENT_READ, callback)
    return key_of(made, read_end), (read_end, write_end)


def test_a_client_dropped_earlier_in_a_batch_is_not_read(local):
    made, connect = local
    peer = connect()
    made._accept()
    old_key = key_of(made, made.client)
    first, fds = trigger(made, made._drop_client)
    made._dispatch([(first, selectors.EVENT_READ), (old_key, selectors.EVENT_READ)])
    assert made.client is None
    for fd in fds:
        os.close(fd)
    peer.close()


def test_a_new_client_is_not_read_by_the_dropped_ones_key(local):
    made, connect = local
    old = connect()
    made._accept()
    old_key = key_of(made, made.client)
    new = connect()

    def replace():
        made._drop_client()
        made._accept()

    first, fds = trigger(made, replace)
    began = time.monotonic()
    made._dispatch([(first, selectors.EVENT_READ), (old_key, selectors.EVENT_READ)])
    assert time.monotonic() - began < 0.25
    assert made.client is not None and "hello" in first_message(new)
    for fd in fds:
        os.close(fd)
    old.close()
    new.close()


def test_a_reconnect_right_after_an_ack_is_not_a_second_client(local):
    made, connect = local
    made._line("one", 3)
    old = connect()
    made._accept()
    old.sendall(b'{"ack": 1}\n')
    old.close()
    new = connect()
    made._accept()
    assert made.acked == 1
    assert first_message(new)["hello"]["next_seq"] == 2
    new.close()


def test_a_malformed_spec_is_removed(short_state):
    spec = short_state / "spec.json"
    spec.write_text('{"env": {"SECRET": "x"}')
    assert bridge.main([str(spec)]) == 127
    assert not spec.exists()


def test_a_signal_at_startup_reaches_the_child(short_state, monkeypatch, tmp_path):
    def unexpected(*_):
        raise AssertionError("SIGTERM reached the test process")

    names = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    saved = {sig: signal.getsignal(sig) for sig in names}
    signal.signal(signal.SIGTERM, unexpected)
    real_popen = subprocess.Popen

    def popen(*args, **kwargs):
        os.kill(os.getpid(), signal.SIGTERM)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(bridge.subprocess, "Popen", popen)
    spec = short_state / "spec.json"
    spec.write_text(json.dumps({"argv": [sys.executable, "-c", "import time; time.sleep(30)"],
                                "cwd": str(tmp_path), "env": {}, "session_id": 1,
                                "unset": []}))
    try:
        assert bridge.main([str(spec)]) == 128 + signal.SIGTERM
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def test_a_failed_start_restores_the_signal_handlers(short_state):
    names = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    saved = {sig: signal.getsignal(sig) for sig in names}

    def mine(*_):
        pass

    for sig in names:
        signal.signal(sig, mine)
    try:
        spec = short_state / "spec.json"
        spec.write_text("not json")
        assert bridge.main([str(spec)]) == 127
        assert all(signal.getsignal(sig) is mine for sig in names)
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def test_a_send_never_blocks_and_a_stalled_client_is_dropped_cleanly(local):
    made, connect = local
    peer = connect()
    made._accept()
    big = "x" * 1_000_000
    began = time.monotonic()
    for _ in range(3):
        made._line(big, len(big))
    assert time.monotonic() - began < 0.25
    assert made.client is not None and made.client_out
    time.sleep(0.6)
    made._drop_stalled()
    assert made.client is None and not made.client_out

    new = connect()
    made._accept()
    assert "hello" in first_message(new)
    peer.close()
    new.close()


def pull(made, peer, done, limit=None):
    """Drive the bridge's loop and read `peer` (non-blocking) until `done(messages)`; the
    messages. `limit` is the most the out-buffer may ever hold."""
    peer.settimeout(0)
    received = bytearray()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        made._dispatch(made.sel.select(0.02))
        made._drop_stalled()
        if limit is not None:
            assert len(made.client_out) <= limit
        try:
            received += peer.recv(1 << 20)
        except BlockingIOError:
            pass
        messages = [json.loads(raw) for raw in bytes(received).split(b"\n")[:-1]]
        if done(messages):
            return messages
    raise AssertionError("the messages did not all arrive")


def test_the_unsent_output_is_capped_and_replays_on_reconnect(local, monkeypatch):
    # Without the pump's high-water mark, so that the cap is what stops the buffer.
    monkeypatch.setattr(bridge, "HIGH_WATER_BYTES", 10**9)
    made, connect = local
    peer = connect()
    made._accept()
    big = "z" * 100_000
    made._line(big, len(big))
    assert made.client is not None and made.client_out
    monkeypatch.setattr(bridge, "OUT_MAX_BYTES", len(made.client_out) + 10)
    made._line(big, len(big))
    made._pump()
    assert made.client is None and not made.client_out
    peer.close()

    monkeypatch.setattr(bridge, "OUT_MAX_BYTES", 10_000_000)
    monkeypatch.setattr(bridge, "HIGH_WATER_BYTES", 64 * 1024)
    new = connect()
    made._accept()
    assert made.client is not None
    messages = pull(made, new, lambda got: sum("seq" in m for m in got) >= 2)
    assert "hello" in messages[0]
    assert messages[1:] == [{"seq": 1, "line": big}, {"seq": 2, "line": big}]
    new.close()


def test_a_replay_of_a_large_window_goes_through_the_cursor_in_order(local):
    made, connect = local
    lines = [f"{n:03}-" + "w" * 50_000 for n in range(1, 101)]
    for line in lines:
        made._line(line, len(line))
    peer = connect()
    made._accept()
    assert len(made.client_out) <= bridge.HIGH_WATER_BYTES + 51_000
    messages = pull(made, peer, lambda got: sum("seq" in m for m in got) >= 100,
                    limit=bridge.HIGH_WATER_BYTES + 51_000)
    assert [m["seq"] for m in messages[1:]] == list(range(1, 101))
    assert [m["line"] for m in messages[1:]] == lines
    peer.close()


def test_a_line_counts_its_overhead_against_the_window(local, monkeypatch):
    monkeypatch.setattr(bridge, "REPLAY_MAX_BYTES", 1000)
    made, _ = local
    for _ in range(20):
        made._line("a", 1)
    assert len(made.unacked) == 1000 // (1 + bridge.LINE_OVERHEAD)
    assert made.lost_through == 20 - len(made.unacked)


def test_a_line_longer_than_the_window_less_its_overhead_is_a_gap(start):
    start(overrides={"REPLAY_MAX_BYTES": 200}, wait=True, print=["x" * 100, "y" * 150, "z"])
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    next(lines)
    client.write("go")
    assert take(lines, 3) == [{"seq": 1, "line": "x" * 100}, {"gap": {"lost_through": 2}},
                              {"seq": 3, "line": "z"}]
    client.close()


def test_the_last_flush_is_skipped_after_a_hangup(local, monkeypatch):
    monkeypatch.setattr(bridge, "SEND_TIMEOUT_SECONDS", 5)
    made, connect = local
    peer = connect()
    made._accept()
    big = "x" * 1_000_000
    made._line(big, len(big))
    assert made.client is not None and made.client_out
    made.status, made.exited_at = 0, time.monotonic()
    made.stop = made.hangup = True
    began = time.monotonic()
    assert made.run() == 0
    assert time.monotonic() - began < 1
    peer.close()


def test_a_slow_reader_gets_every_line_whole(local):
    made, connect = local
    peer = connect()
    peer.settimeout(0)
    made._accept()
    big = "y" * 300_000
    for _ in range(3):
        made._line(big, len(big))
    received = bytearray()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and received.count(b"\n") < 4:
        made._dispatch(made.sel.select(0.05))
        made._drop_stalled()
        try:
            received += peer.recv(65536)
        except BlockingIOError:
            pass
    messages = [json.loads(raw) for raw in bytes(received).split(b"\n")[:-1]]
    assert "hello" in messages[0]
    assert [m["seq"] for m in messages[1:]] == [1, 2, 3]
    assert all(m["line"] == big for m in messages[1:])
    assert made.client is not None and not made.client_out
    peer.close()


def test_pending_stdin_is_capped(local, monkeypatch):
    monkeypatch.setattr(bridge, "CLIENT_MAX_BYTES", 1000)
    made, connect = local
    peer = connect()
    made._accept()
    made._handle({"write": "x" * 600})
    assert made.client is not None
    made._handle({"write": "x" * 600})
    assert made.client is None
    assert len(made.in_buf) <= 1000
    peer.close()


def test_a_client_line_without_an_end_is_capped(local, monkeypatch):
    monkeypatch.setattr(bridge, "CLIENT_MAX_BYTES", 1000)
    made, connect = local
    peer = connect()
    made._accept()
    peer.sendall(b"x" * 3000)
    for _ in range(5):
        made._dispatch(made.sel.select(0.1))
    assert made.client is None
    assert len(made.client_buf) <= 1000
    peer.close()


def test_the_accept_drain_is_bounded(local, monkeypatch):
    monkeypatch.setattr(bridge, "DRAIN_MAX_READS", 1)
    made, connect = local
    old = connect()
    made._accept()

    def flood():
        old.sendall(b'{"ack": 0}\n' * 30000)
        old.close()

    sender = threading.Thread(target=flood)
    sender.start()
    time.sleep(0.2)
    new = connect()
    made._accept()
    assert made.client is not None and made.acked == 0
    new.settimeout(0.2)
    assert new.recv(1) == b""
    for _ in range(50):
        if made.client is None:
            break
        made._dispatch(made.sel.select(0.1))
    assert made.client is None
    sender.join()
    new.close()


def test_the_last_flush_survives_a_signal_after_the_exit(local):
    made, connect = local
    peer = connect()
    made._accept()
    big = "x" * 1_000_000
    made._line(big, len(big))
    assert made.client is not None and made.client_out
    made.status, made.exited_at = 0, time.monotonic()
    made.on_signal(signal.SIGTERM, None)
    assert made.stop and not made.hangup
    made._enqueue(made._exit_message())
    received = bytearray()

    def read():
        while chunk := peer.recv(1 << 20):
            received.extend(chunk)

    reader = threading.Thread(target=read)
    reader.start()
    assert made.run() == 0
    reader.join(5)
    last = json.loads(bytes(received).rstrip(b"\n").split(b"\n")[-1])
    assert last == {"exit": {"status": 0, "signal": None}}
    peer.close()


def _response(request_id):
    return json.dumps({"type": "control_response", "response": {
        "subtype": "success", "request_id": request_id, "response": {"behavior": "allow"}}})


def test_the_hello_names_the_requests_a_client_answered_while_they_are_in_the_window(local):
    made, connect = local
    made._line(json.dumps({"type": "control_request", "request_id": "r1"}), 40)
    old = connect()
    made._accept()
    old.sendall((json.dumps({"write": _response("r1")}) + "\n").encode()
                + (json.dumps({"write": json.dumps({"type": "user"})}) + "\n").encode())
    old.close()
    new = connect()
    made._accept()
    assert first_message(new)["hello"]["answered"] == ["r1"]
    new.sendall(b'{"ack": 1}\n')
    new.close()
    again = connect()
    made._accept()
    # the request's line left the window: its answer no longer needs naming
    assert made.acked == 1
    assert first_message(again)["hello"]["answered"] == []
    again.close()


def test_the_hello_names_the_json_rpc_answers_a_client_wrote_by_their_id_as_json(local):
    made, connect = local
    made._line(json.dumps({"id": 5, "method": "item/tool/requestUserInput"}), 40)
    old = connect()
    made._accept()
    for line in ({"id": 5, "result": {"answers": {}}},
                 {"jsonrpc": "2.0", "id": "a", "error": {"code": -32601, "message": "no"}},
                 # a request of the client's own and a notification are no answers
                 {"jsonrpc": "2.0", "id": 9, "method": "session/prompt", "params": {}},
                 {"jsonrpc": "2.0", "method": "session/cancel", "params": {}},
                 {"id": True, "result": {}}, {"id": None, "result": {}}):
        old.sendall((json.dumps({"write": json.dumps(line)}) + "\n").encode())
    old.close()
    new = connect()
    made._accept()
    assert first_message(new)["hello"]["answered"] == ["5", '"a"']
    new.close()


def test_the_answered_requests_are_capped(local, monkeypatch):
    monkeypatch.setattr(bridge, "ANSWERED_MAX", 3)
    made, _ = local
    made._line("line", 4)
    for n in range(5):
        made._handle({"write": _response(f"r{n}")})
    assert list(made.answered) == ["r2", "r3", "r4"]


def test_a_child_that_exits_having_written_nothing_ends_the_bridge_at_once(start):
    start(wait=True, exit=3)
    client = bridge.BridgeClient.connect(1)
    lines = client.lines()
    assert "hello" in next(lines)
    client.write("go")
    assert next(lines) == {"exit": {"status": 3, "signal": None}}
    began = time.monotonic()
    # no line waits for an acknowledgement: no linger, whether the client stays or not
    assert wait_for(lambda: (p := pane(1)) and p.dead and p, timeout=5).dead_status == 3
    assert time.monotonic() - began < bridge.EXIT_LINGER_SECONDS / 10
    client.close()


def test_a_write_that_is_json_but_no_object_reaches_the_child_and_the_bridge_stays(local):
    made, _ = local
    made._line("line", 4)
    for line in ('"control_response"', '["control_response"]', "7"):
        made._handle({"write": line})
    assert made.in_buf == b'"control_response"\n["control_response"]\n7\n'
    assert made.answered == {}
