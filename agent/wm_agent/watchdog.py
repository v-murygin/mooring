"""`wm watchdog` - keeps the agent alive, and carries the owner's hands to it.

A second process with its own launchd job, loop and heartbeat, so it still answers when the
agent hangs. Every 10 seconds: claim owner commands (start / stop / restart / update) from core,
judge liveness (launchd's view, the age of `agent.alive`, the agent's heartbeat age core reports)
and `launchctl kickstart -k` a hung agent at most RESTART_BUDGET times an hour, then beat. A 404
from core is tolerated: the local half never depends on core.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NoReturn

from wm_agent import bundle, cliout, control_lock, fuse, install, launcher, paths, statefile
from wm_agent.cli import agent_version
from wm_agent.config import load_credentials
from wm_agent.http import CoreClient, CoreUnreachable

# A release tag, and nothing else, is installable: the tag lands in a git URL.
VERSION_RE = r"^v\d+\.\d+\.\d+$"
_TAG = re.compile(VERSION_RE, re.ASCII)

PERIOD_SECONDS = 10
# A pass that came round less recently than this, on two checks in a row.
ALIVE_STALE_SECONDS = 300
# The heartbeat age core reports past which an agent whose loop still turns is hung
# anyway - it comes round but nothing it sends lands.
REMOTE_STALE_SECONDS = 900
# launchd restarts a crashed agent itself within its 30-second ThrottleInterval
# (KeepAlive SuccessfulExit=false); a job with no process for longer than this
# is one launchd is not going to restart.
PROCESS_GONE_SECONDS = 60
# After any restart, the time the new agent gets to make its first pass and
# land its first beat before its staleness is believed again.
RESTART_GRACE_SECONDS = 120
# How long core must have answered the health read, every pass in a row, before a staleness rule
# is believed: during a core outage a healthy agent loop comes round only every ~9 minutes.
CORE_SETTLE_SECONDS = ALIVE_STALE_SECONDS
RESTART_BUDGET = 3
RESTART_WINDOW_SECONDS = 3600

# One core call may take this long, and is tried once: the next pass is ten seconds away.
REQUEST_TIMEOUT_SECONDS = 10
COMMAND_TIMEOUT_SECONDS = 30
# `run`'s returncode for a command that did not answer in time.
TIMED_OUT = 124
NO_ANSWER = "launchctl did not answer in time"
INSTALL_TIMEOUT_SECONDS = 900
DETAIL_CHARS = 2000
NO_SOURCE = "cannot find the install source: "
NOT_LOADED = "the agent is not loaded - use Start"
SUMMARY_CHARS = 160
# How often a reload asks launchd whether the old agent is gone before it bootstraps the new one.
GONE_POLLS = 50
# Passes in a row that must find the launcher gone before the jobs fall back: a Finder replace
# of the app, or one slow signature check, is not a deleted app.
HEAL_PASSES = 2

_ROUTE = "/api/machine/watchdog"
_TOOL = "mooring"

log = logging.getLogger("wm-watchdog")


def run(argv: list[str], timeout: float = COMMAND_TIMEOUT_SECONDS,
        env: dict | None = None) -> tuple[int, str]:
    """Run one command; (returncode, stdout+stderr). Never raises: output that is not UTF-8
    (`pmset -g assertions` prints assertion names in their own encoding) is decoded with
    replacement characters."""
    try:
        done = subprocess.run(argv, check=False, capture_output=True, text=True,
                              errors="replace", timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return TIMED_OUT, f"timed out after {timeout}s"
    except OSError as error:
        return 127, str(error)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def parse_pid(text: str) -> int | None:
    match = re.search(r"^\s*pid = (\d+)\s*$", text, re.MULTILINE)
    return int(match.group(1)) if match else None


def is_disabled(text: str, label: str = install.AGENT_LABEL) -> bool:
    """`launchctl print-disabled` spells it `=> disabled` today and `=> true`
    on older systems; a label it does not list is enabled."""
    pattern = rf'"{re.escape(label)}" => (disabled|true)\b'
    return re.search(pattern, text) is not None


def job_state(label: str, *, run=run) -> dict:
    """launchd's view of one job in this user's GUI domain. A fact launchctl did not answer
    in time is None, never false."""
    domain = f"gui/{os.getuid()}"
    rc, out = run(["launchctl", "print", f"{domain}/{label}"])
    pid = parse_pid(out) if rc == 0 else None
    drc, disabled = run(["launchctl", "print-disabled", domain])
    loaded, running = (None, None) if rc == TIMED_OUT else (rc == 0, pid is not None)
    return {"loaded": loaded, "running": running, "pid": pid,
            "enabled": None if drc == TIMED_OUT else not is_disabled(disabled, label)}


def failure_summary(error: str | None, *, command: str, old_version: str,
                    machine: str) -> str | None:
    """One plain line for the Telegram notice of a failed command, from the code of the step
    that failed; None for no failure or a failure this has no sentence for."""
    lines = {
        "bad_tag": "That is not a release tag.",
        "no_install_source": "The Mac cannot tell where the agent was installed from.",
        "install_failed": f"Installing the release failed. {machine} still runs {old_version}.",
        "not_loaded": "The agent is not loaded - start it instead.",
        "launchd_unanswered": f"launchd on {machine} did not answer.",
        "launchctl_failed": f"macOS refused to {command} the agent.",
    }
    line = lines.get(error)
    return None if line is None else line[:SUMMARY_CHARS]


def _tail(text: str | None, limit: int = DETAIL_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "..." + text[-limit:]


class Watchdog:
    def __init__(self, client: CoreClient | None, agent_label: str, state_dir: Path, *,
                 monotonic=time.monotonic, wall=time.time, run=run,
                 launcher_pid: int | None = None):
        self.client = client
        self.agent_label = agent_label
        self.state_dir = state_dir
        self.monotonic = monotonic
        self.wall = wall
        self.run = run
        self.launcher_pid = launcher_pid
        self._stale_checks = 0
        self._gone_since: float | None = None
        self._core_since: float | None = None   # monotonic time core began answering
        self._core_since_wall: float | None = None
        self._restarts: list[float] = []        # monotonic times of automatic restarts
        self._last_restart: float | None = None  # monotonic time of any restart
        self._gave_up = False
        self._last_action: dict | None = None
        self._agent_age: float | None = None    # from the last heartbeat answer
        self._standing: dict[str, str | None] = {}
        self._launcher_seen: tuple[str, int, int] | None = None   # (path, st_dev, st_ino)
        self._launcher_bad_passes = 0

    # -- launchd names ---------------------------------------------------------------

    def _domain(self) -> str:
        return f"gui/{os.getuid()}"

    def _service(self) -> str:
        return f"{self._domain()}/{self.agent_label}"

    def _plist(self) -> Path:
        return Path.home() / "Library" / "LaunchAgents" / f"{self.agent_label}.plist"

    # -- logging ---------------------------------------------------------------------

    def _note(self, key: str, message: str | None) -> None:
        """Log a repeating condition once per change, not once per pass."""
        if self._standing.get(key) == message:
            return
        self._standing[key] = message
        if message is not None:
            log.warning("%s", message)

    # -- core ------------------------------------------------------------------------

    def _call(self, method: str, path: str, body: dict | None = None) -> dict | None:
        """One core call; the payload, or None when it could not be had."""
        return self._ask(method, path, body)[1]

    def _ask(self, method: str, path: str, body: dict | None = None) -> tuple[bool, dict | None]:
        """One core call; (answered, payload).

        `answered` is False only when core was never reached - no credentials, the
        network, a 5xx. A refusal (a 4xx) is an answer, with no payload."""
        if self.client is None:
            return False, None
        try:
            status, payload = self.client.request(method, path, body, retry=False,
                                                  timeout=REQUEST_TIMEOUT_SECONDS)
        except CoreUnreachable as error:
            self._note(path, f"{method} {path}: {error}")
            return False, None
        if status >= 500:
            self._note(path, f"{method} {path}: HTTP {status}")
            return False, None
        if status >= 400:
            self._note(path, f"{method} {path}: {status} {_tail(str(payload), 200)}")
            return True, None
        self._note(path, None)
        return True, payload

    def _event(self, kind: str, payload: dict) -> None:
        self._call("POST", f"{_ROUTE}/events", {"type": kind, "payload": payload})

    # -- what launchd and the files say ----------------------------------------------

    def _release_lid(self) -> None:
        """An agent that died holding remote access leaves the Mac unable to sleep: let it."""
        from wm_agent import lidguard  # lidguard imports this module
        lidguard.release(self.run, self.state_dir / lidguard.MARKER)

    def probe(self) -> dict:
        job = job_state(self.agent_label, run=self.run)
        try:
            alive_age = max(0, int(self.wall() - paths.alive_path().stat().st_mtime))
        except OSError:
            alive_age = None
        return {
            **job,
            "crashloop": fuse.crashloop_path().exists(),
            "alive_age_seconds": alive_age,
        }

    def restart_reason(self, agent: dict, health: dict | None, now: float) -> str | None:
        """Why the agent should be restarted now, or None.

        Never a job the owner stopped, never one the crash-loop fuse stopped (a human's to
        clear). Neither staleness is believed until core has answered for CORE_SETTLE_SECONDS;
        a job with no process is judged regardless.
        """
        settled = self._core_settled(health, now)
        if agent["loaded"] is None or agent["enabled"] is None:
            return None     # launchd did not answer: the counters hold until it does
        if not agent["loaded"] or not agent["enabled"] or agent["crashloop"]:
            self._stale_checks = 0
            self._gone_since = None
            return None
        if not agent["running"]:
            self._stale_checks = 0
            if self._gone_since is None:
                self._gone_since = now
            gone = now - self._gone_since
            return f"no process for {int(gone)}s" if gone >= PROCESS_GONE_SECONDS else None
        self._gone_since = None
        age = agent["alive_age_seconds"]
        if settled and age is not None and age > ALIVE_STALE_SECONDS:
            self._stale_checks += 1
        else:
            self._stale_checks = 0
        if self._stale_checks >= 2:
            return f"agent.alive is {age}s old"
            # only from a settled core, and never from a missing age; `/api/health` has no
            # per-machine age, so the age comes from the answer to this process's own beat
        remote = self._agent_age
        if settled and isinstance(remote, (int, float)) and remote > REMOTE_STALE_SECONDS:
            return f"heartbeat is {int(remote)}s old on core"
        return None

    def _core_settled(self, health: dict | None, now: float) -> bool:
        """Has core answered the health read on every pass for CORE_SETTLE_SECONDS? Always true
        on a Mac with no credentials, where the alive file is the only witness."""
        if self.client is None:
            return True
        if health is None:
            self._core_since = self._core_since_wall = None
            return False
        if self._core_since is None:
            self._core_since, self._core_since_wall = now, self.wall()
        return now - self._core_since >= CORE_SETTLE_SECONDS

    # -- acting ----------------------------------------------------------------------

    def _record(self, action: str, ok: bool, detail: str, actor: str) -> None:
        self._last_action = {"at": statefile.utc(self.wall()),
                             "action": action, "ok": ok, "actor": actor,
                             "detail": _tail(detail, 500)}

    def watch(self, agent: dict, health: dict | None) -> None:
        now = self.monotonic()
        reason = self.restart_reason(agent, health, now)
        if reason is None:
            return
        if self._last_restart is not None and now - self._last_restart < RESTART_GRACE_SECONDS:
            return
        if self._gave_up:
            return
        self._restarts = [t for t in self._restarts if now - t < RESTART_WINDOW_SECONDS]
        if len(self._restarts) >= RESTART_BUDGET:
            self._gave_up = True
            message = (f"the agent needs a restart ({reason}) but {RESTART_BUDGET} in the "
                       "last hour did not hold - giving up until the owner starts it")
            log.error("%s", message)
            self._record("gave_up", False, message, "watchdog")
            self._event("gave_up", {"reason": reason, "restarts": len(self._restarts)})
            return
        rc, out = self.run(["launchctl", "kickstart", "-k", self._service()])
        self._restarts.append(now)
        self._last_restart = now
        self._stale_checks = 0
        self._gone_since = None
        log.warning("restarted the agent (%s): rc=%s %s", reason, rc, out.strip())
        self._record("restart", rc == 0, f"{reason}; {out}", "watchdog")
        self._event("restarted", {"reason": reason, "ok": rc == 0, "detail": _tail(out, 500)})

    def _owner_restarted(self) -> None:
        """An owner command that (re)starts the agent is a fresh start: the budget and
        the give-up latch are the watchdog's, not the owner's."""
        self._restarts = []
        self._gave_up = False
        self._last_restart = self.monotonic()
        self._stale_checks = 0
        self._gone_since = None

    def _commanded_start(self) -> str | None:
        """Before an owner command starts the agent: clear a tripped fuse (or the agent
        reads it and exits at once) and mark the coming start as commanded, so the fuse
        does not count it. Returns the removed breadcrumb's text, if there was one."""
        note = fuse.clear()
        fuse.mark_commanded(self.wall())
        return note

    def start(self) -> tuple[bool, str]:
        lines = []
        note = self._commanded_start()
        if note is not None:
            lines.append("removed agent.crashloop: " + _tail(note, 300))
        rc, out = self.run(["launchctl", "enable", self._service()])
        ok = rc == 0
        lines.append(f"enable: rc={rc} {out.strip()}")
        loaded = self.run(["launchctl", "print", self._service()])[0]
        if loaded == TIMED_OUT:
            lines.append(f"kickstart or bootstrap: not tried, {NO_ANSWER}")
            return False, "\n".join(lines)
        if loaded == 0:
            # Loaded already: kick it without -k, so a running agent is left
            # running and a stopped one starts.
            rc, out = self.run(["launchctl", "kickstart", self._service()])
            lines.append(f"kickstart: rc={rc} {out.strip()}")
        else:
            rc, out = self.run(["launchctl", "bootstrap", self._domain(), str(self._plist())])
            lines.append(f"bootstrap: rc={rc} {out.strip()}")
        ok = ok and rc == 0
        self._owner_restarted()
        return ok, "\n".join(lines)

    def stop(self) -> tuple[bool, str]:
        rc, out = self.run(["launchctl", "disable", self._service()])
        lines = [f"disable: rc={rc} {out.strip()}"]
        ok = rc == 0
        loaded = self.run(["launchctl", "print", self._service()])[0]
        if loaded == TIMED_OUT:
            lines.append(f"bootout: not tried, {NO_ANSWER}")
            ok = False
        elif loaded == 0:
            rc, out = self.run(["launchctl", "bootout", self._service()])
            lines.append(f"bootout: rc={rc} {out.strip()}")
            ok = ok and rc == 0
        else:
            lines.append("bootout: not loaded")
        return ok, "\n".join(lines)

    def restart(self) -> tuple[bool, str]:
        loaded = self.run(["launchctl", "print", self._service()])[0]
        if loaded == TIMED_OUT:
            return False, f"the agent was not restarted: {NO_ANSWER}"
        if loaded != 0:
            return False, NOT_LOADED
        note = self._commanded_start()
        lines = [] if note is None else ["removed agent.crashloop: " + _tail(note, 300)]
        rc, out = self.run(["launchctl", "kickstart", "-k", self._service()])
        lines.append(f"kickstart -k: rc={rc} {out.strip()}")
        self._owner_restarted()
        return rc == 0, "\n".join(lines)

    def _reload_agent(self) -> tuple[bool, str]:
        """bootout, then bootstrap from the plist on disk once launchd let the old job go."""
        rc, out = self.run(["launchctl", "bootout", self._service()])
        lines = [f"bootout: rc={rc} {out.strip()}"]
        for _ in range(GONE_POLLS):
            if self.run(["launchctl", "print", self._service()])[0] != 0:
                break
            time.sleep(install.GONE_POLL_SECONDS)
        rc, out = self.run(["launchctl", "bootstrap", self._domain(), str(self._plist())])
        lines.append(f"bootstrap: rc={rc} {out.strip()}")
        return rc == 0, "\n".join(lines)

    def _named_launcher(self) -> list[str] | None:
        """ProgramArguments of the first of our plists that starts through a launcher."""
        for label in (self.agent_label, install.WATCHDOG_LABEL):
            args = launcher.program_arguments(install.plist_path(label))
            if args is not None and len(args) >= 3 and args[0].endswith(launcher.SUFFIX):
                return args
        return None

    def _launcher_bad(self, path: Path) -> bool:
        """The launcher is missing, or was replaced by a file that does not verify. A file seen
        for the first time is trusted: `wm install` verified it before writing it."""
        try:
            st = path.stat()
        except OSError:
            return True
        seen = (str(path), st.st_dev, st.st_ino)
        if self._launcher_seen not in (None, seen) and seen[0] == self._launcher_seen[0] \
                and launcher.verify(path, run=self.run) is not None:
            return True
        self._launcher_seen = seen
        return False

    def heal_launcher(self) -> dict | None:
        """When the launcher our plists name is gone, or was replaced by one that no longer
        verifies, on HEAL_PASSES passes in a row: rewrite both plists with what `wm install`
        would choose now and reload a loaded agent whose plist changed. Returns the
        `last_action` it recorded, or None."""
        args = self._named_launcher()
        if args is None or not self._launcher_bad(Path(args[0])):
            self._launcher_bad_passes = 0
            if args is None:
                self._launcher_seen = None
            return None
        self._launcher_bad_passes += 1
        if self._launcher_bad_passes < HEAL_PASSES:
            return None
        self._launcher_bad_passes = 0
        self._launcher_seen = None
        gone = Path(args[0])
        plist = self._plist()
        chosen = launcher.choose(flag=None, no_launcher=False, plist=plist, home=Path.home(),
                                 run=self.run)
        if chosen == gone:
            return None
        detail = (f"{gone} is gone; the jobs start mooring directly" if chosen is None
                  else f"{gone} is gone; the jobs start through {chosen}")
        ok = True
        try:
            before = plist.read_bytes() if plist.exists() else None
            for label in (self.agent_label, install.WATCHDOG_LABEL):
                if install.plist_path(label).exists():
                    install.write_plist(label, args[-2], chosen)
            changed = before is not None and plist.read_bytes() != before
        except OSError as error:
            ok, detail = False, f"{detail}; the plists were not rewritten: {error}"
        else:
            loaded = job_state(self.agent_label, run=self.run)["loaded"] if changed else False
            if loaded:
                ok, steps = self._reload_agent()
                self._last_restart = self.monotonic()
                self._stale_checks = 0
                self._gone_since = None
                if not ok:
                    detail += f"; {steps}"
            elif loaded is None:
                ok, detail = False, f"{detail}; the agent was not reloaded: {NO_ANSWER}"
        log.warning("%s", detail)
        self._record("launcher_fallback", ok, detail, "watchdog")
        return self._last_action

    def install_source(self) -> str:
        """The uv requirement the tool was installed from, with `{tag}` where the tag goes.

        Read from the tool's own receipt, so an update installs from wherever the
        install came from. Raises RuntimeError when the receipt cannot be read."""
        rc, out = self.run(["uv", "tool", "dir"])
        if rc != 0 or not out.strip():
            raise RuntimeError(f"uv tool dir: rc={rc} {_tail(out, 200)}")
        receipt = Path(out.strip().splitlines()[-1]) / _TOOL / "uv-receipt.toml"
        try:
            requirement = tomllib.loads(receipt.read_text())["tool"]["requirements"][0]
            git = requirement["git"]
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            raise RuntimeError(f"no git requirement in {receipt}: {error!r}") from error
        url, _, query = git.partition("?")
        subdirectory = urllib.parse.parse_qs(query.partition("#")[0]).get("subdirectory", [""])[0]
        source = f"git+{url}@{{tag}}"
        return f"{source}#subdirectory={subdirectory}" if subdirectory else source

    def install_release(self, tag: str) -> tuple[bool, str, str | None]:
        """Install the named release tag and put the agent onto it.

        (ok, step log, error code): `bundled`, `bad_tag`, `no_install_source`, `install_failed`
        or None. Only a release tag is installed: the tag becomes part of a git URL. The agent
        inside Mooring.app is updated with the app, never by uv."""
        if bundle.agent_dir() is not None:
            return False, cliout.message("bundled"), "bundled"
        if not isinstance(tag, str) or not _TAG.fullmatch(tag):
            return False, f"not a release tag: {_tail(str(tag), 80)}", "bad_tag"
        try:
            source = self.install_source().replace("{tag}", tag)
        except RuntimeError as error:
            return False, f"{NO_SOURCE}{error}", "no_install_source"
        rc, out = self.run(["uv", "tool", "install", "--force", source],
                           timeout=INSTALL_TIMEOUT_SECONDS)
        detail = f"uv tool install rc={rc}:\n{out}"
        if rc != 0:
            return False, detail, "install_failed"
        # The install can leave an ENABLED job unloaded, which `restart_reason` reads as
        # an owner's stop and never touches again. Loaded back here, the way Start loads
        # it; a job the owner disabled is left down. A loaded one is kicked onto the new code.
        agent = self.probe()
        if agent["loaded"] is None or (agent["loaded"] is False and agent["enabled"] is None):
            detail += f"\nthe agent was neither loaded nor restarted: {NO_ANSWER}"
        elif agent["enabled"] and not agent["loaded"]:
            self._commanded_start()
            brc, bout = self.run(["launchctl", "bootstrap", self._domain(), str(self._plist())])
            detail += f"\nthe agent was left unloaded; bootstrap: rc={brc} {bout.strip()}"
        elif agent["loaded"]:
            self._commanded_start()
            krc, kout = self.run(["launchctl", "kickstart", "-k", self._service()])
            detail += f"\nkickstart -k: rc={krc} {kout.strip()}"
        self._owner_restarted()
        return True, detail, None

    def update(self, command_id: int, tag: str) -> bool:
        """Install the named release tag, restart the agent, report; True when the watchdog
        should now become the new code.

        The result is posted BEFORE the exec, because nothing after it runs."""
        ok, detail, error = self.install_release(tag)
        self._finish(command_id, "update", ok, detail, error)
        return ok

    def reexec(self) -> NoReturn:
        log.info("re-executing mooring watchdog on the updated install")
        for handler in logging.getLogger().handlers:
            handler.flush()
        sys.stdout.flush()
        sys.stderr.flush()
        wm = shutil.which("mooring") or shutil.which("wm") or str(Path(sys.argv[0]).resolve())
        if self.launcher_pid is not None:
            # The new image is still the launcher's child; it reads the pid as a fresh start does.
            os.environ[launcher.PID_ENV] = str(self.launcher_pid)
        os.execv(wm, [wm, "watchdog"])

    @contextmanager
    def _noting_timeouts(self) -> Iterator[list[bool]]:
        """While it holds, a launchctl step that timed out leaves a mark in the yielded list."""
        timed_out: list[bool] = []
        original = self.run

        def noting(argv, *args, **kwargs):
            answer = original(argv, *args, **kwargs)
            if argv[0] == "launchctl" and answer[0] == TIMED_OUT:
                timed_out.append(True)
            return answer

        self.run = noting
        try:
            yield timed_out
        finally:
            self.run = original

    def _launchctl_error(self, detail: str, timed_out: bool) -> str:
        """The code of a failed start, stop or restart."""
        if timed_out:
            return "launchd_unanswered"
        if NOT_LOADED in detail:
            return "not_loaded"
        return "launchctl_failed"

    def _machine_name(self) -> str:
        status = statefile.read_json(self.state_dir / "status.json") or {}
        name = status.get("machine_name")
        return name if isinstance(name, str) and name else "This Mac"

    def _finish(self, command_id: int, name: str, ok: bool, detail: str,
                error: str | None = None) -> None:
        self._record(name, ok, detail, "owner")
        summary = None if ok else failure_summary(
            error, command=name, old_version=agent_version(), machine=self._machine_name())
        unposted = self._unposted()
        unposted.append({"id": command_id, "status": "done" if ok else "failed",
                         "detail": _tail(detail), "summary": summary})
        self._keep_unposted(unposted)
        self.post_results()

    def post_results(self) -> None:
        """Post every command result core has not taken yet.

        Core never expires a `claimed` row, so each result is written to
        `watchdog.results.json` first and dropped only once core answers (a 4xx is final); the
        file outlives the re-exec after an Update, and a repeat is safe.
        """
        unposted = self._unposted()
        if not unposted:
            return
        left = [result for result in unposted
                if not self._ask("POST", f"{_ROUTE}/commands/{result['id']}/result",
                                 {"status": result["status"], "detail": result["detail"],
                                  "summary": result.get("summary")})[0]]
        self._keep_unposted(left)

    def _results_file(self) -> Path:
        return self.state_dir / "watchdog.results.json"

    def _unposted(self) -> list:
        try:
            results = json.loads(self._results_file().read_text())
        except (OSError, ValueError):
            return []
        return results if isinstance(results, list) else []

    def _keep_unposted(self, results: list) -> None:
        path = self._results_file()
        if not results:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        scratch = path.with_suffix(".tmp")
        scratch.write_text(json.dumps(results))
        os.replace(scratch, path)

    def take_command(self) -> None:
        payload = self._call("POST", f"{_ROUTE}/commands/claim", {})
        command = (payload or {}).get("command") if isinstance(payload, dict) else None
        if not isinstance(command, dict) or command.get("id") is None:
            return
        command_id, name = command["id"], command.get("command")
        log.info("owner command #%s: %s", command_id, name)
        with self._writing_status():
            exec_wanted = self._run_command(command_id, name, command.get("args"))
        if exec_wanted:
            self.reexec()

    @contextmanager
    def _writing_status(self) -> Iterator[None]:
        """watchdog.json goes on being written while a command runs: an update installs for
        up to INSTALL_TIMEOUT_SECONDS, and a file that stops changing reads as a dead
        watchdog."""
        done = threading.Event()

        def keep_writing():
            while not done.wait(PERIOD_SECONDS):
                try:
                    self._write_status(self.probe())
                except Exception as error:  # noqa: BLE001 - the writer must outlive any one write
                    self._note("watchdog.json writer", "cannot write watchdog.json during a "
                                                       f"command: {type(error).__name__}")
                else:
                    self._note("watchdog.json writer", None)

        writer = threading.Thread(target=keep_writing, name="wm-watchdog-status", daemon=True)
        writer.start()
        try:
            yield
        finally:
            done.set()
            writer.join()

    def _run_command(self, command_id: int, name, args) -> bool:
        """Run a claimed command; True when the watchdog should re-exec afterwards."""
        # a claimed command always gets a result, or it would sit `claimed` for ever
        try:
            if name == "update":
                return self.update(command_id,
                                   args.get("tag") if isinstance(args, dict) else None)
            handler = {"start": self.start, "stop": self.stop,
                       "restart": self.restart}.get(name)
            error = None
            if handler is None:
                ok, detail = False, f"unknown command {name!r}"
            else:
                with self._noting_timeouts() as timed_out:
                    ok, detail = handler()
                if not ok:
                    error = self._launchctl_error(detail, bool(timed_out))
        except Exception as raised:
            log.exception("owner command #%s (%s) failed", command_id, name)
            ok, detail, error = False, f"{name} raised {raised!r}", None
        self._finish(command_id, name, ok, detail, error)
        return False

    # -- the pass --------------------------------------------------------------------

    def _restarts_last_hour(self) -> int:
        now = self.monotonic()
        return len([t for t in self._restarts if now - t < RESTART_WINDOW_SECONDS])

    def beat(self, agent: dict) -> None:
        answer = self._call("POST", f"{_ROUTE}/heartbeat", {
            "version": agent_version(),
            "pid": os.getpid(),
            "state": {
                "agent": agent,
                "restarts_last_hour": self._restarts_last_hour(),
                "gave_up": self._gave_up,
                "last_action": self._last_action,
            },
        })
        age = answer.get("agent_age_seconds") if isinstance(answer, dict) else None
        self._agent_age = age if isinstance(age, (int, float)) and not isinstance(age, bool) \
            else None

    def status_snapshot(self, agent: dict) -> dict:
        """What `watchdog.json` holds: this pass's reading, for the Mac app."""
        since = self._core_since_wall
        return {
            "v": 1,
            "written_at": statefile.utc(self.wall()),
            "version": agent_version(),
            "pid": os.getpid(),
            "core_answering_since": None if since is None else statefile.utc(since),
            "agent": agent,
            "restarts_last_hour": self._restarts_last_hour(),
            "gave_up": self._gave_up,
            "last_action": self._last_action,
        }

    def _take_owner_marker(self) -> None:
        """`wm ctl` started the agent from this Mac: the same fresh start a panel command is."""
        try:
            paths.owner_marker_path().unlink()
        except FileNotFoundError:
            return
        self._owner_restarted()

    def _claim_unless_busy(self) -> None:
        """The launcher is healed and a command claimed only while no local `wm` action holds
        the control lock; a command that finds it held stays queued in core for a later pass."""
        try:
            with control_lock.hold(control_lock.WATCHDOG):
                self._note("control.lock", None)
                self.heal_launcher()
                self.take_command()
        except control_lock.Busy as busy:
            self._note("control.lock", f"the control lock is held by {busy.holder}; "
                                       "owner commands wait")

    def _write_status(self, agent: dict) -> None:
        try:
            statefile.write_json(paths.watchdog_status_path(), self.status_snapshot(agent))
        except OSError as error:
            self._note("watchdog.json", f"cannot write watchdog.json: {error}")
        else:
            self._note("watchdog.json", None)

    def run_pass(self) -> bool:
        """One pass; False when this watchdog should exit instead."""
        if launcher.orphaned(self.launcher_pid):
            # launchd has started the job again next to this process, or is about to
            log.warning("launcher gone, exiting")
            return False
        # A result an earlier pass could not deliver goes before the next claim.
        self.post_results()
        # Commands first, so the liveness reading below sees what they did: a Stop is
        # not followed by an automatic restart of the agent it stopped.
        self._claim_unless_busy()
        health = self._call("GET", "/api/health")
        agent = self.probe()
        if agent["running"] is False:
            self._release_lid()
        # Read last before judging: a `wm ctl` start during this pass's core calls is not
        # followed by an automatic restart of the agent it just started.
        self._take_owner_marker()
        self.watch(agent, health)
        self.beat(agent)
        self._write_status(agent)
        return True

    def run_forever(self) -> None:
        while True:
            try:
                if not self.run_pass():
                    return
            except Exception:
                log.exception("watchdog pass failed")
            time.sleep(PERIOD_SECONDS)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    creds = load_credentials()
    client = (CoreClient(creds.server, creds.token, timeout=REQUEST_TIMEOUT_SECONDS)
              if creds else None)
    # before the first pass, so no write of this process's own is in flight
    statefile.clear_leftovers(paths.watchdog_status_path())
    log.info("mooring watchdog %s starting%s", agent_version(),
             "" if client else " (no credentials: watching locally only)")
    Watchdog(client, install.AGENT_LABEL, paths.state_dir(),
             launcher_pid=launcher.take_pid()).run_forever()
    return 0
