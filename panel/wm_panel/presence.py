"""The presence reporter: which sessions the owner is watching, from the relay to core.

One background task beside the app. Every POLL_SECONDS it reads the relay's watched sessions
and puts the whole set to core's `PUT /api/presence` when it changed, and again every
REFRESH_SECONDS while it is not empty, inside core's 45 s hold. A failed report is tried
again REFRESH_SECONDS later. Nothing here is needed for a notice to go out: a panel that stops
reporting lets core's set lapse, and every notice is sent as usual.
"""
import asyncio
import contextlib
import logging
import time

from wm_panel import relay

log = logging.getLogger("wm-panel.presence")

POLL_SECONDS = 1.0
REFRESH_SECONDS = 15.0


class PresenceReporter:
    """`core_call(method, path, body) -> (status, payload)` is `upstream.call` (blocking, run
    in a thread)."""

    def __init__(self, core_call, *, poll: float = POLL_SECONDS,
                 refresh: float = REFRESH_SECONDS):
        self._core_call = core_call
        self._poll = poll
        self._refresh = refresh
        self._sent: list[int] | None = None  # None: nothing reported yet, or the last failed
        self._sent_at = 0.0
        self._failed_at: float | None = None

    async def run_once(self, now: float | None = None) -> bool:
        """Report the set if it is due; whether a report was made and core took it."""
        now = time.monotonic() if now is None else now
        watched = relay.registry.watched_sessions(now)
        due = watched != self._sent or (watched and now - self._sent_at >= self._refresh)
        if not due or (self._failed_at is not None and now - self._failed_at < self._refresh):
            return False
        try:
            status, _ = await asyncio.to_thread(
                self._core_call, "PUT", "/api/presence", {"session_ids": watched})
        except Exception as exc:  # noqa: BLE001 - the reporter outlives any one failure
            log.warning("presence report failed: %s", type(exc).__name__)
            status = None
        if status != 200:
            if status is not None:
                log.warning("presence report answered %s", status)
            self._sent, self._failed_at = None, now
            return False
        self._sent, self._sent_at, self._failed_at = watched, now, None
        return True

    async def run(self, stop: asyncio.Event) -> None:
        """Until `stop` is set; nothing here raises."""
        while not stop.is_set():
            await self.run_once()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self._poll)
