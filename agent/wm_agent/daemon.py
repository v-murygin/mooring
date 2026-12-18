"""The agent daemon: the claim loop, the heartbeat with its tmux snapshot, the
pane monitor and the alive rule.

Every loop talks to core with `retry=False` and backs off on its own, waiting in
steps of at most 5 s that each mark progress, so no loop sits inside a hidden
retry ladder past its alive bound. The alive file is touched only while every
long-lived thread made progress within its bound: a hung thread stops it, and
the watchdog restarts the agent.
"""
import logging
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from wm_agent import agents_probe, cli, cswap, handoff, hook, launcher, paths, procs, spool, tmux
from wm_agent.adapters import acp_profiles, codex_launch, registry
from wm_agent.channel import BACKOFF_CAP_SECONDS, backoff_delays
from wm_agent.config import AgentConfig, load_disabled_agents, load_keep_awake
from wm_agent.http import CoreClient, CoreUnreachable
from wm_agent.keepawake import KeepAwake
from wm_agent.lidguard import LidGuard
from wm_agent.localstatus import LocalStatus, http_failure
from wm_agent.session_map import Entry, SessionMap, rebuilt
from wm_agent.tmux import PaneInfo
from wm_agent.types import CommandResult

log = logging.getLogger("wm.daemon")

# The longest a loop waits without marking progress.
PROGRESS_STEP_SECONDS = 5.0
# The least time from one claim to the next: a core (or a proxy) that answers at once
# instead of long-polling must not turn the claim loop into a busy loop.
CLAIM_MIN_INTERVAL_SECONDS = 1.0
REFUSED = "machine token refused - re-pair this Mac"


def utcnow() -> datetime:
    return datetime.now(UTC)


def _mtime_ns(path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


@dataclass(frozen=True)
class Timings:
    heartbeat: float = 15.0
    panes: float = 3.0
    claim_wait: int = 25
    claim_timeout: float = 35.0
    accounts: float = 60.0
    folders: float = 300.0
    ack_linger: float = 600.0
    alive: float = 5.0
    result_retry: float = 120.0
    flush: float = 10.0
    # How long a beat waits for an accounts read it started; a slower cswap lands on a
    # later beat.
    accounts_wait: float = 2.0
    attachments_sweep: float = 3600.0
    # How often the machine's name is read again for the status file.
    whoami: float = 600.0
    # How often core's external rows are listed again while an external pid is tracked.
    external_relist: float = 60.0
    # How often each live session's pull request is read with gh.
    prs: float = 120.0


# The built-in long-lived threads and how long each may go without progress.
THREAD_BOUNDS = {"claim": 90.0, "heartbeat": 90.0, "panes": 30.0, "forwarder": 90.0,
                 "external": 30.0}


@dataclass(frozen=True)
class ExtraThread:
    """A long-lived thread beyond the built-in ones. `run(stop, on_progress)` calls
    `on_progress()` at least once per `bound / 3` seconds while healthy, idle included."""
    name: str
    bound: float
    run: Callable[[threading.Event, Callable[[], None]], None]


class SpoolForwarder(Protocol):
    def flush(self, deadline: float) -> bool: ...
    def run(self, stop: threading.Event, on_progress: Callable[[], None] | None = None) -> None: ...
    def acked(self, event_id: str) -> bool: ...


class ExternalSessions(Protocol):
    def tracking(self) -> bool: ...
    def recheck_on_connect(self) -> None: ...
    def run(self, stop: threading.Event, on_progress: Callable[[], None] | None = None) -> None: ...


@dataclass
class Components:
    client: CoreClient
    handlers: Mapping[str, Callable[[dict], CommandResult]]
    panes: Callable[[], list[PaneInfo] | None]
    session_map: SessionMap
    forwarder: SpoolForwarder
    external: ExternalSessions
    startup_check: Callable[[datetime], None]
    accounts: Callable[[], dict | None]
    folders: Callable[[], list[str]]
    cswap_version: Callable[[], str | None]
    config: AgentConfig
    extra_threads: Sequence[ExtraThread]
    # The attachments sweep (`Attachments.sweep`), run by the pane monitor every
    # `Timings.attachments_sweep` seconds with the wall clock.
    attachments_sweep: Callable[[float], object] | None = None
    status: LocalStatus | None = None
    keep_awake: KeepAwake | None = None
    lid_guard: LidGuard | None = None
    # The launcher this agent was started through (`launcher.take_pid`), or None.
    launcher_pid: int | None = None
    # The heartbeat's `power` object (`power.sleep_state`), so core can tell a Mac asleep from
    # one that is gone; None leaves it out of the beat.
    sleep_state: Callable[[], dict | None] | None = None
    # Each live pane's pull request (`prs.PrReader.read`): `{session id: value or None}`, a
    # failed lookup absent; None leaves `prs` out of the beat.
    prs: Callable[[list[PaneInfo]], dict[int, dict | None]] | None = None
    # `Runtime.attach`, for a pane the map lacked; None attaches nothing.
    attach: Callable[[Entry], None] | None = None
    # `Runtime.waiting`: whether a session has an open request; None counts none as waiting.
    waiting: Callable[[int], bool] | None = None
    # The models each agent reported (`agents_probe.Catalog.current`), read from memory on
    # every beat; None, or an empty list, leaves `agents` out of the beat.
    agents: Callable[[], list[dict]] | None = None
    # The Codex accounts' last read (`codex_accounts.CodexAccounts.current`), read from memory
    # on every beat: None until the first read, and None leaves Codex out of `accounts`.
    codex_accounts: Callable[[], list[dict] | None] | None = None


@dataclass
class _End:
    """A `wm.ended` this process spooled for a dead pane, until the pane is gone."""
    event_id: str
    acked_at: float | None = None


class Daemon:
    def __init__(self, components: Components, now: Callable[[], datetime] = utcnow,
                 timings: Timings = Timings(),
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self._c = components
        self._now = now
        self._t = timings
        self._mono = monotonic
        self._stop = threading.Event()
        self._bounds = {**THREAD_BOUNDS, **{x.name: x.bound for x in components.extra_threads}}
        # Every watched name is registered now: a thread that never reports is stuck
        # once its bound has passed.
        started = monotonic()
        self._progress = dict.fromkeys(self._bounds, started)
        self._progress_lock = threading.Lock()
        self._stuck: list[str] = []
        # claim loop
        self._claim_ladder = backoff_delays()
        self._claim_delay = 0.0
        self._refused = False
        # heartbeat
        self._reconnect_pending = True
        self._external_listed_at: float | None = None
        self._beat_failing = False
        self._accounts_reread = False
        self._accounts_read_at: float | None = None
        self._accounts_sent: list[dict] | None = None
        self._accounts_unsent: list[dict] | None = None
        # Claude's accounts from the last cswap read that worked ([] once cswap is missing),
        # and whether cswap's automatic switch runs; None before a read that worked, when
        # Claude's accounts are left out of the beat.
        self._claude_accounts: list[dict] | None = None
        self._auto_switch: bool | None = None
        self._cswap_version: str | None = None
        self._accounts_reader: threading.Thread | None = None
        self._accounts_read: tuple[dict | None, str | None, bool] | None = None
        self._accounts_read_lock = threading.Lock()
        self._agents_sent: list[dict] | None = None
        self._folders_read_at: float | None = None
        self._folders_sent: list[str] | None = None
        self._folders_unsent: list[str] | None = None
        self._whoami_reader: threading.Thread | None = None
        self._whoami_ok_at: float | None = None
        self._prs_read_at: float | None = None
        self._prs_reader: threading.Thread | None = None
        self._prs_read: dict[int, dict | None] | None = None
        self._prs_read_lock = threading.Lock()
        # what core accepted, and what differs from it and waits for a beat that lands
        self._prs_sent: dict[int, dict | None] = {}
        self._prs_unsent: dict[int, dict | None] = {}
        # pane monitor
        self._ends: dict[tuple[int, int | None], _End] = {}
        self._swept_at: float | None = None
        # keep-awake: the `[keep_awake]` table, read again when config.toml's mtime changes.
        # No stamp yet: an edit after `load_config()` and before this line is read on the
        # first tick, since stamping the file now would match its post-edit mtime.
        self._keep_awake = components.config.keep_awake
        self._config_stamp: int | None = None
        self._keep_awake_error: str | None = None
        # a marker left by a switch while no daemon ran is stale: the first read follows anyway
        paths.accounts_reread_path().unlink(missing_ok=True)

    # --- progress and the alive rule ------------------------------------------------------

    def progress(self, name: str) -> None:
        with self._progress_lock:
            self._progress[name] = self._mono()

    def alive_once(self) -> bool:
        if launcher.orphaned(self._c.launcher_pid):
            # launchd has started the job again next to this process, or is about to
            log.warning("launcher gone, exiting")
            self._stop.set()
            return False
        now = self._mono()
        with self._progress_lock:
            stuck = sorted(name for name, bound in self._bounds.items()
                           if now - self._progress[name] > bound)
        if stuck != self._stuck:
            if stuck:
                log.warning("no progress within its bound: %s", ", ".join(stuck))
            else:
                log.info("every thread is making progress again")
            self._stuck = stuck
        self._tick_accounts_marker()
        self._tick_keep_awake()
        self._tick_external_relist()
        if self._c.status is not None:
            self._c.status.write(stuck)
        if stuck:
            return False
        path = paths.alive_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        except OSError as error:
            log.warning("could not touch the alive file (%s)", type(error).__name__)
            return False
        return True

    def _tick_accounts_marker(self) -> None:
        """`mooring accounts switch` leaves a marker: the next beat reads cswap again."""
        try:
            paths.accounts_reread_path().unlink()
        except OSError:
            return
        self._accounts_reread = True

    def _tick_external_relist(self) -> None:
        """Core's external rows are listed again every `Timings.external_relist` seconds,
        whether or not a pid is tracked: core may have given a row a new generation or put it
        back after a Continue in panel that did not take, and the tracker takes the listed one
        or reports its dead pid. A failed read waits for the next period."""
        now = self._mono()
        if self._external_listed_at is not None \
                and now - self._external_listed_at < self._t.external_relist:
            return
        self._external_listed_at = now
        try:
            self._c.external.recheck_on_connect()
        except Exception as error:  # noqa: BLE001 - the alive rule must not depend on core
            log.warning("external re-list failed (%s)", type(error).__name__)

    def _tick_keep_awake(self) -> None:
        awake, status = self._c.keep_awake, self._c.status
        if awake is None or status is None:
            return
        try:
            stamp = _mtime_ns(paths.config_path())
            if stamp != self._config_stamp:
                self._config_stamp = stamp
                self._keep_awake = load_keep_awake()
            live = status.sessions_live()
            state = awake.tick(live, self._keep_awake)
            if self._c.lid_guard is not None:
                state = {**state, "remote": self._c.lid_guard.tick(live, self._keep_awake)}
            status.note_keep_awake(state)
        except Exception as error:  # noqa: BLE001 - keep-awake must not end the alive loop
            text = type(error).__name__
            if text != self._keep_awake_error:
                log.warning("keep awake tick raised %s", text)
                self._keep_awake_error = text
            return
        self._keep_awake_error = None

    # --- claim loop -----------------------------------------------------------------------

    def claim_once(self) -> None:
        """One long-poll. Leaves the wait before the next one in `_claim_delay`."""
        self.progress("claim")
        began = self._mono()
        try:
            status, body = self._c.client.request(
                "POST", f"/api/machine/commands/claim?wait={self._t.claim_wait}", {},
                retry=False, timeout=self._t.claim_timeout)
        except CoreUnreachable as error:
            log.debug("claim: core unreachable (%s)", error)
            self._claim_delay = next(self._claim_ladder)
            return
        finally:
            self.progress("claim")
        if status in (401, 403):
            if not self._refused:
                log.error(REFUSED)
                self._refused = True
            self._note_core(False, *http_failure(status))
            self._claim_delay = BACKOFF_CAP_SECONDS
            return
        if status != 200:
            log.debug("claim: HTTP %d", status)
            self._claim_delay = next(self._claim_ladder)
            return
        self._refused = False
        self._claim_ladder = backoff_delays()
        command = body.get("command")
        # The minimum applies only to an empty answer: a queued burst is claimed back to back.
        self._claim_delay = 0.0 if isinstance(command, dict) else max(
            0.0, CLAIM_MIN_INTERVAL_SECONDS - (self._mono() - began))
        if isinstance(command, dict):
            threading.Thread(target=self._run_command, args=(command,),
                             name=f"wm-command-{command.get('type')}", daemon=True).start()

    def _run_command(self, command: dict) -> None:
        command_id, kind = command["id"], command.get("type")
        args = (command.get("args") or {}) | {"command_id": command_id,
                                              "session_id": command.get("session_id")}
        handler = self._c.handlers.get(kind)
        if handler is None:
            result = CommandResult("failed", f"unknown command type {kind}")
        else:
            try:
                result = handler(args)
            except Exception as error:  # noqa: BLE001 - a failing handler still posts a result
                log.warning("command %s (%s) raised %s", command_id, kind, type(error).__name__)
                result = CommandResult("failed", f"handler raised {type(error).__name__}")
        if kind == "switch_account":  # a start on an account runs `cswap run`: nothing moves
            self._accounts_reread = True
        self._post_result(command_id, kind, result)
        if kind == "resume" and (result.data or {}).get("external_stopped") is False:
            # core puts the row back as a live external one at the failed resume's generation:
            # the next beat lists the rows again, after core has this result
            self._reconnect_pending = True

    def _post_result(self, command_id: str, kind: str | None, result: CommandResult) -> None:
        body = {"status": result.status, "detail": result.detail, "data": result.data}
        deadline = self._mono() + self._t.result_retry
        ladder = backoff_delays()
        while True:
            try:
                status, _ = self._c.client.request(
                    "POST", f"/api/machine/commands/{command_id}/result", body, retry=False)
            except CoreUnreachable:
                status = None
            if status is not None and status < 500:
                if status >= 300:
                    log.warning("result for command %s (%s) refused: HTTP %d",
                                command_id, kind, status)
                return
            delay = next(ladder)
            if self._mono() + delay > deadline or self._stop.wait(delay):
                log.warning("result for command %s (%s) lost after %.0f s",
                            command_id, kind, self._t.result_retry)
                return

    # --- heartbeat ------------------------------------------------------------------------

    def heartbeat_once(self) -> bool:
        """One beat. Every snapshot follows a flush of the spool, so after an outage
        core sees the agent's own end events before a snapshot that omits the session."""
        self.progress("heartbeat")
        self._read_machine_name()
        if self._reconnect_pending:
            try:
                self._c.external.recheck_on_connect()
                self._reconnect_pending = False
            except Exception as error:  # noqa: BLE001 - a failed re-check stays pending
                log.warning("external re-check failed (%s)", type(error).__name__)
        flushed = self._c.forwarder.flush(self._mono() + self._t.flush)
        self.progress("heartbeat")
        panes = self._c.panes() if flushed else None
        sessions = None if panes is None else [
            {"session_id": p.session_id, "generation": p.generation, "pane_dead": p.dead,
             "exit_status": p.dead_status, "pane_pid": p.pane_pid} for p in panes]
        self._read_accounts()
        self._read_folders()
        self._read_prs(panes)
        body = {
            "agent_version": cli.agent_version(),
            "cswap_version": self._cswap_version,
            "pid": os.getpid(),
            "boot_time": procs.boot_time().isoformat(),
            "roots": [str(root.expanduser()) for root in self._c.config.roots],
            "sessions": sessions,
        }
        if self._accounts_unsent is not None:
            body["accounts"] = self._accounts_unsent
        if self._c.agents is not None:
            agents = self._with_live_state(self._c.agents())
            if self._c.status is not None:
                self._c.status.note_agents(agents)
            # an empty catalog (no answer yet, a lost cache) never overwrites core's last list
            if agents and agents != self._agents_sent:
                body["agents"] = agents
        if self._folders_unsent is not None:
            body["recent_folders"] = self._folders_unsent
        if self._c.sleep_state is not None:
            body["power"] = self._c.sleep_state()
        sent_prs = dict(self._prs_unsent)
        if sent_prs:
            body["prs"] = {str(sid): value for sid, value in sent_prs.items()}
        try:
            status, answer = self._c.client.request("POST", "/api/machine/heartbeat", body,
                                                    retry=False)
            failure = None if 200 <= status < 300 else f"HTTP {status}"
            if failure is not None:
                self._note_core(False, *http_failure(status))
        except CoreUnreachable as error:
            failure = f"unreachable ({error})"
            self._note_core(False, "unreachable", str(error))
        self.progress("heartbeat")
        if failure is not None:
            if not self._beat_failing:
                log.warning("heartbeat failed: %s", failure)
            self._beat_failing = True
            self._reconnect_pending = True
            return False
        self._note_core(True)
        name = answer.get("name") if isinstance(answer, dict) else None
        if isinstance(name, str) and self._c.status is not None:
            self._c.status.note_machine_name(name)
        if self._beat_failing:
            log.info("heartbeat delivered again")
        self._beat_failing = False
        if "accounts" in body:
            self._accounts_sent, self._accounts_unsent = body["accounts"], None
        if "agents" in body:
            self._agents_sent = body["agents"]
        if "recent_folders" in body:
            self._folders_sent, self._folders_unsent = body["recent_folders"], None
        self._prs_sent.update(sent_prs)
        for sid in sent_prs:
            self._prs_unsent.pop(sid, None)
        return True

    def _note_core(self, ok: bool, reason: str | None = None, detail: str | None = None) -> None:
        if self._c.status is not None:
            self._c.status.note_beat(ok, reason, detail)

    def _read_machine_name(self) -> None:
        """The panel's name for this machine, for the status file only, on a reader thread of
        its own; read again `Timings.whoami` after a read that worked, at the next beat after
        one that did not."""
        reader = self._whoami_reader
        if self._c.status is None or (reader is not None and reader.is_alive()):
            return
        if not self._due(self._whoami_ok_at, self._t.whoami):
            return
        reader = threading.Thread(target=self._whoami_once, name="wm-whoami", daemon=True)
        self._whoami_reader = reader
        reader.start()

    def _whoami_once(self) -> None:
        try:
            status, body = self._c.client.request("GET", "/api/machine/whoami", retry=False)
        except CoreUnreachable:
            return
        name = body.get("name") if status == 200 and isinstance(body, dict) else None
        if isinstance(name, str):
            self._whoami_ok_at = self._mono()
            self._c.status.note_machine_name(name)

    def _due(self, read_at: float | None, period: float) -> bool:
        return read_at is None or self._mono() - read_at >= period

    def _read_accounts(self) -> None:
        """cswap runs on a reader thread of its own: a hung cswap (30 s per call) must
        not stretch a beat past the panel's online window. A beat that starts a read
        waits `accounts_wait` for it; one still in flight is never waited on again. The beat's
        `accounts` is one list for every agent: Claude's from the last cswap read, then the
        Codex accounts' last read, sent when it differs from the list core last took. A cswap
        read that failed changes nothing: Claude's accounts stay as the last read that worked
        left them, and before any worked they are left out, so the other agents' accounts still
        go; a cswap that is not installed has none. A beat with nothing to list sends nothing."""
        reader = self._accounts_reader
        idle = reader is None or not reader.is_alive()
        if idle and (self._accounts_reread or self._due(self._accounts_read_at, self._t.accounts)):
            self._accounts_reread = False
            self._accounts_read_at = self._mono()
            reader = threading.Thread(target=self._accounts_read_once, name="wm-accounts",
                                      daemon=True)
            self._accounts_reader = reader
            reader.start()
            reader.join(self._t.accounts_wait)
        with self._accounts_read_lock:
            read, self._accounts_read = self._accounts_read, None
        if read is not None:
            value, version, missing = read
            if value is not None:
                self._cswap_version = version
                self._claude_accounts = cswap.account_list(value)
                self._auto_switch = value.get("auto_running") is True
            elif missing:
                self._claude_accounts = []
        codex = self._c.codex_accounts() if self._c.codex_accounts is not None else None
        if self._claude_accounts is None and codex is None:
            return
        value = (self._claude_accounts or []) + (codex or [])
        if self._c.status is not None:
            self._c.status.note_accounts(value)
        self._accounts_unsent = None if value == self._accounts_sent else value

    def _with_live_state(self, agents: list[dict]) -> list[dict]:
        """Each catalog entry with its `min_version`, `below_min` and `enabled` (off in
        `disabled_agents`, read from the file each time), a custom agent's with `custom` and
        its `label`, Claude's with
        `auto_switch: {running}` from the last cswap read, and Codex's with `signed_in` from the
        last read of its first account: the probe asks again only when the version changes, the
        account read every few minutes."""
        codex = self._c.codex_accounts() if self._c.codex_accounts is not None else None
        disabled = load_disabled_agents()
        out = []
        for entry in agents:
            version = entry.get("version")
            entry = {**entry, **agents_probe.minimum(
                entry.get("agent"), version if isinstance(version, str) else None)}
            entry["enabled"] = entry.get("agent") not in disabled
            if registry.is_custom(entry.get("agent")):
                entry["custom"] = True
                entry["label"] = acp_profiles.PROFILES[entry["agent"]].label
            if entry.get("agent") == cswap.AGENT and self._auto_switch is not None:
                entry = {**entry, "auto_switch": {"running": self._auto_switch}}
            elif entry.get("agent") == codex_launch.AGENT and codex:
                entry = {**entry, "signed_in": codex[0]["signed_in"]}
            out.append(entry)
        return out

    def _accounts_read_once(self) -> None:
        missing = False
        try:
            value = self._c.accounts()
            # the version only after a list that worked: a failing cswap costs one timeout
            version = self._c.cswap_version() if value is not None else None
        except cswap.CswapMissing:
            value, version, missing = None, None, True
        except Exception as error:  # noqa: BLE001 - a failed read is retried when due
            log.warning("accounts read failed (%s)", type(error).__name__)
            value, version = None, None
        if self._c.status is not None:
            self._c.status.note_cswap(value, version)
        with self._accounts_read_lock:
            self._accounts_read = (value, version, missing)

    def _read_folders(self) -> None:
        if not self._due(self._folders_read_at, self._t.folders):
            return
        self._folders_read_at = self._mono()
        value = self._c.folders()
        changed = self._folders_sent is None or value != self._folders_sent
        self._folders_unsent = value if changed else None

    def _read_prs(self, panes: list[PaneInfo] | None) -> None:
        """gh runs on a reader thread of its own, never waited on: a read lands on a later
        beat. Only a value that differs from what core accepted waits to be sent."""
        if self._c.prs is None:
            return
        reader = self._prs_reader
        idle = reader is None or not reader.is_alive()
        if idle and panes is not None and self._due(self._prs_read_at, self._t.prs):
            self._prs_read_at = self._mono()
            live = [p for p in panes if not p.dead]
            reader = threading.Thread(target=self._prs_read_once, args=(live,),
                                      name="wm-prs", daemon=True)
            self._prs_reader = reader
            reader.start()
        with self._prs_read_lock:
            read, self._prs_read = self._prs_read, None
        for sid, value in (read or {}).items():
            if sid in self._prs_sent and self._prs_sent[sid] == value:
                self._prs_unsent.pop(sid, None)
            else:
                self._prs_unsent[sid] = value

    def _prs_read_once(self, panes: list[PaneInfo]) -> None:
        try:
            value = self._c.prs(panes)
        except Exception as error:  # noqa: BLE001 - a failed read is retried when due
            log.warning("pull request read failed (%s)", type(error).__name__)
            return
        with self._prs_read_lock:
            self._prs_read = value

    # --- pane monitor ---------------------------------------------------------------------

    def monitor_panes_once(self) -> None:
        self.progress("panes")
        panes = self._c.panes()
        if panes is None:
            return
        if self._c.status is not None:
            self._c.status.note_panes(panes, self._c.waiting or (lambda _: False))
        now = self._now()
        current = {(p.session_id, p.generation) for p in panes}
        for key in [key for key in self._ends if key not in current]:
            del self._ends[key]
        for pane in panes:
            key = (pane.session_id, pane.generation)
            if pane.dead and key not in self._ends:
                pid = self._dead_pid(pane)
                self._ends[key] = _End(self._spool_end(pane, pid, now))
        stopped = {(p.session_id, p.generation) for p in panes if p.stopped}
        reaping = set()
        for (session_id, generation), end in self._ends.items():
            if end.acked_at is None:
                if not self._c.forwarder.acked(end.event_id):
                    continue
                end.acked_at = self._mono()
            # core has the end: a handoff of this generation is ready for `mooring continue`
            handoff.publish(session_id, generation or 0)
            # A crash's last screen stays a while; an owner's stop leaves nothing to read,
            # so its pane goes at the ack.
            linger = 0.0 if (session_id, generation) in stopped else self._t.ack_linger
            if self._mono() - end.acked_at < linger:
                continue
            reaping.add(session_id)
            self._reap(session_id, generation)
        self._c.startup_check(self._now())
        self._repair_map(panes, reaping, now)
        self._sweep_attachments()

    def _sweep_attachments(self) -> None:
        sweep = self._c.attachments_sweep
        if sweep is None or not self._due(self._swept_at, self._t.attachments_sweep):
            return
        self._swept_at = self._mono()
        try:
            sweep(time.time())
        except Exception as error:  # noqa: BLE001 - a failed sweep waits for the next hour
            log.warning("attachments sweep raised %s", type(error).__name__)

    def _dead_pid(self, pane: PaneInfo) -> int | None:
        """The pid that died: tmux 3.8 prints none for a dead pane, so the map's, while it is
        this generation."""
        if pane.pane_pid is not None:
            return pane.pane_pid
        entry = self._c.session_map.get(pane.session_id)
        return entry.pane_pid if entry and entry.generation == (pane.generation or 0) else None

    def _spool_end(self, pane: PaneInfo, pid: int | None, now: datetime) -> str:
        record = hook.base_record(
            "wm.ended", agent_pid=pid, agent_pid_start=None, cwd=None,
            agent_session_id=None, wm_session_id=pane.session_id,
            fields={"exit_status": pane.dead_status, "pane_dead": True,
                    "signal": pane.dead_signal},
            now=now, session_id=pane.session_id, generation=pane.generation)
        spool.append(record)
        log.info("session %d generation %s ended (event %s)", pane.session_id,
                 pane.generation, record["event_id"])
        return record["event_id"]

    def _reap(self, session_id: int, generation: int | None) -> None:
        """Kill the dead pane once core has its end; repeated each pass until the pane is gone.
        The map entry goes only while it is still this generation (a resume may own it now),
        and with it an empty attachments folder; a folder with files is the hourly sweep's.
        The lock keeps a start or resume, which makes the folder, out until then."""
        smap = self._c.session_map
        with smap.lock_for(session_id):
            tmux.kill_dead(session_id, generation)
            entry = smap.get(session_id)
            if entry is not None and entry.generation == (generation or 0):
                smap.remove(session_id)
            if not smap.contains(session_id):
                try:
                    os.rmdir(paths.attachments_dir(session_id))
                except OSError:
                    pass  # not there, not empty, or a link: the sweep decides

    def _repair_map(self, panes: list[PaneInfo], reaping: set[int], now: datetime) -> None:
        """Add every pane the map lacks, as `rebuild` does, and hand each live one to the
        runtime: an agent that started while tmux was unreadable built an empty map."""
        smap = self._c.session_map
        for pane in panes:
            if pane.session_id in reaping or smap.contains(pane.session_id):
                continue
            with smap.lock_for(pane.session_id):
                if not smap.contains(pane.session_id):
                    entry = rebuilt(pane, now)
                    smap.put(entry)
                    if not pane.dead and self._c.attach is not None:
                        self._c.attach(entry)

    # --- threads --------------------------------------------------------------------------

    def _pause(self, name: str, seconds: float) -> None:
        end = self._mono() + seconds
        while not self._stop.is_set():
            left = end - self._mono()
            if left <= 0:
                return
            self._stop.wait(min(left, PROGRESS_STEP_SECONDS))
            self.progress(name)

    def _loop(self, name: str, once: Callable[[], object], interval: Callable[[], float]) -> None:
        while not self._stop.is_set():
            try:
                once()
            except Exception as error:  # noqa: BLE001 - one failed pass must not end the loop
                log.error("%s pass raised %s", name, type(error).__name__)
            self._pause(name, interval())

    def _alive_loop(self) -> None:
        while not self._stop.is_set():
            self.alive_once()
            self._stop.wait(self._t.alive)

    def run(self, stop: threading.Event) -> None:
        self._stop = stop
        c = self._c
        bodies: list[tuple[str, Callable[[], None]]] = [
            ("claim", lambda: self._loop("claim", self.claim_once, lambda: self._claim_delay)),
            ("heartbeat", lambda: self._loop("heartbeat", self.heartbeat_once,
                                             lambda: self._t.heartbeat)),
            ("panes", lambda: self._loop("panes", self.monitor_panes_once,
                                         lambda: self._t.panes)),
            ("alive", self._alive_loop),
            ("forwarder", lambda: c.forwarder.run(stop, lambda: self.progress("forwarder"))),
            ("external", lambda: c.external.run(stop, lambda: self.progress("external"))),
        ]
        for extra in c.extra_threads:
            bodies.append((extra.name, lambda x=extra: x.run(stop, lambda: self.progress(x.name))))
        threads = [threading.Thread(target=body, name=f"wm-{name}", daemon=True)
                   for name, body in bodies]
        for thread in threads:
            thread.start()
        stop.wait()
        if c.status is not None:
            c.status.remove()
        if c.keep_awake is not None:
            c.keep_awake.stop()
        if c.lid_guard is not None:
            c.lid_guard.stop()
        for thread in threads:
            thread.join(5)
