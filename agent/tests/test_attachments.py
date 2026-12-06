"""Attachments: the per-session folder and its modes, the name rules, the refusals and
their acks, the idle and reconnect cleanup, the quota and the sweep."""
import base64
import os
import stat
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from wm_agent import assemble, attachments, channel, paths, tmux
from wm_agent.attachments import Attachments, sanitize
from wm_agent.config import AgentConfig, Credentials
from wm_agent.session_map import Entry, SessionMap

TID = "0123456789abcdef0123456789abcdef"
END = "fedcba9876543210fedcba9876543210"


class FakeChannel:
    def __init__(self):
        self.acks: list[dict] = []

    def send_control(self, frame):
        self.acks.append(frame)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _entry(session_id, origin="platform"):
    return Entry(session_id=session_id, generation=0, pane_pid=7000 + session_id, origin=origin,
                 started_at=datetime.now(UTC), prompted=True, identified=True,
                 agent_session_id=None, transcript_path=None, agent="claude")


@pytest.fixture
def smap():
    session_map = SessionMap()
    session_map.put(_entry(7))
    session_map.put(_entry(8, "unknown"))
    session_map.put(_entry(9, "external"))
    return session_map


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def root(tmp_path):
    return tmp_path / "attachments"


@pytest.fixture
def svc(smap, root, clock):
    chan = FakeChannel()
    return Attachments(chan, smap, root=root, now=clock), chan


def _begin(svc, data_or_size, *, tid=TID, name="shot.png", session="7"):
    size = data_or_size if isinstance(data_or_size, int) else len(data_or_size)
    svc.on_frame({"t": "upload-begin", "id": tid, "session": session, "name": name,
                  "mime": "image/png", "size": size})


def _chunk(svc, data, seq, *, tid=TID):
    svc.on_frame({"t": "upload-chunk", "id": tid, "seq": seq,
                  "b64": base64.b64encode(data).decode()})


def _end(svc, *, tid=TID, ack=END):
    svc.on_frame({"t": "upload-end", "id": tid, "ack": ack})


def _upload(svc, data, chunk=4, **kwargs):
    _begin(svc, data, **kwargs)
    for seq, at in enumerate(range(0, len(data), chunk)):
        _chunk(svc, data[at:at + chunk], seq, tid=kwargs.get("tid", TID))
    _end(svc, tid=kwargs.get("tid", TID))


def _parts(root):
    return sorted(p.name for p in root.rglob(".part-*"))


def test_upload_written_0600_in_0700_dir_with_sanitized_name(svc, root):
    service, chan = svc
    _upload(service, b"\x89PNG-bytes-here", name="../my shot.png")
    ack = chan.acks[-1]
    assert ack["ack"] == END and ack["ok"] is True and set(ack) == {"t", "ack", "ok", "path"}
    path = Path(ack["path"])
    assert path.is_absolute()
    assert path.parent == root / "cs-7"
    prefix, rest = path.name.split("-", 1)
    assert len(prefix) == 8 and int(prefix, 16) >= 0 and rest == "my_shot.png"
    assert path.read_bytes() == b"\x89PNG-bytes-here"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert _parts(root) == []
    assert len(chan.acks) == 1                              # chunks are not acked


def test_default_root_is_the_state_attachments_dir(smap, agent_env):
    chan = FakeChannel()
    _upload(Attachments(chan, smap), b"hello", name="a.txt")
    assert Path(chan.acks[-1]["path"]).parent == paths.attachments_dir(7)
    assert paths.attachments_dir(7).parent == agent_env.state_dir / "attachments"


def test_an_existing_session_dir_is_tightened_to_0700(svc, root):
    service, chan = svc
    (root / "cs-7").mkdir(parents=True, mode=0o755)
    os.chmod(root / "cs-7", 0o755)
    _upload(service, b"x", name="a.txt")
    assert chan.acks[-1]["ok"] is True
    assert stat.S_IMODE((root / "cs-7").stat().st_mode) == 0o700


def test_sanitize_rules():
    assert sanitize("../a b.png") == "a_b.png"
    assert sanitize("..\\dir\\x.pdf") == "x.pdf"
    assert sanitize(".hidden.txt") == "hidden.txt"
    assert sanitize("...log.log") == "log.log"
    assert sanitize("café menu.JPG") == "caf__menu.JPG"
    long = sanitize("a" * 200 + ".json")
    assert len(long) == 80 and long.endswith(".json") and long.startswith("a")
    for bad in ("run.sh", "photo", "a.png.exe", ".png", "", "dir/", None, 5, "x.heic"):
        assert sanitize(bad) is None, bad


def test_begin_refused_for_unknown_session_acks_not_mapped(svc, root):
    service, chan = svc
    for session in ("8", "9", "7x", 7):
        _begin(service, 3, session=session)
        assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "not_mapped"}
    assert not root.exists()


def test_begin_refusals_name_size_and_id(svc, root):
    service, chan = svc
    _begin(service, 3, name="evil.sh")
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "bad_name"}
    _begin(service, attachments.MAX_FILE_BYTES + 1)
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "too_large"}
    for size in (-1, True, "3", None):
        _begin(service, 3)                                   # opens TID
        service.on_frame({"t": "upload-begin", "id": END, "session": "7", "name": "a.png",
                          "mime": "image/png", "size": size})
        assert chan.acks[-1] == {"t": "ack", "ack": END, "ok": False,
                                 "reason": "bad_sequence"}
        _begin(service, 3)                                   # a second begin of an open id
        assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False,
                                 "reason": "bad_sequence"}
        service.on_connect()
    count = len(chan.acks)
    _begin(service, 3, tid="not-hex")                        # no id to answer under
    assert len(chan.acks) == count


def test_size_mismatch_refused_and_part_removed(svc, root):
    service, chan = svc
    _begin(service, 10)
    _chunk(service, b"12345", 0)
    assert _parts(root) == [f".part-{TID}"]
    _end(service)
    assert chan.acks[-1] == {"t": "ack", "ack": END, "ok": False, "reason": "bad_sequence"}
    assert _parts(root) == [] and list((root / "cs-7").iterdir()) == []

    _begin(service, 4)
    _chunk(service, b"12345", 0)                             # more than the begin said
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "too_large"}
    assert _parts(root) == []


def test_out_of_order_chunk_bad_sequence(svc, root):
    service, chan = svc
    _begin(service, 8)
    _chunk(service, b"1234", 1)
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "bad_sequence"}
    assert _parts(root) == []
    _chunk(service, b"1234", 0)                              # the transfer is gone
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "bad_sequence"}
    _end(service)
    assert chan.acks[-1] == {"t": "ack", "ack": END, "ok": False, "reason": "bad_sequence"}

    _begin(service, 4)
    service.on_frame({"t": "upload-chunk", "id": TID, "seq": 0, "b64": "not base64!"})
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "bad_sequence"}
    assert _parts(root) == []


def test_quota_refuses_over_100mb(svc, root, smap):
    service, chan = svc
    folder = root / "cs-7"
    folder.mkdir(parents=True)
    with open(folder / "abcd0123-big.pdf", "wb") as handle:
        handle.truncate(attachments.MAX_DIR_BYTES - 10)      # sparse: no real 100 MB
    _begin(service, 10, name="fits.txt")
    assert chan.acks == []                                   # exactly at the quota is fine
    _begin(service, 1, tid=END, name="over.txt")             # the open transfer counts
    assert chan.acks[-1] == {"t": "ack", "ack": END, "ok": False, "reason": "quota"}
    # another session's folder has its own quota
    smap.put(_entry(8))
    count = len(chan.acks)
    _begin(service, 1, tid=END, name="other.txt", session="8")
    assert len(chan.acks) == count
    assert (root / "cs-8" / f".part-{END}").exists()


def test_reconnect_drops_partial_upload(svc, root):
    service, chan = svc
    _begin(service, 8)
    _chunk(service, b"1234", 0)
    folder = root / "cs-7"
    leftover = folder / ".part-11111111111111111111111111111111"
    leftover.write_bytes(b"old")
    old = time.time() - attachments.IDLE_SECONDS - 5
    os.utime(leftover, (old, old))
    fresh = folder / ".part-22222222222222222222222222222222"
    fresh.write_bytes(b"new")
    kept = folder / "abcd0123-kept.png"
    kept.write_bytes(b"file")
    os.utime(kept, (old, old))
    service.on_connect()
    assert sorted(p.name for p in folder.iterdir()) == [fresh.name, kept.name]
    # the cut transfer is forgotten: its next chunk is refused and nothing lands
    _chunk(service, b"5678", 1)
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "bad_sequence"}
    _end(service)
    assert chan.acks[-1]["ok"] is False
    assert sorted(p.name for p in folder.iterdir()) == [fresh.name, kept.name]


def test_idle_transfer_expires(svc, root, clock):
    service, chan = svc
    _begin(service, 8)
    _chunk(service, b"1234", 0)
    clock.now += attachments.IDLE_SECONDS - 1
    _chunk(service, b"56", 1)                                # still alive, and touched
    clock.now += attachments.IDLE_SECONDS - 1
    assert _parts(root) == [f".part-{TID}"]
    clock.now += 2
    _chunk(service, b"78", 2)
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "bad_sequence"}
    assert _parts(root) == []
    # the sweep expires an idle transfer too, with no frame arriving
    _begin(service, 8)
    clock.now += attachments.IDLE_SECONDS
    service.sweep(time.time())
    assert _parts(root) == []


def test_sweep_removes_files_older_than_7_days_only(svc, root, smap):
    service, chan = svc
    now = time.time()
    week = attachments.KEEP_DAYS * 86400
    live, ended = root / "cs-7", root / "cs-12"
    for folder in (live, ended):
        folder.mkdir(parents=True)
    old, young = live / "aaaa0000-old.png", live / "bbbb1111-young.png"
    old_ended = ended / "cccc2222-old.txt"
    for path, age in ((old, week + 60), (young, week - 60), (old_ended, week + 60)):
        path.write_bytes(b"x")
        os.utime(path, (now - age, now - age))
    empty_ended, empty_live = root / "cs-13", root / "cs-14"
    empty_ended.mkdir()
    empty_live.mkdir()
    smap.put(_entry(14))
    other = root / "not-a-session"
    other.mkdir()
    (other / "x.png").write_bytes(b"x")
    os.utime(other / "x.png", (now - week - 60, now - week - 60))
    target = root.parent / "outside.png"
    target.write_bytes(b"x")
    (live / "link.png").symlink_to(target)
    assert service.sweep(now) == 2
    assert not old.exists() and young.exists() and not old_ended.exists()
    assert not ended.exists() and not empty_ended.exists()   # empty, session gone
    assert live.exists() and empty_live.exists()             # the live session keeps its dir
    assert (other / "x.png").exists() and target.exists()
    assert service.sweep(now) == 0
    assert chan.acks == []


def test_sweep_without_a_root_is_zero(smap, tmp_path):
    assert Attachments(FakeChannel(), smap, root=tmp_path / "none").sweep(time.time()) == 0


def test_symlinked_dir_refused(svc, root, tmp_path):
    service, chan = svc
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root.mkdir()
    (root / "cs-7").symlink_to(elsewhere)
    _begin(service, 3)
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "io"}
    assert list(elsewhere.iterdir()) == []
    # a symlinked root is refused the same way
    (root / "cs-7").unlink()
    root.rmdir()
    root.symlink_to(elsewhere)
    _begin(service, 3)
    assert chan.acks[-1] == {"t": "ack", "ack": TID, "ok": False, "reason": "io"}
    assert list(elsewhere.iterdir()) == []


def test_no_bytes_in_logs(svc, caplog):
    service, chan = svc
    with caplog.at_level("DEBUG"):
        _upload(service, b"SECRET-UPLOAD-BYTES", name="secret-name.txt")
        _begin(service, 3, name="evil.sh")
        _begin(service, 4, tid=END)
        _chunk(service, b"SECRET-CHUNK", 0, tid=END)
    assert chan.acks[0]["ok"] is True
    for secret in ("SECRET-UPLOAD-BYTES", "SECRET-CHUNK", "secret-name", "evil", "U0VDUkVU"):
        assert secret not in caplog.text
    assert "19 octets" in caplog.text


def test_uploads_registered_in_assemble(monkeypatch):
    built = []

    class Recording(channel.Channel):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(channel, "Channel", Recording)
    monkeypatch.setattr(tmux, "list_panes", list)
    config = AgentConfig(roots=(Path.home(),), forbidden_modes=())
    daemon = assemble.build(config, Credentials("http://127.0.0.1:9", 1, "token"))
    for kind in ("upload-begin", "upload-chunk", "upload-end"):
        assert isinstance(built[0]._handlers[kind].__self__, Attachments)
    assert daemon._c.attachments_sweep.__self__ is built[0]._handlers["upload-end"].__self__


def test_channel_open_runs_every_step(monkeypatch, caplog):
    calls = []

    def boom():
        calls.append("boom")
        raise RuntimeError("x")

    with caplog.at_level("ERROR"):
        assemble.on_open(boom, lambda: calls.append("next"))()
    assert calls == ["boom", "next"]
    assert "a channel open step raised" in caplog.text


def test_the_pane_monitor_sweeps_hourly_and_survives_a_failing_sweep(caplog):
    from tests.test_daemon import Clock as MonoClock
    from tests.test_daemon import make_daemon

    mono = MonoClock()
    daemon = make_daemon(monotonic=mono)
    calls = []

    def sweep(now_wall):
        calls.append(now_wall)
        raise OSError("disk")

    daemon._c.attachments_sweep = sweep
    daemon.monitor_panes_once()
    assert len(calls) == 1 and abs(calls[0] - time.time()) < 5
    mono.t += 3599
    daemon.monitor_panes_once()
    assert len(calls) == 1
    mono.t += 1
    daemon.monitor_panes_once()
    assert len(calls) == 2
    assert "attachments sweep raised OSError" in caplog.text
