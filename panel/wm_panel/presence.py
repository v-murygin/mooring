"""The presence reporter: which sessions the owner is watching, from the relay to core.

One background task beside the app. Every POLL_SECONDS it reads the relay's watched sessions
and puts the whole set to core's `PUT /api/presence` when it changed, and again every
REFRESH_SECONDS while it is not empty, inside core's 45 s hold. After a failed report the next
one waits REFRESH_SECONDS, unless the set lost a session core may still hold: that is the safe
direction, so it is tried again after SHRINK_RETRY_SECONDS. On stop it puts the empty set once,
best effort, so core stops quieting at once. Nothing here is needed for a notice to go out: a
panel that stops reporting lets core's set lapse, and every notice is sent as usual.
"""
import asyncio
import contextlib
import logging
import time

from wm_panel import relay

log = logging.getLogger("wm-panel.presence")

PATH = "/api/presence"
POLL_SECONDS = 1.0
REFRESH_SECONDS = 15.0
SHRINK_RETRY_SECONDS = 3.0
# The report on stop must not hold the shutdown.
STOP_TIMEOUT_SECONDS = 2.0


class PresenceReporter:
    """`core_call(method, path, body, *, read_timeout=None) -> (status, payload)` is
    `upstream.call` (blocking, run in a thread)."""

    def __init__(self, core_call, *, poll: float = POLL_SECONDS,
                 refresh: float = REFRESH_SECONDS):
        self._core_call = core_call
        self._poll = poll
        self._refresh = refresh
        self._acked: list[int] | None = None  # the last set core took; None: none yet
        self._acked_at = 0.0
        # Every id core may hold: the last set it took and every set sent since that failed
        # (a failed call may still have reached it).
        self._may_hold: set[int] = set()
        self._failed_at: float | None = None

    def _due(self, watched: list[int], now: float) -> bool:
        if self._failed_at is not None:
            since = now - self._failed_at
            shrank = bool(self._may_hold - set(watched))
            return since >= self._refresh or (shrank and since >= SHRINK_RETRY_SECONDS)
        return watched != self._acked or bool(watched and now - self._acked_at >= self._refresh)

    async def run_once(self, now: float | None = None) -> bool:
        """Report the set if it is due; whether a report was made and core took it."""
        now = time.monotonic() if now is None else now
        watched = relay.registry.watched_sessions(now)
        if not self._due(watched, now):
            return False
        try:
            status, _ = await asyncio.to_thread(
                self._core_call, "PUT", PATH, {"session_ids": watched})
        except Exception as exc:  # noqa: BLE001 - the reporter outlives any one failure
            log.warning("presence report failed: %s", type(exc).__name__)
            status = None
        if status != 200:
            if status is not None:
                log.warning("presence report answered %s", status)
            self._may_hold |= set(watched)
            self._failed_at = now
            return False
        self._acked, self._acked_at, self._failed_at = watched, now, None
        self._may_hold = set(watched)
        return True

    async def stop(self) -> None:
        """Put the empty set once, when core may hold any session; errors are ignored."""
        if not self._may_hold:
            return
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.to_thread(
                self._core_call, "PUT", PATH, {"session_ids": []},
                read_timeout=STOP_TIMEOUT_SECONDS), STOP_TIMEOUT_SECONDS + 1)

    async def run(self, stop: asyncio.Event) -> None:
        """Until `stop` is set, then `stop()`; nothing here raises."""
        while not stop.is_set():
            await self.run_once()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self._poll)
        await self.stop()
