"""What keeps this Mac awake, or lets it sleep: the power source and pmset's readings.

Read only: every pmset call here prints settings, none changes one."""
import re

import psutil

from wm_agent import watchdog

PMSET = "/usr/bin/pmset"
PMSET_TIMEOUT_SECONDS = 5
# The assertions that keep the system out of idle sleep; display-only ones do not.
SYSTEM_ASSERTIONS = frozenset({"PreventUserIdleSystemSleep", "PreventSystemSleep"})
# `pmset -g` prints `SleepDisabled\t\t0` under "System-wide power settings" (measured on
# macOS 27.2); the `1` form after `pmset disablesleep 1` is not measured yet.
SLEEP_DISABLED = re.compile(r"^\s*SleepDisabled\s+([01])\s*$", re.MULTILINE)

_SECTION = re.compile(r"^(Battery Power|AC Power):\s*$")
_MINUTES = re.compile(r"^\s+(sleep|displaysleep)\s+(\d+)\b")
_HOLDER = re.compile(r"^\s*pid (\d+)\((.*?)\): (?:\[0x[0-9a-fA-F]+\] )?(?:\d+:\d\d:\d\d )?"
                     r"(\w+) named: \"?(.*?)\"?\s*$")
# Our caffeinate runs with `-w <agent pid>` and says so in its Details line.
_ON_BEHALF = re.compile(r"^\s*Details: caffeinate asserting on behalf of Process ID (\d+)\b")
_SOURCES = {"Battery Power": "battery", "AC Power": "ac"}


def parse_custom(text: str) -> dict:
    """`pmset -g custom`: system and display sleep minutes per power source (0 = never). A Mac
    with no battery prints no battery section, so its battery values are None."""
    minutes = {"sleep": {"ac": None, "battery": None},
               "displaysleep": {"ac": None, "battery": None}}
    source = None
    for line in text.splitlines():
        section = _SECTION.match(line)
        if section:
            source = _SOURCES[section.group(1)]
            continue
        if not line.startswith((" ", "\t")):
            source = None
            continue
        value = _MINUTES.match(line)
        if value and source:
            minutes[value.group(1)][source] = int(value.group(2))
    return {"system_sleep_minutes": minutes["sleep"],
            "display_sleep_minutes": minutes["displaysleep"]}


def parse_assertions(text: str, exclude: frozenset[int]) -> list[dict]:
    """`pmset -g assertions`: each process holding a system sleep assertion, once per kind.
    A holder whose pid is in `exclude`, or a caffeinate asserting on behalf of one, is left
    out."""
    found: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        holder = _HOLDER.match(line)
        if holder:
            current = {"pid": int(holder.group(1)), "name": holder.group(2),
                       "assertion": holder.group(3), "named": holder.group(4)}
            if current["assertion"] in SYSTEM_ASSERTIONS and current["pid"] not in exclude:
                found.append(current)
            continue
        behalf = _ON_BEHALF.match(line)
        if behalf and current is not None and int(behalf.group(1)) in exclude:
            found = [row for row in found if row is not current]
    unique: list[dict] = []
    for row in found:
        if not any(row["pid"] == u["pid"] and row["assertion"] == u["assertion"]
                   and row["named"] == u["named"] for u in unique):
            unique.append(row)
    return unique


def parse_sleep_disabled(text: str) -> bool | None:
    """The `SleepDisabled` line of `pmset -g`; None when it is not there."""
    match = SLEEP_DISABLED.search(text)
    return None if match is None else match.group(1) == "1"


def _pmset(run, *args: str) -> str | None:
    rc, out = run([PMSET, *args], timeout=PMSET_TIMEOUT_SECONDS)
    return out if rc == 0 else None


def _battery(battery) -> dict:
    try:
        reading = (battery or psutil.sensors_battery)()
    except Exception:  # noqa: BLE001 - an unreadable battery is an unknown source
        return {"source": None, "battery_percent": None, "is_laptop": None}
    if reading is None:
        return {"source": "ac", "battery_percent": None, "is_laptop": False}
    plugged = reading.power_plugged
    return {"source": None if plugged is None else ("ac" if plugged else "battery"),
            "battery_percent": None if reading.percent is None else round(reading.percent),
            "is_laptop": True}


def facts(*, run=watchdog.run, battery=None, exclude_pids: frozenset[int] = frozenset()) -> dict:
    """The `power` object of `wm status`. A pmset call that fails leaves its fields None."""
    custom = _pmset(run, "-g", "custom")
    sleep = parse_custom(custom) if custom is not None else None
    assertions = _pmset(run, "-g", "assertions")
    settings = _pmset(run, "-g")
    return {
        **_battery(battery),
        "system_sleep_minutes": sleep and sleep["system_sleep_minutes"],
        "display_sleep_minutes": sleep and sleep["display_sleep_minutes"],
        "holders": None if assertions is None else parse_assertions(assertions, exclude_pids),
        "sleep_disabled": None if settings is None else parse_sleep_disabled(settings),
    }


IOREG = "/usr/sbin/ioreg"
IOREG_TIMEOUT_SECONDS = 5
# IOPMrootDomain's properties, one `"Key" = Value` per line (measured on macOS 27.2).
_ROOT_DOMAIN = ("-n", "IOPMrootDomain", "-r", "-d", "1")
_PROPERTY = re.compile(r'^\s*"([^"]+)" = (.+?)\s*$')
# The graphics bit of `System Capabilities`: a full wake has it (15 measured), a dark wake
# (Power Nap, a maintenance or sleep service wake) runs without it.
CAPABILITY_GRAPHICS = 0x2


def parse_sleep_state(text: str) -> dict:
    """The heartbeat's `power` object from `ioreg -n IOPMrootDomain -r -d 1`: whether the lid is
    closed (None on a Mac without one), whether system sleep is disabled, and whether this is a
    dark wake. A key that is not there is None."""
    props = {}
    for line in text.splitlines():
        found = _PROPERTY.match(line)
        if found:
            props[found.group(1)] = found.group(2)

    def flag(key: str) -> bool | None:
        value = props.get(key)
        return None if value not in ("Yes", "No") else value == "Yes"

    capabilities = props.get("System Capabilities")
    dark = None if capabilities is None or not capabilities.isdigit() else (
        not int(capabilities) & CAPABILITY_GRAPHICS)
    lid = flag("AppleClamshellState")
    return {"lid": None if lid is None else ("closed" if lid else "open"),
            "sleep_disabled": flag("SleepDisabled"), "dark_wake": dark}


def sleep_state(*, run=watchdog.run) -> dict | None:
    """The heartbeat's `power` object, or None when ioreg fails."""
    rc, out = run([IOREG, *_ROOT_DOMAIN], timeout=IOREG_TIMEOUT_SECONDS)
    return parse_sleep_state(out) if rc == 0 else None
