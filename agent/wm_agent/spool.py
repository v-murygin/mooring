"""The spool: where every event waits until the forwarder sends it to core.

Records are lines of `<spool>/<UTC date>.jsonl`, each written by ONE `write()` on
an `O_APPEND` descriptor, so lines from concurrent hooks never interleave.

Waiting markers `<spool>/<claude_pid>.waiting.<kind>.<key>.<nonce>` (content
`{"agent_id", "tool_name", "at"}`) are the fast hook path's state: while a claude
has none, its `PostToolUse` events are not worth a python start. Each request gets
its own file, so two open dialogs with the same call key are two markers, as they
are two in core. Markers and blobs
are written to a hidden temp file and renamed into place, so a reader never sees a
half-written one and the fast path's `*.waiting.*` glob never matches a temp file.
"""
import glob
import json
import os
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import paths

MARKER_KINDS = ("permission", "question", "notify")


def default_dir() -> Path:
    override = os.environ.get("WM_SPOOL")
    return Path(override) if override else paths.spool_dir()


def _ensure_dir(path: Path) -> None:
    """Create `path` and any missing parents, each 0700."""
    if path.is_dir():
        return
    _ensure_dir(path.parent)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass


def _day(at: object) -> str:
    try:
        moment = datetime.fromisoformat(at)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        moment = datetime.now(UTC)
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC)
    return moment.strftime("%Y-%m-%d")


def append(record: dict, spool: Path | None = None) -> None:
    where = spool or default_dir()
    _ensure_dir(where)
    line = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    fd = os.open(where / f"{_day(record.get('at'))}.jsonl",
                 os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def _write_atomic(path: Path, body: dict) -> None:
    _ensure_dir(path.parent)
    temp = path.parent / f".tmp-{uuid.uuid4().hex}"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _marker_prefix(claude_pid: int, kind: str, key: str) -> str:
    return f"{claude_pid}.waiting.{kind}.{key}"


def set_marker(claude_pid: int, kind: str, key: str, info: dict | None = None,
               spool: Path | None = None) -> None:
    """Add one marker; a second request with the same key adds a second file."""
    if kind not in MARKER_KINDS:
        raise ValueError(f"unknown marker kind {kind!r}")
    info = info or {}
    body = {"agent_id": info.get("agent_id"), "tool_name": info.get("tool_name"),
            "at": info.get("at") or datetime.now(UTC).isoformat()}
    name = f"{_marker_prefix(claude_pid, kind, key)}.{uuid.uuid4().hex[:8]}"
    _write_atomic((spool or default_dir()) / name, body)


def clear_marker(claude_pid: int, kind: str, key: str | None,
                 spool: Path | None = None) -> None:
    """Remove the oldest marker of `kind` with that key, or with `key` None every marker
    of `kind` for that pid."""
    where = spool or default_dir()
    if key is None:
        for path in where.glob(f"{claude_pid}.waiting.{kind}.*"):
            path.unlink(missing_ok=True)
        return
    pattern = f"{glob.escape(_marker_prefix(claude_pid, kind, key))}.*"
    matches = [(_age_key(path, _read_marker(path) or {}), path) for path in where.glob(pattern)]
    if matches:
        min(matches)[1].unlink(missing_ok=True)


def _read_marker(path: Path) -> dict | None:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def _age_key(path: Path, body: dict) -> tuple[float, str]:
    try:
        at = datetime.fromisoformat(body["at"]).timestamp()
    except (KeyError, TypeError, ValueError):
        try:
            at = path.stat().st_mtime
        except OSError:
            at = float("inf")
    return at, path.name


def _remove_oldest(matches: list[tuple[tuple[float, str], Path]]) -> bool:
    if not matches:
        return False
    min(matches)[1].unlink(missing_ok=True)
    return True


def clear_oldest_keyed(claude_pid: int, kinds: Sequence[str], key: str,
                       spool: Path | None = None) -> bool:
    """Remove the oldest marker of `kinds` for that pid with that key; True when one was
    removed."""
    where = spool or default_dir()
    matches = []
    for kind in kinds:
        for path in where.glob(f"{glob.escape(_marker_prefix(claude_pid, kind, key))}.*"):
            matches.append((_age_key(path, _read_marker(path) or {}), path))
    return _remove_oldest(matches)


def clear_oldest_marker(claude_pid: int, kinds: Sequence[str], agent_id: str | None,
                        tool_name: str | None, spool: Path | None = None) -> bool:
    """Remove the oldest marker of `kinds` for that pid whose `(agent_id, tool_name)`
    match; True when one was removed."""
    where = spool or default_dir()
    matches = []
    for kind in kinds:
        for path in where.glob(f"{claude_pid}.waiting.{kind}.*"):
            body = _read_marker(path)
            if body is not None and body.get("agent_id") == agent_id \
                    and body.get("tool_name") == tool_name:
                matches.append((_age_key(path, body), path))
    return _remove_oldest(matches)


def answered_markers(claude_pid: int, spool: Path | None = None) -> list[Path]:
    """The markers an answer about to be typed closes, as core's consume empties the
    session's markers: the oldest permission or question marker of that pid and every
    notify marker (the `permission_prompt` that announced the dialog)."""
    where = spool or default_dir()
    dialogs = [(_age_key(path, _read_marker(path) or {}), path)
               for kind in ("permission", "question")
               for path in where.glob(f"{claude_pid}.waiting.{kind}.*")]
    found = list(where.glob(f"{claude_pid}.waiting.notify.*"))
    if dialogs:
        found.append(min(dialogs)[1])
    return found


def remove_markers(found: Sequence[Path]) -> None:
    for path in found:
        path.unlink(missing_ok=True)


def has_markers(claude_pid: int, spool: Path | None = None) -> bool:
    where = spool or default_dir()
    return next(iter(where.glob(f"{claude_pid}.waiting.*")), None) is not None


def blob_path(name: str, spool: Path | None = None) -> Path:
    return (spool or default_dir()) / "blobs" / name


def write_blob(name: str, body: dict, spool: Path | None = None) -> None:
    _write_atomic(blob_path(name, spool), body)
