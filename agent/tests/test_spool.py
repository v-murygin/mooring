"""The spool: the append-only day files every event goes through, and the waiting
markers the fast hook path reads."""
import json
import os
import stat

import pytest

from wm_agent import spool
from wm_agent.paths import spool_dir


@pytest.fixture(autouse=True)
def _no_outer_spool(monkeypatch):
    monkeypatch.delenv("WM_SPOOL", raising=False)


def _names(where):
    """Marker names without their per-request nonce."""
    return sorted(p.name.rsplit(".", 1)[0] for p in where.glob("*.waiting.*"))


def test_default_dir_follows_the_state_dir_unless_wm_spool_is_set(monkeypatch, tmp_path):
    assert spool.default_dir() == spool_dir()
    monkeypatch.setenv("WM_SPOOL", str(tmp_path / "elsewhere"))
    assert spool.default_dir() == tmp_path / "elsewhere"


def test_append_writes_one_line_per_record_into_a_private_day_file():
    spool.append({"at": "2026-11-20T23:59:59+00:00", "type": "A", "fields": {"m": "ü"}})
    spool.append({"at": "2026-11-20T10:00:00+00:00", "type": "B", "fields": {}})
    day = spool_dir() / "2026-11-20.jsonl"
    text = day.read_text(encoding="utf-8")
    assert text.endswith("\n") and len(text.splitlines()) == 2
    assert '"m":"ü"' in text
    assert [json.loads(line)["type"] for line in text.splitlines()] == ["A", "B"]
    assert stat.S_IMODE(day.stat().st_mode) == 0o600
    assert stat.S_IMODE(spool_dir().stat().st_mode) == 0o700


def test_markers_are_set_cleared_and_counted_per_pid(tmp_path):
    where = tmp_path / "sp"
    spool.set_marker(10, "permission", "k1", {"agent_id": None, "tool_name": "Bash"}, spool=where)
    spool.set_marker(10, "question", "k2", {"agent_id": "a", "tool_name": "AskUserQuestion"},
                     spool=where)
    spool.set_marker(11, "notify", "notify", spool=where)
    assert _names(where) == ["10.waiting.permission.k1", "10.waiting.question.k2",
                             "11.waiting.notify.notify"]
    (path,) = where.glob("10.waiting.permission.k1.*")
    body = json.loads(path.read_text())
    assert body["agent_id"] is None and body["tool_name"] == "Bash" and body["at"]
    assert spool.has_markers(10, spool=where) and not spool.has_markers(12, spool=where)

    spool.clear_marker(10, "permission", "k1", spool=where)
    spool.clear_marker(10, "permission", "missing", spool=where)
    assert _names(where) == ["10.waiting.question.k2", "11.waiting.notify.notify"]
    spool.clear_marker(11, "notify", None, spool=where)
    assert _names(where) == ["10.waiting.question.k2"]
    assert not list(where.glob(".*"))
    with pytest.raises(ValueError):
        spool.set_marker(10, "bogus", "k", spool=where)


def test_two_requests_with_one_key_are_two_markers_cleared_oldest_first(tmp_path):
    where = tmp_path / "sp"
    spool.set_marker(3, "permission", "k", {"tool_name": "Bash", "at": "2026-11-20T10:00:02+00:00"},
                     spool=where)
    spool.set_marker(3, "permission", "k", {"tool_name": "Bash", "at": "2026-11-20T10:00:01+00:00"},
                     spool=where)
    spool.set_marker(3, "permission", "k2", {"tool_name": "Bash"}, spool=where)
    assert _names(where) == ["3.waiting.permission.k", "3.waiting.permission.k",
                             "3.waiting.permission.k2"]
    spool.clear_marker(3, "permission", "k", spool=where)
    (left,) = where.glob("3.waiting.permission.k.*")
    assert json.loads(left.read_text())["at"] == "2026-11-20T10:00:02+00:00"
    spool.clear_marker(3, "permission", "k", spool=where)
    assert _names(where) == ["3.waiting.permission.k2"]


def test_clear_oldest_marker_matches_agent_and_tool_not_key(tmp_path):
    where = tmp_path / "sp"
    spool.set_marker(5, "permission", "new", {"agent_id": None, "tool_name": "Bash",
                                              "at": "2026-11-20T10:00:02+00:00"}, spool=where)
    spool.set_marker(5, "permission", "old", {"agent_id": None, "tool_name": "Bash",
                                              "at": "2026-11-20T10:00:01+00:00"}, spool=where)
    spool.set_marker(5, "permission", "sub", {"agent_id": "a1", "tool_name": "Bash",
                                              "at": "2026-11-20T10:00:00+00:00"}, spool=where)
    spool.set_marker(5, "notify", "notify", {"at": "2026-11-20T09:00:00+00:00"}, spool=where)

    assert spool.clear_oldest_marker(5, ("permission", "question"), None, "Bash", spool=where)
    assert _names(where) == ["5.waiting.notify.notify", "5.waiting.permission.new",
                             "5.waiting.permission.sub"]
    assert not spool.clear_oldest_marker(5, ("permission",), None, "Edit", spool=where)
    assert not spool.clear_oldest_marker(6, ("permission",), None, "Bash", spool=where)
    assert spool.clear_oldest_marker(5, ("permission",), "a1", "Bash", spool=where)
    assert _names(where) == ["5.waiting.notify.notify", "5.waiting.permission.new"]


def test_blobs_live_under_blobs_and_are_written_whole(tmp_path):
    where = tmp_path / "sp"
    spool.write_blob("e1.json", {"summary": "done", "attachments": []}, spool=where)
    path = spool.blob_path("e1.json", spool=where)
    assert path == where / "blobs" / "e1.json"
    assert json.loads(path.read_text()) == {"summary": "done", "attachments": []}
    assert os.listdir(where / "blobs") == ["e1.json"]


def test_clear_oldest_keyed_matches_the_key_across_kinds(tmp_path):
    where = tmp_path / "sp"
    spool.set_marker(5, "question", "k", {"at": "2026-11-20T10:00:02+00:00"}, spool=where)
    spool.set_marker(5, "permission", "k", {"at": "2026-11-20T10:00:01+00:00"}, spool=where)
    spool.set_marker(5, "permission", "k2", {"at": "2026-11-20T10:00:00+00:00"}, spool=where)
    spool.set_marker(5, "notify", "k", {"at": "2026-11-20T09:00:00+00:00"}, spool=where)
    assert spool.clear_oldest_keyed(5, ("permission", "question"), "k", spool=where)
    assert _names(where) == ["5.waiting.notify.k", "5.waiting.permission.k2",
                             "5.waiting.question.k"]
    assert not spool.clear_oldest_keyed(6, ("permission", "question"), "k", spool=where)
    assert not spool.clear_oldest_keyed(5, ("permission",), "k*", spool=where)
    assert spool.clear_oldest_keyed(5, ("permission", "question"), "k", spool=where)
    assert not spool.clear_oldest_keyed(5, ("permission", "question"), "k", spool=where)
    assert _names(where) == ["5.waiting.notify.k", "5.waiting.permission.k2"]
