"""A session's pull request, read with the owner's `gh` for the branch of the pane's folder.

What leaves the Mac is only `{number, url, state, checks, conflict, review}`: never a title,
a body, a comment or a check's log. Nothing here logs a path, a branch or a url.
"""
import json
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from wm_agent import tools
from wm_agent.git import run_git, toplevel
from wm_agent.tmux import PaneInfo

log = logging.getLogger(__name__)

AUTH_RECHECK_SECONDS = 600.0
GH_TIMEOUT_SECONDS = 15.0
GIT_TIMEOUT_SECONDS = 10.0
URL_MAX_CHARS = 300
_FIELDS = ("number,url,state,isDraft,mergeable,reviewDecision,statusCheckRollup,"
           "isCrossRepository")
# Enough of a branch's newest pull requests to find one from this repository among forks'.
_LIST_LIMIT = "5"
_STATES = {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}
_REVIEWS = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes_requested",
            "REVIEW_REQUIRED": "required"}
# A session on one of these, or on the repository's default branch, has no pull request of its
# own: the branch's pull request is the project's release, not the session's work.
MAIN_BRANCHES = frozenset({"main", "master", "develop", "dev"})
_FAILED_RUNS = frozenset({"FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED",
                          "STARTUP_FAILURE"})
_FAILED_CONTEXTS = frozenset({"ERROR", "FAILURE"})
_PENDING_CONTEXTS = frozenset({"PENDING", "EXPECTED"})


def _checks(rollup) -> str:
    if not isinstance(rollup, list) or not rollup:
        return "none"
    pending = False
    for check in rollup:
        if not isinstance(check, dict):
            continue
        if check.get("__typename") == "StatusContext":
            state = check.get("state")
            if state in _FAILED_CONTEXTS:
                return "failing"
            pending = pending or state in _PENDING_CONTEXTS
        elif check.get("conclusion") in _FAILED_RUNS:
            return "failing"
        else:
            pending = pending or check.get("status") != "COMPLETED"
    return "pending" if pending else "passing"


def summarize(raw: dict) -> dict | None:
    """One `gh pr list --json` item as sent to core; None when it cannot be sent cleanly."""
    number, url, state = raw.get("number"), raw.get("url"), _STATES.get(raw.get("state"))
    if type(number) is not int or number <= 0 or state is None:
        return None
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > URL_MAX_CHARS:
        return None
    if state == "open" and raw.get("isDraft") is True:
        state = "draft"
    return {"number": number, "url": url, "state": state,
            "checks": _checks(raw.get("statusCheckRollup")),
            "conflict": raw.get("mergeable") == "CONFLICTING",
            "review": _REVIEWS.get(raw.get("reviewDecision"), "none")}


def find_gh() -> str | None:
    """`gh` on PATH, else in a Homebrew bin: launchd's PATH is short."""
    found = shutil.which("gh")
    if found:
        return found
    for folder in tools.HOMEBREW_BINS:
        candidate = Path(folder) / "gh"
        if os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _branch(folder: Path) -> tuple[Path, str] | None:
    top = toplevel(folder)
    if top is None:
        return None
    try:
        done = run_git(["symbolic-ref", "--short", "-q", "HEAD"], top, GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    branch = os.fsdecode(done.stdout.strip())
    return (top, branch) if done.returncode == 0 and branch else None


def _is_main(top: Path, branch: str) -> bool:
    if branch in MAIN_BRANCHES:
        return True
    try:
        done = run_git(["symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD"], top,
                       GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return False
    default = os.fsdecode(done.stdout.strip()).removeprefix("origin/")
    return done.returncode == 0 and default == branch


class PrReader:
    """`read(panes)` -> `{session id: summary or None}`; a lookup that failed is absent."""

    def __init__(self, gh: str | None = None, monotonic: Callable[[], float] = time.monotonic):
        self._gh = gh
        self._mono = monotonic
        self._auth_at: float | None = None
        self._auth_ok = False
        # GitHub answers `mergeable: UNKNOWN` while it computes, often right after the base
        # moved: the last known answer per pull request stands until a real one comes.
        self._conflict: dict[str, bool] = {}

    def _env(self) -> dict[str, str]:
        return {**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"}

    def _run(self, gh: str, args: list[str], cwd: Path | None = None):
        return subprocess.run([gh, *args], cwd=cwd, env=self._env(), stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=GH_TIMEOUT_SECONDS, check=False)

    def _signed_in(self, gh: str) -> bool:
        now = self._mono()
        if self._auth_at is not None and now - self._auth_at < AUTH_RECHECK_SECONDS:
            return self._auth_ok
        try:
            ok = self._run(gh, ["auth", "status", "--hostname", "github.com"]).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if ok != self._auth_ok or self._auth_at is None:
            if ok:
                log.info("gh signed in: pull requests are read")
            else:
                log.warning("gh is not signed in: pull requests are not read")
        self._auth_at, self._auth_ok = now, ok
        return ok

    def _lookup(self, gh: str, top: Path, branch: str) -> tuple[bool, dict | None]:
        args = ["pr", "list", "--head", branch, "--state", "all", "--limit", _LIST_LIMIT,
                "--json", _FIELDS]
        try:
            done = self._run(gh, args, cwd=top)
            items = json.loads(done.stdout) if done.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return False, None
        if not isinstance(items, list):
            return False, None
        own = next((i for i in items if isinstance(i, dict)
                    and i.get("isCrossRepository") is not True), None)
        value = None if own is None else summarize(own)
        if value is not None:
            if own.get("mergeable") == "UNKNOWN":
                value["conflict"] = self._conflict.get(value["url"], False)
            else:
                self._conflict[value["url"]] = value["conflict"]
        return True, value

    def read(self, panes: list[PaneInfo]) -> dict[int, dict | None]:
        gh = self._gh or find_gh()
        if gh is None or not self._signed_in(gh):
            return {}
        found: dict[tuple[Path, str], tuple[bool, dict | None]] = {}
        out: dict[int, dict | None] = {}
        for pane in panes:
            if pane.dead or not pane.cwd:
                continue
            where = _branch(Path(pane.cwd))
            if where is None:
                continue
            if where not in found:
                found[where] = (True, None) if _is_main(*where) else self._lookup(gh, *where)
            ok, value = found[where]
            if ok:
                out[pane.session_id] = value
        return out
