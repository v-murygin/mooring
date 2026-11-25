"""The live mode switch: a scripted pane whose footer moves one step along a Shift+Tab
cycle per press, the spool gate, the refusals and the ack."""
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from wm_agent import assemble, channel, modeswitch, spool, tmux
from wm_agent.config import AgentConfig, Credentials
from wm_agent.modeswitch import FOOTERS, ModeSwitch, parse_mode
from wm_agent.session_map import Entry, SessionMap

ACK = "0123456789abcdef0123456789abcdef"
CYCLE = ["manual", "acceptEdits", "plan", "auto"]
# The mode footers as the screen shows them (idle and during a turn).
FOOTERS_SHOWN = {
    "manual": "  ⏸ manual mode on · ? for shortcuts",
    "acceptEdits": "  ⏵⏵ accept edits on (shift+tab to cycle) · esc to interrupt",
    "plan": "  ⏸ plan mode on (shift+tab to cycle)",
    "auto": "  ⏵⏵ auto mode on (shift+tab to cycle) · ← for agents",
    "bypassPermissions": "  ⏵⏵ bypass permissions on (shift+tab to cycle)"
                         "                ◐ medium · /effort",
    "dontAsk": "  ⏵⏵ don't ask on (shift+tab to cycle)",
}


def _screen(footer: str) -> str:
    return f"⏺ Done.\n\n────\n❯ \n────\n{footer}\n\n\n"


class FakeChannel:
    def __init__(self):
        self.acks: list[dict] = []
        self._ready = threading.Condition()

    def send_control(self, frame):
        with self._ready:
            self.acks.append(frame)
            self._ready.notify_all()

    def wait(self, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        with self._ready:
            while not self.acks:
                left = deadline - time.monotonic()
                assert left > 0, "no ack"
                self._ready.wait(left)
            return self.acks[-1]


class Pane:
    """A pane at `cycle[at]`; each Shift+Tab moves one step. `footers` overrides the screen
    per mode (None: the pane shows no known footer)."""
    session_name = staticmethod(tmux.session_name)

    def __init__(self, start: str, cycle: list[str] = CYCLE, frozen: bool = False):
        self.cycle = cycle
        self.mode = start
        self.frozen = frozen
        self.footers: dict[str, str | None] = dict(FOOTERS_SHOWN)
        self.sent: list[tuple[str, str]] = []
        self.reads: list[dict] = []

    def send_keys(self, name, text):
        self.sent.append((name, text))
        if not self.frozen:
            index = self.cycle.index(self.mode) if self.mode in self.cycle else -1
            self.mode = self.cycle[(index + 1) % len(self.cycle)]
        return True

    def read(self, tmux_mod, session_id, **kwargs):
        assert tmux_mod is self
        self.reads.append(kwargs)
        footer = self.footers.get(self.mode)
        return _screen(footer if footer is not None else "  some other footer")


def _entry(session_id, origin="platform"):
    return Entry(session_id=session_id, generation=0, pane_pid=7000 + session_id, origin=origin,
                 started_at=datetime.now(UTC), prompted=True, saw_hook=True,
                 claude_session_id=None, transcript_path=None)


@pytest.fixture
def smap():
    session_map = SessionMap()
    session_map.put(_entry(7))
    session_map.put(_entry(9, "external"))
    return session_map


def _switch(smap, pane, target, *, forbidden=(), session="7"):
    chan = FakeChannel()
    sleeps: list[float] = []
    config = AgentConfig(roots=(Path.home(),), models=("opus",), forbidden_modes=forbidden)
    svc = ModeSwitch(chan, smap, config, tmux_mod=pane, read=pane.read, sleep=sleeps.append)
    svc.on_frame({"t": "mode", "session": session, "target": target, "ack": ACK})
    return chan.wait(), sleeps


def _presses(pane):
    return [text for _, text in pane.sent]


def test_already_in_target_sends_no_keys(smap):
    pane = Pane("plan")
    ack, _ = _switch(smap, pane, "plan")
    assert ack == {"t": "ack", "ack": ACK, "ok": True, "mode": "plan"}
    assert pane.sent == []


def test_two_presses_to_plan(smap):
    pane = Pane("manual")
    ack, sleeps = _switch(smap, pane, "plan")
    assert ack == {"t": "ack", "ack": ACK, "ok": True, "mode": "plan"}
    assert pane.sent == [("cs-7", "\x1b[Z"), ("cs-7", "\x1b[Z")]
    assert sleeps == [0.3, 0.3]
    # the footer is read as plain text, dim kept
    assert all(kwargs == {"keep_dim": True} for kwargs in pane.reads)


def test_unreachable_after_full_cycle_max_six_presses(smap):
    pane = Pane("manual")
    ack, _ = _switch(smap, pane, "bypassPermissions")
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": "manual",
                   "reason": "mode_unreachable"}
    assert _presses(pane) == ["\x1b[Z"] * 4                 # back at the start

    # a dontAsk start leaves the cycle on the first press and never returns: still bounded
    left = Pane("dontAsk")
    ack, _ = _switch(smap, left, "bypassPermissions")
    assert len(left.sent) == modeswitch.MAX_PRESSES == 6
    assert ack["ok"] is False and ack["reason"] == "mode_unreachable"
    assert ack["mode"] == left.mode


def test_dialog_open_types_nothing(smap, agent_env):
    spool.set_marker(7007, "permission", "call-1")
    pane = Pane("manual")
    ack, _ = _switch(smap, pane, "plan")
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": None, "reason": "dialog_open"}
    assert pane.sent == [] and pane.reads == []


def test_refused_until_the_first_hook(smap, agent_env):
    # the folder-trust dialog draws before claude's first hook, with no marker
    smap.update(7, saw_hook=False)
    pane = Pane("manual")
    ack, _ = _switch(smap, pane, "plan")
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": None, "reason": "dialog_open"}
    assert pane.sent == []
    smap.update(7, saw_hook=True)
    ack, _ = _switch(smap, pane, "plan")
    assert ack == {"t": "ack", "ack": ACK, "ok": True, "mode": "plan"}


def test_a_dialog_opening_mid_cycle_stops_the_presses(smap, agent_env):
    pane = Pane("manual")
    real = pane.send_keys

    def press_then_dialog(name, text):
        spool.set_marker(7007, "notify", "n")
        return real(name, text)

    pane.send_keys = press_then_dialog
    ack, _ = _switch(smap, pane, "auto")
    assert len(pane.sent) == 1
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": "acceptEdits",
                   "reason": "dialog_open"}


def test_forbidden_mode_refused(smap):
    pane = Pane("manual", cycle=["manual", "acceptEdits", "plan", "bypassPermissions", "auto"])
    ack, _ = _switch(smap, pane, "bypassPermissions", forbidden=("bypassPermissions",))
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": None, "reason": "forbidden"}
    assert pane.sent == []


@pytest.mark.parametrize("target", ["default", "", None, 3, "Plan"])
def test_bad_target_refused(smap, target):
    pane = Pane("manual")
    ack, _ = _switch(smap, pane, target)
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": None, "reason": "bad_target"}
    assert pane.sent == []


def test_unknown_footer_is_mode_unknown_after_one_press(smap):
    pane = Pane("manual")
    pane.footers = dict.fromkeys(CYCLE)                    # a newer CLI's footer text
    ack, _ = _switch(smap, pane, "plan")
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": None, "reason": "mode_unknown"}
    assert len(pane.sent) == 1

    # a press the footer does not follow is not pressed again either
    stuck = Pane("manual", frozen=True)
    ack, _ = _switch(smap, stuck, "plan")
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": "manual",
                   "reason": "mode_unknown"}
    assert len(stuck.sent) == 1


@pytest.mark.parametrize("session", ["8", "9", "x", 7, None])
def test_not_mapped(smap, session):
    # 8 is not in the map, 9 is external, the rest are not decimal strings
    pane = Pane("manual")
    ack, _ = _switch(smap, pane, "plan", session=session)
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": None, "reason": "not_mapped"}
    assert pane.sent == [] and pane.reads == []


def test_ack_carries_final_mode(smap):
    pane = Pane("acceptEdits", cycle=["manual", "acceptEdits", "plan", "bypassPermissions",
                                      "auto"])
    ack, _ = _switch(smap, pane, "manual")
    assert ack == {"t": "ack", "ack": ACK, "ok": True, "mode": "manual"}
    assert len(pane.sent) == 4
    # an unknown footer after some presses: the mode is null, the presses stop
    pane = Pane("manual")
    pane.footers["plan"] = None
    ack, _ = _switch(smap, pane, "auto")
    assert ack["mode"] is None and ack["reason"] == "mode_unknown" and len(pane.sent) == 2


def test_a_frame_without_an_ack_is_dropped(smap):
    pane = Pane("manual")
    chan = FakeChannel()
    config = AgentConfig(roots=(Path.home(),), models=("opus",), forbidden_modes=())
    ModeSwitch(chan, smap, config, tmux_mod=pane, read=pane.read,
               sleep=lambda _s: None).on_frame({"t": "mode", "session": "7", "target": "plan"})
    time.sleep(0.05)
    assert chan.acks == [] and pane.sent == []


def test_parse_mode_table():
    assert FOOTERS == {"manual": "manual mode on", "acceptEdits": "accept edits on",
                       "plan": "plan mode on", "auto": "auto mode on",
                       "bypassPermissions": "bypass permissions on",
                       "dontAsk": "don't ask on"}
    for mode, footer in FOOTERS_SHOWN.items():
        assert parse_mode(_screen(footer)) == mode
    # only the last non-blank line is the footer
    assert parse_mode("we talked about plan mode on Monday\n  ? for shortcuts\n") is None
    assert parse_mode("") is None and parse_mode("\n\n  \n") is None


def test_mode_registered_in_assemble(monkeypatch):
    built = []

    class Recording(channel.Channel):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(channel, "Channel", Recording)
    monkeypatch.setattr(tmux, "list_panes", list)
    config = AgentConfig(roots=(Path.home(),), models=("opus",), forbidden_modes=())
    assemble.build(config, Credentials("http://127.0.0.1:9", 1, "token"))
    assert isinstance(built[0]._handlers["mode"].__self__, ModeSwitch)


def test_a_failing_read_is_still_answered(smap):
    pane = Pane("manual")

    def broken(*_args, **_kwargs):
        raise OSError("tmux gone")

    pane.read = broken
    ack, _ = _switch(smap, pane, "plan")
    assert ack == {"t": "ack", "ack": ACK, "ok": False, "mode": None, "reason": "mode_unknown"}


class GatedPane(Pane):
    """A pane whose reads for session 7 wait for `gate`, so a switch there stays running."""

    def __init__(self, start: str):
        super().__init__(start)
        self.gate = threading.Event()
        self.waiting = threading.Event()

    def read(self, tmux_mod, session_id, **kwargs):
        if session_id == 7 and not self.gate.is_set():
            self.waiting.set()
            assert self.gate.wait(5.0), "the gate never opened"
        return super().read(tmux_mod, session_id, **kwargs)


def _service(smap, pane):
    chan = FakeChannel()
    config = AgentConfig(roots=(Path.home(),), models=("opus",), forbidden_modes=())
    return chan, ModeSwitch(chan, smap, config, tmux_mod=pane, read=pane.read,
                            sleep=lambda _s: None)


def _frame(target, ack, session="7"):
    return {"t": "mode", "session": session, "target": target, "ack": ack}


def _ack_for(chan, ack, timeout=5.0):
    deadline = time.monotonic() + timeout
    with chan._ready:
        while not any(a["ack"] == ack for a in chan.acks):
            left = deadline - time.monotonic()
            assert left > 0, f"no ack {ack}"
            chan._ready.wait(left)
        return next(a for a in chan.acks if a["ack"] == ack)


def test_a_second_switch_while_one_runs_is_busy(smap):
    smap.put(_entry(8))
    pane = GatedPane("manual")
    chan, svc = _service(smap, pane)
    svc.on_frame(_frame("plan", "a" * 32))
    assert pane.waiting.wait(5.0)
    # the same session again: refused at once, no thread, no key
    svc.on_frame(_frame("auto", "b" * 32))
    assert chan.acks == [{"t": "ack", "ack": "b" * 32, "ok": False, "mode": None,
                          "reason": "busy"}]
    assert pane.sent == []
    # another session is not held by session 7's switch
    svc.on_frame(_frame("manual", "c" * 32, session="8"))
    assert _ack_for(chan, "c" * 32) == {"t": "ack", "ack": "c" * 32, "ok": True,
                                        "mode": "manual"}
    pane.gate.set()
    assert _ack_for(chan, "a" * 32) == {"t": "ack", "ack": "a" * 32, "ok": True, "mode": "plan"}
    assert _presses(pane) == ["\x1b[Z"] * 2
    # the first one done, the next goes through
    svc.on_frame(_frame("auto", "d" * 32))
    assert _ack_for(chan, "d" * 32) == {"t": "ack", "ack": "d" * 32, "ok": True, "mode": "auto"}
    assert _presses(pane) == ["\x1b[Z"] * 3


def test_a_retry_sent_on_the_ack_is_not_refused(smap):
    pane = Pane("manual")
    chan, svc = _service(smap, pane)
    real = chan.send_control

    def retry_on_first(frame):
        real(frame)
        if frame["ack"] == "a" * 32:
            svc.on_frame(_frame("manual", "b" * 32))

    chan.send_control = retry_on_first
    svc.on_frame(_frame("plan", "a" * 32))
    assert _ack_for(chan, "a" * 32)["ok"] is True
    assert _ack_for(chan, "b" * 32) == {"t": "ack", "ack": "b" * 32, "ok": True,
                                        "mode": "manual"}


def test_a_thread_that_will_not_start_is_busy_and_leaves_no_mark(smap, monkeypatch):
    pane = Pane("manual")
    chan, svc = _service(smap, pane)

    def refuse(_self):
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", refuse)
        svc.on_frame(_frame("plan", "a" * 32))
    assert chan.acks == [{"t": "ack", "ack": "a" * 32, "ok": False, "mode": None,
                          "reason": "busy"}]
    assert pane.sent == []
    svc.on_frame(_frame("plan", "b" * 32))
    assert _ack_for(chan, "b" * 32) == {"t": "ack", "ack": "b" * 32, "ok": True, "mode": "plan"}
