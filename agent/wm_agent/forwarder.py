"""The forwarder: spool lines to core, each event exactly once across restarts.

Spool files `<UTC date>.jsonl` are read in name order from the byte offset kept in
`offsets.json` (`{file name: offset}`). The offsets move ONLY after core answered a
2xx for the events they cover, and are replaced atomically, so a crash at any point
either resends a batch (core dedupes by `event_id`) or sends nothing twice - it
never loses one. Only complete lines are read: a hook that is mid-`write()` leaves a
partial last line, which waits for its newline.

A line that is not a v1 record, or that attribution skips, is passed over once and
logged by position and reason only - a line's content is never logged.
"""
import json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from wm_agent import spool
from wm_agent.attribution import Attributor
from wm_agent.channel import backoff_delays
from wm_agent.http import CoreClient, CoreUnreachable

log = logging.getLogger("wm-agent.forwarder")

BATCH_MAX = 100
BATCH_MAX_BYTES = 512 * 1024
ACKED_MAX = 10_000
IDLE_SECONDS = 1.0
EVENTS = "/api/machine/events"
# Answers about the batch's content: one item in it may be the cause, so the items
# are retried one by one and only those core refuses alone are dropped. 413 is one: a
# single item past core's body limit would otherwise hold the spool back for good.
REFUSED = frozenset({400, 404, 409, 413, 422})

_DAY_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.jsonl")
_DONE, _MORE, _FAILED = "done", "more", "failed"


@dataclass
class _Line:
    name: str
    end: int
    item: dict | None = None
    blob: Path | None = None
    accepted: bool = False


class Forwarder:
    def __init__(self, client: CoreClient, spool_dir: Path, offsets_path: Path,
                 attributor: Attributor, *, sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic):
        self._client = client
        self._spool = spool_dir
        self._offsets_path = offsets_path
        self._attributor = attributor
        self._sleep = sleep
        self._monotonic = monotonic
        self._lock = threading.RLock()
        self._acked: dict[str, None] = {}
        self._acked_lock = threading.Lock()
        self._skip_logged: set[tuple[str, int]] = set()

    def forward_once(self) -> bool:
        """One pass. True when nothing is left to send; False when work remains or a
        post failed. Never raises."""
        with self._lock:
            return self._safe_pass() == _DONE

    def flush(self, deadline: float) -> bool:
        """Pass until nothing is left (True) or `deadline` on `monotonic` passes (False)."""
        with self._lock:
            delays = backoff_delays()
            while True:
                outcome = self._safe_pass()
                if outcome == _DONE:
                    return True
                if self._monotonic() >= deadline:
                    return False
                if outcome == _FAILED:
                    self._sleep(min(next(delays), max(0.0, deadline - self._monotonic())))
                    if self._monotonic() >= deadline:
                        return False

    def run(self, stop: threading.Event, on_progress: Callable[[], None] | None = None) -> None:
        delays = backoff_delays()
        while not stop.is_set():
            with self._lock:
                outcome = self._safe_pass()
            if on_progress is not None:
                on_progress()
            if outcome == _FAILED:
                stop.wait(next(delays))
                continue
            delays = backoff_delays()
            if outcome == _DONE:
                stop.wait(IDLE_SECONDS)

    def acked(self, event_id: str) -> bool:
        with self._acked_lock:
            return event_id in self._acked

    # -- one pass ---------------------------------------------------------------

    def _safe_pass(self) -> str:
        try:
            return self._pass()
        except Exception as error:  # noqa: BLE001 - a pass must never end the thread
            log.warning("forward pass failed: %s", type(error).__name__)
            return _FAILED

    def _pass(self) -> str:
        offsets = self._load_offsets()
        lines, full, unreachable = self._collect(offsets)
        if not any(line.item for line in lines):
            if lines:
                self._commit(offsets, lines)
            if unreachable:
                return _FAILED
            self._prune(offsets)
            return _DONE
        resolved, ok = self._post(lines)
        if resolved:
            self._commit(offsets, lines[:resolved])
        if not ok or unreachable:
            return _FAILED
        self._prune(offsets)
        return _MORE if full else _DONE

    def _collect(self, offsets: dict[str, int]) -> tuple[list[_Line], bool, bool]:
        """Lines from the offsets on, up to a full batch. Returns the lines, whether the
        batch filled up, and whether attribution could not reach core."""
        lines: list[_Line] = []
        count = size = 0
        for path in self._day_files():
            name = path.name
            pos = offsets.get(name, 0)
            with open(path, "rb") as f:
                f.seek(pos)
                while True:
                    raw = f.readline()
                    if not raw.endswith(b"\n"):
                        break
                    end = pos + len(raw)
                    record, reason = _parse(raw)
                    item = None
                    if record is not None:
                        if count >= BATCH_MAX:
                            return lines, True, False
                        try:
                            item = self._attributor.attribute(record)
                        except CoreUnreachable:
                            return lines, False, True
                        reason = "no session"
                    if item is None:
                        self._log_skip(name, pos, reason)
                        lines.append(_Line(name, end))
                        pos = end
                        continue
                    item, blob = self._inline(item)
                    item_bytes = len(json.dumps(item)) + 2
                    if count and size + item_bytes > BATCH_MAX_BYTES:
                        return lines, True, False
                    lines.append(_Line(name, end, item, blob))
                    count += 1
                    size += item_bytes
                    pos = end
        return lines, False, False

    def _inline(self, item: dict) -> tuple[dict, Path | None]:
        """A report's body from its blob, put into `fields`."""
        fields = item.get("fields")
        name = fields.get("blob") if isinstance(fields, dict) else None
        if not isinstance(name, str):
            return item, None
        status = fields.get("status")
        path = spool.blob_path(name, self._spool)
        body = None
        if name == Path(name).name and not name.startswith("."):
            try:
                body = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                body = None
        if not isinstance(body, dict):
            return item | {"fields": {"status": status, "summary": None,
                                      "blob_missing": True}}, None
        return item | {"fields": {"status": status, **body}}, path

    def _post(self, lines: list[_Line]) -> tuple[int, bool]:
        """Send the batch. Returns how many leading lines are settled (sent, refused
        or skipped) and whether the pass may go on."""
        status = self._send([line.item for line in lines if line.item])
        if status is not None and 200 <= status < 300:
            for line in lines:
                line.accepted = line.item is not None
            return len(lines), True
        if status not in REFUSED:
            log.warning("events post failed: %s", "unreachable" if status is None
                        else f"HTTP {status}")
            return 0, False
        for index, line in enumerate(lines):
            if line.item is None:
                continue
            single = self._send([line.item])
            if single is not None and 200 <= single < 300:
                line.accepted = True
            elif single in REFUSED:
                log.warning("event refused by core: %s %s", line.item.get("event_id"),
                            line.item.get("type"))
            else:
                log.warning("events post failed: %s", "unreachable" if single is None
                            else f"HTTP {single}")
                return index, False
        return len(lines), True

    def _send(self, items: list[dict]) -> int | None:
        try:
            status, _ = self._client.request("POST", EVENTS, {"events": items}, retry=False)
        except CoreUnreachable:
            return None
        return status

    def _commit(self, offsets: dict[str, int], lines: list[_Line]) -> None:
        for line in lines:
            offsets[line.name] = line.end
        self._save_offsets(offsets)
        with self._acked_lock:
            for line in lines:
                if line.accepted:
                    self._acked[line.item["event_id"]] = None
            while len(self._acked) > ACKED_MAX:
                del self._acked[next(iter(self._acked))]
        for line in lines:
            if line.blob is not None:
                line.blob.unlink(missing_ok=True)

    def _prune(self, offsets: dict[str, int]) -> None:
        """Delete files before yesterday (UTC) that are fully forwarded."""
        cutoff = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
        changed = False
        for path in self._day_files():
            if path.stem >= cutoff or offsets.get(path.name, 0) != path.stat().st_size:
                continue
            path.unlink(missing_ok=True)
            self._skip_logged = {key for key in self._skip_logged if key[0] != path.name}
            changed = True
        for name in [name for name in offsets if not (self._spool / name).exists()]:
            del offsets[name]
            changed = True
        if changed:
            self._save_offsets(offsets)

    # -- files ------------------------------------------------------------------

    def _day_files(self) -> list[Path]:
        if not self._spool.is_dir():
            return []
        return sorted(p for p in self._spool.iterdir() if _DAY_FILE.fullmatch(p.name))

    def _load_offsets(self) -> dict[str, int]:
        try:
            body = json.loads(self._offsets_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            log.warning("offsets unreadable, starting over: %s", type(error).__name__)
            return {}
        if not isinstance(body, dict):
            return {}
        return {k: v for k, v in body.items()
                if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)}

    def _save_offsets(self, offsets: dict[str, int]) -> None:
        parent = self._offsets_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        temp = parent / f".offsets-{uuid.uuid4().hex}.tmp"
        try:
            temp.write_text(json.dumps(offsets, sort_keys=True), encoding="utf-8")
            os.replace(temp, self._offsets_path)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise

    def _log_skip(self, name: str, offset: int, reason: str) -> None:
        if (name, offset) in self._skip_logged:
            return
        self._skip_logged.add((name, offset))
        log.warning("spool line skipped at %s:%s (%s)", name, offset, reason)


def _parse(raw: bytes) -> tuple[dict | None, str]:
    try:
        record = json.loads(raw)
    except ValueError as error:
        return None, type(error).__name__
    if not isinstance(record, dict) or record.get("v") != 1:
        return None, "not a v1 record"
    return record, ""
