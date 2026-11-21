"""Attachments from the panel (spec P5): `upload-begin`, `upload-chunk`, `upload-end` down,
one ack up - `{"ok": true, "path"}` under the end's `ack`, or a refusal
(`not_mapped`, `too_large`, `bad_name`, `quota`, `bad_sequence`, `io`) under the transfer's
own `id` for a begin or a chunk, under the end's `ack` for an end.

Files land only in `<state>/attachments/cs-<id>` of a session in this agent's map with a
typable origin: the folder 0700, each file 0600, every open `O_NOFOLLOW` and relative to a
folder opened `O_NOFOLLOW`, so a symlink planted anywhere on the path refuses the upload.
Chunks append to `.part-<id>`; the end checks the size and renames it to
`<8 random hex>-<sanitized name>`. A transfer idle for IDLE_SECONDS, or open when the
channel reconnects, is deleted. The hourly sweep deletes files older than KEEP_DAYS and the
empty folders of sessions no longer in the map.

The bytes and the names are never logged; only sizes and outcomes are.
"""
import base64
import binascii
import logging
import os
import re
import secrets
import stat
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from wm_agent import paths
from wm_agent.session_map import SessionMap
from wm_agent.terminal import TYPABLE_ORIGINS

log = logging.getLogger("wm.attachments")

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_DIR_BYTES = 100 * 1024 * 1024
IDLE_SECONDS = 60
KEEP_DAYS = 7
MAX_NAME_CHARS = 80
# The panel shim's allowlist (`panel/wm_panel/shim.py` `_TYPE_BY_EXTENSION`).
EXTENSIONS = frozenset(("png", "jpg", "jpeg", "gif", "webp", "pdf", "txt", "md", "log", "json",
                        "csv", "yaml", "yml", "diff", "patch"))
PART_PREFIX = ".part-"
DIR_PREFIX = "cs-"

_ID = re.compile(r"[0-9a-f]{32}")
_SESSION = re.compile(r"[0-9]{1,18}")
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def sanitize(name: str) -> str | None:
    """The file name kept on disk: the last path part, `[A-Za-z0-9._-]` with anything else
    as `_`, no leading `.`, at most MAX_NAME_CHARS with the extension kept; None without an
    allowlisted extension."""
    if not isinstance(name, str):
        return None
    base = _UNSAFE.sub("_", name.replace("\\", "/").rsplit("/", 1)[-1]).lstrip(".")
    stem, dot, extension = base.rpartition(".")
    if not dot or not stem or extension.lower() not in EXTENSIONS:
        return None
    return stem[:MAX_NAME_CHARS - len(extension) - 1] + "." + extension


class _Refused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class _Transfer:
    session_id: int
    name: str
    size: int
    dir_fd: int
    fd: int
    folder: Path
    written: int = 0
    seq: int = 0
    last_at: float = 0.0


class Attachments:
    def __init__(self, channel, session_map: SessionMap, *, root: Path | None = None,
                 now: Callable[[], float] = time.monotonic):
        self._channel = channel
        self._map = session_map
        self._root = root
        self._now = now
        self._lock = threading.Lock()
        self._open: dict[str, _Transfer] = {}

    def _root_dir(self) -> Path:
        """The folder holding every session's `cs-<id>`."""
        return self._root if self._root is not None else paths.attachments_dir(0).parent

    # --- down frames (the channel's thread) ----------------------------------------------

    def on_frame(self, frame: dict) -> None:
        """Registered for `upload-begin`, `upload-chunk` and `upload-end`."""
        with self._lock:
            self._expire()
            kind = frame.get("t")
            if kind == "upload-begin":
                self._begin(frame)
            elif kind == "upload-chunk":
                self._chunk(frame)
            elif kind == "upload-end":
                self._end(frame)

    def _begin(self, frame: dict) -> None:
        transfer_id = frame.get("id")
        if not isinstance(transfer_id, str) or not _ID.fullmatch(transfer_id):
            return
        try:
            if transfer_id in self._open:
                raise _Refused("bad_sequence")
            session_id = self._mapped(frame.get("session"))
            name = sanitize(frame.get("name"))
            if name is None:
                raise _Refused("bad_name")
            size = frame.get("size")
            if type(size) is not int or size < 0:
                raise _Refused("bad_sequence")
            if size > MAX_FILE_BYTES:
                raise _Refused("too_large")
            self._open[transfer_id] = self._create(transfer_id, session_id, name, size)
        except _Refused as refused:
            log.info("upload refused at begin: %s", refused.reason)
            self._refuse(transfer_id, refused.reason)

    def _mapped(self, session) -> int:
        if isinstance(session, str) and _SESSION.fullmatch(session):
            entry = self._map.get(int(session))
            if entry is not None and entry.origin in TYPABLE_ORIGINS:
                return entry.session_id
        raise _Refused("not_mapped")

    def _create(self, transfer_id: str, session_id: int, name: str, size: int) -> _Transfer:
        root = self._root_dir()
        folder = root / f"{DIR_PREFIX}{session_id}"
        dir_fd = fd = None
        try:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            root_fd = os.open(root, _DIR_FLAGS)
            try:
                try:
                    os.mkdir(folder.name, 0o700, dir_fd=root_fd)
                except FileExistsError:
                    pass
                dir_fd = os.open(folder.name, _DIR_FLAGS, dir_fd=root_fd)
            finally:
                os.close(root_fd)
            os.fchmod(dir_fd, 0o700)
            if self._used(dir_fd, session_id) + size > MAX_DIR_BYTES:
                raise _Refused("quota")
            fd = os.open(PART_PREFIX + transfer_id,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                         dir_fd=dir_fd)
            os.fchmod(fd, 0o600)
        except _Refused:
            _close(dir_fd)
            raise
        except OSError as error:
            _close(fd)
            _close(dir_fd)
            log.warning("upload folder refused (%s)", type(error).__name__)
            raise _Refused("io") from None
        return _Transfer(session_id, name, size, dir_fd, fd, folder.absolute(),
                         last_at=self._now())

    def _used(self, dir_fd: int, session_id: int) -> int:
        """The octets kept in the folder plus those promised to its open transfers."""
        used = sum(t.size for t in self._open.values() if t.session_id == session_id)
        for entry in os.scandir(dir_fd):
            if entry.name.startswith(PART_PREFIX):
                continue
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                used += info.st_size
        return used

    def _chunk(self, frame: dict) -> None:
        transfer_id = frame.get("id")
        if not isinstance(transfer_id, str) or not _ID.fullmatch(transfer_id):
            return
        transfer = self._open.get(transfer_id)
        seq = frame.get("seq")
        try:
            if transfer is None or type(seq) is not int or seq != transfer.seq:
                raise _Refused("bad_sequence")
            encoded = frame.get("b64")
            if not isinstance(encoded, str):
                raise _Refused("bad_sequence")
            try:
                data = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                raise _Refused("bad_sequence") from None
            if transfer.written + len(data) > transfer.size:
                raise _Refused("too_large")
            try:
                view = memoryview(data)
                while view:
                    view = view[os.write(transfer.fd, view):]
            except OSError:
                raise _Refused("io") from None
            transfer.written += len(data)
            transfer.seq += 1
            transfer.last_at = self._now()
        except _Refused as refused:
            log.info("upload refused at chunk: %s", refused.reason)
            self._drop(transfer_id)
            self._refuse(transfer_id, refused.reason)

    def _end(self, frame: dict) -> None:
        transfer_id, ack = frame.get("id"), frame.get("ack")
        if not isinstance(ack, str):
            return
        transfer = self._open.get(transfer_id) if isinstance(transfer_id, str) else None
        if transfer is None or transfer.written != transfer.size:
            log.info("upload refused at end: bad_sequence")
            if transfer is not None:
                self._drop(transfer_id)
            self._refuse(ack, "bad_sequence")
            return
        del self._open[transfer_id]
        try:
            _close(transfer.fd)
            final = self._free_name(transfer.dir_fd, transfer.name)
            os.rename(PART_PREFIX + transfer_id, final, src_dir_fd=transfer.dir_fd,
                      dst_dir_fd=transfer.dir_fd)
        except OSError as error:
            log.warning("upload refused at end: io (%s)", type(error).__name__)
            _unlink(transfer.dir_fd, PART_PREFIX + transfer_id)
            self._refuse(ack, "io")
            return
        finally:
            _close(transfer.dir_fd)
        log.info("upload for session %d stored: %d octets", transfer.session_id,
                 transfer.size)
        self._channel.send_control({"t": "ack", "ack": ack, "ok": True,
                                    "path": str(transfer.folder / final)})

    @staticmethod
    def _free_name(dir_fd: int, name: str) -> str:
        while True:
            final = f"{secrets.token_hex(4)}-{name}"
            try:
                os.stat(final, dir_fd=dir_fd, follow_symlinks=False)
            except FileNotFoundError:
                return final

    def _refuse(self, ack: str, reason: str) -> None:
        self._channel.send_control({"t": "ack", "ack": ack, "ok": False, "reason": reason})

    def _drop(self, transfer_id: str) -> None:
        """Forget an open transfer and delete its part file."""
        transfer = self._open.pop(transfer_id, None)
        if transfer is None:
            return
        _close(transfer.fd)
        _unlink(transfer.dir_fd, PART_PREFIX + transfer_id)
        _close(transfer.dir_fd)

    def _expire(self) -> None:
        now = self._now()
        for transfer_id in [i for i, t in self._open.items()
                            if now - t.last_at >= IDLE_SECONDS]:
            log.info("upload expired after %d s idle", IDLE_SECONDS)
            self._drop(transfer_id)

    # --- the channel's reconnect and the hourly sweep ------------------------------------

    def on_connect(self) -> None:
        """A new channel connection: every open transfer was cut, so each is deleted, and
        so is every part file older than IDLE_SECONDS (one a previous run left)."""
        with self._lock:
            for transfer_id in list(self._open):
                self._drop(transfer_id)
            self._scan(time.time(), keep_days=False)

    def sweep(self, now_wall: float) -> int:
        """Delete files older than KEEP_DAYS, stale part files and the empty folders of
        sessions no longer in the map; how many files were deleted."""
        with self._lock:
            self._expire()
            return self._scan(now_wall, keep_days=True)

    def _scan(self, now_wall: float, *, keep_days: bool) -> int:
        root = self._root_dir()
        try:
            folders = [e for e in os.scandir(root)
                       if e.name.startswith(DIR_PREFIX) and e.is_dir(follow_symlinks=False)]
        except OSError:
            return 0
        open_parts = {(t.session_id, PART_PREFIX + i) for i, t in self._open.items()}
        removed = 0
        for folder in folders:
            session = folder.name[len(DIR_PREFIX):]
            session_id = int(session) if _SESSION.fullmatch(session) else None
            try:
                files = list(os.scandir(folder.path))
            except OSError:
                continue
            left = len(files)
            for entry in files:
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                age = now_wall - info.st_mtime
                if entry.name.startswith(PART_PREFIX):
                    stale = (session_id, entry.name) not in open_parts and age > IDLE_SECONDS
                else:
                    stale = keep_days and age > KEEP_DAYS * 86400
                if stale:
                    try:
                        os.unlink(entry.path)
                    except OSError:
                        continue
                    removed += 1
                    left -= 1
            if (keep_days and left == 0 and session_id is not None
                    and not self._map.contains(session_id)):
                try:
                    os.rmdir(folder.path)
                except OSError:
                    pass
        if removed:
            log.info("attachments: %d file(s) deleted", removed)
        return removed


def _close(fd: int | None) -> None:
    if fd is None:
        return
    try:
        os.close(fd)
    except OSError:
        pass


def _unlink(dir_fd: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=dir_fd)
    except OSError:
        pass
