import os
import subprocess
from pathlib import Path

import pytest

from tests.test_gitinfo import make_repo
from wm_agent import git


def test_run_git_uses_env_and_quotepath(monkeypatch, tmp_path):
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setenv("GIT_DIR", "/somewhere/else")
    monkeypatch.setattr(git.subprocess, "run", fake_run)
    git.run_git(["status"], tmp_path, 3.0)
    assert seen["argv"] == ["git", "-c", "core.quotepath=off", "-C", str(tmp_path), "status"]
    env = seen["kwargs"]["env"]
    assert env["GIT_OPTIONAL_LOCKS"] == "0"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["LC_ALL"] == "C"
    assert "GIT_DIR" not in env
    assert seen["kwargs"]["timeout"] == 3.0
    assert seen["kwargs"]["stdin"] is subprocess.DEVNULL


def test_toplevel_none_outside_repo(tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    assert git.toplevel(folder) is None
    repo = make_repo(tmp_path / "repo")
    (repo / "sub").mkdir()
    assert git.toplevel(repo / "sub") == Path(os.path.realpath(repo))


def test_run_git_capped_cuts_and_kills(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "big.txt").write_text("x" * 300_000)
    subprocess.run(["git", "-C", str(repo), "add", "big.txt"], check=True)
    status, out, cut = git.run_git_capped(["cat-file", "-p", ":big.txt"], repo, 5.0, 1000)
    assert cut is True and out == b"x" * 1000
    status, out, cut = git.run_git_capped(["rev-parse", "--is-inside-work-tree"], repo, 5.0,
                                          1000)
    assert (status, out, cut) == (0, b"true\n", False)


def test_run_git_capped_times_out(tmp_path, monkeypatch):
    monkeypatch.setattr(git, "_argv", lambda args, cwd: ["sleep", "5"])
    with pytest.raises(subprocess.TimeoutExpired):
        git.run_git_capped([], tmp_path, 0.2, 100)
