"""`status.json`: what the running agent knows about itself, for the Mac app.

Every note is a memory update under one lock and never waits on a network call; the
daemon's alive loop writes the file every few seconds, and a change the app shows at once
(the pane set, an open request, the panel socket, keep-awake) is written within a second,
never more than once a second. Session titles, folders, prompts and origins never enter it.
"""
import http
import logging
import math
import os
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import agents_probe, cli, handoff, paths, statefile
from wm_agent.config import AgentConfig, Credentials
from wm_agent.tmux import PaneInfo

log = logging.getLogger("wm.status")

# The least time between two writes that a change asks for.
MIN_WRITE_GAP_SECONDS = 1.0
DETAIL_MAX_CHARS = 200

_URL_TAIL = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s?#]*)[?#]\S*", re.IGNORECASE)
_HEADER = re.compile(r"\b(?:x-[\w-]+|authorization|proxy-authorization|cookie|set-cookie)\s*:",
                     re.IGNORECASE)


def clean_detail(text: str | None) -> str | None:
    """The first line, cut before any header, with no URL query or fragment, at most
    DETAIL_MAX_CHARS long."""
    if text is None:
        return None
    line = text.splitlines()[0] if text else ""
    header = _HEADER.search(line)
    if header is not None:
        line = line[:header.start()]
    return _URL_TAIL.sub(r"\1", line).strip()[:DETAIL_MAX_CHARS]


def http_failure(status: int) -> tuple[str, str]:
    """`(reason, detail)` for a non-2xx answer from core."""
    try:
        line = f"HTTP {status} {http.HTTPStatus(status).phrase}"
    except ValueError:
        line = f"HTTP {status}"
    return ("refused" if status in (401, 403) else f"http_{status}"), line


def _utc(ts: float | None) -> str | None:
    return None if ts is None else statefile.utc(ts)


def _instant(value) -> str | None:
    """A time cswap printed, as UTC with seconds and `Z`; None when it does not parse or
    names no zone."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return None if parsed.tzinfo is None else statefile.utc(parsed.timestamp())


def _window(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    pct = raw.get("pct")
    known = isinstance(pct, int | float) and not isinstance(pct, bool) and math.isfinite(pct)
    return {"pct": pct if known else None, "resetsAt": _instant(raw.get("resetsAt"))}


def _account(raw: dict) -> dict:
    """One account with every key of the contract: an unknown value is null."""
    usage = raw.get("usage")
    return {"number": raw.get("number"), "email": raw.get("email"), "alias": raw.get("alias"),
            "active": raw.get("active") is True,
            "usage": None if not isinstance(usage, dict) else {
                "fiveHour": _window(usage.get("fiveHour")),
                "sevenDay": _window(usage.get("sevenDay"))},
            "login_expires_at": _instant(raw.get("login_expires_at"))}


class LocalStatus:
    def __init__(self, creds: Credentials, config: AgentConfig, *, path: Path | None = None,
                 wall: Callable[[], float] = time.time, pid: int | None = None,
                 version: str | None = None, launcher_pid: int | None = None) -> None:
        self._path = path or paths.status_path()
        self._wall = wall
        self._pid = pid if pid is not None else os.getpid()
        self._launcher_pid = launcher_pid
        self._version = version or cli.agent_version()
        self._started_at = wall()
        self._machine_id = creds.machine_id
        self._server = creds.server
        self._roots = [str(root.expanduser()) for root in config.roots]
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._machine_name: str | None = None
        self._core_ok_at: float | None = None
        self._core_failing_since: float | None = None
        self._core_reason: str | None = None
        self._core_detail: str | None = None
        self._panel_open = False
        self._panel_since: float | None = None
        self._panel_error: str | None = None
        self._sessions: list[dict] = []
        self._cswap: dict | None = None
        self._agents: list[dict] = []
        self._accounts: list[dict] = []
        self._cswap_version: str | None = None
        self._keep_awake: dict | None = None
        self._stuck: list[str] = []
        self._written: float | None = None
        self._timer: threading.Timer | None = None
        self._closed = False
        self._write_error: str | None = None

    # --- notes --------------------------------------------------------------------------

    def note_beat(self, ok: bool, reason: str | None = None, detail: str | None = None) -> None:
        now = self._wall()
        with self._lock:
            if ok:
                self._core_ok_at = now
                self._core_failing_since = self._core_reason = self._core_detail = None
                return
            if self._core_failing_since is None:
                self._core_failing_since = now
            self._core_reason = reason
            self._core_detail = clean_detail(detail)

    def note_panel(self, open: bool, error: str | None = None) -> None:
        now = self._wall()
        with self._lock:
            before = (self._panel_open, self._panel_error)
            if open != self._panel_open or self._panel_since is None:
                self._panel_since = now
            self._panel_open = open
            self._panel_error = None if open else error
            changed = before != (self._panel_open, self._panel_error)
        if changed:
            self._changed()

    def note_panes(self, panes: list[PaneInfo], waiting: Callable[[int], bool]) -> None:
        rows = [{"id": p.session_id, "generation": p.generation, "alive": not p.dead,
                 "waiting": not p.dead and waiting(p.session_id),
                 "created_at": _utc(p.created_at)}
                for p in sorted(panes, key=lambda p: p.session_id, reverse=True)]
        with self._lock:
            changed = rows != self._sessions
            self._sessions = rows
        if changed:
            self._changed()

    def note_cswap(self, value: dict | None, version: str | None) -> None:
        """A cswap read that worked; a failed one (None) keeps the last good read."""
        if value is None:
            return
        cswap = {"read_at": self._wall(), "active": value.get("active"),
                 "auto_running": value.get("auto_running") is True,
                 "accounts": [_account(row) for row in value.get("accounts") or ()
                              if isinstance(row, dict)]}
        with self._lock:
            self._cswap = cswap
            self._cswap_version = version

    def note_agents(self, entries: list[dict]) -> None:
        """The catalog as the heartbeat has it: per agent its version, whether it is signed in,
        how many models it offers, and its minimum version."""
        rows = []
        for entry in entries:
            agent, version = entry.get("agent"), entry.get("version")
            if not isinstance(agent, str):
                continue
            version = version if isinstance(version, str) else None
            models = entry.get("models")
            rows.append({"agent": agent, "version": version,
                         "signed_in": entry.get("signed_in") is True,
                         "models": len(models) if isinstance(models, list) else 0,
                         **agents_probe.minimum(agent, version)})
        with self._lock:
            self._agents = rows

    def note_accounts(self, accounts: list[dict]) -> None:
        """The heartbeat's `accounts`: `{agent, id, label, active, signed_in, usage}` for every
        agent's account. A usage window goes through the cleanup of the `cswap` block, so a time
        cswap wrote without seconds reads as a time the Mac app decodes."""
        rows = []
        for row in accounts:
            usage = row.get("usage")
            rows.append({**row, "usage": None if not isinstance(usage, dict) else {
                "fiveHour": _window(usage.get("fiveHour")),
                "sevenDay": _window(usage.get("sevenDay"))}})
        with self._lock:
            self._accounts = rows

    def note_machine_name(self, name: str | None) -> None:
        with self._lock:
            self._machine_name = name

    def note_keep_awake(self, state: dict) -> None:
        with self._lock:
            changed = state != self._keep_awake
            self._keep_awake = dict(state)
        if changed:
            self._changed()

    def sessions_live(self) -> int:
        with self._lock:
            return sum(1 for row in self._sessions if row["alive"])

    # --- the file -----------------------------------------------------------------------

    def snapshot(self, stuck: list[str]) -> dict:
        handoffs = self._handoffs()
        with self._lock:
            return self._snapshot(stuck, handoffs)

    def _handoffs(self) -> list[dict]:
        """Read outside `_lock`: a note never waits on the disk."""
        return handoff.pending(datetime.fromtimestamp(self._wall(), UTC))

    def _snapshot(self, stuck: list[str], handoffs: list[dict]) -> dict:
        cswap = None
        if self._cswap is not None:
            cswap = {**self._cswap, "read_at": _utc(self._cswap["read_at"])}
        return {
            "v": 1,
            "written_at": _utc(self._wall()),
            "agent_version": self._version,
            "pid": self._pid,
            "launcher_pid": self._launcher_pid,
            "started_at": _utc(self._started_at),
            "machine_id": self._machine_id,
            "machine_name": self._machine_name,
            "server": self._server,
            "stuck": list(stuck),
            "core": {"last_ok_at": _utc(self._core_ok_at),
                     "failing_since": _utc(self._core_failing_since),
                     "reason": self._core_reason, "detail": self._core_detail},
            "panel": {"open": self._panel_open, "since": _utc(self._panel_since),
                      "last_error": self._panel_error},
            "sessions": [dict(row) for row in self._sessions],
            "sessions_live": sum(1 for row in self._sessions if row["alive"]),
            "sessions_waiting": sum(1 for row in self._sessions if row["waiting"]),
            "handoffs": handoffs,
            "agents": [dict(row) for row in self._agents],
            "accounts": [dict(row) for row in self._accounts],
            "cswap": cswap,
            "cswap_version": self._cswap_version,
            "roots": list(self._roots),
            "keep_awake": None if self._keep_awake is None else dict(self._keep_awake),
        }

    def write(self, stuck: list[str]) -> None:
        self._write(list(stuck))

    def clear_leftovers(self) -> None:
        """Remove the temps a killed write left beside the file."""
        statefile.clear_leftovers(self._path)

    def remove(self) -> None:
        """The clean stop: no write after this one recreates the file."""
        with self._write_lock:
            with self._lock:
                self._closed = True
                timer, self._timer = self._timer, None
            if timer is not None:
                timer.cancel()
            try:
                self._path.unlink(missing_ok=True)
            except OSError as error:
                log.warning("could not remove the status file (%s)", type(error).__name__)

    def _changed(self) -> None:
        with self._lock:
            if self._timer is not None or self._closed:
                return
            delay = 0.0 if self._written is None else max(
                0.0, self._written + MIN_WRITE_GAP_SECONDS - time.monotonic())
            timer = threading.Timer(delay, self._write, kwargs={"from_timer": True})
            timer.daemon = True
            self._timer = timer
        timer.start()

    def _write(self, stuck: list[str] | None = None, *, from_timer: bool = False) -> None:
        """The snapshot and the file write share `_write_lock`, so an older snapshot never
        lands after a newer one; a note waits only on `_lock`, never on the disk."""
        with self._write_lock:
            handoffs = self._handoffs()
            with self._lock:
                if from_timer:
                    self._timer = None
                if self._closed:
                    return
                if stuck is None:
                    stuck = self._stuck
                self._stuck = stuck
                self._written = time.monotonic()
                payload = self._snapshot(stuck, handoffs)
            try:
                statefile.write_json(self._path, payload)
            except (OSError, TypeError, ValueError) as error:
                # an OSError's strerror is the errno's text; any other message may quote a value
                text = type(error).__name__
                if isinstance(error, OSError):
                    text += f" ({error.strerror or 'no detail'})"
                if text != self._write_error:
                    log.warning("could not write the status file: %s", text)
                    self._write_error = text
                return
            if self._write_error is not None:
                log.info("the status file is written again")
                self._write_error = None
