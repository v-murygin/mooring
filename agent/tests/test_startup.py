"""The startup check: a session that has shown no hook 20 s after its start."""
import json
from datetime import UTC, datetime, timedelta

from wm_agent import spool, startup
from wm_agent.session_map import Entry, SessionMap

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def entry(session_id, *, generation=0, pane_pid=1000, age=21, saw_hook=False):
    return Entry(session_id=session_id, generation=generation, pane_pid=pane_pid,
                 origin="platform", started_at=NOW - timedelta(seconds=age), prompted=True,
                 saw_hook=saw_hook, claude_session_id="c-1", transcript_path=None)


def timeouts():
    lines = []
    for path in sorted(spool.default_dir().glob("*.jsonl")):
        lines += [json.loads(line) for line in path.read_text().splitlines()]
    return [r for r in lines if r["type"] == "wm.startup_timeout"]


def test_startup_timeout_fires_once_and_not_after_a_hook():
    smap = SessionMap()
    smap.put(entry(501, generation=2, pane_pid=4321))
    smap.put(entry(502, saw_hook=True))
    smap.put(entry(503, age=19))

    startup.check(smap, NOW)
    startup.check(smap, NOW)

    fired = timeouts()
    assert len(fired) == 1
    one = fired[0]
    assert (one["session_id"], one["generation"], one["claude_pid"]) == (501, 2, 4321)
    assert one["fields"] == {} and one["v"] == 1

    smap.update(501, generation=3, started_at=NOW - timedelta(seconds=30))
    startup.check(smap, NOW)
    assert [(r["session_id"], r["generation"]) for r in timeouts()] == [(501, 2), (501, 3)]


def test_startup_seconds_is_twenty():
    assert startup.STARTUP_SECONDS == 20
    smap = SessionMap()
    smap.put(entry(511, age=20))
    startup.check(smap, NOW)
    assert [r["session_id"] for r in timeouts()] == [511]
