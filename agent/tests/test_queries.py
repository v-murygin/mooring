import json
import logging
import threading
import time
from pathlib import Path

import pytest

from tests.test_gitinfo import commit_all, make_repo
from wm_agent import gitinfo, queries
from wm_agent.config import AgentConfig, Credentials
from wm_agent.queries import Queries

QID = "0123456789abcdef0123456789abcdef"


class FakeChannel:
    def __init__(self):
        self.frames: list[dict] = []
        self.raw: list[str] = []
        self._ready = threading.Condition()

    def send_reliable(self, frame: str, timeout: float) -> bool:
        with self._ready:
            self.raw.append(frame)
            self.frames.append(json.loads(frame))
            self._ready.notify_all()
        return True

    def wait(self, count: int = 1, timeout: float = 10.0) -> list[dict]:
        deadline = time.monotonic() + timeout
        with self._ready:
            while len(self.frames) < count:
                left = deadline - time.monotonic()
                assert left > 0, "no answer"
                self._ready.wait(left)
            return list(self.frames)


def _queries(tmp_path: Path, **kwargs) -> tuple[Queries, FakeChannel]:
    channel = FakeChannel()
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=())
    return Queries(channel, config, **kwargs), channel


def _ask(svc: Queries, channel: FakeChannel, op: str, cwd: Path | str, args: dict | None = None,
         qid: str = QID) -> dict:
    count = len(channel.frames)
    svc.on_frame({"t": "query", "id": qid, "op": op, "session": "12", "cwd": str(cwd),
                  "args": args or {}})
    return channel.wait(count + 1)[-1]


def test_unknown_op_answers_reason(tmp_path):
    svc, channel = _queries(tmp_path)
    assert _ask(svc, channel, "rm", tmp_path) == {"t": "answer", "id": QID, "ok": False,
                                                  "reason": "unknown_op"}


def test_malformed_frames(tmp_path):
    svc, channel = _queries(tmp_path)
    svc.on_frame({"t": "query", "id": "not-hex", "op": "files", "session": "1", "cwd": "/"})
    svc.on_frame({"t": "query", "id": QID.upper(), "op": "files", "session": "1", "cwd": "/"})
    assert channel.frames == []
    for frame in ({"session": "x1"}, {"session": 1}, {"cwd": None}, {"args": []}):
        base = {"t": "query", "id": QID, "op": "files", "session": "1", "cwd": str(tmp_path),
                "args": {}}
        svc.on_frame(dict(base, **frame))
        assert channel.wait(1)[-1]["reason"] == "bad_request"
        channel.frames.clear()
    assert _ask(svc, channel, "files", tmp_path, {"q": "x" * 201})["reason"] == "bad_request"
    assert _ask(svc, channel, "diff", tmp_path, {"path": 3})["reason"] == "bad_request"


def test_cwd_outside_roots_answers_outside_roots(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    channel = FakeChannel()
    svc = Queries(channel, AgentConfig(roots=(root,), forbidden_modes=()))
    for op in ("commands", "files", "changes", "diff"):
        answer = _ask(svc, channel, op, other, {"path": "a"})
        assert (answer["ok"], answer["reason"]) == (False, "outside_roots")
    assert _ask(svc, channel, "files", root / "missing")["reason"] == "no_folder"
    assert _ask(svc, channel, "files", "relative/path")["reason"] == "no_folder"


def _touch(root: Path, *paths: str) -> None:
    for rel in paths:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")


def test_files_ranks_basename_prefix_first(tmp_path):
    work = tmp_path / "work"
    _touch(work, "docs/thread.txt", "src/deep/read.py", "README.md", "rea/x.txt", "zzz.txt")
    svc, channel = _queries(tmp_path)
    answer = _ask(svc, channel, "files", work, {"q": "rea"})
    assert answer["ok"] is True
    paths = [item["path"] for item in answer["data"]["items"]]
    assert paths == ["rea", "README.md", "src/deep/read.py", "rea/x.txt", "docs/thread.txt"]
    assert answer["data"]["items"][0] == {"path": "rea", "dir": True}
    assert answer["data"]["truncated"] is False
    top = _ask(svc, channel, "files", work, {"q": ""})["data"]["items"]
    assert sorted(item["path"] for item in top) == ["README.md", "docs", "rea", "src", "zzz.txt"]
    children = _ask(svc, channel, "files", work, {"q": "src/"})["data"]["items"]
    assert children[0]["path"] == "src/deep"


def test_files_returns_50_relative_paths(tmp_path):
    repo = make_repo(tmp_path / "repo")
    _touch(repo, *[f"pkg/file{index:03d}.txt" for index in range(80)])
    commit_all(repo)
    svc, channel = _queries(tmp_path)
    answer = _ask(svc, channel, "files", repo, {"q": "file"})
    items = answer["data"]["items"]
    assert len(items) == queries.FILES_RESULTS
    assert answer["data"]["truncated"] is True
    for item in items:
        assert not item["path"].startswith(("/", ".."))
        assert (repo / item["path"]).is_file()


def test_files_query_with_dotdot_stays_in_cwd(tmp_path):
    work = tmp_path / "work"
    _touch(work, "a..b/c.txt", "inside.txt")
    _touch(tmp_path, "outside.txt")
    svc, channel = _queries(tmp_path)
    for query in ("../", "../outside.txt", "..", "/etc"):
        items = _ask(svc, channel, "files", work, {"q": query})["data"]["items"]
        for item in items:
            assert not item["path"].startswith(("..", "/"))
            assert (work / item["path"]).resolve().is_relative_to(work.resolve())
        assert "outside.txt" not in [item["path"] for item in items]


def test_files_cached_per_cwd(tmp_path, monkeypatch):
    work = tmp_path / "work"
    _touch(work, "a.txt")
    calls = []
    real = gitinfo.list_files
    monkeypatch.setattr(gitinfo, "list_files", lambda cwd: calls.append(cwd) or real(cwd))
    svc, channel = _queries(tmp_path)
    _ask(svc, channel, "files", work, {"q": "a"})
    _touch(work, "b.txt")
    assert [i["path"] for i in _ask(svc, channel, "files", work, {"q": ""})["data"]["items"]] \
        == ["a.txt"]
    assert len(calls) == 1


def test_changes_answer_shape(tmp_path):
    repo = make_repo(tmp_path / "repo")
    _touch(repo, "a.txt")
    commit_all(repo)
    (repo / "a.txt").write_text("y\nz\n")
    svc, channel = _queries(tmp_path)
    answer = _ask(svc, channel, "changes", repo)
    assert answer["ok"] is True and answer["id"] == QID
    data = answer["data"]
    assert set(data) == {"repo", "branch", "head", "files", "truncated"}
    assert data["files"] == [{"path": "a.txt", "status": "M", "added": 2, "removed": 1,
                              "binary": False}]
    plain = tmp_path / "plain"
    plain.mkdir()
    assert _ask(svc, channel, "changes", plain)["reason"] == "not_a_repo"
    diff = _ask(svc, channel, "diff", repo, {"path": "a.txt"})["data"]
    assert set(diff) == {"path", "text", "truncated", "binary"}
    assert _ask(svc, channel, "diff", repo, {"path": "../x"})["reason"] == "bad_path"


def test_answer_over_900k_is_truncated(tmp_path, monkeypatch):
    big = "ж" * 400_000
    monkeypatch.setattr(gitinfo, "diff", lambda cwd, path: {
        "path": path, "text": big, "truncated": False, "binary": False})
    svc, channel = _queries(tmp_path)
    answer = _ask(svc, channel, "diff", tmp_path, {"path": "a.txt"})
    assert answer["ok"] is True
    assert answer["data"]["truncated"] is True
    assert 0 < len(answer["data"]["text"]) < len(big)
    assert len(json.dumps(answer["data"])) <= queries.ANSWER_MAX_BYTES
    assert len(channel.raw[-1].encode()) < 1024 * 1024
    items = [{"path": "p" * 100, "dir": False}] * 20_000
    cut = queries.fit({"items": items, "truncated": False})
    assert cut["truncated"] is True and 0 < len(cut["items"]) < len(items)


def test_slow_op_times_out_with_reason_timeout(tmp_path, monkeypatch):
    release = threading.Event()

    def slow(cwd):
        release.wait(5)
        return {}

    monkeypatch.setattr(gitinfo, "changes", slow)
    svc, channel = _queries(tmp_path, timeouts={"changes": 0.2})
    started = time.monotonic()
    answer = _ask(svc, channel, "changes", tmp_path)
    release.set()
    assert answer == {"t": "answer", "id": QID, "ok": False, "reason": "timeout"}
    assert time.monotonic() - started < 3


def test_on_frame_does_not_block(tmp_path, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(gitinfo, "changes", lambda cwd: release.wait(5) and {})
    svc, channel = _queries(tmp_path)
    started = time.monotonic()
    for index in range(queries.IN_FLIGHT_MAX + 1):
        svc.on_frame({"t": "query", "id": f"{index:032x}", "op": "changes", "session": "1",
                      "cwd": str(tmp_path), "args": {}})
    assert time.monotonic() - started < 1
    assert channel.wait(1)[0]["reason"] == "busy"
    release.set()


def test_answers_never_logged(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    repo = make_repo(tmp_path / "repo")
    _touch(repo, "zebrafilename.txt")
    commit_all(repo)
    (repo / "zebrafilename.txt").write_text("SECRETDIFFLINE\n")
    svc, channel = _queries(tmp_path)
    _ask(svc, channel, "files", repo, {"q": "zebra"})
    _ask(svc, channel, "changes", repo)
    _ask(svc, channel, "diff", repo, {"path": "zebrafilename.txt"})
    _ask(svc, channel, "diff", repo, {"path": "../zebra-outside"})
    assert "SECRETDIFFLINE" in channel.raw[2]
    assert "zebra" not in caplog.text and "SECRETDIFFLINE" not in caplog.text
    assert str(repo) not in caplog.text
    assert "query diff ok" in caplog.text


def test_query_registered_in_assemble(monkeypatch):
    from wm_agent import assemble, channel, tmux

    built = []

    class Recording(channel.Channel):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(channel, "Channel", Recording)
    monkeypatch.setattr(tmux, "list_panes", list)
    config = AgentConfig(roots=(Path.home(),), forbidden_modes=())
    assemble.build(config, Credentials("http://127.0.0.1:9", 1, "token"))
    assert assemble.QUERY_FRAMES == ("query",)
    handler = built[0]._handlers["query"]
    assert isinstance(handler.__self__, Queries)


@pytest.mark.parametrize("op", ["commands", "files", "changes", "diff"])
def test_default_timeouts(op):
    assert queries.DEFAULT_TIMEOUTS[op] == {"commands": 5, "files": 5, "changes": 10,
                                            "diff": 10}[op]


def test_commands_op_from_runtime(tmp_path):
    items = ({"name": "review", "description": "Review a change", "argument_hint": "<pr>"},)
    asked = []
    channel = FakeChannel()
    svc = Queries(channel, AgentConfig(roots=(tmp_path,), forbidden_modes=()),
                  commands=lambda session: asked.append(session) or items)
    answer = _ask(svc, channel, "commands", tmp_path)
    assert answer == {"t": "answer", "id": QID, "ok": True, "data": {"items": list(items)}}
    assert asked == [12]


def test_commands_op_not_mapped(tmp_path):
    channel = FakeChannel()
    svc = Queries(channel, AgentConfig(roots=(tmp_path,), forbidden_modes=()),
                  commands=lambda session: None)
    assert _ask(svc, channel, "commands", tmp_path)["reason"] == "not_mapped"
    # the folder is still checked first
    assert _ask(svc, channel, "commands", "/etc")["reason"] == "outside_roots"
