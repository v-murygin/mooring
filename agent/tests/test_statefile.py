import json
import os
import stat
import threading
from pathlib import Path

import pytest

from wm_agent import statefile


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_write_json_is_atomic_and_0600(tmp_path, monkeypatch):
    target = tmp_path / "state" / "status.json"
    statefile.write_json(target, {"v": 1, "pid": 7})
    assert list(json.loads(target.read_text()).items()) == [("v", 1), ("pid", 7)]
    assert mode(target) == 0o600
    assert sorted(p.name for p in target.parent.iterdir()) == ["status.json"]

    seen = []
    real_replace = os.replace

    def replace(src, dst):
        seen.append((os.path.dirname(src), mode(Path(src)),
                     json.loads(target.read_text())))
        real_replace(src, dst)

    monkeypatch.setattr(statefile.os, "replace", replace)
    statefile.write_json(target, {"v": 1, "pid": 8})
    assert seen == [(str(target.parent), 0o600, {"v": 1, "pid": 7})]
    assert json.loads(target.read_text()) == {"v": 1, "pid": 8}
    assert sorted(p.name for p in target.parent.iterdir()) == ["status.json"]


def test_write_json_over_a_leftover_temp_keeps_0600(tmp_path):
    target = tmp_path / "status.json"
    for leftover in (tmp_path / "status.json.tmp", tmp_path / ".status.json.tmp"):
        leftover.write_text("half")
        leftover.chmod(0o644)
    statefile.write_json(target, {"v": 1})
    assert mode(target) == 0o600
    assert json.loads(target.read_text()) == {"v": 1}


def test_concurrent_writes_never_tear_the_file(tmp_path):
    target = tmp_path / "state" / "status.json"
    statefile.write_json(target, {"v": 1, "who": "start"})
    payloads = [{"v": 1, "who": "short"}, {"v": 1, "who": "long", "pad": "x" * 5000}]
    errors, torn = [], []
    stop = threading.Event()

    def writer(payload):
        try:
            for _ in range(300):
                statefile.write_json(target, payload)
        except OSError as error:
            errors.append(error)

    def reader():
        while not stop.is_set():
            if statefile.read_json(target) is None:
                torn.append(1)

    threads = [threading.Thread(target=writer, args=(p,)) for p in payloads]
    watcher = threading.Thread(target=reader)
    watcher.start()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    stop.set()
    watcher.join()
    assert errors == [] and torn == []
    assert statefile.read_json(target) in payloads
    assert sorted(p.name for p in target.parent.iterdir()) == ["status.json"]


def test_a_failed_write_removes_only_its_own_temp(tmp_path, monkeypatch):
    target = tmp_path / "state" / "status.json"
    target.parent.mkdir()
    other = target.parent / ".status.json.other.tmp"
    other.write_text("another writer's")

    def refuse(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(statefile.os, "replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        statefile.write_json(target, {"v": 1})
    assert sorted(p.name for p in target.parent.iterdir()) == [".status.json.other.tmp"]


def test_read_json_missing_or_corrupt_is_none(tmp_path):
    path = tmp_path / "x.json"
    assert statefile.read_json(path) is None
    path.write_text("{not json")
    assert statefile.read_json(path) is None
    path.write_text("[1, 2]")
    assert statefile.read_json(path) is None
    path.write_bytes(b"\xff\xfe")
    assert statefile.read_json(path) is None
    path.write_text('{"v": 1}')
    assert statefile.read_json(path) == {"v": 1}


def test_utc_has_seconds_and_z():
    assert statefile.utc(1_795_323_672.9) == "2026-11-22T05:01:12Z"
    assert statefile.utc(0) == "1970-01-01T00:00:00Z"


def test_age_seconds_none_when_missing(tmp_path):
    path = tmp_path / "status.json"
    assert statefile.age_seconds(path, 1_000.0) is None
    path.write_text("{}")
    os.utime(path, (900.0, 900.0))
    assert statefile.age_seconds(path, 1_000.0) == 100
    assert statefile.age_seconds(path, 850.0) == 0


def test_clear_leftovers_removes_only_this_files_temps(tmp_path, caplog):
    target = tmp_path / "state" / "status.json"
    statefile.write_json(target, {"v": 1})
    for name in (".status.json.abc.tmp", ".status.json.def.tmp", ".other.json.abc.tmp",
                 "status.json.tmp"):
        (target.parent / name).write_text("half")
    statefile.clear_leftovers(target)
    assert sorted(p.name for p in target.parent.iterdir()) == [
        ".other.json.abc.tmp", "status.json", "status.json.tmp"]
    statefile.clear_leftovers(tmp_path / "missing" / "status.json")
    assert caplog.records == []
