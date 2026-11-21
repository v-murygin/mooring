"""`gitinfo` against real git repositories under `tmp_path` (the helpers here build them for
the other query tests too)."""
import os
import subprocess
from pathlib import Path

import pytest

from wm_agent import gitinfo
from wm_agent.gitinfo import GitRefused


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "commit.gpgsign=false", "-C", str(repo), *args],
                          capture_output=True, text=True, check=True)
    return done.stdout


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    return path


def commit_all(repo: Path, message: str = "c") -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def _by_path(data: dict) -> dict:
    return {item["path"]: item for item in data["files"]}


def test_changes_counts_modified_added_deleted_untracked(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "keep.txt").write_text("a\nb\nc\n")
    (repo / "gone.txt").write_text("x\ny\n")
    commit_all(repo)
    (repo / "keep.txt").write_text("a\nB\nc\nd\n")
    (repo / "gone.txt").unlink()
    (repo / "staged.txt").write_text("1\n2\n")
    git(repo, "add", "staged.txt")
    (repo / "sub").mkdir()
    (repo / "sub" / "new.txt").write_text("one\ntwo\nthree")
    data = gitinfo.changes(repo / "sub")
    assert data["repo"] == str(Path(os.path.realpath(repo)))
    assert data["branch"] == "main"
    assert len(data["head"]) == 40
    assert data["truncated"] is False
    files = _by_path(data)
    assert files["keep.txt"] == {"path": "keep.txt", "status": "M", "added": 2, "removed": 1,
                                 "binary": False}
    assert files["gone.txt"]["status"] == "D" and files["gone.txt"]["removed"] == 2
    assert files["staged.txt"]["status"] == "A" and files["staged.txt"]["added"] == 2
    assert files["sub/new.txt"] == {"path": "sub/new.txt", "status": "?", "added": 3,
                                    "removed": 0, "binary": False}
    assert [item["path"] for item in data["files"]] == sorted(files)


def test_changes_repo_without_commit_uses_empty_tree(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "a.txt").write_text("1\n2\n")
    git(repo, "add", "a.txt")
    (repo / "b.txt").write_text("z\n")
    data = gitinfo.changes(repo)
    assert data["head"] is None
    files = _by_path(data)
    assert files["a.txt"]["status"] == "A" and files["a.txt"]["added"] == 2
    assert files["b.txt"]["status"] == "?" and files["b.txt"]["added"] == 1


def test_changes_rename(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "old.txt").write_text("".join(f"line {n}\n" for n in range(20)))
    commit_all(repo)
    git(repo, "mv", "old.txt", "new.txt")
    files = _by_path(gitinfo.changes(repo))
    assert list(files) == ["new.txt"]
    assert files["new.txt"]["status"] == "R"
    assert files["new.txt"]["added"] == 0 and files["new.txt"]["removed"] == 0


def test_changes_binary_has_no_counts(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "img.bin").write_bytes(b"\x00\x01\x02")
    commit_all(repo)
    (repo / "img.bin").write_bytes(b"\x00\x01\x03\x04")
    (repo / "new.bin").write_bytes(b"ab\x00cd")
    files = _by_path(gitinfo.changes(repo))
    for path in ("img.bin", "new.bin"):
        assert files[path]["binary"] is True
        assert files[path]["added"] is None and files[path]["removed"] is None


def test_changes_caps_at_500(tmp_path):
    repo = make_repo(tmp_path / "r")
    for index in range(gitinfo.CHANGES_MAX_FILES + 5):
        (repo / f"f{index:04d}.txt").write_text("x\n")
    data = gitinfo.changes(repo)
    assert len(data["files"]) == gitinfo.CHANGES_MAX_FILES
    assert data["truncated"] is True
    assert data["files"][0]["path"] == "f0000.txt"


def test_diff_tracked_and_untracked(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "a.txt").write_text("old line\n")
    commit_all(repo)
    (repo / "a.txt").write_text("new line\n")
    (repo / "b.txt").write_text("fresh\n")
    tracked = gitinfo.diff(repo, "a.txt")
    assert tracked["path"] == "a.txt"
    assert "-old line" in tracked["text"] and "+new line" in tracked["text"]
    assert tracked["truncated"] is False and tracked["binary"] is False
    untracked = gitinfo.diff(repo, "b.txt")
    assert "+fresh" in untracked["text"] and "/dev/null" in untracked["text"]
    (repo / "c.bin").write_bytes(b"\x00\x01")
    assert gitinfo.diff(repo, "c.bin")["binary"] is True


def test_diff_pathspec_is_literal(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "a.txt").write_text("1\n")
    (repo / "b.txt").write_text("1\n")
    commit_all(repo)
    (repo / "a.txt").write_text("2\n")
    (repo / "b.txt").write_text("2\n")
    assert gitinfo.diff(repo, "*.txt")["text"] == ""


@pytest.mark.parametrize("rel", ["../x", "-x", "/etc/hosts", "link", "a\0b", "", ".", "sub/../.."])
def test_diff_refuses_escape(tmp_path, rel):
    repo = make_repo(tmp_path / "r")
    (repo / "sub").mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n")
    (repo / "link").symlink_to(outside)
    with pytest.raises(GitRefused) as refused:
        gitinfo.diff(repo, rel)
    assert refused.value.reason == "bad_path"


def test_diff_refuses_a_folder(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "sub").mkdir()
    with pytest.raises(GitRefused) as refused:
        gitinfo.diff(repo, "sub")
    assert refused.value.reason == "not_a_file"


def test_diff_cut_at_512k(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "big.txt").write_text("x" * 100 + "\n")
    commit_all(repo)
    (repo / "big.txt").write_text("".join(f"line {n:07d}\n" for n in range(80_000)))
    data = gitinfo.diff(repo, "big.txt")
    assert data["truncated"] is True
    assert len(data["text"].encode()) <= gitinfo.DIFF_MAX_BYTES


def test_not_a_repo(tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    for call in (lambda: gitinfo.changes(folder), lambda: gitinfo.diff(folder, "a.txt")):
        with pytest.raises(GitRefused) as refused:
            call()
        assert refused.value.reason == "not_a_repo"


def test_list_files_git_and_walk(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / ".gitignore").write_text("ignored.txt\n")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x")
    commit_all(repo)
    (repo / "src" / "new.py").write_text("y")
    (repo / "ignored.txt").write_text("z")
    listed = gitinfo.list_files(repo)
    assert ("src", True) in listed
    assert ("src/app.py", False) in listed and ("src/new.py", False) in listed
    assert ("ignored.txt", False) not in listed
    assert gitinfo.list_files(repo / "src") == [("app.py", False), ("new.py", False)]

    plain = tmp_path / "plain"
    deep = plain.joinpath(*[f"d{n}" for n in range(10)])
    deep.mkdir(parents=True)
    (deep / "deep.txt").write_text("x")
    (plain / "node_modules" / "pkg").mkdir(parents=True)
    (plain / "node_modules" / "pkg" / "i.js").write_text("x")
    (plain / "top.txt").write_text("x")
    walked = gitinfo.list_files(plain)
    paths = [path for path, _ in walked]
    assert ("top.txt", False) in walked and ("d0", True) in walked
    assert not any(path.startswith("node_modules") for path in paths)
    assert max(path.count("/") for path in paths) == gitinfo.WALK_DEPTH - 1
    assert not any(path.endswith("deep.txt") for path in paths)


def test_worktree_state_clean_dirty_and_ahead(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "a.txt").write_text("1\n")
    commit_all(repo)
    tree = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "wm/cs-7", str(tree), "HEAD")
    assert gitinfo.worktree_state(tree, "wm/cs-7") == {"clean": True, "ahead": 0}
    (tree / "scratch.txt").write_text("x\n")
    assert gitinfo.worktree_state(tree, "wm/cs-7") == {"clean": False, "ahead": 0}
    commit_all(tree)
    assert gitinfo.worktree_state(tree, "wm/cs-7") == {"clean": True, "ahead": 1}
    head = git(repo, "rev-parse", "HEAD").strip()
    assert gitinfo.worktree_state(tree, "wm/cs-7", head)["ahead"] == 1
    git(tree, "checkout", "-q", "--detach")
    (tree / "more.txt").write_text("y\n")
    commit_all(tree)
    assert gitinfo.worktree_state(tree, "wm/cs-7")["ahead"] == 2


def test_worktree_state_unknown_base_is_none(tmp_path):
    repo = make_repo(tmp_path / "r")
    (repo / "a.txt").write_text("1\n")
    commit_all(repo)
    git(repo, "branch", "plain")
    git(repo, "reflog", "expire", "--expire=now", "--all")
    assert gitinfo.worktree_state(repo, "plain") == {"clean": True, "ahead": None}
    with pytest.raises(GitRefused):
        gitinfo.worktree_state(tmp_path, "plain")
