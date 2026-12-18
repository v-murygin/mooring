"""The Codex accounts of this Mac for the heartbeat: one per `CODEX_HOME` folder of
`codex_homes`, read through a one-shot `codex app-server` in each home (`account/read` and
`account/rateLimits/read`), every `READ_SECONDS` on a thread of its own, never inside a beat.

An account's email reaches core only as its label; the plan, the auth mode and every other field
of the answers stay here. Mooring never reads a Codex auth file.
"""
import logging
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import oneshot
from wm_agent.adapters import codex_launch
from wm_agent.adapters.jsonrpc import JsonRpcError

log = logging.getLogger("wm.codex_accounts")

READ_SECONDS = 300.0
# The wait after a read where a home did not finish.
RETRY_SECONDS = 60.0
# Each home's read; with the one-shot lock's wait it stays within the thread's progress bound.
READ_TIMEOUT_SECONDS = 10.0
THREAD_BOUND_SECONDS = 120.0
PROGRESS_SECONDS = 10.0
# Core's longest account label.
LABEL_MAX = 200
# A read that did not end, as against Codex's own answer: it says nothing about being signed in.
TRANSPORT_FAILURES = (oneshot.TIMED_OUT, oneshot.EXITED, oneshot.LINE_TOO_LONG)
# A rate limit window's length in minutes, as the heartbeat names it.
WINDOWS = {300: "fiveHour", 10080: "sevenDay"}


def _iso(seconds) -> str | None:
    if isinstance(seconds, bool) or not isinstance(seconds, int | float):
        return None
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _usage(answer: object) -> dict | None:
    """`{fiveHour, sevenDay}` from the snapshot's windows, each `{pct, resetsAt}` or null."""
    limits = answer.get("rateLimits") if isinstance(answer, dict) else None
    if not isinstance(limits, dict):
        return None
    usage: dict = {name: None for name in WINDOWS.values()}
    for key in ("primary", "secondary"):
        window = limits.get(key)
        if not isinstance(window, dict) or window.get("windowDurationMins") not in WINDOWS:
            continue
        used = window.get("usedPercent")
        pct = None if isinstance(used, bool) or not isinstance(used, int | float) \
            else min(100, round(used))
        usage[WINDOWS[window["windowDurationMins"]]] = {"pct": pct,
                                                        "resetsAt": _iso(window.get("resetsAt"))}
    return usage


def _account(number: int, answers: list) -> dict:
    account_answer, limits = (answers + [None, None])[:2]
    account = account_answer.get("account") if isinstance(account_answer, dict) else None
    signed_in = isinstance(account, dict)
    email = account.get("email") if signed_in else None
    label = email[:LABEL_MAX] if isinstance(email, str) and email else f"Codex {number}"
    return {"agent": codex_launch.AGENT, "id": number, "label": label, "active": number == 1,
            "signed_in": signed_in,
            "usage": _usage(limits) if signed_in and not isinstance(limits, JsonRpcError)
            else None}


def read(homes: tuple[Path, ...], *, env: Mapping[str, str], cwd: Path,
         previous: list[dict] | None = None, run: Callable = oneshot.run,
         on_progress: Callable[[], None] = lambda: None) -> tuple[list[dict] | None, bool]:
    """`([{agent, id, label, active, signed_in, usage}], complete)`, one account per home in
    order: `id` its position from 1, the first `active`. A home whose answer says it is signed
    out, or whose read Codex refused, is `signed_in: false` with no usage. A home whose read did
    not finish (a timeout, a busy one-shot lock, an early exit) keeps its entry in `previous` and
    makes `complete` False; with no such entry the accounts are None, as they are for a Mac
    where `codex` cannot start at all (`[]`, complete)."""
    accounts: list[dict | None] = []
    complete = True
    for number, home in enumerate(homes, start=1):
        answers = list(run(codex_launch.APP_SERVER, env=codex_launch.child_env(env, home),
                           cwd=cwd, handshake=codex_launch.handshake(),
                           requests=[("account/read", {"refreshToken": False}),
                                     ("account/rateLimits/read", None)],
                           timeout=READ_TIMEOUT_SECONDS))
        on_progress()
        if oneshot.NOT_STARTED in answers:
            return [], True
        if any(answer in TRANSPORT_FAILURES for answer in answers):
            complete = False
            kept = previous[number - 1] if previous and number <= len(previous) else None
            accounts.append(kept)
            continue
        accounts.append(_account(number, answers))
    return (None if None in accounts else accounts), complete  # type: ignore[return-value]


class CodexAccounts:
    """The last read, for the heartbeat; None until a first read ends."""

    def __init__(self, homes: tuple[Path, ...], *, env: Mapping[str, str], cwd: Path,
                 run: Callable = oneshot.run) -> None:
        self._homes = homes
        self._env = dict(env)
        self._cwd = cwd
        self._run = run
        self._lock = threading.Lock()
        self._current: list[dict] | None = None

    def current(self) -> list[dict] | None:
        with self._lock:
            return self._current

    def read_once(self, on_progress: Callable[[], None] = lambda: None) -> bool:
        """One read; whether every home finished."""
        accounts, complete = read(self._homes, env=self._env, cwd=self._cwd,
                                  previous=self.current(), run=self._run,
                                  on_progress=on_progress)
        if accounts is not None:
            with self._lock:
                self._current = accounts
        return complete

    def run(self, stop: threading.Event, on_progress: Callable[[], None]) -> None:
        """An extra daemon thread: a read now, then every `READ_SECONDS`, or `RETRY_SECONDS`
        after a read that did not finish."""
        while not stop.is_set():
            on_progress()
            try:
                complete = self.read_once(on_progress)
            except Exception as error:  # noqa: BLE001 - one failed read must not end the loop
                log.error("Codex accounts read raised %s", type(error).__name__)
                complete = False
            wait = READ_SECONDS if complete else RETRY_SECONDS
            for _ in range(int(wait / PROGRESS_SECONDS)):
                on_progress()
                if stop.wait(PROGRESS_SECONDS):
                    return
