"""The agent's map of the sessions it runs in tmux."""
import threading
from datetime import UTC, datetime

from wm_agent.session_map import Entry, SessionMap
from wm_agent.tmux import PaneInfo

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def _entry(session_id, pane_pid, **over):
    fields = {"session_id": session_id, "generation": 0, "pane_pid": pane_pid,
              "origin": "platform", "started_at": NOW, "prompted": True, "saw_hook": False,
              "claude_session_id": "abc", "transcript_path": None}
    return Entry(**(fields | over))


def test_session_map_lookup_update_and_rebuild():
    sessions = SessionMap()
    sessions.put(_entry(1, 100))
    sessions.put(_entry(2, 200))
    assert sessions.by_pane_pid(200).session_id == 2
    assert sessions.by_pane_pid(999) is None
    assert sessions.contains(1) and not sessions.contains(3)
    updated = sessions.update(1, saw_hook=True, transcript_path="/t.jsonl")
    assert updated == sessions.get(1)
    assert (updated.saw_hook, updated.transcript_path, updated.pane_pid) == (True, "/t.jsonl", 100)
    assert sessions.update(3, saw_hook=True) is None
    sessions.remove(2)
    sessions.remove(2)
    assert [e.session_id for e in sessions.entries()] == [1]

    sessions.rebuild([PaneInfo(7, False, None, None, 700, 3),
                      PaneInfo(8, True, 0, None, 800, None)], NOW)
    assert sorted(e.session_id for e in sessions.entries()) == [7, 8]
    seven = sessions.get(7)
    assert seven == Entry(7, 3, 700, "unknown", NOW, False, True, None, None)
    assert sessions.get(8).generation == 0 and sessions.by_pane_pid(800).session_id == 8
    assert all(e.saw_hook for e in sessions.entries())
    assert sessions.lock_for(5) is sessions.lock_for(5)
    assert sessions.lock_for(5) is not sessions.lock_for(6)


def test_lock_for_hands_one_lock_to_concurrent_callers():
    sessions = SessionMap()
    seen = []
    barrier = threading.Barrier(8)

    def grab():
        barrier.wait()
        seen.append(sessions.lock_for(9))

    threads = [threading.Thread(target=grab) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len({id(lock) for lock in seen}) == 1
