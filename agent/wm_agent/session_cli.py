"""`wm ask`, `wm report`, `wm meta`: one spool line each, from inside a claude session."""
import argparse
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import cli, procs, spool
from wm_agent.hook import base_record

MAX_FILE_BYTES = 64 * 1024
MAX_ASK_CHARS = 4000
# Measured as sent: `json.dumps` escapes every non-ASCII character, so Cyrillic text
# grows about 3x on the wire. The item then stays below core's 1 MiB body limit with
# room for the batch envelope (the forwarder sends an item over its 512 KiB batch cap
# alone).
MAX_REPORT_BYTES = 800 * 1024
MAX_META_VALUE_CHARS = 200
_META_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")


def _say(message: str) -> None:
    print(message, file=sys.stderr)


def _wm_session_id() -> int | None:
    try:
        return int(os.environ["WM_SESSION_ID"])
    except (KeyError, ValueError):
        return None


def _record(event_type: str, agent_pid: int, fields: dict) -> dict:
    return base_record(event_type, agent_pid=agent_pid,
                       agent_pid_start=procs.start_time(agent_pid), cwd=os.getcwd(),
                       agent_session_id=None, wm_session_id=_wm_session_id(),
                       fields=fields, now=datetime.now(UTC))


def _agent_pid(command: str) -> int | None:
    pid = procs.claude_ancestor()
    if pid is None:
        _say(f"mooring {command} must run inside a claude session")
    return pid


def ask_main(argv: list[str]) -> int:
    if cli.asks_for_help(argv):
        return cli.print_usage("ask")
    text = " ".join(argv)
    if not text.strip():
        _say("usage: mooring ask <text...>")
        return 2
    if len(text) > MAX_ASK_CHARS:
        _say(f"mooring ask: the text is {len(text)} characters; the limit is {MAX_ASK_CHARS}")
        return 2
    if "\x00" in text:
        _say("mooring ask: the text must not contain NUL")
        return 2
    pid = _agent_pid("ask")
    if pid is None:
        return 1
    spool.append(_record("wm.ask", pid, {"text": text}), spool.default_dir())
    return 0


def _read_file(path: str, label: str) -> str | None:
    file = Path(path)
    try:
        size = file.stat().st_size
        if size > MAX_FILE_BYTES:
            _say(f"mooring report: {file.name} is {size} bytes; the limit is {MAX_FILE_BYTES}")
            return None
        text = file.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        _say(f"mooring report: cannot read {label} {file.name}: {type(error).__name__}")
        return None
    if len(text.encode()) > MAX_FILE_BYTES:
        _say(f"mooring report: {file.name} is over {MAX_FILE_BYTES} bytes")
        return None
    if "\x00" in text:
        _say(f"mooring report: {file.name} contains NUL")
        return None
    return text


def report_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="mooring report")
    parser.add_argument("--status", required=True, choices=["done", "failed"])
    parser.add_argument("--summary-file", required=True)
    parser.add_argument("--attach", action="append", default=[])
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return error.code if isinstance(error.code, int) else 2
    summary = _read_file(args.summary_file, "summary")
    if summary is None:
        return 2
    attachments = []
    for path in args.attach:
        text = _read_file(path, "attachment")
        if text is None:
            return 2
        try:
            content = json.loads(text)
        except ValueError:
            _say(f"mooring report: {Path(path).name} is not valid JSON")
            return 2
        attachments.append({"name": Path(path).name, "content": content})
    blob = {"summary": summary, "attachments": attachments}
    size = len(json.dumps(blob))
    if size > MAX_REPORT_BYTES:
        _say(f"mooring report: the report is {size} bytes; the limit is {MAX_REPORT_BYTES}")
        return 2
    pid = _agent_pid("report")
    if pid is None:
        return 1
    record = _record("wm.report", pid, {})
    blob_name = record["event_id"] + ".json"
    record["fields"] = {"status": args.status, "blob": blob_name}
    spool.write_blob(blob_name, blob, spool.default_dir())
    spool.append(record, spool.default_dir())
    return 0


def meta_main(argv: list[str]) -> int:
    if cli.asks_for_help(argv):
        return cli.print_usage("meta")
    if not argv:
        _say("usage: mooring meta key=value...")
        return 2
    meta: dict[str, str] = {}
    for item in argv:
        key, sep, value = item.partition("=")
        if not sep or not _META_KEY.fullmatch(key):
            _say(f"mooring meta: bad pair {key!r}; keys match [a-z][a-z0-9_]{{0,31}}")
            return 2
        if len(value) > MAX_META_VALUE_CHARS or "\x00" in value:
            _say(f"mooring meta: the value of {key} is over {MAX_META_VALUE_CHARS} characters "
                 "or contains NUL")
            return 2
        meta[key] = value
    pid = _agent_pid("meta")
    if pid is None:
        return 1
    spool.append(_record("wm.meta", pid, {"meta": meta}), spool.default_dir())
    return 0
