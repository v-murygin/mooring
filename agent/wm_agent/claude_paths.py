"""Adapted from slopus/happy@42d90b4c786b3bcff6111b363ff8fe3fbc42b4f2 packages/happy-cli/src/claude/utils/path.ts (MIT)

Where Claude Code keeps a folder's conversations: `<config dir>/projects/<encoded cwd>/`,
one `<claude session id>.jsonl` per conversation.
"""
import glob
import os
from pathlib import Path


def config_dir() -> Path:
    """`$CLAUDE_CONFIG_DIR`, else `~/.claude`."""
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(override) if override else Path.home() / ".claude"


def encode_project(cwd: str) -> str:
    """The absolute cwd with every character outside `[A-Za-z0-9]` replaced by `-`.

    Claude Code is JavaScript, whose regex replaces per UTF-16 code unit, so a
    character outside the BMP becomes two dashes."""
    out = []
    for char in os.path.abspath(cwd):
        if char.isascii() and char.isalnum():
            out.append(char)
        else:
            out.append("-" * (2 if ord(char) > 0xFFFF else 1))
    return "".join(out)


def project_dir_for(cwd: str) -> Path:
    return config_dir() / "projects" / encode_project(cwd)


def transcript_for(cwd: str, agent_session_id: str) -> Path:
    """The computed path when it exists, else the first `projects/*/<id>.jsonl`, else
    the computed path."""
    computed = project_dir_for(cwd) / f"{agent_session_id}.jsonl"
    if computed.exists():
        return computed
    pattern = str(config_dir() / "projects" / "*" / glob.escape(f"{agent_session_id}.jsonl"))
    found = sorted(glob.glob(pattern))
    return Path(found[0]) if found else computed


def find_transcript(agent_session_id: str) -> Path | None:
    """The first `projects/*/<id>.jsonl` that is, after `realpath`, a regular file under the
    projects folder; None when there is none."""
    root = os.path.realpath(config_dir() / "projects")
    pattern = os.path.join(glob.escape(root), "*", glob.escape(f"{agent_session_id}.jsonl"))
    for found in sorted(glob.glob(pattern)):
        real = os.path.realpath(found)
        if os.path.commonpath([root, real]) == root and os.path.isfile(real):
            return Path(real)
    return None
