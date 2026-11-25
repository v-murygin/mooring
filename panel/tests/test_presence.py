"""Presence: a viewer's `presence` frame, the relay's watched set and its reports to a fake core.

One `asyncio.run` per test, as in `test_relay.py`. conftest stubs `PresenceReporter.run` for
every test; the real one is kept here as REAL_RUN, read when this module is imported.
"""
import asyncio
import json

import pytest
from test_relay import settle, viewer

from wm_panel import presence, relay

REAL_RUN = presence.PresenceReporter.run


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch):
    monkeypatch.setattr(relay, "registry", relay.Registry())


class FakeCore:
    """`upstream.call`'s shape: records every call and answers `status`, or raises `error`."""

    def __init__(self, status=200, error=None):
        self.calls = []
        self.status = status
        self.error = error

    def __call__(self, method, path, body=None, **options):
        self.calls.append((method, path, body))
        self.options = options
        if self.error is not None:
            raise self.error
        return self.status, {"ok": True}

    def reported(self):
        return [body["session_ids"] for _, _, body in self.calls]


def test_a_presence_frame_marks_the_session_watched_until_it_goes_stale():
    async def body():
        ws, v = await viewer("7", 1, streams=("chat",))
        assert relay.registry.watched_sessions() == []
        ws.push({"t": "presence", "active": True})
        await settle()
        assert v.active is True
        assert relay.registry.watched_sessions() == [7]
        stale = v.active_at + relay.PRESENCE_STALE_SECONDS
        assert relay.registry.watched_sessions(stale - 0.1) == [7]
        assert relay.registry.watched_sessions(stale) == []
        ws.push({"t": "presence", "active": False})
        await settle()
        assert relay.registry.watched_sessions() == []
        assert ws.sent == [json.dumps({"t": "agent", "online": False})]   # never answered
    asyncio.run(body())


def test_one_active_viewer_is_enough_and_a_closed_tab_stops_counting():
    async def body():
        w1, _ = await viewer("3", 1)
        w2, _ = await viewer("3", 1)
        w3, _ = await viewer("12", 2)
        w1.push({"t": "presence", "active": True})
        w2.push({"t": "presence", "active": False})
        w3.push({"t": "presence", "active": True})
        await settle()
        assert relay.registry.watched_sessions() == [3, 12]
        w1.hang_up()
        await settle()
        assert relay.registry.watched_sessions() == [12]
    asyncio.run(body())


@pytest.mark.parametrize("frame", [
    {"t": "presence"}, {"t": "presence", "active": 1}, {"t": "presence", "active": "true"},
    {"t": "presence", "active": None},
])
def test_a_malformed_presence_frame_changes_nothing(frame):
    async def body():
        ws, v = await viewer("5", 1)
        ws.push({"t": "presence", "active": True})
        await settle()
        ws.push(frame)
        await settle()
        assert v.active is True and relay.registry.watched_sessions() == [5]
    asyncio.run(body())


def test_a_route_viewer_is_never_watching():
    v = relay.Viewer(None, "9", 1, frozenset({"terminal"}), "route-1")
    assert v.active is False
    assert relay.registry.watched_sessions() == []


def test_the_reporter_puts_the_set_on_change_and_refreshes_it():
    async def body():
        core = FakeCore()
        reporter = presence.PresenceReporter(core, refresh=15.0)
        assert await reporter.run_once(100.0)              # the first report clears core's set
        assert core.calls == [("PUT", "/api/presence", {"session_ids": []})]
        assert not await reporter.run_once(101.0)          # unchanged and empty: nothing
        _, v = await viewer("4", 1)
        relay.registry.set_presence(v, True, now=101.5)
        assert await reporter.run_once(102.0)
        assert not await reporter.run_once(110.0)          # unchanged, inside the refresh
        relay.registry.set_presence(v, True, now=116.0)    # the browser's heartbeat
        assert await reporter.run_once(117.0)              # refreshed for core's hold
        relay.registry.set_presence(v, False, now=118.0)
        assert await reporter.run_once(118.5)
        assert core.reported() == [[], [4], [4], []]
    asyncio.run(body())


@pytest.mark.parametrize("core", [FakeCore(status=500), FakeCore(error=OSError("down"))])
def test_a_failed_report_is_tried_again_after_the_refresh(core):
    async def body():
        reporter = presence.PresenceReporter(core, refresh=15.0)
        _, v = await viewer("4", 1)
        relay.registry.set_presence(v, True, now=99.0)
        assert not await reporter.run_once(100.0)
        assert not await reporter.run_once(105.0)          # no retry storm on a core outage
        assert len(core.calls) == 1
        core.status, core.error = 200, None
        relay.registry.set_presence(v, True, now=114.0)
        assert await reporter.run_once(115.0)
        assert core.reported() == [[4], [4]]
    asyncio.run(body())


def test_a_set_that_shrank_is_tried_again_soon_after_a_failure():
    async def body():
        core = FakeCore()
        reporter = presence.PresenceReporter(core, refresh=15.0)
        _, v = await viewer("4", 1)
        relay.registry.set_presence(v, True, now=99.0)
        assert await reporter.run_once(100.0)
        core.status = 500                                  # core goes down
        relay.registry.set_presence(v, False, now=101.0)   # and the owner walks away
        assert not await reporter.run_once(101.0)
        assert not await reporter.run_once(102.0)          # not every poll
        assert not await reporter.run_once(101.0 + presence.SHRINK_RETRY_SECONDS)
        core.status = 200
        assert await reporter.run_once(101.0 + 2 * presence.SHRINK_RETRY_SECONDS)
        assert core.reported() == [[4], [], [], []]
    asyncio.run(body())


def test_a_set_that_grew_after_a_failure_waits_the_refresh():
    async def body():
        core = FakeCore(status=500)
        reporter = presence.PresenceReporter(core, refresh=15.0)
        assert not await reporter.run_once(100.0)          # core held nothing it could lose
        _, v = await viewer("4", 1)
        relay.registry.set_presence(v, True, now=101.0)
        assert not await reporter.run_once(101.0 + presence.SHRINK_RETRY_SECONDS)
        assert core.reported() == [[]]
    asyncio.run(body())


def test_the_reporter_stops_with_the_app_and_clears_what_core_holds():
    async def body():
        core = FakeCore()
        _, v = await viewer("4", 1)
        relay.registry.set_presence(v, True)
        stop = asyncio.Event()
        reporter = presence.PresenceReporter(core, poll=0.01)
        task = asyncio.create_task(REAL_RUN(reporter, stop))
        await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, 1.0)
        assert core.reported()[0] == [4] and core.reported()[-1] == []
        assert core.options == {"read_timeout": presence.STOP_TIMEOUT_SECONDS}
    asyncio.run(body())


@pytest.mark.parametrize("error", [None, OSError("down")])
def test_the_stop_report_is_skipped_when_core_holds_nothing_and_never_raises(error):
    async def body():
        core = FakeCore()
        reporter = presence.PresenceReporter(core)
        await reporter.stop()
        assert core.calls == []
        _, v = await viewer("4", 1)
        relay.registry.set_presence(v, True)
        assert await reporter.run_once()
        core.error = error
        await reporter.stop()
        assert core.reported() == [[4], []]
    asyncio.run(body())
