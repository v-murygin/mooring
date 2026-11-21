"""`wm watchdog` - keeps the agent alive, and carries the owner's hands to it.

Why a second process: an agent can hang with launchd reporting it loaded and nothing
able to revive it remotely, because every control reaches the agent through the
agent's own channel. This process shares nothing with the agent except the machine - its
own launchd job, its own loop, its own heartbeat - so it is still answering when the
agent is not.

Every 10 seconds, one pass:

- owner commands (start / stop / restart / update), claimed from core;
- liveness: launchd's view of the job, the age of `agent.alive` (touched by every agent
  pass) and the heartbeat age core reports in the answer to this process's own beat - and
  a `launchctl kickstart -k` when they say the agent is hung, at most RESTART_BUDGET
  times an hour;
- once a day between 04:00 and 05:00 local time, a docker prune;
- its own heartbeat to core.

Every core route this calls may answer 404 on a core deployed before them, and that is
tolerated: the local half of the job does not depend on core at all.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from wm_agent import fuse, install, paths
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
# How long core must have answered this process's health read, every pass in
# a row, before a staleness rule is believed. The agent's loop is mostly core calls,
# each up to several attempts against a core that drops packets, so during an outage a
# healthy loop comes round every ~9 minutes; and just after one, it may still be inside
# calls it started during it. As long as the alive file's own threshold, so a loop that
# had begun its slowest call when the core came back has had the time to finish it.
CORE_SETTLE_SECONDS = ALIVE_STALE_SECONDS
RESTART_BUDGET = 3
RESTART_WINDOW_SECONDS = 3600
# The prune runs only inside this local hour, once a day: never just because the watchdog
# started (an install, a restart, an update) later in the day.
PRUNE_HOUR = 4
DOCKER_INFO_TIMEOUT_SECONDS = 60
PRUNE_TIMEOUT_SECONDS = 900

# One core call may take this long, and is tried once: the next pass is ten seconds
# away, and a pass that waited out several attempts on a black-holed core would watch
# the agent that much less often.
REQUEST_TIMEOUT_SECONDS = 10
COMMAND_TIMEOUT_SECONDS = 30
INSTALL_TIMEOUT_SECONDS = 900
DETAIL_CHARS = 2000

_ROUTE = "/api/machine/watchdog"
_TOOL = "workflow-murygin"

log = logging.getLogger("wm-watchdog")


def run(argv: list[str], timeout: float = COMMAND_TIMEOUT_SECONDS,
        env: dict | None = None) -> tuple[int, str]:
    """Run one command; (returncode, stdout+stderr). Never raises."""
    try:
        done = subprocess.run(argv, check=False, capture_output=True, text=True,
                              timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"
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


def _tail(text: str | None, limit: int = DETAIL_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "..." + text[-limit:]


class Watchdog:
    def __init__(self, client: CoreClient | None, agent_label: str, state_dir: Path, *,
                 monotonic=time.monotonic, wall=time.time, local_now=datetime.now, run=run):
        self.client = client
        self.agent_label = agent_label
        self.state_dir = state_dir
        self.monotonic = monotonic
        self.wall = wall
        self.local_now = local_now
        self.run = run
        self._stale_checks = 0
        self._gone_since: float | None = None
        self._core_since: float | None = None   # monotonic time core began answering
        self._restarts: list[float] = []        # monotonic times of automatic restarts
        self._last_restart: float | None = None  # monotonic time of any restart
        self._gave_up = False
        self._last_action: dict | None = None
        self._last_prune: dict | None = None
        self._prune_day = None
        self._agent_age: float | None = None    # from the last heartbeat answer
        self._standing: dict[str, str | None] = {}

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

    def probe(self) -> dict:
        rc, out = self.run(["launchctl", "print", self._service()])
        loaded = rc == 0
        pid = parse_pid(out) if loaded else None
        _, disabled = self.run(["launchctl", "print-disabled", self._domain()])
        try:
            alive_age = max(0, int(self.wall() - paths.alive_path().stat().st_mtime))
        except OSError:
            alive_age = None
        return {
            "loaded": loaded,
            "running": pid is not None,
            "pid": pid,
            "enabled": not is_disabled(disabled, self.agent_label),
            "crashloop": fuse.crashloop_path().exists(),
            "alive_age_seconds": alive_age,
        }

    def restart_reason(self, agent: dict, health: dict | None, now: float) -> str | None:
        """Why the agent should be restarted now, or None.

        Never a job the owner stopped (disabled, or not loaded at all), never one the
        crash-loop fuse stopped: that fuse is a human's to clear, and a kick would only
        make the agent read it and exit again.

        NEITHER STALENESS IS BELIEVED UNTIL CORE HAS ANSWERED FOR CORE_SETTLE_SECONDS
        (see there): a stale alive file would be a healthy agent waiting on the network,
        and a stale remote beat the age an outage or a powered-off Mac left behind - and
        a restart buys a new agent the same wait. An agent with no process is judged
        regardless - that is launchd's fact, not the network's.
        """
        settled = self._core_settled(health, now)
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
        # Only from a core that has answered for the settle window, and never from a
        # missing age: a heartbeat that never existed is not a stale one. The age is the
        # one core put in the answer to this process's last beat (this machine's
        # `last_seen_at`); `/api/health` carries no per-machine age, so a core that does
        # not answer with it leaves this rule inactive.
        remote = self._agent_age
        if settled and isinstance(remote, (int, float)) and remote > REMOTE_STALE_SECONDS:
            return f"heartbeat is {int(remote)}s old on core"
        return None

    def _core_settled(self, health: dict | None, now: float) -> bool:
        """Has core answered the health read on every pass for CORE_SETTLE_SECONDS?
        `/api/health` is public, so None here is the network or a 5xx, never a refused
        credential.

        Always true on a Mac with no credentials: there the agent makes no call that
        could be slow, and the alive file is the only witness."""
        if self.client is None:
            return True
        if health is None:
            self._core_since = None
            return False
        if self._core_since is None:
            self._core_since = now
        return now - self._core_since >= CORE_SETTLE_SECONDS

    # -- acting ----------------------------------------------------------------------

    def _record(self, action: str, ok: bool, detail: str, actor: str) -> None:
        self._last_action = {"at": datetime.fromtimestamp(self.wall(), UTC).isoformat(),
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

    def start(self) -> tuple[bool, str]:
        lines = []
        breadcrumb = fuse.crashloop_path()
        # Before the agent starts, or it reads the fuse and exits at once.
        if breadcrumb.exists():
            lines.append("removed agent.crashloop: "
                         + _tail(breadcrumb.read_text(errors="replace"), 300))
            breadcrumb.unlink()
        rc, out = self.run(["launchctl", "enable", self._service()])
        ok = rc == 0
        lines.append(f"enable: rc={rc} {out.strip()}")
        if self.run(["launchctl", "print", self._service()])[0] == 0:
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
        if self.run(["launchctl", "print", self._service()])[0] == 0:
            rc, out = self.run(["launchctl", "bootout", self._service()])
            lines.append(f"bootout: rc={rc} {out.strip()}")
            ok = ok and rc == 0
        else:
            lines.append("bootout: not loaded")
        return ok, "\n".join(lines)

    def restart(self) -> tuple[bool, str]:
        if fuse.crashloop_path().exists():
            return False, ("agent.crashloop is present - a restart would exit at once; "
                           "Start clears it")
        if self.run(["launchctl", "print", self._service()])[0] != 0:
            return False, "the agent is not loaded - use Start"
        rc, out = self.run(["launchctl", "kickstart", "-k", self._service()])
        self._owner_restarted()
        return rc == 0, f"kickstart -k: rc={rc} {out.strip()}"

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

    def update(self, command_id: int, tag: str) -> None:
        """Install the named release tag, restart the agent, report - then become the new code.

        The result is posted BEFORE the exec, because nothing after it runs. Only a
        release tag is installed: the tag becomes part of a git URL."""
        if not isinstance(tag, str) or not _TAG.fullmatch(tag):
            self._finish(command_id, "update", False, f"not a release tag: {_tail(str(tag), 80)}")
            return
        try:
            source = self.install_source().replace("{tag}", tag)
        except RuntimeError as error:
            self._finish(command_id, "update", False, f"cannot find the install source: {error}")
            return
        rc, out = self.run(["uv", "tool", "install", "--force", source],
                           timeout=INSTALL_TIMEOUT_SECONDS)
        if rc != 0:
            self._finish(command_id, "update", False, f"uv tool install rc={rc}:\n{out}")
            return
        detail = f"uv tool install rc={rc}:\n{out}"
        # The install can leave an ENABLED job unloaded, which `restart_reason` reads as
        # an owner's stop and never touches again. Loaded back here, the way Start loads
        # it; a job the owner disabled is left down. A loaded one is kicked onto the new code.
        agent = self.probe()
        if agent["enabled"] and not agent["loaded"]:
            brc, bout = self.run(["launchctl", "bootstrap", self._domain(), str(self._plist())])
            detail += f"\nthe agent was left unloaded; bootstrap: rc={brc} {bout.strip()}"
        elif agent["loaded"]:
            krc, kout = self.run(["launchctl", "kickstart", "-k", self._service()])
            detail += f"\nkickstart -k: rc={krc} {kout.strip()}"
        self._owner_restarted()
        self._finish(command_id, "update", True, detail)
        self.reexec()

    def reexec(self) -> NoReturn:
        log.info("re-executing wm watchdog on the updated install")
        for handler in logging.getLogger().handlers:
            handler.flush()
        sys.stdout.flush()
        sys.stderr.flush()
        wm = shutil.which("wm") or str(Path(sys.argv[0]).resolve())
        os.execv(wm, [wm, "watchdog"])

    def _finish(self, command_id: int, name: str, ok: bool, detail: str) -> None:
        self._record(name, ok, detail, "owner")
        unposted = self._unposted()
        unposted.append({"id": command_id, "status": "done" if ok else "failed",
                         "detail": _tail(detail)})
        self._keep_unposted(unposted)
        self.post_results()

    def post_results(self) -> None:
        """Post every command result core has not taken yet.

        Core never expires a `claimed` row - the result is the watchdog's to post - so a
        result POST lost to a 502 or a timeout would leave the command shown as running
        for ever. Each result is written to `watchdog.results.json` first and taken off
        it only once core has answered, and every pass retries what is left; the file
        outlives the re-exec that follows an Update. A repeat is safe: core returns the
        row unchanged for the same result posted twice. A refusal (a 4xx) is core's final
        word about that command and is dropped."""
        unposted = self._unposted()
        if not unposted:
            return
        left = [result for result in unposted
                if not self._ask("POST", f"{_ROUTE}/commands/{result['id']}/result",
                                 {"status": result["status"], "detail": result["detail"]})[0]]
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
        # A claimed command always gets a result: one that raised and posted nothing
        # would sit `claimed` for ever, and the panel would show it running long after
        # the watchdog had moved on.
        try:
            if name == "update":
                args = command.get("args")
                self.update(command_id, args.get("tag") if isinstance(args, dict) else None)
                return
            handler = {"start": self.start, "stop": self.stop,
                       "restart": self.restart}.get(name)
            if handler is None:
                ok, detail = False, f"unknown command {name!r}"
            else:
                ok, detail = handler()
        except Exception as error:
            log.exception("owner command #%s (%s) failed", command_id, name)
            ok, detail = False, f"{name} raised {error!r}"
        self._finish(command_id, name, ok, detail)

    # -- docker ----------------------------------------------------------------------

    def _utc_now(self) -> str:
        return datetime.fromtimestamp(self.wall(), UTC).isoformat()

    def maybe_prune(self) -> None:
        local = self.local_now()
        if local.hour != PRUNE_HOUR or self._prune_day == local.date():
            return
        self._prune_day = local.date()
        rc, out = self.run(["docker", "info"], timeout=DOCKER_INFO_TIMEOUT_SECONDS)
        if rc != 0:
            self._last_prune = {"at": self._utc_now(), "ok": False,
                                "detail": "docker is not running - skipped"}
            return
        rc, out = self.run(["docker", "system", "prune", "-f"], timeout=PRUNE_TIMEOUT_SECONDS)
        self._last_prune = {"at": self._utc_now(), "ok": rc == 0,
                            "detail": _tail(f"prune: rc={rc} {out}", 500)}
        log.info("daily docker prune: %s", self._last_prune["detail"])

    # -- the pass --------------------------------------------------------------------

    def beat(self, agent: dict) -> None:
        now = self.monotonic()
        recent = [t for t in self._restarts if now - t < RESTART_WINDOW_SECONDS]
        answer = self._call("POST", f"{_ROUTE}/heartbeat", {
            "version": agent_version(),
            "pid": os.getpid(),
            "state": {
                "agent": agent,
                "restarts_last_hour": len(recent),
                "gave_up": self._gave_up,
                "last_action": self._last_action,
                "last_prune": self._last_prune,
            },
        })
        age = answer.get("agent_age_seconds") if isinstance(answer, dict) else None
        self._agent_age = age if isinstance(age, (int, float)) and not isinstance(age, bool) \
            else None

    def run_pass(self) -> None:
        # A result an earlier pass could not deliver goes before the next claim.
        self.post_results()
        # Commands first, so the liveness reading below sees what they did: a Stop is
        # not followed by an automatic restart of the agent it stopped.
        self.take_command()
        health = self._call("GET", "/api/health")
        agent = self.probe()
        self.watch(agent, health)
        self.maybe_prune()
        self.beat(agent)

    def run_forever(self) -> None:
        while True:
            try:
                self.run_pass()
            except Exception:
                log.exception("watchdog pass failed")
            time.sleep(PERIOD_SECONDS)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    creds = load_credentials()
    client = (CoreClient(creds.server, creds.token, timeout=REQUEST_TIMEOUT_SECONDS)
              if creds else None)
    log.info("wm watchdog %s starting%s", agent_version(),
             "" if client else " (no credentials: watching locally only)")
    Watchdog(client, install.AGENT_LABEL, paths.state_dir()).run_forever()
    return 0
