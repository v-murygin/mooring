"""Remote access: the system `SleepDisabled` flag held while the owner's setting wants this Mac
reachable with its lid closed, so a start from the panel finds it awake.

Only a closed lid needs it: `caffeinate` (keep awake) cannot stop lid sleep. The flag is set and
cleared with `sudo -n /usr/bin/pmset -a disablesleep 1|0`, which the sudoers rule the Mooring app
installs allows and nothing else does. A marker file records that this agent set it, so the
agent, and the watchdog after an agent that died, clear only a flag Mooring set, never the owner's
own."""
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path

import psutil

from wm_agent import paths, power, watchdog
from wm_agent.config import KeepAwakeConfig

log = logging.getLogger("wm.lidguard")

SUDO = "/usr/bin/sudo"
TIMEOUT_SECONDS = 5
# Back-to-back sessions keep the flag, as keep awake keeps its assertion.
LINGER_SECONDS = 180.0
# A failed sudo is tried again at most this often, so a missing rule is not a sudo every tick.
RETRY_SECONDS = 60.0
# `pmset -g therm` after a thermal warning (unmeasured: a cool Mac prints only "No thermal
# warning level has been recorded").
_THERMAL = re.compile(r"thermal warning level set to (\d+)", re.IGNORECASE)

OFF = "off"
ON = "on"
WAITING = "waiting"            # While sessions run, and none does
PAUSED_BATTERY = "paused_battery"
PAUSED_HOT = "paused_hot"
NEEDS_PERMISSION = "needs_permission"


MARKER = "lid.held"


def marker_path() -> Path:
    return paths.state_dir() / MARKER


def _argv(on: bool) -> list[str]:
    return [SUDO, "-n", power.PMSET, "-a", "disablesleep", "1" if on else "0"]


def release(run=watchdog.run, marker: Path | None = None) -> bool:
    """Clear the flag if this agent set it; True when it is clear (or was never ours)."""
    marker = marker or marker_path()
    if not marker.exists():
        return True
    rc, out = run(_argv(False), timeout=TIMEOUT_SECONDS)
    if rc != 0:
        log.warning("could not let the Mac sleep again: %s", out.strip()[:200])
        return False
    marker.unlink(missing_ok=True)
    log.info("lid sleep allowed again")
    return True


class LidGuard:
    def __init__(self, *, run: Callable = watchdog.run, battery: Callable | None = None,
                 mono: Callable[[], float] = time.monotonic, marker: Path | None = None) -> None:
        self._run = run
        self._battery = battery or psutil.sensors_battery
        self._mono = mono
        self._marker = marker
        self._last_live: float | None = None
        self._failed_at: float | None = None
        self._lid_was_closed = False

    @property
    def marker(self) -> Path:
        return self._marker or marker_path()

    def tick(self, live: int, config: KeepAwakeConfig) -> dict:
        """Hold or clear the flag for this moment; the `remote` object of keep awake's state."""
        now = self._mono()
        if live:
            self._last_live = now
        state = self._wanted(config, now)
        held = self.marker.exists()
        if state == ON:
            if not held:
                state = self._hold(now)
            if state == ON:
                self._darken_on_close()
        elif held and release(self._run, self.marker):
            self._failed_at = None
        return {"mode": config.lid, "battery_floor": int(config.battery_floor), "state": state}

    def stop(self) -> None:
        """The clean stop: the Mac may sleep again."""
        release(self._run, self.marker)

    def _wanted(self, config: KeepAwakeConfig, now: float) -> str:
        if config.lid == "off":
            return OFF
        if config.lid == "sessions" and not (
                self._last_live is not None and now - self._last_live <= LINGER_SECONDS):
            return WAITING
        if self._low_battery(int(config.battery_floor)):
            return PAUSED_BATTERY
        if self._hot():
            return PAUSED_HOT
        return ON

    def _hold(self, now: float) -> str:
        if self._failed_at is not None and now - self._failed_at < RETRY_SECONDS:
            return NEEDS_PERMISSION
        rc, out = self._run(_argv(True), timeout=TIMEOUT_SECONDS)
        if rc != 0:
            if self._failed_at is None:
                log.warning("cannot keep the Mac awake with the lid closed: %s", out.strip()[:200])
            self._failed_at = now
            return NEEDS_PERMISSION
        self._failed_at = None
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.touch()
        log.info("keeping the Mac awake with the lid closed")
        return ON

    def _low_battery(self, floor: int) -> bool:
        try:
            reading = self._battery()
        except Exception:  # noqa: BLE001 - an unreadable battery is no reason to sleep
            return False
        if reading is None or reading.power_plugged or reading.percent is None:
            return False
        return reading.percent < floor

    def _hot(self) -> bool:
        rc, out = self._run([power.PMSET, "-g", "therm"], timeout=TIMEOUT_SECONDS)
        found = _THERMAL.search(out) if rc == 0 else None
        return found is not None and int(found.group(1)) > 0

    def _darken_on_close(self) -> None:
        """The display off once each time the lid closes, so a lit panel does not heat a bag."""
        state = power.sleep_state(run=self._run)
        closed = state is not None and state["lid"] == "closed"
        if closed and not self._lid_was_closed:
            self._run([power.PMSET, "displaysleepnow"], timeout=TIMEOUT_SECONDS)
        self._lid_was_closed = closed
