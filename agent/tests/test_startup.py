"""The startup check: a session whose Claude has not answered `initialize` 30 s after its start."""
import json
from datetime import UTC, datetime, timedelta

from wm_agent import spool, startup
from wm_agent.session_map import Entry, SessionMap

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def entry(session_id, *, generation=0, pane_pid=1000, age=31, identified=False):
    return Entry(session_id=session_id, generation=generation, pane_pid=pane_pid,
                 origin="platform", started_at=NOW - timedelta(seconds=age), prompted=True,
                 identified=identified, agent_session_id="c-1", transcript_path=None, agent="claude")


def timeouts():
    lines = []
    for path in sorted(spool.default_dir().glob("*.jsonl")):
        lines += [json.loads(line) for line in path.read_text().splitlines()]
    return [r for r in lines if r["type"] == "wm.startup_timeout"]


def test_startup_timeout_fires_once_and_never_once_identified():
    smap = SessionMap()
    smap.put(entry(501, generation=2, pane_pid=4321))
    smap.put(entry(502, identified=True))
    smap.put(entry(503, age=29))

    startup.check(smap, NOW)
    startup.check(smap, NOW)

    fired = timeouts()
    assert len(fired) == 1
    one = fired[0]
    assert (one["session_id"], one["generation"], one["agent_pid"]) == (501, 2, 4321)
    assert one["fields"] == {} and one["v"] == 1

    smap.update(501, generation=3, started_at=NOW - timedelta(seconds=40))
    startup.check(smap, NOW)
    assert [(r["session_id"], r["generation"]) for r in timeouts()] == [(501, 2), (501, 3)]


def test_startup_seconds_is_thirty():
    assert startup.STARTUP_SECONDS == 30
    smap = SessionMap()
    smap.put(entry(511, age=30))
    startup.check(smap, NOW)
    assert [r["session_id"] for r in timeouts()] == [511]
