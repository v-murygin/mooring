"""Keep-awake: a `caffeinate` child of the agent while the owner's setting wants the Mac awake.

The child waits on the agent's pid (`-w`), so it exits with the agent, also after a SIGKILL or
a crash, and never holds the Mac awake on its own. Only the agent's own child is ever stopped;
no other caffeinate on the Mac is touched."""
import logging
import subprocess
import threading
import time
from collections.abc import Callable

import psutil

from wm_agent import statefile
from wm_agent.config import KeepAwakeConfig

log = logging.getLogger("wm.keepawake")

CAFFEINATE = "/usr/bin/caffeinate"
# Back-to-back sessions keep one assertion.
LINGER_SECONDS = 120.0
# A child that died is started again at most this often.
RESTART_GAP_SECONDS = 30.0
DEATHS_TO_GIVE_UP = 3
DEATH_WINDOW_SECONDS = 600.0
STOP_WAIT_SECONDS = 2.0

SETTING_OFF = "off: setting is Off"
NO_SESSION = "off: no live session"
ON_BATTERY = "off: on battery (set to power adapter only)"
NOT_FOUND = "failed: caffeinate not found"
KEEPS_EXITING = "failed: caffeinate keeps exiting"


def _sessions(live: int) -> str:
    return f"{live} live session" + ("" if live == 1 else "s")


class KeepAwake:
    def __init__(self, *, agent_pid: int, spawn: Callable[..., subprocess.Popen] = subprocess.Popen,
                 battery: Callable[[], object] | None = None,
                 mono: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, caffeinate: str | None = None) -> None:
        self._agent_pid = agent_pid
        self._spawn = spawn
        self._battery = battery
        self._mono = mono
        self._wall = wall
        self._caffeinate = caffeinate
        self._lock = threading.Lock()
        self._child: subprocess.Popen | None = None
        self._child_argv: list[str] | None = None
        self._started_at: float | None = None
        self._not_before: float | None = None
        self._deaths: list[float] = []
        self._gave_up_for: KeepAwakeConfig | None = None
        self._missing = False
        self._last_live = 0
        self._zero_since: float | None = None
        self._active: bool | None = None
        self._since: float | None = None
        self._logged: tuple[bool, str] | None = None
        self._closed = False

    def tick(self, live: int, config: KeepAwakeConfig) -> dict:
        """Start, keep or stop the child for this live count and setting; the state the
        status file carries."""
        with self._lock:
            now = self._mono()
            self._reap(now, config)
            if self._gave_up_for is not None and self._gave_up_for != config:
                self._gave_up_for = None
                self._deaths.clear()
            want, reason = self._wanted(live, config, now)
            if not want:
                self._end_child()
            elif self._gave_up_for is not None:
                reason = KEEPS_EXITING
            else:
                argv = self._argv(config)
                if self._child is not None and self._child_argv != argv:
                    self._end_child()
                if self._child is None and not self._closed:
                    self._start(argv, now)
                if self._child is None and self._missing:
                    reason = NOT_FOUND
            return self._state(config, reason)

    def stop(self) -> None:
        """The agent's clean stop: end the child; nothing starts after this."""
        with self._lock:
            self._closed = True
            self._end_child()

    def _on_power(self) -> bool:
        """Unless the battery says it is unplugged; a Mac with no battery, an unknown plug
        state and a reading that fails all count as on power."""
        try:
            battery = (self._battery or psutil.sensors_battery)()
        except Exception:  # noqa: BLE001 - an IOKit failure is an unknown plug state
            return True
        return battery is None or getattr(battery, "power_plugged", None) is not False

    def _wanted(self, live: int, config: KeepAwakeConfig, now: float) -> tuple[bool, str]:
        if live > 0:
            self._zero_since = None
        elif self._last_live > 0:
            self._zero_since = now
        self._last_live = live
        if config.when == "off":
            return False, SETTING_OFF
        if config.when == "sessions":
            lingering = self._zero_since is not None and now - self._zero_since < LINGER_SECONDS
            if live <= 0 and not lingering:
                return False, NO_SESSION
            head = _sessions(max(live, 0))
        else:
            head = "always"
        on_power = self._on_power()
        if not on_power and config.power == "ac":
            return False, ON_BATTERY
        return True, f"{head}, on {'power' if on_power else 'battery'}"

    def _argv(self, config: KeepAwakeConfig) -> list[str]:
        display = ["-d"] if config.display == "on" else []
        return [self._caffeinate or CAFFEINATE, "-i", *display, "-w", str(self._agent_pid)]

    def _start(self, argv: list[str], now: float) -> None:
        if self._not_before is not None and now < self._not_before:
            return
        self._started_at = now
        try:
            self._child = self._spawn(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
        except OSError as error:
            if not self._missing:
                log.warning("caffeinate did not start (%s)", type(error).__name__)
            self._missing = True
            self._not_before = now + RESTART_GAP_SECONDS
            return
        self._child_argv = argv
        self._missing = False
        self._not_before = None

    def _reap(self, now: float, config: KeepAwakeConfig) -> None:
        """A child that exited without being asked to is a death."""
        child = self._child
        if child is None or child.poll() is None:
            return
        log.warning("caffeinate exited by itself (exit %s)", child.returncode)
        self._child = None
        self._deaths = [t for t in self._deaths if now - t < DEATH_WINDOW_SECONDS] + [now]
        self._not_before = (self._started_at or now) + RESTART_GAP_SECONDS
        if len(self._deaths) >= DEATHS_TO_GIVE_UP:
            self._gave_up_for = config

    def _end_child(self) -> None:
        child, self._child = self._child, None
        if child is None:
            return
        child.terminate()
        try:
            child.wait(timeout=STOP_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()

    def _state(self, config: KeepAwakeConfig, reason: str) -> dict:
        active = self._child is not None
        if active != self._active:
            self._active = active
            self._since = self._wall()
        if (active, reason) != self._logged:
            self._logged = (active, reason)
            if active:
                log.info("keep awake on: %s", reason)
            else:
                log.info("keep awake off: %s", reason.removeprefix("off: "))
        return {"when": config.when, "power": config.power, "display": config.display,
                "active": active, "since": statefile.utc(self._since),
                "pid": self._child.pid if active else None, "reason": reason}
