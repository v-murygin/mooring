"""The agent's map of the sessions it runs in tmux."""
import threading
from datetime import UTC, datetime

from tests.realtmux import fake_bin_on_path, read_log, use_real_tmux, wait_for, write_fake_claude
from wm_agent import tmux
from wm_agent.session_map import Entry, SessionMap
from wm_agent.tmux import PaneInfo

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def _entry(session_id, pane_pid, **over):
    fields = {"session_id": session_id, "generation": 0, "pane_pid": pane_pid,
              "origin": "platform", "started_at": NOW, "prompted": True, "identified": False,
              "agent_session_id": "abc", "transcript_path": None, "agent": "claude"}
    return Entry(**(fields | over))


def test_session_map_lookup_update_and_rebuild():
    sessions = SessionMap()
    sessions.put(_entry(1, 100))
    sessions.put(_entry(2, 200))
    assert sessions.contains(1) and not sessions.contains(3)
    updated = sessions.update(1, identified=True, transcript_path="/t.jsonl")
    assert updated == sessions.get(1)
    assert (updated.identified, updated.transcript_path, updated.pane_pid) == (True, "/t.jsonl", 100)
    assert sessions.update(3, identified=True) is None
    sessions.remove(2)
    sessions.remove(2)
    assert [e.session_id for e in sessions.entries()] == [1]

    sessions.rebuild([PaneInfo(7, False, None, None, 700, 3),
                      PaneInfo(8, True, 0, None, 800, None)], NOW)
    assert sorted(e.session_id for e in sessions.entries()) == [7, 8]
    seven = sessions.get(7)
    assert seven == Entry(7, 3, 700, "platform", NOW, False, True, None, None, "")
    assert sessions.get(8).generation == 0 and sessions.get(8).pane_pid == 800
    assert all(e.identified for e in sessions.entries())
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


def test_entry_agent_persists(tmp_path, short_state, monkeypatch):
    """The pane names its agent, so the map an agent restart rebuilds runs the right adapter."""
    use_real_tmux(monkeypatch)
    log = tmp_path / "log"
    write_fake_claude(fake_bin_on_path(monkeypatch, tmp_path), log)
    tmux.new_session(7, tmp_path, ["claude"], {"WM_FAKE_EXIT": "0"}, 0, agent="codex")
    wait_for(lambda: read_log(log))
    dead = wait_for(lambda: next((p for p in tmux.list_panes() if p.dead), None))
    assert dead.agent == "codex"
    tmux.respawn(7, ["claude"], {}, 1, tmp_path, agent="other")
    sessions = SessionMap()
    sessions.rebuild(tmux.list_panes(), NOW)
    assert sessions.get(7).agent == "other" and sessions.get(7).generation == 1
