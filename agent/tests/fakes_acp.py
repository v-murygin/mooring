"""A scripted ACP agent (`<program> acp`) for tests: an executable the test writes, which replays a
fixture (`wm_agent.devrecord`'s format) on its stdio and checks what the client sends against it.

ACP is JSON-RPC 2.0 over stdio, one object per line. The replay is `fakes_codex`'s: an `out`
record (an answer to `initialize` or to a `session/*` request, a `session/update`, or the agent's
own `session/request_permission`) is written to stdout; an `in` record is read from stdin and
compared with the recorded line as JSON, with the header's `ignore_keys` (`clientInfo`) left out
at any depth. Two ACP rules come on top. The recorded `cwd` is the fixture's, not the client's:
`FakeAcp(..., cwd=...)` replaces it in every `in` line before the comparison, so a client that
leaves `cwd` out or sends another folder is a mismatch. A prompt's `text` is the client's own: its
value is ignored, its key is required.
The agent's request id is its own, so the client's answer to a `session/request_permission` must
carry it; a client request's id is the client's, so the fake gives each recorded answer the id the
client used. The order of the `in` lines is the recording's: a cancel is `session/cancel` first,
then the client's `cancelled` answer to each open permission request, and only then the agent's
`session/prompt` answer. On a mismatch it writes both lines to `mismatches.jsonl` and exits 97;
every line the client sent is in `received.jsonl`.

The fixtures are one folder per agent and version, `tests/fixtures/acp/<agent>/<version>/`."""
import json
import subprocess
import sys
import threading
from pathlib import Path

from tests.fakes_codex import MISMATCH_EXIT, Player, _strip

AGENT_DIR = Path(__file__).resolve().parent.parent
FIXTURES = AGENT_DIR / "tests" / "fixtures" / "acp"
RECORD_SCRIPTS = FIXTURES / "record"
MISMATCH = MISMATCH_EXIT
# Keys whose value the client chooses, the prompt text: the key must be there, its value is not compared.
IGNORED_VALUES = frozenset({"text"})


def _mask(value):
    if isinstance(value, dict):
        return {k: None if k in IGNORED_VALUES else _mask(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask(v) for v in value]
    return value


class AcpPlayer(Player):
    def _same(self, want, got) -> bool:
        return _mask(_strip(want, self.ignore)) == _mask(_strip(got, self.ignore))


def _recorded_cwd(records: list[dict]) -> str | None:
    for record in records:
        if record.get("dir") == "in" and "line" in record:
            params = json.loads(record["line"]).get("params")
            if isinstance(params, dict) and isinstance(params.get("cwd"), str):
                return params["cwd"]
    return None


def _with_cwd(value, recorded: str, cwd: str):
    if isinstance(value, dict):
        return {k: cwd if k == "cwd" and v == recorded else _with_cwd(v, recorded, cwd)
                for k, v in value.items()}
    if isinstance(value, list):
        return [_with_cwd(v, recorded, cwd) for v in value]
    return value


def substitute_cwd(records: list[dict], cwd: str) -> list[dict]:
    """`records` with the fixture's `cwd` replaced by `cwd` in every line the client must send."""
    recorded = _recorded_cwd(records)
    if recorded is None:
        return records
    return [{**r, "line": _compact(_with_cwd(json.loads(r["line"]), recorded, cwd))}
            if r.get("dir") == "in" and "line" in r else r for r in records]


def play(directory: str, cwd: str | None = None) -> int:
    from wm_agent import devrecord
    directory_path = Path(directory)
    header, records = devrecord.load(directory_path / "script.jsonl")
    with (directory_path / "argv.json").open("w", encoding="utf-8") as f:
        json.dump(sys.argv[1:], f)
    if cwd is not None:
        records = substitute_cwd(records, cwd)
    ignore = frozenset((header or {}).get("ignore_keys", []))
    return AcpPlayer(directory_path, records, ignore).play()


class FakeAcp:
    """`script` is a fixture path or its records, a header first if any. `cwd` is the folder the
    client works in, which the fake expects where the fixture has its recorded one. `argv` runs
    it as `<program> acp`."""

    def __init__(self, directory: Path, script: Path | list[dict], program: str = "agent", *,
                 cwd: str | None = None):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        text = script.read_text(encoding="utf-8") if isinstance(script, Path) else \
            "".join(json.dumps(record) + "\n" for record in script)
        (directory / "script.jsonl").write_text(text, encoding="utf-8")
        executable = directory / program
        executable.write_text(
            f"#!{sys.executable} -I\n"
            "import sys\n"
            f"sys.path.insert(0, {str(AGENT_DIR)!r})\n"
            "from tests.fakes_acp import play\n"
            f"sys.exit(play({str(directory)!r}, {cwd!r}))\n", encoding="utf-8")
        executable.chmod(0o755)
        self.executable = executable

    @property
    def argv(self) -> list[str]:
        return [str(self.executable), "acp"]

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


def shows_command_gate(path: Path) -> bool:
    """Whether a fixture is evidence that its agent asks before a shell command: a recording (its
    header has `recorded_at`) in which the agent raises a `session/request_permission` for a tool
    call of kind `execute`. A profile may claim `gates_commands: true` only from a turn-shell
    fixture for which this is true; a hand-written fixture is never evidence."""
    from wm_agent import devrecord
    header, records = devrecord.load(path)
    if "recorded_at" not in (header or {}):
        return False
    for record in records:
        if record.get("dir") == "out" and "line" in record:
            body = json.loads(record["line"])
            if body.get("method") == "session/request_permission" and \
                    body.get("params", {}).get("toolCall", {}).get("kind") == "execute":
                return True
    return False


def _compact(body: dict) -> str:
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)


def out(body: dict) -> dict:
    """A line the agent writes."""
    return {"dir": "out", "line": _compact(body)}


def expect(body: dict) -> dict:
    """A line the client must send."""
    return {"dir": "in", "line": _compact(body)}


def request(id_, method: str, params: dict | None = None) -> dict:
    body = {"jsonrpc": "2.0", "id": id_, "method": method}
    return {**body, "params": params} if params is not None else body


def notification(method: str, params: dict | None = None) -> dict:
    body = {"jsonrpc": "2.0", "method": method}
    return {**body, "params": params} if params is not None else body


def result(id_, value: dict) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": value}


def failure(id_, code: int, message: str, data=None) -> dict:
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": id_, "error": error}


def update(session_id: str, **fields) -> dict:
    """A `session/update` notification: `update(sid, sessionUpdate="agent_message_chunk", ...)`."""
    return notification("session/update", {"sessionId": session_id, "update": fields})


def replay_as_client(fake: FakeAcp, records: list[dict], *, timeout: float = 20.0) -> int:
    """Plays the client's side of `records` against `fake`: each `in` record is written to its
    stdin, each `out` record must be the next line on its stdout. Returns the fake's exit code.
    A fake that exits on a mismatch before a write fails the test with its mismatch, not with the
    broken pipe."""
    proc = subprocess.Popen(fake.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    try:
        try:
            for record in records:
                if "exit" in record:
                    break
                if record.get("eof"):
                    proc.stdin.close()
                elif record["dir"] == "in":
                    proc.stdin.write(record["line"] + "\n")
                    proc.stdin.flush()
                else:
                    line = proc.stdout.readline()
                    assert json.loads(line or "null") == json.loads(record["line"]), \
                        f"expected {record['line']}, the fake wrote {line!r}"
        except BrokenPipeError:
            proc.wait()
            assert fake.mismatches() == [], f"the fake rejected the client's line: {fake.mismatches()}"
            raise
        return proc.wait()
    finally:
        timer.cancel()
        proc.kill()
        proc.stdout.close()
