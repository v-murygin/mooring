"""The machine's past conversations, newest first: Claude Code's transcripts and the rows of
the other agents (Codex's threads, `codex_history.Threads`).

Only the agent, the id, the folder, a title, the time and the account leave this module; no
other transcript text is kept or logged.
"""
import glob
import json
import logging
import os
import re
import stat
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from wm_agent.claude_paths import config_dir
from wm_agent.folders import CWD_TAIL_BYTES, last_cwd, read_tail

log = logging.getLogger("wm.history")

_OLDEST = datetime.min.replace(tzinfo=UTC)
TITLE_BYTES = 256 * 1024
TITLE_MAX = 80
_SKIPPED_PROMPTS = ("<task-notification>",)


def _entries(chunk: bytes):
    for line in chunk.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def _last(entries: list[dict], kind: str, key: str) -> str | None:
    values = [e.get(key) for e in entries if e.get("type") == kind]
    values = [v for v in values if isinstance(v, str) and v.strip()]
    return values[-1] if values else None


def _first_prompt(head: bytes) -> str | None:
    for entry in _entries(head):
        if entry.get("type") != "user" or entry.get("isMeta"):
            continue
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            continue
        if content.lstrip().startswith(_SKIPPED_PROMPTS):
            continue
        return content.strip()[:TITLE_MAX]
    return None


def _item(path: Path, mtime: float) -> dict:
    with open(path, "rb") as handle:
        head = handle.read(TITLE_BYTES)
    tail = read_tail(path, TITLE_BYTES)
    entries = list(_entries(tail))
    title = (_last(entries, "custom-title", "customTitle") or _last(entries, "ai-title", "aiTitle")
             or _first_prompt(head))
    return {"agent": "claude", "agent_session_id": path.stem,
            "cwd": last_cwd(tail[-CWD_TAIL_BYTES:]), "title": title,
            "last_at": datetime.fromtimestamp(mtime, UTC).isoformat(), "account": None}


def scan(limit: int = 50, *, others: Callable[[], list[dict]] = list) -> list[dict]:
    """`[{agent, agent_session_id, cwd, title, last_at, account}]`, the newest `limit` of
    Claude's transcripts and the rows `others` gives (Codex's threads), newest first."""
    rows = claude(limit)
    try:
        rows += others()
    except Exception as error:  # noqa: BLE001 - Claude's rows still go
        log.warning("history rows failed: %s", type(error).__name__)
    rows.sort(key=lambda row: _when(row.get("last_at")), reverse=True)
    return rows[:limit]


def _when(value: object) -> datetime:
    try:
        when = datetime.fromisoformat(value) if isinstance(value, str) else _OLDEST
    except ValueError:
        return _OLDEST
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def claude(limit: int = 50) -> list[dict]:
    """`[{agent, agent_session_id, cwd, title, last_at, account}]` for the newest `limit`
    transcripts; `account` is null, as a transcript does not say. Title: the last
    `custom-title` (`-n`), else the last `ai-title`, else the first real prompt cut to 80
    characters."""
    files = []
    for path in (config_dir() / "projects").glob("*/*.jsonl"):
        try:
            files.append((path.stat().st_mtime, path))
        except OSError:
            continue
    files.sort(key=lambda item: item[0], reverse=True)
    items = []
    for mtime, path in files[:limit]:
        try:
            items.append(_item(path, mtime))
        except OSError:
            continue
    return items


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def claude_title(agent_session_id: str | None, path: str | None = None) -> str | None:
    """The name Claude gave conversation `agent_session_id`: its last `custom-title` (`-n`),
    else its last `ai-title`, cut to TITLE_MAX; never a prompt. `path` is the session map's
    transcript path when it has one, else the first `projects/*/<id>.jsonl`. Only a regular
    file under `<config dir>/projects` is read; None when there is none or no title yet."""
    if not _UUID.fullmatch(agent_session_id or ""):
        return None
    root = os.path.realpath(config_dir() / "projects")
    if not path:
        found = sorted(glob.glob(str(config_dir() / "projects" / "*"
                                     / glob.escape(f"{agent_session_id}.jsonl"))))
        path = found[0] if found else None
    if not path:
        return None
    real = os.path.realpath(path)
    if not real.endswith(".jsonl") or os.path.commonpath([root, real]) != root:
        return None
    try:
        if not stat.S_ISREG(os.stat(real).st_mode):
            return None
        entries = list(_entries(read_tail(Path(real), TITLE_BYTES)))
    except OSError:
        return None
    title = _last(entries, "custom-title", "customTitle") or _last(entries, "ai-title", "aiTitle")
    return " ".join(title.split())[:TITLE_MAX] if title else None
