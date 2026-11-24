"""The JSON files the Mac app reads: written whole or not at all, owner-only."""
import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger("wm.statefile")


def write_text(path: Path, text: str, *, dir_mode: int | None = None) -> None:
    """A temp file of this write's own in the same directory, mode 0600, then `os.replace`:
    writers to one file from several threads never share a temp. `dir_mode` also sets the
    directory's mode."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if dir_mode is not None:
        os.chmod(path.parent, dir_mode)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def clear_leftovers(path: Path) -> None:
    """Remove the temps of `path` that a killed write left beside it: SIGKILL or a power
    loss between the temp's creation and its `os.replace` runs no cleanup."""
    for temp in path.parent.glob(f".{path.name}.*.tmp"):
        try:
            temp.unlink(missing_ok=True)
        except OSError as error:
            log.warning("could not remove a leftover %s temp (%s)", path.name,
                        type(error).__name__)


def write_json(path: Path, payload: dict) -> None:
    write_text(path, json.dumps(payload) + "\n")


def read_json(path: Path) -> dict | None:
    """The object in the file; None when it is missing, unreadable or not a JSON object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def age_seconds(path: Path, now: float) -> int | None:
    """Whole seconds since the file was last written; None when it is missing."""
    try:
        return max(0, int(now - path.stat().st_mtime))
    except OSError:
        return None
