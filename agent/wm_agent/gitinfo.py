"""What a session's folder looks like to git: the changed files with their counts, one
file's diff, the files an `@` mention can name, and whether a session's worktree holds
anything a removal would lose.

Read-only. Every answer is file content or names from the owner's own folders, so nothing
here logs a path, a name or a line of a diff.
"""
import os
import stat
import subprocess
from pathlib import Path

from wm_agent.git import run_git, run_git_capped, toplevel

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
GIT_TIMEOUT_SECONDS = 10.0
CHANGES_MAX_FILES = 500
UNTRACKED_READ_BYTES = 1024 * 1024
DIFF_MAX_BYTES = 512 * 1024
PATH_MAX_CHARS = 4096
FILES_MAX = 20_000
WALK_DEPTH = 8
WALK_SKIP = frozenset({".git", "node_modules", ".venv", "dist", "build"})
_LIST_MAX_BYTES = 8 * 1024 * 1024
_CREATED = "branch: Created from "


class GitRefused(Exception):
    """A git read that cannot be answered; `reason` is the code the answer carries."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _top(cwd: Path) -> Path:
    top = toplevel(cwd)
    if top is None:
        raise GitRefused("not_a_repo")
    return top


def _git(args: list[str], top: Path, ok: tuple[int, ...] = (0,)) -> bytes:
    try:
        done = run_git(args, top, GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise GitRefused("timeout") from None
    except OSError:
        raise GitRefused("git_failed") from None
    if done.returncode not in ok:
        raise GitRefused("git_failed")
    return done.stdout


def _optional(args: list[str], top: Path) -> str | None:
    """One line of output, or None when git answers non-zero (no HEAD, a detached HEAD)."""
    try:
        done = run_git(args, top, GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = os.fsdecode(done.stdout.strip())
    return out if done.returncode == 0 and out else None


# --- changes -------------------------------------------------------------------------------


def _letter(xy: str) -> str:
    if xy == "??":
        return "?"
    if "R" in xy:
        return "R"
    if xy[0] in "AC":
        return "A"
    if "D" in xy:
        return "D"
    return "M"


def _status(top: Path) -> dict[str, str]:
    """path -> status letter, from `status --porcelain=v1 -z`: a rename's record is
    followed by its old path, which is not a change of its own."""
    out = _git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], top)
    fields = out.split(b"\0")
    result: dict[str, str] = {}
    index = 0
    while index < len(fields):
        record = fields[index]
        index += 1
        if len(record) < 4:
            continue
        xy = record[:2].decode("ascii", "replace")
        result[os.fsdecode(record[3:])] = _letter(xy)
        if xy[0] in "RC" or xy[1] in "RC":
            index += 1
    return result


def _numstat(top: Path, base: str) -> dict[str, tuple[int | None, int | None]]:
    """path -> (added, removed), None for a binary file. A rename's counts go to its new
    path."""
    out = _git(["diff", "--numstat", "-z", "--no-color", "--no-ext-diff", base], top)
    fields = out.split(b"\0")
    result: dict[str, tuple[int | None, int | None]] = {}
    index = 0
    while index < len(fields):
        record = fields[index]
        index += 1
        parts = record.split(b"\t", 2)
        if len(parts) != 3:
            continue
        added, removed, path = parts
        if not path:
            if index + 1 >= len(fields):
                break
            path = fields[index + 1]
            index += 2
        counts = (None, None) if added == b"-" else (int(added), int(removed))
        result[os.fsdecode(path)] = counts
    return result


def _count_lines(path: Path) -> int | None:
    """Lines in the first UNTRACKED_READ_BYTES of a regular file, None when binary (a NUL
    appears). A symlink counts one line (git diffs its target text), anything else none."""
    try:
        info = os.lstat(path)
    except OSError:
        return 0
    if stat.S_ISLNK(info.st_mode):
        return 1
    if not stat.S_ISREG(info.st_mode):
        return 0
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return 0
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(UNTRACKED_READ_BYTES)
    except OSError:
        return 0
    if b"\0" in data:
        return None
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


def changes(cwd: Path) -> dict:
    """`{repo, branch, head, files: [{path, status, added, removed, binary}], truncated}` for
    the work tree holding `cwd`, paths relative to its top folder, at most CHANGES_MAX_FILES
    sorted by path. A repository with no commit diffs against the empty tree."""
    top = _top(cwd)
    head = _optional(["rev-parse", "-q", "--verify", "HEAD"], top)
    branch = _optional(["symbolic-ref", "--short", "-q", "HEAD"], top)
    statuses = _status(top)
    counts = _numstat(top, head or EMPTY_TREE)
    paths = sorted(statuses)
    files = []
    for path in paths[:CHANGES_MAX_FILES]:
        letter = statuses[path]
        if letter == "?":
            lines = _count_lines(top / path)
            added, removed = (None, None) if lines is None else (lines, 0)
        else:
            added, removed = counts.get(path, (0, 0))
        files.append({"path": path, "status": letter, "added": added, "removed": removed,
                      "binary": added is None})
    return {"repo": str(top), "branch": branch, "head": head, "files": files,
            "truncated": len(paths) > CHANGES_MAX_FILES}


# --- diff ----------------------------------------------------------------------------------


def _confined(top: Path, rel: object) -> str:
    """`rel` normalized, when it names a path inside `top` and leads there through any
    symlink; else GitRefused("bad_path")."""
    if (not isinstance(rel, str) or not rel or "\0" in rel or rel.startswith("-")
            or len(rel) > PATH_MAX_CHARS or os.path.isabs(rel)):
        raise GitRefused("bad_path")
    norm = os.path.normpath(rel)
    if norm == "." or norm == ".." or norm.startswith("../"):
        raise GitRefused("bad_path")
    real_top = os.path.realpath(top)
    real = os.path.realpath(os.path.join(real_top, norm))
    if real == real_top or not Path(real).is_relative_to(real_top):
        raise GitRefused("bad_path")
    if os.path.isdir(real):
        raise GitRefused("not_a_file")
    return norm


def _is_binary(text: bytes) -> bool:
    return any(line.startswith(b"Binary files ") for line in text.split(b"\n"))


def diff(cwd: Path, rel: str) -> dict:
    """`{path, text, truncated, binary}`: the unified diff of one file against HEAD (a new
    untracked file against /dev/null), its text cut at DIFF_MAX_BYTES."""
    top = _top(cwd)
    path = _confined(top, rel)
    untracked = _git(["--literal-pathspecs", "ls-files", "-z", "--others", "--exclude-standard",
                      "--", path], top)
    if untracked.strip(b"\0"):
        args = ["diff", "--no-color", "--no-ext-diff", "--no-index", "--", "/dev/null", path]
    else:
        base = _optional(["rev-parse", "-q", "--verify", "HEAD"], top) or EMPTY_TREE
        args = ["--literal-pathspecs", "diff", "--no-color", "--no-ext-diff", base, "--", path]
    try:
        status, out, cut = run_git_capped(args, top, GIT_TIMEOUT_SECONDS, DIFF_MAX_BYTES)
    except subprocess.TimeoutExpired:
        raise GitRefused("timeout") from None
    except OSError:
        raise GitRefused("git_failed") from None
    if not cut and status not in (0, 1):
        raise GitRefused("git_failed")
    return {"path": path, "text": out.decode("utf-8", "replace"), "truncated": cut,
            "binary": _is_binary(out)}


# --- files ---------------------------------------------------------------------------------


def _with_folders(files: list[str]) -> list[tuple[str, bool]]:
    folders: set[str] = set()
    for path in files:
        parent = os.path.dirname(path)
        while parent and parent not in folders:
            folders.add(parent)
            parent = os.path.dirname(parent)
    return [(folder, True) for folder in sorted(folders)] + [(path, False)
                                                               for path in sorted(files)]


def _git_files(cwd: Path) -> list[tuple[str, bool]] | None:
    try:
        status, out, cut = run_git_capped(
            ["ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd,
            GIT_TIMEOUT_SECONDS, _LIST_MAX_BYTES)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if not cut and status != 0:
        return None
    records = out.split(b"\0")
    if cut or records[-1]:
        records = records[:-1]
    seen: set[str] = set()
    files: list[str] = []
    for record in records:
        path = os.fsdecode(record)
        if path and path not in seen and not path.startswith("../"):
            seen.add(path)
            files.append(path)
            if len(files) >= FILES_MAX:
                break
    return _with_folders(files)


def _walk(cwd: Path) -> list[tuple[str, bool]]:
    """Breadth first to WALK_DEPTH, symlinks not followed, WALK_SKIP folders left out."""
    found: list[tuple[str, bool]] = []
    level = [""]
    for _depth in range(WALK_DEPTH):
        below: list[str] = []
        for rel in level:
            try:
                with os.scandir(cwd / rel if rel else cwd) as entries:
                    items = sorted(entries, key=lambda entry: entry.name)
            except OSError:
                continue
            for entry in items:
                path = f"{rel}/{entry.name}" if rel else entry.name
                try:
                    folder = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if folder and entry.name in WALK_SKIP:
                    continue
                found.append((path, folder))
                if len(found) >= FILES_MAX:
                    return found
                if folder:
                    below.append(path)
        level = below
    return found


def list_files(cwd: Path) -> list[tuple[str, bool]]:
    """(path relative to `cwd`, is a folder) for every file an `@` mention may name: in a
    work tree the tracked and untracked files not ignored, with the folders they imply; else
    a walk. At most FILES_MAX entries."""
    if toplevel(cwd) is not None:
        listed = _git_files(cwd)
        if listed is not None:
            return listed[:FILES_MAX]
    return _walk(cwd)


# --- worktree cleanup ----------------------------------------------------------------------


def _created_from(top: Path, branch: str) -> str | None:
    """The commit `branch` was created at, from the oldest entry of its reflog, or None when
    that entry is not the creation (expired, or the branch was made another way)."""
    out = _git(["reflog", "show", "--format=%H %gs", f"refs/heads/{branch}", "--"], top, (0, 128))
    lines = [line for line in os.fsdecode(out).splitlines() if line.strip()]
    if not lines:
        return None
    sha, _, subject = lines[-1].partition(" ")
    return sha if subject.startswith(_CREATED) else None


def worktree_state(path: Path, branch: str, base: str | None = None) -> dict:
    """`{clean, ahead}` for a session's worktree, what its automatic removal needs: `clean`
    is True when `status` lists nothing (untracked files count, ignored ones do not);
    `ahead` is how many commits `branch` or the worktree's HEAD hold beyond `base` (default:
    the commit the branch was created at), None when that cannot be told. Remove only when
    `clean` and `ahead == 0`."""
    top = _top(path)
    clean = not _git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], top)
    start = base or _created_from(top, branch)
    if start is None:
        return {"clean": clean, "ahead": None}
    try:
        done = run_git(["rev-list", "--count", f"refs/heads/{branch}", "HEAD", f"^{start}",
                        "--"], top, GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return {"clean": clean, "ahead": None}
    count = done.stdout.strip()
    if done.returncode != 0 or not count.isdigit():
        return {"clean": clean, "ahead": None}
    return {"clean": clean, "ahead": int(count)}
