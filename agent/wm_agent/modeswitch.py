"""The live permission-mode switch (spec P2): `{"t": "mode", "session", "target", "ack"}`
down, `{"t": "ack", "ack", "ok", "mode"[, "reason"]}` up.

Claude Code has no command that sets the mode; Shift+Tab cycles it and the footer says
where it is (spike S1). So the switch reads the footer, presses Shift+Tab, waits
PRESS_WAIT_SECONDS and reads it again, at most MAX_PRESSES times, and the ack carries the
mode on screen at the end whatever the outcome.

Gated like `keys`: only a session in this agent's map with a typable origin; never while a
spool waiting marker is open for the pane (Shift+Tab would act on the dialog); never to a
mode in `config.forbidden_modes`. The presses run on a thread of their own, one switch per
session at a time, so the channel thread only checks the frame. The screen stays in
memory; only the outcome is logged.
"""
import logging
import re
import threading
import time
from collections.abc import Callable

from wm_agent import spool, tmux
from wm_agent.config import AgentConfig
from wm_agent.session_map import SessionMap
from wm_agent.terminal import TYPABLE_ORIGINS, read_screen

log = logging.getLogger("wm.modeswitch")

SHIFT_TAB = "\x1b[Z"
PRESS_WAIT_SECONDS = 0.3
MAX_PRESSES = 6
# Spike S1: the left part of the footer (the last non-blank line) per mode.
FOOTERS: dict[str, str] = {
    "manual": "manual mode on",
    "acceptEdits": "accept edits on",
    "plan": "plan mode on",
    "auto": "auto mode on",
    "bypassPermissions": "bypass permissions on",
    "dontAsk": "don't ask on",
}

_SESSION = re.compile(r"[0-9]{1,18}")


def parse_mode(screen: str) -> str | None:
    """The mode the footer names, or None when the last non-blank line names none."""
    lines = [line for line in screen.splitlines() if line.strip()]
    if not lines:
        return None
    footer = lines[-1]
    for mode, words in FOOTERS.items():
        if words in footer:
            return mode
    return None


class ModeSwitch:
    def __init__(self, channel, session_map: SessionMap, config: AgentConfig, *,
                 tmux_mod=tmux, read: Callable[..., str | None] = read_screen,
                 sleep: Callable[[float], None] = time.sleep):
        self._channel = channel
        self._map = session_map
        self._config = config
        self._tmux = tmux_mod
        self._read = read
        self._sleep = sleep
        self._locks_lock = threading.Lock()
        self._locks: dict[int, threading.Lock] = {}

    def on_frame(self, frame: dict) -> None:
        """Registered for `mode`."""
        ack = frame.get("ack")
        if not isinstance(ack, str):
            return
        session = frame.get("session")
        entry = None
        if isinstance(session, str) and _SESSION.fullmatch(session):
            entry = self._map.get(int(session))
        if entry is None or entry.origin not in TYPABLE_ORIGINS:
            self._answer(ack, "not_mapped", None)
            return
        if spool.has_markers(entry.pane_pid):
            self._answer(ack, "dialog_open", None)
            return
        target = frame.get("target")
        if target in self._config.forbidden_modes:
            self._answer(ack, "forbidden", None)
            return
        if target not in FOOTERS:
            self._answer(ack, "bad_target", None)
            return
        threading.Thread(target=self._switch, args=(entry.session_id, entry.pane_pid, target,
                                                    ack),
                         name="wm-mode", daemon=True).start()

    def _lock(self, session_id: int) -> threading.Lock:
        with self._locks_lock:
            return self._locks.setdefault(session_id, threading.Lock())

    def _switch(self, session_id: int, pane_pid: int, target: str, ack: str) -> None:
        try:
            with self._lock(session_id):
                reason, mode, presses = self._cycle(session_id, pane_pid, target)
        except Exception as error:  # noqa: BLE001 - the switch is answered whatever happens
            log.warning("mode switch for session %d raised %s", session_id,
                        type(error).__name__)
            reason, mode, presses = "mode_unknown", None, 0
        log.info("mode switch for session %d: %s after %d press(es)", session_id,
                 reason or "ok", presses)
        self._answer(ack, reason, mode)

    def _mode_on_screen(self, session_id: int) -> str | None:
        screen = self._read(self._tmux, session_id, keep_dim=True)
        return None if screen is None else parse_mode(screen)

    def _cycle(self, session_id: int, pane_pid: int,
               target: str) -> tuple[str | None, str | None, int]:
        """(reason or None, the mode on screen at the end, presses sent)."""
        start = self._mode_on_screen(session_id)
        if start == target:
            return None, start, 0
        name = self._tmux.session_name(session_id)
        previous = start
        for presses in range(1, MAX_PRESSES + 1):
            if spool.has_markers(pane_pid):
                return "dialog_open", previous, presses - 1
            if not self._tmux.send_keys(name, SHIFT_TAB):
                return "tmux_refused", previous, presses - 1
            self._sleep(PRESS_WAIT_SECONDS)
            current = self._mode_on_screen(session_id)
            if current == target:
                return None, current, presses
            if current is None or current == previous:
                # an unknown footer, or one a press did not move: never press blind again
                return "mode_unknown", current, presses
            if current == start:
                return "mode_unreachable", current, presses
            previous = current
        return "mode_unreachable", previous, MAX_PRESSES

    def _answer(self, ack: str, reason: str | None, mode: str | None) -> None:
        frame = {"t": "ack", "ack": ack, "ok": reason is None, "mode": mode}
        if reason is not None:
            frame["reason"] = reason
        self._channel.send_control(frame)
