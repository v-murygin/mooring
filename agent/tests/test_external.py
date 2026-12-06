"""External sessions: a plain `claude` the agent did not start, tracked by `(pid, start)`."""
import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from wm_agent import procs, spool
from wm_agent.external import ExternalTracker
from wm_agent.http import CoreUnreachable

GONE_PID = 99_999_999


class FakeClient:
    """Records `(method, path, body)`; answers from per-path scripts. A script item is
    a status, a `(status, payload)` pair, an exception to raise, or a callable taking
    the body and returning one of those. An empty script answers 200 with `default`."""

    def __init__(self, default=None):
        self.calls = []
        self.scripts = {}
        self.default = default or {}

    def script(self, path, items):
        self.scripts[path] = list(items)

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        sent = json.loads(json.dumps(body))
        items = self.scripts.get(path) or []
        answer = items.pop(0) if items else (200, self.default.get(path, {}))
        if callable(answer) and not isinstance(answer, BaseException):
            answer = answer(sent)
        if isinstance(answer, int):
            answer = (answer, {})
        status = None if isinstance(answer, BaseException) else answer[0]
        self.calls.append((method, path, sent, status))
        if status is None:
            raise answer
        return answer

    def posted(self, path):
        """Every body POSTed to `path`, answered or not."""
        return [c[2] for c in self.calls if c[0] == "POST" and c[1] == path]

    def delivered(self, path):
        """The bodies POSTed to `path` that core answered with a 2xx."""
        return [c[2] for c in self.calls
                if c[0] == "POST" and c[1] == path and c[3] is not None and c[3] < 300]


def spool_lines(where):
    out = []
    for path in sorted(where.glob("*.jsonl")):
        out += [json.loads(line) for line in path.read_text().splitlines()]
    return out


def test_recheck_ends_a_dead_pid_and_a_reused_pid(tmp_path):
    me = os.getpid()
    mine = procs.start_time(me)
    rows = [{"session_id": 11, "generation": 0, "agent_pid": GONE_PID,
             "agent_pid_start": mine.isoformat()},
            {"session_id": 12, "generation": 0, "agent_pid": me,
             "agent_pid_start": (mine - timedelta(seconds=60)).isoformat()},
            {"session_id": 13, "generation": 0, "agent_pid": me,
             "agent_pid_start": mine.isoformat()}]
    client = FakeClient(default={"/api/machine/external-sessions": {"sessions": rows}})
    where = tmp_path / "spool"
    spool.set_marker(GONE_PID, "permission", "k1", spool=where)
    spool.set_marker(GONE_PID, "notify", "k2", spool=where)
    tracker = ExternalTracker(client, spool_dir=where)

    tracker.recheck_on_connect()

    ended = [r for r in spool_lines(where) if r["type"] == "wm.ended"]
    assert sorted(r["session_id"] for r in ended) == [11, 12]
    for r in ended:
        assert r["fields"] == {"pid_gone": True}
        assert r["generation"] == 0 and r["v"] == 1
    gone = next(r for r in ended if r["session_id"] == 11)
    assert (gone["agent_pid"], gone["agent_pid_start"]) == (GONE_PID, mine.isoformat())
    assert not spool.has_markers(GONE_PID, spool=where)
    assert tracker.lookup(me, mine) == (13, 0)
    assert tracker.lookup(GONE_PID, mine) is None
    assert tracker.lookup(me, mine - timedelta(seconds=60)) is None

    tracker.recheck_on_connect()   # core still lists the dead rows until the ends arrive
    assert len([r for r in spool_lines(where) if r["type"] == "wm.ended"]) == 2


def test_recheck_raises_when_core_cannot_be_reached(tmp_path):
    client = FakeClient()
    client.script("/api/machine/external-sessions", [CoreUnreachable("URLError"), 503])
    tracker = ExternalTracker(client, spool_dir=tmp_path / "spool")
    with pytest.raises(CoreUnreachable):
        tracker.recheck_on_connect()
    with pytest.raises(CoreUnreachable):
        tracker.recheck_on_connect()
    assert client.calls[0][0] == "GET"


def test_poll_ends_a_tracked_pid_that_is_gone(tmp_path):
    where = tmp_path / "spool"
    start = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
    tracker = ExternalTracker(FakeClient(), spool_dir=where)
    me = os.getpid()
    tracker.track(21, 0, GONE_PID, start, "/t/a.jsonl")
    tracker.track(22, 0, me, procs.start_time(me), None)
    spool.set_marker(GONE_PID, "question", "q", spool=where)

    tracker.poll()
    tracker.poll()

    ended = [r for r in spool_lines(where) if r["type"] == "wm.ended"]
    assert [(r["session_id"], r["fields"]) for r in ended] == [(21, {"pid_gone": True})]
    assert not spool.has_markers(GONE_PID, spool=where)
    assert tracker.lookup(GONE_PID, start) is None
    assert tracker.lookup(me, procs.start_time(me)) == (22, 0)


def test_transcript_path_is_stored_per_session(tmp_path):
    tracker = ExternalTracker(FakeClient(), spool_dir=tmp_path / "spool")
    start = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
    tracker.track(31, 0, 500, start, "/t/a.jsonl")
    assert tracker.transcript_path(31) == "/t/a.jsonl"
    tracker.set_transcript(31, "/t/b.jsonl")
    assert tracker.transcript_path(31) == "/t/b.jsonl"
    tracker.track(31, 0, 500, start, None)       # a re-check keeps the known path
    assert tracker.transcript_path(31) == "/t/b.jsonl"
    assert tracker.transcript_path(99) is None


def test_ended_record_carries_tracked_generation(tmp_path):
    # after Continue in panel core is on a newer generation: this end must not touch it
    where = tmp_path / "spool"
    start = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
    tracker = ExternalTracker(FakeClient(), spool_dir=where)
    tracker.track(21, 4, GONE_PID, start, None)
    assert tracker.lookup(GONE_PID, start) == (21, 4)

    tracker.poll()

    (ended,) = [r for r in spool_lines(where) if r["type"] == "wm.ended"]
    assert (ended["session_id"], ended["generation"]) == (21, 4)
    assert ended["fields"] == {"pid_gone": True}


def test_recheck_reads_generation(tmp_path):
    me = os.getpid()
    mine = procs.start_time(me)
    rows = [{"session_id": 11, "generation": 5, "agent_pid": GONE_PID,
             "agent_pid_start": mine.isoformat()},
            {"session_id": 13, "generation": 2, "agent_pid": me,
             "agent_pid_start": mine.isoformat()}]
    client = FakeClient(default={"/api/machine/external-sessions": {"sessions": rows}})
    where = tmp_path / "spool"
    tracker = ExternalTracker(client, spool_dir=where)

    tracker.recheck_on_connect()

    (ended,) = [r for r in spool_lines(where) if r["type"] == "wm.ended"]
    assert (ended["session_id"], ended["generation"]) == (11, 5)
    assert tracker.lookup(me, mine) == (13, 2)


def test_recheck_takes_the_listed_generation_for_a_tracked_pid(tmp_path):
    # a Continue in panel that did not stop the process: core put the row back as a live
    # external one at the generation of the failed resume
    me = os.getpid()
    mine = procs.start_time(me)
    rows = [{"session_id": 13, "generation": 3, "agent_pid": me,
             "agent_pid_start": mine.isoformat()}]
    client = FakeClient(default={"/api/machine/external-sessions": {"sessions": rows}})
    tracker = ExternalTracker(client, spool_dir=tmp_path / "spool")
    tracker.track(13, 2, me, mine, None)
    tracker.recheck_on_connect()
    assert tracker.lookup(me, mine) == (13, 3)


def test_a_row_put_back_at_a_newer_generation_is_ended_again(tmp_path):
    # the pid was reported gone on generation 2; a Continue in panel that did not take put the
    # row back at generation 3 with the same dead pid: it must be reported on 3 too
    mine = procs.start_time(os.getpid())
    rows = [{"session_id": 11, "generation": 2, "agent_pid": GONE_PID,
             "agent_pid_start": mine.isoformat()}]
    client = FakeClient(default={"/api/machine/external-sessions": {"sessions": rows}})
    where = tmp_path / "spool"
    tracker = ExternalTracker(client, spool_dir=where)
    tracker.recheck_on_connect()
    tracker.recheck_on_connect()
    rows[0]["generation"] = 3
    tracker.recheck_on_connect()
    tracker.recheck_on_connect()
    ended = [(r["session_id"], r["generation"]) for r in spool_lines(where)
             if r["type"] == "wm.ended"]
    assert ended == [(11, 2), (11, 3)]


@pytest.mark.parametrize("generation", [None, "2", True, 1.0], ids=["none", "str", "bool", "float"])
def test_row_without_generation_is_malformed(tmp_path, generation):
    me = os.getpid()
    mine = procs.start_time(me)
    alive = {"session_id": 13, "agent_pid": me, "agent_pid_start": mine.isoformat()}
    gone = {"session_id": 11, "agent_pid": GONE_PID, "agent_pid_start": mine.isoformat()}
    if generation is not None:
        alive["generation"] = gone["generation"] = generation
    client = FakeClient(default={"/api/machine/external-sessions": {"sessions": [alive, gone]}})
    where = tmp_path / "spool"
    tracker = ExternalTracker(client, spool_dir=where)

    tracker.recheck_on_connect()

    assert tracker.lookup(me, mine) is None
    assert spool_lines(where) == []
