"""cswap, the account switcher: its account list, a switch, its version, the prefix that runs
one command on one account, and whether an auto-switch runs on this Mac.

`cswap switch` changes the account of every claude on the Mac; `cswap run <n> --share-history
-- claude ...` runs one claude on account <n> and leaves the Mac's active account as it is.
`--share-history` keeps that claude's transcripts in `~/.claude/projects`, where the chat, the
history list, resume and the fork cut read them. Only the fields the
heartbeat sends survive parsing: `unclaimedCredentials`, every `organization*` key
(which can hold an email) and every other key are dropped here.
"""
import dataclasses
import json
import logging
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import psutil

log = logging.getLogger("wm.cswap")

# The agent whose accounts cswap switches.
AGENT = "claude"
_NAMES = ("cswap", "claude-swap", "claude_swap")
_WINDOWS = ("fiveHour", "sevenDay")
_WINDOW_KEYS = ("pct", "resetsAt")
_VERSION = re.compile(r"\d+\.\d+\.\d+")


class CswapError(Exception):
    pass


class CswapMissing(CswapError):
    """The cswap binary is not installed."""


def run_prefix(binary: str, account: int) -> list[str]:
    """The argv before `claude ...` that runs it on `account`, a number from 1."""
    if type(account) is not int or account < 1:
        raise ValueError("account is not a number from 1")
    return [binary, "run", str(account), "--share-history", "--"]


@dataclass(frozen=True)
class Account:
    number: int
    email: str | None
    alias: str | None
    active: bool
    usage: dict | None
    login_expires_at: str | None


@dataclass(frozen=True)
class Accounts:
    active: int | None
    items: tuple[Account, ...]


def _str(value) -> str | None:
    return value if isinstance(value, str) else None


def _usage(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    usage = {}
    for window in _WINDOWS:
        values = raw.get(window)
        if isinstance(values, dict):
            usage[window] = {key: values[key] for key in _WINDOW_KEYS if key in values}
    return usage


def _account(row) -> Account | None:
    if not isinstance(row, dict):
        return None
    number = row.get("number")
    if type(number) is not int:
        return None
    return Account(number=number, email=_str(row.get("email")), alias=_str(row.get("alias")),
                   active=row.get("active") is True, usage=_usage(row.get("usage")),
                   login_expires_at=_str(row.get("loginExpiresAt")))


def _error_message(data) -> str | None:
    if isinstance(data, dict) and "error" in data:
        error = data["error"]
        message = error.get("message") if isinstance(error, dict) else error
        return str(message or "cswap reported an error")
    return None


def _last_line(text: str | None) -> str | None:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1] if lines else None


def _parse_list(stdout: str) -> Accounts:
    """`cswap list --json`: the object `{activeAccountNumber, accounts}` (0.29.0), or a
    top-level array of account rows."""
    try:
        data = json.loads(stdout)
    except ValueError:
        raise CswapError("cswap list printed no JSON") from None
    message = _error_message(data)
    if message is not None:
        raise CswapError(message)
    if isinstance(data, dict):
        rows, active = data.get("accounts"), data.get("activeAccountNumber")
    else:
        rows, active = data, None
    if not isinstance(rows, list):
        raise CswapError("cswap list printed no accounts")
    items = tuple(a for a in (_account(row) for row in rows) if a is not None)
    if type(active) is not int:
        active = next((a.number for a in items if a.active), None)
    return Accounts(active=active, items=items)


def _process_cmdlines() -> list[list[str]]:
    out = []
    for proc in psutil.process_iter():
        try:
            out.append(proc.cmdline())
        except (psutil.Error, OSError):
            continue
    return out


def _program(argv: list[str]) -> tuple[str, list[str]]:
    """The program a command line runs and its args: the script after an
    interpreter, or the module after `-m`."""
    first = os.path.basename(argv[0])
    if not first.lower().startswith("python"):
        return first, argv[1:]
    for index in range(1, len(argv)):
        item = argv[index]
        if item == "-m":
            return (argv[index + 1], argv[index + 2:]) if index + 1 < len(argv) else ("", [])
        if not item.startswith("-"):
            return os.path.basename(item), argv[index + 1:]
    return first, []


def _menubar_auto_enabled() -> bool:
    path = Path.home() / ".claude-swap-backup" / "menubar_settings.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("auto_switch_enabled") is True


class Cswap:
    def __init__(self, binary: str = "cswap", timeout: float = 30.0,
                 run: Callable = subprocess.run):
        self.binary = binary
        self.timeout = timeout
        self._run = run

    def _call(self, *args: str) -> subprocess.CompletedProcess:
        try:
            return self._run([self.binary, *args], capture_output=True, text=True,
                             timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise CswapError(f"cswap timed out after {self.timeout:g}s") from None
        except FileNotFoundError:
            raise CswapMissing("cswap not installed") from None

    def list(self) -> Accounts:
        result = self._call("list", "--json")
        if result.returncode != 0:
            try:
                message = _error_message(json.loads(result.stdout or ""))
            except ValueError:
                message = None
            raise CswapError(message or _last_line(result.stderr)
                             or f"cswap list exited {result.returncode}")
        return _parse_list(result.stdout)

    def switch(self, number: int) -> None:
        result = self._call("switch", str(number))
        if result.returncode != 0:
            raise CswapError(_last_line(result.stderr) or f"cswap switch exited {result.returncode}")

    def version(self) -> str | None:
        """The first `x.y.z` that `cswap --version` prints; None when cswap is missing,
        times out or prints none."""
        try:
            result = self._call("--version")
        except CswapError:
            return None
        match = _VERSION.search(result.stdout or "")
        return match.group(0) if match else None

    def auto_running(self) -> bool:
        """True when `cswap auto` (not `--once`) runs, or the menubar app runs with its
        auto-switch enabled: it hosts the same engine in a thread, and no cswap
        subcommand reports either."""
        menubar = False
        for argv in _process_cmdlines():
            if not argv:
                continue
            name, rest = _program(argv)
            if name not in _NAMES:
                continue
            if "auto" in rest and "--once" not in rest:
                return True
            if "menubar" in rest:
                menubar = True
        return menubar and _menubar_auto_enabled()


def _window(value) -> dict | None:
    """A usage window as core keeps it: `{pct, resetsAt}`, each a number or string or null."""
    if not isinstance(value, dict):
        return None
    pct, resets = value.get("pct"), value.get("resetsAt")
    return {"pct": pct if isinstance(pct, int | float) and not isinstance(pct, bool) else None,
            "resetsAt": resets if isinstance(resets, str) else None}


def account_list(read: dict) -> list[dict]:
    """Claude's part of the heartbeat's `accounts` from a `heartbeat_accounts` read: `{agent,
    id, label, active, signed_in, usage}` per cswap account, `id` its number, `label` its alias,
    else its email, else "Claude <n>". cswap lists the accounts it holds a login for."""
    out = []
    for row in read.get("accounts") or ():
        if not isinstance(row, dict) or type(row.get("number")) is not int or row["number"] < 1:
            continue
        number = row["number"]
        label = next((row[key] for key in ("alias", "email")
                      if isinstance(row.get(key), str) and row[key]), f"Claude {number}")
        usage = row.get("usage")
        out.append({"agent": AGENT, "id": number, "label": label[:200],
                    "active": row.get("active") is True, "signed_in": True,
                    "usage": {window: _window(usage.get(window)) for window in _WINDOWS}
                    if isinstance(usage, dict) else None})
    return out


def heartbeat_accounts(cswap: Cswap) -> dict | None:
    """`{active, accounts, auto_running}` for the heartbeat, or None when cswap fails; a missing
    cswap raises `CswapMissing`."""
    try:
        accounts = cswap.list()
    except CswapMissing:
        raise
    except CswapError:
        log.info("cswap list failed")
        return None
    return {"active": accounts.active,
            "accounts": [dataclasses.asdict(a) for a in accounts.items],
            "auto_running": cswap.auto_running()}
