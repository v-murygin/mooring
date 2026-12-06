"""Read queries over the channel: `{"t": "query", "id", "op", "session", "cwd", "args"}` down,
`{"t": "answer", "id", "ok": true, "data"}` or `{"t": "answer", "id", "ok": false, "reason"}`
up, through `Channel.send_reliable`.

The ops read a session's folder (files, git changes, one file's diff), only inside a cwd
`argv.resolve_cwd` accepts, and `commands` the live session's slash commands, as Claude reported
them to the runtime (a session the runtime does not run answers `not_mapped`). Each runs on its own thread under its own timeout; only
the op, the duration and the outcome are logged.
"""
import collections
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from wm_agent import argv, gitinfo
from wm_agent.config import AgentConfig

log = logging.getLogger("wm.queries")

DEFAULT_TIMEOUTS: dict[str, float] = {"commands": 5.0, "files": 5.0, "changes": 10.0,
                                      "diff": 10.0}
ANSWER_MAX_BYTES = 900 * 1024
SEND_TIMEOUT_SECONDS = 10.0
QUERY_MAX_CHARS = 200
FILES_RESULTS = 50
FILES_CACHE_SECONDS = 10.0
FILES_CACHE_ENTRIES = 16
IN_FLIGHT_MAX = 8
_ID = re.compile(r"[0-9a-f]{32}")
_SESSION = re.compile(r"[0-9]{1,18}")
_OUTSIDE = "cwd is outside the roots"


class _Bad(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _subsequence(needle: str, hay: str) -> bool:
    found = iter(hay)
    return all(char in found for char in needle)


def rank(candidates: list[tuple[str, bool]], query: str,
         limit: int = FILES_RESULTS) -> tuple[list[tuple[str, bool]], bool]:
    """The best `limit` candidates for `query`, case-insensitive: basename prefix, then path
    prefix, then subsequence; ties by the shorter path, then the path. An empty query
    lists the top level. Also says whether more matched."""
    needle = query.lower()
    scored = []
    for path, folder in candidates:
        lower = path.lower()
        if not needle:
            if "/" in path:
                continue
            tier = 0
        elif lower.rsplit("/", 1)[-1].startswith(needle):
            tier = 0
        elif lower.startswith(needle):
            tier = 1
        elif _subsequence(needle, lower):
            tier = 2
        else:
            continue
        scored.append((tier, len(path), path, folder))
    scored.sort()
    return [(path, folder) for _, _, path, folder in scored[:limit]], len(scored) > limit


def _size(data: dict) -> int:
    return len(json.dumps(data))


def fit(data: dict, limit: int = ANSWER_MAX_BYTES) -> dict:
    """`data` when its JSON fits `limit` bytes; else a copy whose list (`items`, `files`) or
    `text` is cut to fit, marked `truncated: true`."""
    if _size(data) <= limit:
        return data
    data = dict(data, truncated=True)
    for key in ("items", "files", "text"):
        value = data.get(key)
        if not isinstance(value, (list, str)):
            continue
        low, high = 0, len(value)
        while low < high:
            middle = (low + high + 1) // 2
            if _size(dict(data, **{key: value[:middle]})) <= limit:
                low = middle
            else:
                high = middle - 1
        data[key] = value[:low]
        if _size(data) <= limit:
            return data
    return {"truncated": True}


class Queries:
    """Registered for the `query` frame. `on_frame` never blocks: a well-formed frame
    starts its own thread, which runs the op on a worker under the op's timeout and sends
    the answer."""

    def __init__(self, channel, config: AgentConfig, *,
                 commands: Callable[[int], tuple[dict, ...] | None] = lambda _session: None,
                 timeouts: dict[str, float] | None = None):
        """`commands` is `Runtime.commands`."""
        self._channel = channel
        self._config = config
        self._session_commands = commands
        self._timeouts = dict(DEFAULT_TIMEOUTS, **(timeouts or {}))
        self._ops: dict[str, Callable[[Path, dict, int], dict]] = {
            "commands": self._commands, "files": self._files, "changes": self._changes,
            "diff": self._diff}
        self._lock = threading.Lock()
        self._in_flight = 0
        self._files_cache: collections.OrderedDict[Path, tuple[float, list, bool]] = (
            collections.OrderedDict())

    # --- the channel thread -------------------------------------------------------------

    def on_frame(self, frame: dict) -> None:
        query_id = frame.get("id")
        if not isinstance(query_id, str) or not _ID.fullmatch(query_id):
            return
        op = frame.get("op")
        if not isinstance(op, str) or op not in self._ops:
            self._refuse(query_id, "unknown", "unknown_op")
            return
        session, args = frame.get("session"), frame.get("args", {})
        if (not isinstance(session, str) or not _SESSION.fullmatch(session)
                or not isinstance(frame.get("cwd"), str) or not isinstance(args, dict)):
            self._refuse(query_id, op, "bad_request")
            return
        with self._lock:
            busy = self._in_flight >= IN_FLIGHT_MAX
            if not busy:
                self._in_flight += 1
        if busy:
            self._refuse(query_id, op, "busy")
            return
        threading.Thread(target=self._serve,
                         args=(query_id, op, frame["cwd"], args, int(session)),
                         name=f"wm-query-{op}", daemon=True).start()

    def _refuse(self, query_id: str, op: str, reason: str) -> None:
        """Answered from a thread of its own: `send_reliable` may wait for room, and the
        channel thread must not."""
        threading.Thread(target=self._answer, args=(query_id, op), kwargs={"reason": reason},
                         name="wm-query-refuse", daemon=True).start()

    # --- the query threads --------------------------------------------------------------

    def _serve(self, query_id: str, op: str, raw_cwd: str, args: dict, session: int) -> None:
        started = time.monotonic()
        box: dict = {}
        done = threading.Event()

        def work() -> None:
            try:
                box["data"] = self._run(op, raw_cwd, args, session)
            except _Bad as bad:
                box["reason"] = bad.reason
            except gitinfo.GitRefused as refused:
                box["reason"] = refused.reason
            except Exception as error:  # noqa: BLE001 - one query's failure is its answer
                log.warning("query %s raised %s", op, type(error).__name__)
                box["reason"] = "failed"
            finally:
                with self._lock:
                    self._in_flight -= 1
                done.set()

        threading.Thread(target=work, name=f"wm-query-{op}-work", daemon=True).start()
        if not done.wait(self._timeouts[op]):
            box = {"reason": "timeout"}
        if "data" in box:
            self._answer(query_id, op, data=fit(box["data"]), started=started)
        else:
            self._answer(query_id, op, reason=box["reason"], started=started)

    def _run(self, op: str, raw_cwd: str, args: dict, session: int) -> dict:
        try:
            cwd = argv.resolve_cwd(raw_cwd, self._config.roots)
        except argv.Refused as refused:
            raise _Bad("outside_roots" if refused.reason == _OUTSIDE else "no_folder") from None
        return self._ops[op](cwd, args, session)

    def _answer(self, query_id: str, op: str, *, data: dict | None = None,
                reason: str | None = None, started: float | None = None) -> None:
        if reason is None:
            frame = {"t": "answer", "id": query_id, "ok": True, "data": data}
        else:
            frame = {"t": "answer", "id": query_id, "ok": False, "reason": reason}
        sent = self._channel.send_reliable(json.dumps(frame), SEND_TIMEOUT_SECONDS)
        took = 0 if started is None else round((time.monotonic() - started) * 1000)
        log.info("query %s %s in %d ms%s", op, "ok" if reason is None else reason, took,
                 "" if sent else " (not sent)")

    # --- the ops ------------------------------------------------------------------------

    def _commands(self, _cwd: Path, _args: dict, session: int) -> dict:
        items = self._session_commands(session)
        if items is None:
            raise _Bad("not_mapped")
        return {"items": list(items)}

    def _candidates(self, cwd: Path) -> tuple[list[tuple[str, bool]], bool]:
        now = time.monotonic()
        with self._lock:
            cached = self._files_cache.get(cwd)
            if cached is not None and now - cached[0] < FILES_CACHE_SECONDS:
                return cached[1], cached[2]
        listed = gitinfo.list_files(cwd)
        capped = len(listed) >= gitinfo.FILES_MAX
        with self._lock:
            self._files_cache[cwd] = (now, listed, capped)
            self._files_cache.move_to_end(cwd)
            while len(self._files_cache) > FILES_CACHE_ENTRIES:
                self._files_cache.popitem(last=False)
        return listed, capped

    def _files(self, cwd: Path, args: dict, _session: int) -> dict:
        query = args.get("q", "")
        if not isinstance(query, str) or len(query) > QUERY_MAX_CHARS or "\0" in query:
            raise _Bad("bad_request")
        candidates, capped = self._candidates(cwd)
        best, more = rank(candidates, query)
        return {"items": [{"path": path, "dir": folder} for path, folder in best],
                "truncated": more or capped}

    def _changes(self, cwd: Path, _args: dict, _session: int) -> dict:
        return gitinfo.changes(cwd)

    def _diff(self, cwd: Path, args: dict, _session: int) -> dict:
        path = args.get("path")
        if not isinstance(path, str):
            raise _Bad("bad_request")
        return gitinfo.diff(cwd, path)
