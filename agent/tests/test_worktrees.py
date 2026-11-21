"""`worktrees` against real git repositories under `tmp_path`."""
import os
from pathlib import Path

import pytest

from tests.test_gitinfo import commit_all, git, make_repo
from wm_agent import worktrees
from wm_agent.worktrees import WorktreeRefused


def repo_at(tmp_path: Path) -> Path:
    repo = make_repo(Path(os.path.realpath(tmp_path)) / "repo")
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("x = 1\n")
    commit_all(repo)
    return repo


def branches(repo: Path) -> list[str]:
    return git(repo, "branch", "--format=%(refname:short)").split()


def listed(repo: Path) -> list[str]:
    out = git(repo, "worktree", "list", "--porcelain")
    return [line[len("worktree "):] for line in out.splitlines() if line.startswith("worktree ")]


def refused(fn, *args) -> WorktreeRefused:
    with pytest.raises(WorktreeRefused) as caught:
        fn(*args)
    assert caught.value.reason
    return caught.value


def test_create_path_and_branch(tmp_path):
    repo = repo_at(tmp_path)
    head = git(repo, "rev-parse", "HEAD").strip()
    info = worktrees.create(repo, 7)
    assert info.path == repo / ".claude" / "worktrees" / "cs-7"
    assert info.branch == "wm/cs-7" and info.repo == repo and info.cwd == info.path
    assert info.base == head
    assert str(info.path) in listed(repo) and "wm/cs-7" in branches(repo)
    assert git(info.path, "rev-parse", "--abbrev-ref", "HEAD").strip() == "wm/cs-7"
    assert (info.path / "src" / "a.py").read_text() == "x = 1\n"


def test_create_keeps_subfolder(tmp_path):
    repo = repo_at(tmp_path)
    info = worktrees.create(repo / "src", 8)
    assert info.cwd == info.path / "src" and info.cwd.is_dir()
    assert info.repo == repo


def test_create_from_a_session_worktree_goes_beside_it_not_inside(tmp_path):
    # removing a worktree deletes every worktree nested in it, dirty or not (measured)
    repo = repo_at(tmp_path)
    first = worktrees.create(repo, 5)
    (first.path / "src" / "b.py").write_text("y = 2\n")
    commit_all(first.path)
    second = worktrees.create(first.path / "src", 9)
    assert second.path == repo / ".claude" / "worktrees" / "cs-9" and second.repo == repo
    assert second.cwd == second.path / "src"
    assert second.base == git(first.path, "rev-parse", "HEAD").strip()
    assert (second.cwd / "b.py").exists()


def test_create_refuses_a_subfolder_not_in_the_last_commit(tmp_path):
    repo = repo_at(tmp_path)
    (repo / "fresh").mkdir()
    assert refused(worktrees.create, repo / "fresh", 3).reason == \
        "folder is not in the last commit"
    assert listed(repo) == [str(repo)] and "wm/cs-3" not in branches(repo)


def test_exclude_line_added_once(tmp_path):
    repo = repo_at(tmp_path)
    exclude = repo / ".git" / "info" / "exclude"
    worktrees.create(repo, 1)
    worktrees.create(repo, 2)
    assert exclude.read_text().splitlines().count(worktrees.EXCLUDE_LINE) == 1
    assert git(repo, "status", "--porcelain") == ""


def test_existing_path_refused(tmp_path):
    repo = repo_at(tmp_path)
    (repo / ".claude" / "worktrees" / "cs-4").mkdir(parents=True)
    assert refused(worktrees.create, repo, 4).reason == "worktree path exists"
    assert "wm/cs-4" not in branches(repo)


def test_not_a_repo_refused(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert refused(worktrees.create, plain, 4).reason == "not a git repository"
    empty = make_repo(tmp_path / "empty")
    assert refused(worktrees.create, empty, 4).reason == "the repository has no commit"


def test_discard_removes_fresh_worktree_and_branch(tmp_path):
    repo = repo_at(tmp_path)
    info = worktrees.create(repo, 6)
    worktrees.discard(info)
    assert not info.path.exists() and listed(repo) == [str(repo)]
    assert "wm/cs-6" not in branches(repo)


def test_remove_refuses_dirty_with_git_message(tmp_path):
    repo = repo_at(tmp_path)
    info = worktrees.create(repo, 7)
    (info.path / "notes.txt").write_text("keep me\n")
    reason = refused(worktrees.remove, repo, info.path, 7).reason
    assert "contains modified or untracked files" in reason
    assert (info.path / "notes.txt").exists()


def test_remove_keeps_branch(tmp_path):
    repo = repo_at(tmp_path)
    info = worktrees.create(repo, 7)
    (info.path / "b.txt").write_text("b\n")
    commit_all(info.path)
    worktrees.remove(repo, info.path, 7)
    assert not info.path.exists() and listed(repo) == [str(repo)]
    assert "wm/cs-7" in branches(repo)


def test_remove_refuses_path_mismatch(tmp_path):
    repo = repo_at(tmp_path)
    info = worktrees.create(repo, 7)
    other = worktrees.create(repo, 8)
    for path in (other.path, repo, info.path / "src", repo / ".claude" / "worktrees" / "cs-7x"):
        assert refused(worktrees.remove, repo, path, 7).reason == \
            "path is not this session's worktree"
    assert info.path.exists() and other.path.exists()


def test_remove_refuses_a_worktree_holding_another(tmp_path):
    repo = repo_at(tmp_path)
    info = worktrees.create(repo, 7)
    inner = info.path / ".claude" / "worktrees" / "x"
    git(info.path, "worktree", "add", "-q", "-b", "inner", str(inner), "HEAD")
    error = refused(worktrees.remove, repo, info.path, 7)
    assert error.reason == "another worktree is inside it" and error.has_changes
    assert inner.exists()


def test_remove_of_a_gone_folder_is_done(tmp_path):
    repo = repo_at(tmp_path)
    info = worktrees.create(repo, 7)
    git(repo, "worktree", "remove", str(info.path))
    worktrees.remove(repo, info.path, 7)              # already removed: nothing to do
    second = worktrees.create(repo, 8)
    os.rename(second.path, tmp_path / "moved-away")   # a folder deleted by hand
    worktrees.remove(repo, second.path, 8)
    assert listed(repo) == [str(repo)]


def test_check_unchanged_refuses_dirty_ahead_and_unknown(tmp_path):
    repo = repo_at(tmp_path)
    info = worktrees.create(repo, 7)
    worktrees.check_unchanged(info.path, info.branch, info.base)
    (info.path / "n.txt").write_text("n\n")
    dirty = refused(worktrees.check_unchanged, info.path, info.branch, info.base)
    assert dirty.has_changes and dirty.reason == "the worktree has uncommitted changes"
    commit_all(info.path)
    ahead = refused(worktrees.check_unchanged, info.path, info.branch, info.base)
    assert ahead.has_changes and ahead.reason == "its branch has 1 commit beyond its base"
    unknown = refused(worktrees.check_unchanged, info.path, info.branch, "0" * 40)
    assert unknown.has_changes
    for bad in ("--all", "HEAD", "x" * 41):
        assert not refused(worktrees.check_unchanged, info.path, info.branch, bad).has_changes


def ignored_repo(tmp_path: Path) -> Path:
    repo = repo_at(tmp_path)
    (repo / ".gitignore").write_text(
        ".env\nnode_modules/\nnotes/\n*.log\n__pycache__/\n.DS_Store\n")
    commit_all(repo)
    return repo


def test_ignored_work_skips_regenerable_folders(tmp_path):
    info = worktrees.create(ignored_repo(tmp_path), 7)
    assert worktrees.ignored_work(info.path) == []
    for rel in ("node_modules/pkg/i.js", "src/__pycache__/a.pyc", ".DS_Store", "src/.DS_Store"):
        (info.path / rel).parent.mkdir(parents=True, exist_ok=True)
        (info.path / rel).write_text("x")
    assert worktrees.ignored_work(info.path) == []
    for rel in (".env", "notes/plan.txt", "src/run.log"):
        (info.path / rel).parent.mkdir(parents=True, exist_ok=True)
        (info.path / rel).write_text("x")
    assert worktrees.ignored_work(info.path) == [".env", "notes/", "src/run.log"]


def test_check_unchanged_refuses_ignored_work(tmp_path):
    info = worktrees.create(ignored_repo(tmp_path), 7)
    (info.path / "node_modules").mkdir()
    (info.path / "node_modules" / "i.js").write_text("x")
    worktrees.check_unchanged(info.path, info.branch, info.base)
    (info.path / ".env").write_text("KEY=1\n")
    error = refused(worktrees.check_unchanged, info.path, info.branch, info.base)
    assert error.has_changes and error.reason == "the worktree holds ignored files: .env"


def test_name_list_is_capped():
    names = [f"f{n}" for n in range(12)]
    assert worktrees.name_list(names) == "f0, f1, f2, f3, f4, f5, f6, f7, f8, f9 and 2 more"
    assert worktrees.name_list(["a", "b"]) == "a, b"


def test_ignored_work_of_a_folder_that_is_not_a_worktree_is_empty(tmp_path):
    repo = ignored_repo(tmp_path)
    (repo / ".env").write_text("KEY=1\n")
    (repo / "src" / "run.log").write_text("x")
    assert worktrees.ignored_work(repo) == [".env", "src/run.log"]
    assert worktrees.ignored_work(repo / "src") == []
