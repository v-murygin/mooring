"""A scripted `codex app-server` for tests: an executable the test writes, which replays a fixture
(`wm_agent.devrecord`'s format) on its stdio and checks what the client sends against it.
Adapted from herder-sh/herder@497cad0250eba8575721f75997c717a8a0294b6d
crates/herder-adapters/src/fixture.rs (Apache-2.0).

An `out` record is written to stdout. An `in` record is read from stdin and compared with the
recorded line as JSON, with the header's `ignore_keys` left out at any depth. A request's id is
the client's own: the fake remembers the id the client used for each recorded request and gives
the recorded answer that id. `{"dir": "in", "eof": true}` waits for the client to close stdin, and
`{"exit": n}` exits with `n` (`null`: SIGKILL to itself). Past the last record the fake waits for
EOF and exits 0. On a mismatch it writes both lines to `mismatches.jsonl` and exits 97; every line
the client sent is in `received.jsonl`."""
import json
import os
import signal
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_VERSION = "0.151.0"
FIXTURES = AGENT_DIR / "tests" / "fixtures" / "codex" / SCHEMA_VERSION
MISMATCH_EXIT = 97


def _strip(value, ignore: frozenset):
    if isinstance(value, dict):
        return {k: _strip(v, ignore) for k, v in value.items() if k not in ignore}
    if isinstance(value, list):
        return [_strip(v, ignore) for v in value]
    return value


def _json(line: str):
    try:
        return json.loads(line)
    except ValueError:
        return line


class Player:
    def __init__(self, directory: Path, records: list[dict], ignore: frozenset):
        self.directory = directory
        self.records = records
        self.ignore = ignore
        self.ids: dict = {}

    def _note(self, name: str, body: dict) -> None:
        with (self.directory / name).open("a", encoding="utf-8") as f:
            f.write(json.dumps(body) + "\n")

    def _read(self) -> str | None:
        line = sys.stdin.readline()
        if not line:
            return None
        line = line.rstrip("\n")
        self._note("received.jsonl", {"line": line})
        return line

    def _mismatch(self, expected, got) -> int:
        self._note("mismatches.jsonl", {"expected": expected, "got": got})
        return MISMATCH_EXIT

    def _expect(self, recorded: str) -> int | None:
        line = self._read()
        if line is None:
            return self._mismatch(recorded, None)
        want, got = _json(recorded), _json(line)
        if isinstance(want, dict) and isinstance(got, dict) and "method" in want and "id" in want:
            if "id" not in got:
                return self._mismatch(recorded, line)
            self.ids[json.dumps(want["id"])] = got["id"]
            want, got = dict(want), dict(got)
            del want["id"], got["id"]
        if not self._same(want, got):
            return self._mismatch(recorded, line)
        return None

    def _same(self, want, got) -> bool:
        return _strip(want, self.ignore) == _strip(got, self.ignore)

    def _send(self, recorded: str) -> None:
        body = _json(recorded)
        if isinstance(body, dict) and "method" not in body and "id" in body:
            body["id"] = self.ids.get(json.dumps(body["id"]), body["id"])
            recorded = json.dumps(body, separators=(",", ":"), ensure_ascii=False)
        sys.stdout.write(recorded + "\n")
        sys.stdout.flush()

    def play(self) -> int:
        for record in self.records:
            if "exit" in record:
                if record["exit"] is None:
                    os.kill(os.getpid(), signal.SIGKILL)
                return record["exit"]
            if record.get("eof"):
                line = self._read()
                if line is not None:
                    return self._mismatch("EOF", line)
            elif record["dir"] == "out":
                self._send(record["line"])
            else:
                failed = self._expect(record["line"])
                if failed is not None:
                    return failed
        while self._read() is not None:
            pass
        return 0


def play(directory: str) -> int:
    from wm_agent import devrecord
    directory_path = Path(directory)
    header, records = devrecord.load(directory_path / "script.jsonl")
    with (directory_path / "argv.json").open("w", encoding="utf-8") as f:
        json.dump(sys.argv[1:], f)
    ignore = frozenset((header or {}).get("ignore_keys", []))
    return Player(directory_path, records, ignore).play()


class FakeCodex:
    """`script` is a fixture path or its records, a header first if any. `argv` runs it."""

    def __init__(self, directory: Path, script: Path | list[dict]):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        text = script.read_text(encoding="utf-8") if isinstance(script, Path) else \
            "".join(json.dumps(record) + "\n" for record in script)
        (directory / "script.jsonl").write_text(text, encoding="utf-8")
        executable = directory / "codex"
        executable.write_text(
            f"#!{sys.executable} -I\n"
            "import sys\n"
            f"sys.path.insert(0, {str(AGENT_DIR)!r})\n"
            "from tests.fakes_codex import play\n"
            f"sys.exit(play({str(directory)!r}))\n", encoding="utf-8")
        executable.chmod(0o755)
        self.executable = executable

    @property
    def argv(self) -> list[str]:
        return [str(self.executable), "app-server"]

    def _lines(self, name: str) -> list[dict]:
        path = self.directory / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def received(self) -> list[str]:
        return [entry["line"] for entry in self._lines("received.jsonl")]

    def mismatches(self) -> list[dict]:
        return self._lines("mismatches.jsonl")

    def started_with(self) -> list[str] | None:
        path = self.directory / "argv.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def out(body: dict) -> dict:
    return {"dir": "out", "line": json.dumps(body, separators=(",", ":"))}


def expect(body: dict) -> dict:
    return {"dir": "in", "line": json.dumps(body, separators=(",", ":"))}
