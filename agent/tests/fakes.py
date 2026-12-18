"""Fake executables for the commands the agent shells out to.

Each fake appends one JSON line to the file named by `WM_FAKE_LOG`, prints the
file named by `WM_FAKE_<NAME>_STDOUT` when set, sleeps `WM_FAKE_<NAME>_SLEEP` seconds when
set, and exits with `WM_FAKE_<NAME>_EXIT` (default 0). `<NAME>` is the name upper-cased, with
`-` as `_`."""
import json
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar

_TEMPLATE = '''#!{python}
import json, os, sys, time
name = {name!r}
with open(os.environ["WM_FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"name": name, "argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
key = "WM_FAKE_" + name.upper().replace("-", "_")
out = os.environ.get(key + "_STDOUT")
if out:
    sys.stdout.buffer.write(open(out, "rb").read())
    sys.stdout.flush()
if os.environ.get(key + "_SLEEP"):
    time.sleep(float(os.environ[key + "_SLEEP"]))
sys.exit(int(os.environ.get(key + "_EXIT", "0")))
'''


def install(bin_dir: Path, log: Path,
            names: Sequence[str] = ("tmux", "cswap", "claude", "codex", "launchctl",
                                     "xcode-select", "brew", "uv", "gh", "pmset")) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch()
    for name in names:
        path = bin_dir / name
        path.write_text(_TEMPLATE.format(python=sys.executable, name=name))
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def calls(log: Path, name: str | None = None) -> list[list[str]]:
    """The argv lists recorded in `log`, optionally for one fake only."""
    if not log.exists():
        return []
    records = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    return [r["argv"] for r in records if name is None or r["name"] == name]


_CAFFEINATE = '''#!{python}
import json, os, sys, time
log = os.environ.get("WM_FAKE_LOG")
if log:
    with open(log, "a") as handle:
        handle.write(json.dumps({{"name": "caffeinate", "argv": sys.argv[1:],
                                  "cwd": os.getcwd()}}) + "\\n")
pid = int(sys.argv[sys.argv.index("-w") + 1])
while True:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        sys.exit(0)
    except PermissionError:
        pass
    time.sleep(0.1)
'''


def install_caffeinate(bin_dir: Path, log: Path) -> Path:
    """A `caffeinate` that logs its argv like the other fakes, holds no assertion, and lives
    until it is signalled or the `-w` pid exits."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch()
    path = bin_dir / "caffeinate"
    path.write_text(_CAFFEINATE.format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class FakeJoinCore:
    """Core's connect-request routes as `mooring join` calls them. `create` answers the create;
    `polls` answer the polls in order, the last one repeating; `cancel` answers a cancel. An
    answer is `(status, body)`, an exception to raise, or a callable that returns either.
    `sent` records every call."""

    CREATED: ClassVar[dict] = {"id": "6f2c4e1a-8b3d-4f5e-9a7c-1d2e3f4a5b6c",
                               "fingerprint": "BRW6-K5HH",
                               "expires_at": "2026-11-22T10:52:00+00:00", "poll_seconds": 3}

    def __init__(self, create=None, polls=((200, {"state": "pending"}),),
                 cancel=(200, {"ok": True})):
        self.create = (201, dict(self.CREATED)) if create is None else create
        self.polls = list(polls)
        self.cancel = cancel
        self.sent: list[dict] = []
        self.servers: list[str] = []

    def client(self, server: str) -> "FakeJoinCore":
        self.servers.append(server)
        return self

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        self.sent.append({"method": method, "path": path, "body": body, "retry": retry,
                          "timeout": timeout})
        if path == "/api/machines/join":
            answer = self.create
        elif path == "/api/machines/join/poll":
            answer = self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]
        elif path == "/api/machines/join/cancel":
            answer = self.cancel
        else:
            raise AssertionError(f"unexpected call {method} {path}")
        if callable(answer):
            answer = answer()
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def calls(self, path: str) -> list[dict]:
        return [call for call in self.sent if call["path"] == path]


class FakeClock:
    """`sleep` records each wait and moves `monotonic` on by it."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


class LatestFetcher:
    """A stand-in for `tools._http_get`: answers by URL, records every call. A value is the
    body (bytes or text), an exception to raise, or a callable taking the URL."""

    def __init__(self, answers: dict | None = None):
        self.answers = dict(answers or {})
        self.calls: list[dict] = []

    def __call__(self, url: str, *, user_agent: str, timeout: float, limit: int) -> bytes:
        self.calls.append({"url": url, "user_agent": user_agent, "timeout": timeout,
                           "limit": limit})
        answer = self.answers[url]
        if callable(answer):
            answer = answer(url)
        if isinstance(answer, BaseException):
            raise answer
        return answer.encode() if isinstance(answer, str) else answer
