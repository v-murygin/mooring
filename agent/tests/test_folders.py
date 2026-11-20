"""Browsing folders under the roots, and the recent folders from Claude Code's history."""
import json
import os
import tempfile
from pathlib import Path

import pytest

from wm_agent import folders
from wm_agent.argv import Refused
from wm_agent.claude_paths import config_dir, encode_project
from wm_agent.folders import list_dir, recent_folders


def transcript(cwd: str, mtime: float, name: str = "a.jsonl", lines=None) -> Path:
    """A transcript in the project dir of `cwd`, its last `cwd` line naming `cwd`."""
    directory = config_dir() / "projects" / encode_project(cwd)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    body = lines if lines is not None else [
        {"type": "last-prompt", "leafUuid": "x"},
        {"type": "user", "cwd": "/somewhere/older", "message": {"content": "hi"}},
        {"type": "assistant", "cwd": cwd, "message": {"content": []}},
        {"type": "ai-title", "aiTitle": "t", "sessionId": "s"},
    ]
    path.write_text("".join(json.dumps(line) + "\n" for line in body))
    os.utime(path, (mtime, mtime))
    return path


def test_list_dir_refuses_outside_roots(tmp_path):
    root = tmp_path / "root"
    (root / "Beta" / ".git").mkdir(parents=True)
    (root / "alpha").mkdir()
    (root / ".claude").mkdir()
    (root / "file.txt").write_text("x")
    (root / "escape").symlink_to("/etc")
    roots = [root]

    with pytest.raises(Refused, match="outside roots"):
        list_dir("/etc", roots)
    with pytest.raises(Refused, match="outside roots"):
        list_dir(str(root / "escape"), roots)
    with pytest.raises(Refused):
        list_dir(str(root / "file.txt"), roots)

    entries = list_dir(str(root), roots)
    names = [e["name"] for e in entries]
    assert names == [".claude", "alpha", "Beta"]
    assert {e["name"]: e["git"] for e in entries} == {".claude": False, "alpha": False,
                                                      "Beta": True}


def test_list_dir_expands_the_tilde_and_caps_the_listing(agent_env, monkeypatch):
    for i in range(5):
        (agent_env.home / f"d{i}").mkdir()
    assert [e["name"] for e in list_dir("~", [Path("~").expanduser()])] == [
        f"d{i}" for i in range(5)]
    monkeypatch.setattr(folders, "LIST_LIMIT", 3)
    assert len(list_dir("~", [agent_env.home])) == 3


def test_recent_folders_keeps_a_folder_with_spaces(tmp_path):
    root = tmp_path / "root"
    fake_temp = tmp_path / "faketemp"
    app = root / "video production" / "app"
    (app / ".git").mkdir(parents=True)
    (app / "src").mkdir()
    plain = root / "plain"
    plain.mkdir()
    worktree = root / "x" / ".claude" / "worktrees" / "w"
    worktree.mkdir(parents=True)
    (fake_temp / "y").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()

    transcript(str(app / "src"), 1000)
    transcript(str(app), 900, name="b.jsonl")  # same top: deduped, the newer one counts
    transcript(str(worktree), 2000)
    transcript(str(fake_temp / "y"), 2100)
    transcript(str(root / "deleted"), 2200)
    transcript(str(outside), 2300)
    transcript(str(plain), 500)
    newest_in_dir = transcript(str(plain) + "-other", 400)
    transcript(str(plain), 300, name="old.jsonl", lines=[{"type": "user", "cwd": "/nope"}])
    # A dir whose newest transcript has no cwd line in its tail is skipped.
    transcript("/no/cwd", 3000, lines=[{"type": "ai-title", "aiTitle": "t"}])
    assert newest_in_dir.exists()

    result = recent_folders([root], temp_dirs=[fake_temp])
    assert result == [str(app), str(plain)]


def test_recent_folders_reads_only_the_tail_and_keeps_the_newest_30(tmp_path, monkeypatch):
    root = tmp_path / "root"
    for i in range(35):
        (root / f"p{i}").mkdir(parents=True)
        transcript(str(root / f"p{i}"), 1000 + i)
    result = recent_folders([root], temp_dirs=[])
    assert len(result) == 30 and result[0] == str(root / "p34") and result[-1] == str(root / "p5")

    big = transcript(str(root / "p0"), 5000, lines=[
        {"type": "user", "cwd": str(root / "p0"), "pad": "x" * 70000},
        {"type": "assistant", "cwd": str(root / "p1")},
    ])
    assert big.stat().st_size > 64 * 1024
    assert recent_folders([root], limit=1, temp_dirs=[]) == [str(root / "p1")]


def test_the_default_temp_dirs_drop_temporary_folders():
    defaults = folders.default_temp_dirs()
    for raw in (tempfile.gettempdir(), "/tmp", "/private/tmp", "/var/folders"):
        assert Path(os.path.realpath(raw)) in defaults
