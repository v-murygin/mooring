"""A session's own git worktree: `<repo>/.claude/worktrees/cs-<id>` on a new branch
`wm/cs-<id>`, made at a `start` with `worktree: true` and removed by `worktree_remove`.

Worktrees never nest: removing one deletes every worktree inside it, uncommitted work
included (measured on git 2.54), so a worktree made from inside another goes into the main
working tree, beside it. Removal never forces and keeps the branch, but git still deletes
IGNORED files: an automatic removal refuses while any is there that a build cannot make again
(a `.env`, notes), and the owner's removal names them.

Reasons carry paths and git's own message, never file contents.
"""
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from wm_agent import gitinfo
from wm_agent.git import run_git, toplevel

GIT_TIMEOUT_SECONDS = 30.0
EXCLUDE_LINE = "/.claude/worktrees/"
_SHA = re.compile(r"[0-9a-f]{7,64}")
# Ignored folders and files a tool makes again; any other ignored file is the owner's work.
REGENERABLE = frozenset({"node_modules", ".venv", "venv", "dist", "build", "__pycache__",
                         ".pytest_cache", ".ruff_cache", ".mypy_cache", ".next", "target",
                         ".DS_Store"})
NAMES_SHOWN = 10

log = logging.getLogger("wm.worktrees")


class WorktreeRefused(Exception):
    """`reason` is what the command result says; `has_changes` marks a refusal because the
    worktree holds work a removal would lose."""

    def __init__(self, reason: str, *, has_changes: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.has_changes = has_changes


@dataclass(frozen=True)
class WorktreeInfo:
    path: Path
    branch: str
    repo: Path
    cwd: Path
    base: str


def path_for(repo: Path, session_id: int) -> Path:
    return repo / ".claude" / "worktrees" / f"cs-{session_id}"


def branch_for(session_id: int) -> str:
    return f"wm/cs-{session_id}"


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    try:
        return run_git(args, cwd, GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise WorktreeRefused(f"git {args[0]} timed out") from None
    except OSError:
        raise WorktreeRefused("git cannot run") from None


def _message(done: subprocess.CompletedProcess[bytes]) -> str:
    lines = os.fsdecode(done.stderr).strip().splitlines()
    return lines[0] if lines else f"git exited {done.returncode}"


def _real(path: Path | str) -> Path:
    return Path(os.path.realpath(path))


def _listed(repo: Path) -> list[tuple[Path, bool]]:
    """Every working tree of `repo` as `(path, bare)`, the main one first."""
    done = _git(["worktree", "list", "--porcelain", "-z"], repo)
    if done.returncode != 0:
        raise WorktreeRefused(_message(done))
    out: list[tuple[Path, bool]] = []
    for field in os.fsdecode(done.stdout).split("\0"):
        if field.startswith("worktree "):
            out.append((_real(field[len("worktree "):]), False))
        elif field == "bare" and out:
            out[-1] = (out[-1][0], True)
    return out


def _main_tree(top: Path) -> Path:
    listed = _listed(top)
    if listed and not listed[0][1]:
        return listed[0][0]
    return top


def _exclude(top: Path) -> None:
    """`EXCLUDE_LINE` in `<git common dir>/info/exclude` unless a line already equals it."""
    done = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], top)
    if done.returncode != 0:
        raise WorktreeRefused(_message(done))
    exclude = Path(os.fsdecode(done.stdout.strip())) / "info" / "exclude"
    try:
        text = exclude.read_text() if exclude.exists() else ""
        if EXCLUDE_LINE not in text.splitlines():
            exclude.parent.mkdir(parents=True, exist_ok=True)
            with exclude.open("a") as handle:
                handle.write(("" if not text or text.endswith("\n") else "\n") + EXCLUDE_LINE
                             + "\n")
    except OSError:
        raise WorktreeRefused("cannot write info/exclude") from None


def create(cwd: Path, session_id: int) -> WorktreeInfo:
    """A new worktree at the last commit of the work tree holding `cwd`; its `cwd` is the
    same subfolder inside it."""
    found = toplevel(cwd)
    if found is None:
        raise WorktreeRefused("not a git repository")
    top = _real(found)
    rel = _real(cwd).relative_to(top)
    head = _git(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], top)
    if head.returncode != 0:
        raise WorktreeRefused("the repository has no commit")
    base = os.fsdecode(head.stdout.strip())
    repo = _main_tree(top)
    path, branch = path_for(repo, session_id), branch_for(session_id)
    if os.path.lexists(path):
        raise WorktreeRefused("worktree path exists")
    done = _git(["worktree", "add", "-b", branch, str(path), base], top)
    if done.returncode != 0:
        raise WorktreeRefused(_message(done))
    info = WorktreeInfo(path=path, branch=branch, repo=repo, cwd=path / rel, base=base)
    try:
        _exclude(top)
        if not info.cwd.is_dir():
            raise WorktreeRefused("folder is not in the last commit")
    except WorktreeRefused:
        discard(info)
        raise
    return info


def discard(info: WorktreeInfo) -> None:
    """Undo `create` after a start that failed: the fresh worktree and its branch go."""
    for args in (["worktree", "remove", str(info.path)], ["branch", "-D", info.branch]):
        try:
            done = _git(args, info.repo)
        except WorktreeRefused:
            done = None
        if done is None or done.returncode != 0:
            log.warning("discarding a fresh worktree: git %s failed", args[0])


def _expected(repo: Path, path: Path, session_id: int) -> None:
    if Path(os.path.abspath(path)) != path_for(repo, session_id):
        raise WorktreeRefused("path is not this session's worktree")


def name_list(names: list[str]) -> str:
    shown = ", ".join(names[:NAMES_SHOWN])
    rest = len(names) - NAMES_SHOWN
    return f"{shown} and {rest} more" if rest > 0 else shown


def ignored_work(path: Path) -> list[str]:
    """The ignored files and folders under `path` that `git worktree remove` would delete and
    no tool makes again: every ignored entry (a wholly ignored folder as `dir/`) with no part
    of its path in REGENERABLE, sorted. Empty for a folder that is not a work tree's top: git
    would answer for the tree holding it."""
    found = toplevel(path)
    if found is None or _real(found) != _real(path):
        return []
    done = _git(["ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"],
                path)
    if done.returncode != 0:
        raise WorktreeRefused(_message(done))
    entries = [os.fsdecode(item) for item in done.stdout.split(b"\0") if item]
    return sorted(entry for entry in entries
                  if not REGENERABLE.intersection(entry.rstrip("/").split("/")))


def check_unchanged(path: Path, branch: str, base: str | None) -> None:
    """Refuse (`has_changes`) unless the worktree is clean, holds no ignored work and `branch`
    holds no commit beyond `base`: what an automatic removal (owner decision D3) needs."""
    if base is not None and (not isinstance(base, str) or not _SHA.fullmatch(base)):
        raise WorktreeRefused("base is not a commit id")
    try:
        state = gitinfo.worktree_state(path, branch, base)
    except gitinfo.GitRefused as refused:
        raise WorktreeRefused(f"git status failed: {refused.reason}") from None
    if not state["clean"]:
        raise WorktreeRefused("the worktree has uncommitted changes", has_changes=True)
    kept = ignored_work(path)
    if kept:
        raise WorktreeRefused(f"the worktree holds ignored files: {name_list(kept)}",
                              has_changes=True)
    ahead = state["ahead"]
    if ahead is None:
        raise WorktreeRefused("cannot tell whether its branch has new commits",
                              has_changes=True)
    if ahead:
        noun = "commit" if ahead == 1 else "commits"
        raise WorktreeRefused(f"its branch has {ahead} {noun} beyond its base",
                              has_changes=True)


def remove(repo: Path, path: Path, session_id: int) -> None:
    """`git worktree remove <path>` (never `--force`); the branch stays. A folder already
    gone and unknown to git is done."""
    _expected(repo, path, session_id)
    listed = [tree for tree, _ in _listed(repo)]
    if path not in listed:
        if not os.path.lexists(path):
            return
        raise WorktreeRefused("not a worktree of this repository")
    if any(tree != path and tree.is_relative_to(path) for tree in listed):
        raise WorktreeRefused("another worktree is inside it", has_changes=True)
    done = _git(["worktree", "remove", str(path)], repo)
    if done.returncode != 0:
        raise WorktreeRefused(_message(done))
