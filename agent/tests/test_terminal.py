"""The terminal service: the session-map gate, the dialog guards, the acks and the pane
stream. A fake channel and a fake tmux module record into one ordered `log`, so every
test reads the order of keystrokes and acks directly."""
import subprocess
import threading
import time
from datetime import UTC, datetime

import pytest

from tests import fakes
from wm_agent import channel, pane, spool, terminal, tmux
from wm_agent.session_map import Entry, SessionMap


class FakeChannel:
    def __init__(self, log):
        self.log = log
        self.open = True

    def send_frame(self, session, data):
        self.log.append(("out", session, data))

    def send_replay(self, session, viewer, data):
        self.log.append(("replay", session, viewer, data))

    def send_control(self, frame):
        self.log.append(("control", frame))

    def is_open(self):
        return self.open


class FakeTmux:
    """`send_keys` and `resize_window` recorded; names and argv from the real module."""
    session_name = staticmethod(tmux.session_name)
    tmux_argv = staticmethod(tmux.tmux_argv)

    def __init__(self, log):
        self.log = log
        self.result = True

    def send_keys(self, name, text):
        self.log.append(("send", name, text))
        return self.result

    def resize_window(self, name, cols, rows):
        self.log.append(("resize", name, cols, rows))
        return True


def _entry(session_id, origin):
    return Entry(session_id=session_id, generation=0, pane_pid=7000 + session_id,
                 origin=origin, started_at=datetime.now(UTC), prompted=True, saw_hook=True,
                 claude_session_id=None, transcript_path=None)


@pytest.fixture
def log():
    return []


@pytest.fixture
def smap():
    session_map = SessionMap()
    for session_id, origin in ((7, "platform"), (8, "local"), (9, "external")):
        session_map.put(_entry(session_id, origin))
    return session_map


@pytest.fixture
def fake_channel(log):
    return FakeChannel(log)


@pytest.fixture
def fake_tmux(log):
    return FakeTmux(log)


@pytest.fixture
def svc(fake_channel, smap, fake_tmux):
    return terminal.TerminalService(fake_channel, smap, tmux_mod=fake_tmux)


@pytest.fixture
def fake_capture(agent_env, monkeypatch, tmp_path):
    """What the PATH `tmux` prints, which is what `capture-pane` reads."""
    def set_screen(text):
        screen = tmp_path / "screen.txt"
        screen.write_text(text)
        monkeypatch.setenv("WM_FAKE_TMUX_STDOUT", str(screen))
    return set_screen


def _tmux_calls(agent_env):
    return fakes.calls(agent_env.fake_log, "tmux")


def _sends(log):
    return [e for e in log if e[0] == "send"]


# --- the gate --------------------------------------------------------------------------

def test_keys_for_a_session_outside_the_map_are_dropped(svc, log):
    svc.on_frame({"t": "keys", "session": "42", "text": "x"})
    svc.on_frame({"t": "keys", "session": "9", "text": "x", "ack": "a1"})   # external
    assert _sends(log) == []
    assert log[-1] == ("control", {"t": "ack", "ack": "a1", "ok": False, "reason": "not_mapped"})


@pytest.mark.parametrize("session", [7, "cs-7", "-7", " 7", "7.0", "", None, "٧"])
def test_a_session_that_is_not_a_decimal_string_is_not_mapped(svc, log, session):
    svc.on_frame({"t": "keys", "session": session, "text": "x", "ack": "b"})
    assert log == [("control", {"t": "ack", "ack": "b", "ok": False, "reason": "not_mapped"})]


def test_a_local_session_is_typable(svc, log):
    svc.on_frame({"t": "keys", "session": "8", "text": "y", "ack": "l1"})
    assert log == [("send", "cs-8", "y"), ("control", {"t": "ack", "ack": "l1", "ok": True})]


def test_a_pane_that_survived_an_agent_restart_is_typable_and_streams(fake_channel, log):
    # after a restart the map is rebuilt from tmux and every surviving pane is "unknown":
    # a cs-<id> pane on the private socket exists only because the agent opened it
    session_map = SessionMap()
    session_map.rebuild([tmux.PaneInfo(session_id=7, dead=False, dead_status=None,
                                       dead_signal=None, pane_pid=7007, generation=2)],
                        datetime.now(UTC))
    assert session_map.get(7).origin == "unknown"
    svc = terminal.TerminalService(fake_channel, session_map, tmux_mod=FakeTmux(log))
    svc.on_frame({"t": "keys", "session": "7", "text": "y", "ack": "u1"})
    svc.on_frame({"t": "resize", "session": "7", "cols": 100, "rows": 30})
    assert log == [("send", "cs-7", "y"), ("control", {"t": "ack", "ack": "u1", "ok": True}),
                   ("resize", "cs-7", 100, 30)]
    _write(7, b"before")
    svc.stream_once()
    _write(7, b" after")
    svc.stream_once()
    assert _outs(log) == [("out", "7", b" after")]


# --- keys and acks ---------------------------------------------------------------------

def test_route_keys_are_acked_after_send_keys_returns(svc, log, fake_tmux):
    svc.on_frame({"t": "keys", "session": "7", "text": "y", "ack": "a2"})
    assert log == [("send", "cs-7", "y"), ("control", {"t": "ack", "ack": "a2", "ok": True})]
    svc.on_frame({"t": "keys", "session": "7", "text": "go", "enter": True, "guard": "prompt",
                  "ack": "a3"})
    assert log[-3:] == [("send", "cs-7", "go"), ("send", "cs-7", "\r"),
                        ("control", {"t": "ack", "ack": "a3", "ok": True})]
    fake_tmux.result = False
    svc.on_frame({"t": "keys", "session": "7", "text": "go", "enter": True, "guard": "prompt",
                  "ack": "a3b"})
    assert log[-2:] == [("send", "cs-7", "go"),
                        ("control", {"t": "ack", "ack": "a3b", "ok": False,
                                     "reason": "tmux_refused"})]


def test_a_plain_browser_keys_frame_is_typed_without_an_ack(svc, log):
    svc.on_frame({"t": "keys", "session": "7", "text": "ls\r"})
    assert log == [("send", "cs-7", "ls\r")]


def test_a_keys_frame_without_text_types_nothing(svc, log):
    svc.on_frame({"t": "keys", "session": "7", "text": 5})
    svc.on_frame({"t": "keys", "session": "7"})
    assert log == []


def test_guarded_text_is_refused_while_a_dialog_marker_is_open(svc, log, smap, fake_capture):
    spool.set_marker(smap.get(7).pane_pid, "permission", "k1")
    svc.on_frame({"t": "keys", "session": "7", "text": "also run tests", "enter": True,
                  "guard": "prompt", "ack": "a4"})
    assert _sends(log) == []
    assert log[-1] == ("control", {"t": "ack", "ack": "a4", "ok": False, "reason": "dialog_open"})
    # an unguarded answer-keys frame for the same pane is still typed
    fake_capture("Do you want to proceed?\n> 1. Yes\n  2. No")
    svc.on_frame({"t": "keys", "session": "7", "text": "1", "expect": "Yes", "ack": "a4a"})
    assert log[-2:] == [("send", "cs-7", "1"), ("control", {"t": "ack", "ack": "a4a", "ok": True})]
    # and so is the "Other..." free text: no guard, with its Enter
    svc.on_frame({"t": "keys", "session": "7", "text": "my answer", "enter": True, "ack": "a4b"})
    assert log[-3:] == [("send", "cs-7", "my answer"), ("send", "cs-7", "\r"),
                        ("control", {"t": "ack", "ack": "a4b", "ok": True})]


@pytest.mark.parametrize("session_id", [7, 8])
def test_guarded_text_is_refused_until_the_first_hook(svc, log, smap, agent_env,
                                                      session_id):
    # the folder-trust dialog draws before claude's first hook, with no marker
    smap.update(session_id, saw_hook=False)
    svc.on_frame({"t": "keys", "session": str(session_id), "text": "hello", "enter": True,
                  "guard": "prompt", "ack": "s1"})
    assert _sends(log) == []
    assert log[-1] == ("control", {"t": "ack", "ack": "s1", "ok": False, "reason": "dialog_open"})
    # unguarded keys still reach the pane: the terminal view answers the dialog itself
    svc.on_frame({"t": "keys", "session": str(session_id), "text": "\r"})
    assert log[-1] == ("send", f"cs-{session_id}", "\r")
    smap.update(session_id, saw_hook=True)
    svc.on_frame({"t": "keys", "session": str(session_id), "text": "hello", "enter": True,
                  "guard": "prompt", "ack": "s2"})
    assert log[-3:] == [("send", f"cs-{session_id}", "hello"), ("send", f"cs-{session_id}", "\r"),
                        ("control", {"t": "ack", "ack": "s2", "ok": True})]


def _marker_names(pid):
    return sorted(p.name.split(".")[2] for p in spool.default_dir().glob(f"{pid}.waiting.*"))


def test_typed_answer_keys_remove_the_markers_the_answer_closed(svc, log, smap, fake_capture,
                                                                 fake_tmux):
    # a Bash dialog and its permission_prompt; No (`4`) and Esc fire no hook
    pid = smap.get(7).pane_pid
    spool.set_marker(pid, "permission", "k1", {"at": "2026-11-20T09:00:00+00:00"})
    spool.set_marker(pid, "notify", "notify")
    fake_capture("Do you want to proceed?\n> 1. Yes\n  4. No")
    # a refused key closes nothing
    fake_tmux.result = False
    svc.on_frame({"t": "keys", "session": "7", "text": "4", "expect": "No", "ack": "d0"})
    assert _marker_names(pid) == ["notify", "permission"]
    # a label not on screen closes nothing
    fake_tmux.result = True
    svc.on_frame({"t": "keys", "session": "7", "text": "4", "expect": "Nope", "ack": "d1"})
    assert _marker_names(pid) == ["notify", "permission"]
    # plain keys are not an answer
    svc.on_frame({"t": "keys", "session": "7", "text": "4", "ack": "d2"})
    assert _marker_names(pid) == ["notify", "permission"]
    svc.on_frame({"t": "keys", "session": "7", "text": "4", "expect": "No", "ack": "d3"})
    assert _marker_names(pid) == []
    assert log[-1] == ("control", {"t": "ack", "ack": "d3", "ok": True})
    # so the owner's next instruction is typed
    svc.on_frame({"t": "keys", "session": "7", "text": "do it differently", "enter": True,
                  "guard": "prompt", "ack": "d4"})
    assert log[-1] == ("control", {"t": "ack", "ack": "d4", "ok": True})


def test_an_answer_closes_the_oldest_dialog_and_keeps_one_opened_while_typing(
        svc, log, smap, fake_capture, fake_tmux, monkeypatch):
    pid = smap.get(7).pane_pid
    spool.set_marker(pid, "question", "old", {"at": "2026-11-20T09:00:00+00:00"})
    spool.set_marker(pid, "permission", "newer", {"at": "2026-11-20T09:00:05+00:00"})
    fake_capture("> 1. Yes")
    real_send = fake_tmux.send_keys

    def send_and_open_the_next_dialog(name, text):
        spool.set_marker(pid, "permission", "next")
        return real_send(name, text)

    monkeypatch.setattr(fake_tmux, "send_keys", send_and_open_the_next_dialog)
    svc.on_frame({"t": "keys", "session": "7", "text": "1", "expect": "Yes", "ack": "o1"})
    assert _marker_names(pid) == ["permission", "permission"]
    assert sorted(p.name.split(".")[3] for p in spool.default_dir().glob(f"{pid}.waiting.*")) \
        == ["newer", "next"]


def test_a_marker_of_another_pane_does_not_guard_this_one(svc, log, smap):
    spool.set_marker(smap.get(8).pane_pid, "question", "k2")
    svc.on_frame({"t": "keys", "session": "7", "text": "go", "enter": True, "guard": "prompt",
                  "ack": "a4c"})
    assert log[-1] == ("control", {"t": "ack", "ack": "a4c", "ok": True})


def test_answer_keys_are_refused_when_the_expected_label_is_not_on_screen(
        svc, log, fake_capture, agent_env):
    fake_capture("Do you want to proceed?\n> 1. Yes\n  2. No")
    svc.on_frame({"t": "keys", "session": "7", "text": "1", "expect": "Yes", "ack": "a5"})
    assert ("send", "cs-7", "1") in log                       # label present -> typed
    assert _tmux_calls(agent_env)[-1][-5:] == ["capture-pane", "-p", "-e", "-t", "=cs-7:"]
    svc.on_frame({"t": "keys", "session": "7", "text": "2", "expect": "Yes, and don't ask",
                  "ack": "a6"})
    assert ("send", "cs-7", "2") not in log
    assert log[-1] == ("control", {"t": "ack", "ack": "a6", "ok": False,
                                   "reason": "dialog_changed"})


def test_a_dim_ghost_suggestion_does_not_pass_for_a_label(svc, log, fake_capture):
    fake_capture("\x1b[1m> \x1b[22m\x1b[2mYes, and go\x1b[22m\n\x1b[38;2;200;0;0m  ? for shortcuts")
    svc.on_frame({"t": "keys", "session": "7", "text": "1", "expect": "Yes, and go", "ack": "g1"})
    assert _sends(log) == []
    assert log[-1] == ("control", {"t": "ack", "ack": "g1", "ok": False,
                                   "reason": "dialog_changed"})


def test_coloured_label_text_still_matches(svc, log, fake_capture):
    # `2` inside a truecolour SGR is a colour component, not dim
    fake_capture("\x1b[38;2;2;2;2m> 1. \x1b[1mYes\x1b[0m\n  2. No")
    svc.on_frame({"t": "keys", "session": "7", "text": "1", "expect": "1. Yes", "ack": "c1"})
    assert log[-1] == ("control", {"t": "ack", "ack": "c1", "ok": True})


def test_a_screen_tmux_cannot_read_refuses_the_answer(svc, log, fake_capture, monkeypatch):
    fake_capture("> 1. Yes")
    monkeypatch.setenv("WM_FAKE_TMUX_EXIT", "1")
    svc.on_frame({"t": "keys", "session": "7", "text": "1", "expect": "Yes", "ack": "c2"})
    assert _sends(log) == []
    assert log[-1] == ("control", {"t": "ack", "ack": "c2", "ok": False,
                                   "reason": "dialog_changed"})


def test_answer_keys_are_sent_one_key_per_send(svc, log, fake_capture):
    fake_capture("MCP server probe requests your input\n> * Color: not set\n  Accept    Decline")
    svc.on_frame({"t": "keys", "session": "7", "text": "\x1b[C\x1b[B \x1b[B\r",
                  "expect": "Decline", "ack": "a7"})
    assert [e[2] for e in log if e[0] == "send"] == ["\x1b[C", "\x1b[B", " ", "\x1b[B", "\r"]
    assert log[-1] == ("control", {"t": "ack", "ack": "a7", "ok": True})


def test_a_lone_escape_is_one_key(svc, log, fake_capture):
    fake_capture("> 1. Yes")
    svc.on_frame({"t": "keys", "session": "7", "text": "\x1bx", "expect": "Yes", "ack": "e1"})
    assert [e[2] for e in log if e[0] == "send"] == ["\x1b", "x"]


def test_a_refused_key_stops_the_answer(svc, log, fake_capture, fake_tmux):
    fake_capture("Accept    Decline")
    fake_tmux.result = False
    svc.on_frame({"t": "keys", "session": "7", "text": "\x1b[B\r", "expect": "Decline",
                  "ack": "r1"})
    assert log == [("send", "cs-7", "\x1b[B"),
                   ("control", {"t": "ack", "ack": "r1", "ok": False, "reason": "tmux_refused"})]


def test_route_text_then_enter_is_sent_literally_and_a_trailing_semicolon_survives(
        fake_channel, smap, agent_env):
    svc = terminal.TerminalService(fake_channel, smap)
    text = 'echo "$(date)" \'a b\' -x ✓;'
    svc.on_frame({"t": "keys", "session": "7", "text": text, "enter": True, "guard": "prompt",
                  "ack": "t1"})
    argvs = _tmux_calls(agent_env)
    assert argvs[0][-4:] == ["=cs-7:", "-l", "--", 'echo "$(date)" \'a b\' -x ✓']
    assert argvs[1][-2:] == ["-H", "3b"]
    assert argvs[2][-3:] == ["-l", "--", "\r"]
    assert fake_channel.log[-1] == ("control", {"t": "ack", "ack": "t1", "ok": True})


def test_the_enter_gap_is_zero():
    assert terminal.ENTER_GAP_SECONDS == 0.0     # text then \r submits at 0 ms


# --- attach and resize -----------------------------------------------------------------

def test_attach_replays_the_ring_to_one_viewer(svc, log):
    svc.ring_for(7).append(b"screen")
    svc.on_frame({"t": "attach", "session": "7", "viewer": "v3"})
    assert log == [("replay", "7", "v3", b"screen")]
    svc.on_frame({"t": "attach", "session": "8", "viewer": "v4"})
    assert log[-1] == ("replay", "8", "v4", channel.marker(
        b"attached - this pane has printed nothing since the agent started watching it"))
    svc.on_frame({"t": "attach", "session": "7", "viewer": 3})
    svc.on_frame({"t": "attach", "session": "9", "viewer": "v5"})
    assert len(log) == 2


def test_a_resize_outside_the_map_or_with_a_bool_dimension_is_dropped(svc, log):
    svc.on_frame({"t": "resize", "session": "9", "cols": 120, "rows": 40})
    svc.on_frame({"t": "resize", "session": "42", "cols": 120, "rows": 40})
    svc.on_frame({"t": "resize", "session": "7", "cols": True, "rows": 40})
    svc.on_frame({"t": "resize", "session": "7", "cols": 120, "rows": 0})
    svc.on_frame({"t": "resize", "session": "7", "cols": 1001, "rows": 40})
    svc.on_frame({"t": "resize", "session": "7", "cols": "120", "rows": 40})
    assert log == []
    svc.on_frame({"t": "resize", "session": "7", "cols": 120, "rows": 40})
    assert log == [("resize", "cs-7", 120, 40)]


# --- the pane stream -------------------------------------------------------------------

def _outs(log):
    return [e for e in log if e[0] == "out"]


def _write(session_id, data, mode="ab"):
    path = pane.log_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, mode) as handle:
        handle.write(data)


def test_stream_panes_starts_at_the_end_then_sends_only_new_bytes(svc, log):
    _write(7, b"history")
    svc.stream_once()
    assert _outs(log) == []
    assert svc.ring_for(7).snapshot() == b"history"
    _write(7, b" new")
    svc.stream_once()
    svc.stream_once()
    assert _outs(log) == [("out", "7", b" new")]     # the core id string, never "cs-7"
    assert svc.ring_for(7).snapshot() == b"history new"


def test_stream_panes_skips_a_session_outside_the_typable_origins(svc, log):
    _write(9, b"a")
    svc.stream_once()
    _write(9, b"b")
    svc.stream_once()
    assert _outs(log) == []


def test_a_shrunk_log_says_log_rotated(svc, log):
    _write(7, b"0123456789")
    svc.stream_once()
    _write(7, b"89", mode="wb")
    svc.stream_once()
    assert _outs(log) == [("out", "7", channel.marker(b"log rotated"))]
    _write(7, b"x")
    svc.stream_once()
    assert _outs(log)[-1] == ("out", "7", b"x")


def test_a_backlog_over_the_frame_cap_says_how_much_was_skipped(svc, log):
    _write(7, b"")
    svc.stream_once()
    behind = channel.FRAME_MAX_BYTES + 1000
    _write(7, b"a" * behind)
    svc.stream_once()
    (_, session, data), = _outs(log)
    assert session == "7" and len(data) <= channel.FRAME_MAX_BYTES
    note = data[:data.index(b"\r\n", 2) + 2]
    skipped = int(note.split(b"[")[1].split(b" ")[0])
    assert note == channel.marker(b"%d bytes skipped" % skipped)
    assert skipped + (len(data) - len(note)) == behind


def test_a_session_that_left_the_map_drops_its_offset_and_ring(svc, log, smap):
    _write(7, b"old run")
    svc.stream_once()
    smap.remove(7)
    svc.stream_once()
    smap.put(_entry(7, "platform"))
    assert svc.ring_for(7).snapshot() == b""
    _write(7, b" more")
    svc.stream_once()
    assert _outs(log) == []                         # a first sighting again: starts at the end


def test_an_unpiped_pane_is_piped_to_its_log(svc, agent_env, fake_capture):
    fake_capture("cs-7 0\ncs-8 1\ncs-9 0\n")       # what list-panes prints
    svc.stream_once()
    pipes = [argv for argv in _tmux_calls(agent_env) if "pipe-pane" in argv]
    assert len(pipes) == 1 and pipes[0][pipes[0].index("-t") + 1] == "=cs-7:"
    assert str(pane.log_path(7)) in pipes[0][-1]


def test_the_capture_repair_is_not_run_on_every_pass(svc, agent_env, fake_capture):
    fake_capture("cs-7 0\n")
    svc.stream_once()
    svc.stream_once()
    assert len([a for a in _tmux_calls(agent_env) if "list-panes" in a]) == 1


def test_a_failing_pass_is_contained_and_logged_once(fake_channel, smap, log, caplog):
    class BrokenPane:
        RING_BYTES = pane.RING_BYTES
        Ring = pane.Ring

        @staticmethod
        def pipe_state():
            raise OSError("tmux gone")

    svc = terminal.TerminalService(fake_channel, smap, tmux_mod=FakeTmux(log),
                                   pane_mod=BrokenPane)
    calls = []
    stop = threading.Event()
    thread = threading.Thread(target=svc.stream_panes, args=(stop, lambda: calls.append(1)))
    with caplog.at_level("ERROR", logger="wm.terminal"):
        thread.start()
        time.sleep(0.35)
        stop.set()
        thread.join(2)
    assert not thread.is_alive()
    assert len(calls) >= 3
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1


def test_stream_panes_reports_progress_while_the_channel_is_closed(svc, fake_channel, log,
                                                                   agent_env):
    fake_channel.open = False
    _write(7, b"x")
    calls = []
    stop = threading.Event()
    thread = threading.Thread(target=svc.stream_panes, args=(stop, lambda: calls.append(1)))
    thread.start()
    time.sleep(0.5)
    stop.set()
    thread.join(2)
    assert not thread.is_alive()
    assert len(calls) >= 3
    assert _outs(log) == []
    assert _tmux_calls(agent_env) == []             # no list-panes, no pipe repair


def test_no_pane_bytes_are_logged(svc, caplog):
    _write(7, b"")
    with caplog.at_level("DEBUG"):
        svc.stream_once()
        _write(7, b"SECRET-PANE-BYTES")
        svc.stream_once()
    assert "SECRET-PANE-BYTES" not in caplog.text


def test_the_screen_text_is_read_in_memory_only(svc, fake_capture, caplog, agent_env):
    fake_capture("TOKEN-ON-SCREEN > 1. Yes")
    with caplog.at_level("DEBUG"):
        svc.on_frame({"t": "keys", "session": "7", "text": "1", "expect": "No", "ack": "m"})
    assert "TOKEN-ON-SCREEN" not in caplog.text
    written = [p for p in agent_env.state_dir.rglob("*") if p.is_file()]
    assert not any("TOKEN-ON-SCREEN" in p.read_text(errors="replace") for p in written)


def test_logs_are_rotated_while_the_channel_is_closed(svc, fake_channel, log, agent_env):
    # a long panel outage must never grow a pane log without bound
    fake_channel.open = False
    _write(7, b"h" * (pane.LOG_MAX_BYTES - pane.LOG_KEEP_BYTES) + b"t" * (pane.LOG_KEEP_BYTES + 1))
    stop = threading.Event()
    thread = threading.Thread(target=svc.stream_panes, args=(stop, lambda: None))
    thread.start()
    time.sleep(0.3)
    stop.set()
    thread.join(2)
    assert pane.log_path(7).read_bytes() == b"t" * pane.LOG_KEEP_BYTES
    assert _outs(log) == []
    assert _tmux_calls(agent_env) == []             # rotation only: no pipe repair


def test_a_rotation_while_closed_is_said_once_the_channel_is_back(svc, fake_channel, log):
    _write(7, b"x" * 100)
    svc.stream_once()                               # first sighting: offset at the end
    fake_channel.open = False
    _write(7, b"y" * 10, mode="wb")                 # the log shrank while the panel was away
    fake_channel.open = True
    svc.stream_once()
    assert _outs(log) == [("out", "7", channel.marker(b"log rotated"))]


# --- the public screen read ------------------------------------------------------------

def test_read_screen_is_public_and_strips_dim(fake_capture, agent_env, monkeypatch):
    fake_capture("\x1b[1m> \x1b[22m\x1b[2mghost text\x1b[22m typed\n"
                 "\x1b[38;5;2m  \u23f8 plan mode on\x1b[0m")
    screen = terminal.read_screen(tmux, 7)
    assert screen == ">  typed\n  \u23f8 plan mode on"
    assert _tmux_calls(agent_env)[-1] == ["-L", "wm", "capture-pane", "-p", "-e", "-t", "=cs-7:"]
    # keep_dim reads the plain text tmux prints without -e
    fake_capture("> ghost text typed\n  \u23f8 plan mode on")
    assert (terminal.read_screen(tmux, 7, keep_dim=True)
            == "> ghost text typed\n  \u23f8 plan mode on")
    assert _tmux_calls(agent_env)[-1] == ["-L", "wm", "capture-pane", "-p", "-t", "=cs-7:"]
    monkeypatch.setenv("WM_FAKE_TMUX_EXIT", "1")
    assert terminal.read_screen(tmux, 7) is None


def test_read_screen_on_a_real_pane_drops_dim_only_without_keep_dim(real_tmux, tmp_path):
    name = tmux.session_name(4242)
    script = tmp_path / "paint.sh"
    script.write_text("printf 'A\\033[2mDIM\\033[22mB\\n\\033[36m  plan mode on\\033[0m'; "
                      "sleep 30\n")
    try:
        subprocess.run(tmux.tmux_argv("new-session", "-d", "-s", name, "-x", "80", "-y", "10",
                                      "--", "/bin/sh", str(script)), check=True)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            plain = terminal.read_screen(tmux, 4242, keep_dim=True)
            if plain and "plan mode on" in plain:
                break
            time.sleep(0.05)
        stripped = terminal.read_screen(tmux, 4242)
    finally:
        tmux.kill_session(name)
    assert plain.splitlines()[:2] == ["ADIMB", "  plan mode on"]
    assert "\x1b" not in plain
    assert stripped.splitlines()[:2] == ["AB", "  plan mode on"]
