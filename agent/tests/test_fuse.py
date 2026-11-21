"""The crash-loop fuse: the agent's one start counter and its breadcrumb."""
import json

from wm_agent import fuse
from wm_agent.paths import state_dir


def test_the_fuse_files_live_in_the_state_dir():
    assert fuse.crashloop_path() == state_dir() / "agent.crashloop"
    assert fuse.starts_path() == state_dir() / "agent.starts"


def test_five_starts_in_ten_minutes_are_allowed():
    assert all(fuse.record_start(1000.0 + i) for i in range(fuse.MAX_STARTS))
    assert not fuse.crashloop_path().exists()


def test_six_starts_in_ten_minutes_trip_the_fuse_and_clear_the_window():
    results = [fuse.record_start(1000.0 + i) for i in range(fuse.MAX_STARTS + 1)]
    assert results == [True] * fuse.MAX_STARTS + [False]
    note = fuse.crashloop_path().read_text()
    assert "launchctl kickstart -k gui/$(id -u)/com.murygin.workflow-murygin.agent" in note
    assert f"{fuse.MAX_STARTS + 1} starts inside {fuse.START_WINDOW_SECONDS}s" in note
    # Deleting the breadcrumb is the whole recovery: the window is empty.
    assert json.loads(fuse.starts_path().read_text()) == []
    fuse.crashloop_path().unlink()
    assert fuse.record_start(1010.0) is True


def test_starts_older_than_the_window_do_not_count():
    for i in range(fuse.MAX_STARTS):
        assert fuse.record_start(1000.0 + i)
    assert fuse.record_start(1000.0 + fuse.START_WINDOW_SECONDS + 10) is True
    assert json.loads(fuse.starts_path().read_text()) == [1000.0 + fuse.START_WINDOW_SECONDS + 10]


def test_a_corrupt_starts_file_is_no_history():
    fuse.starts_path().parent.mkdir(parents=True, exist_ok=True)
    fuse.starts_path().write_text("{not json")
    assert fuse.record_start(1000.0) is True
    assert json.loads(fuse.starts_path().read_text()) == [1000.0]


def test_commanded_starts_never_trip_the_fuse():
    for i in range(fuse.MAX_STARTS * 3):
        now = 1000.0 + i
        fuse.mark_commanded(now)
        assert fuse.record_start(now + 1) is True
    assert not fuse.crashloop_path().exists()


def test_crash_starts_still_trip_at_the_same_threshold_around_commanded_ones():
    fuse.mark_commanded(1000.0)
    assert fuse.record_start(1001.0)
    results = [fuse.record_start(1002.0 + i) for i in range(fuse.MAX_STARTS + 1)]
    assert results == [True] * fuse.MAX_STARTS + [False]
    assert fuse.crashloop_path().exists()


def test_a_stale_commanded_marker_does_not_excuse_a_crash_start():
    fuse.mark_commanded(1000.0)
    for i in range(fuse.MAX_STARTS + 1):
        last = fuse.record_start(1000.0 + fuse.COMMANDED_TTL_SECONDS + 1 + i)
    assert last is False


def test_clear_removes_a_tripped_fuse_and_the_window():
    for i in range(fuse.MAX_STARTS + 1):
        fuse.record_start(1000.0 + i)
    assert "starts inside" in fuse.clear()
    assert not fuse.crashloop_path().exists() and not fuse.starts_path().exists()
    assert fuse.clear() is None
