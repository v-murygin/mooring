"""Folders for new sessions: browsing under the roots, and the folders Claude Code
was used in lately.

Only names and paths leave this module; transcript text is read for its `cwd` and
dropped.
"""
import itertools
import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

from wm_agent.argv import Refused
from wm_agent.claude_paths import config_dir

LIST_LIMIT = 500
CWD_TAIL_BYTES = 64 * 1024


def _real(path) -> Path:
    return Path(os.path.realpath(os.path.expanduser(path)))


def _under_a_root(real: Path, roots: Sequence[Path]) -> bool:
    return any(real.is_relative_to(_real(root)) for root in roots)


def list_dir(path: str, roots: Sequence[Path]) -> list[dict]:
    """The subdirectories of `path` (hidden ones included), `[{name, git}]`, sorted
    case-insensitively, at most `LIST_LIMIT`. `path` must lead, after symlinks, to a
    directory under a root; a child symlink that leads out of the roots is left out."""
    if not isinstance(path, str) or not os.path.isabs(os.path.expanduser(path)):
        raise Refused("path is not absolute")
    real = _real(path)
    if not _under_a_root(real, roots):
        raise Refused("outside roots")
    if not real.is_dir():
        raise Refused("not a directory")
    try:
        children = [entry for entry in os.scandir(real) if entry.is_dir() and (
            not entry.is_symlink() or _under_a_root(_real(entry.path), roots))]
    except OSError as error:
        raise Refused(f"cannot read: {error.strerror}") from None
    children.sort(key=lambda entry: entry.name.casefold())
    return [{"name": entry.name, "git": (Path(entry.path) / ".git").exists()}
            for entry in children[:LIST_LIMIT]]


def read_tail(path: Path, size: int) -> bytes:
    with open(path, "rb") as handle:
        handle.seek(max(0, os.fstat(handle.fileno()).st_size - size))
        return handle.read(size)


def last_cwd(chunk: bytes) -> str | None:
    """The `cwd` of the last JSON line in `chunk` that has one."""
    for line in reversed(chunk.splitlines()):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("cwd"), str) and entry["cwd"]:
            return entry["cwd"]
    return None


def _git_top(path: str) -> str:
    """The nearest folder at or above `path` holding a `.git` entry, else `path`."""
    current = Path(path)
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return str(candidate)
    return path


def _in_claude_worktree(path: str) -> bool:
    parts = Path(path).parts
    return any(a == ".claude" and b == "worktrees" for a, b in itertools.pairwise(parts))


def default_temp_dirs() -> list[Path]:
    return [_real(p) for p in (tempfile.gettempdir(), "/tmp", "/private/tmp", "/var/folders")]


def _newest_transcript(directory: Path) -> tuple[float, Path] | None:
    newest = None
    for path in directory.glob("*.jsonl"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if newest is None or mtime > newest[0]:
            newest = (mtime, path)
    return newest


def recent_folders(roots: Sequence[Path], limit: int = 30, *,
                   temp_dirs: Sequence[Path] | None = None) -> list[str]:
    """Each project dir's newest transcript gives its last `cwd`, collapsed to its git
    top level; worktrees under `.claude/worktrees`, temporary folders, folders that
    are gone or outside the roots are dropped. Newest first, deduplicated."""
    temps = [_real(t) for t in (default_temp_dirs() if temp_dirs is None else temp_dirs)]
    found = []
    for directory in (config_dir() / "projects").glob("*/"):
        newest = _newest_transcript(directory)
        if newest is None:
            continue
        try:
            cwd = last_cwd(read_tail(newest[1], CWD_TAIL_BYTES))
        except OSError:
            continue
        if cwd is not None:
            found.append((newest[0], cwd))
    found.sort(key=lambda item: item[0], reverse=True)
    out: list[str] = []
    for _, cwd in found:
        folder = _git_top(cwd)
        real = _real(folder)
        if (folder in out or _in_claude_worktree(folder) or not real.is_dir()
                or any(real.is_relative_to(t) for t in temps) or not _under_a_root(real, roots)):
            continue
        out.append(folder)
        if len(out) == limit:
            break
    return out
