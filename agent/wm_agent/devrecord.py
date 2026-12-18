"""`mooring dev record` and `mooring dev redact`: record an agent CLI's stdio into a fixture for the
tests, and redact it.

The recorder runs the agent's command as a child and sits between it and the terminal (or a
script of JSON lines): each line sent goes to the child, each line the child prints is shown, and
both are written to the fixture with their direction and time as they happen. It sees only the
child's stdio, and redacts what it writes to the fixture, never what it passes through.

A fixture is a JSON Lines file, one record per line, in the order things happened:

- `{"header": {"agent": "codex", "cli_version": "0.151.0", "recorded_at": "...", "argv": [...],
  "ignore_keys": [...]}}`: first line only, optional.
- `{"t": 0.012, "dir": "in", "line": "..."}`: a line written to the child's stdin; `t` is seconds
  since the child started, optional.
- `{"t": 0.034, "dir": "out", "line": "..."}`: a line the child wrote to its stdout.
- `{"t": 1.5, "dir": "in", "eof": true}`: the child's stdin was closed.
- `{"t": 1.6, "exit": 0}`: the child exited, `null` when a signal ended it. Always last.

Blank lines and lines starting with `#` are skipped. In a replay an `in` record is what the client
is expected to send; `ignore_keys` names object keys left out of that comparison at any depth.

The record format, the recorder's shape and the redactor's patterns are adapted from herder's
`crates/herder-adapters/src/record.rs` and `fixture.rs` (Apache-2.0, agent/THIRD_PARTY.md)."""
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

REDACTED = "[REDACTED]"
REDACTED_HOME = "/home/user"
REDACTED_LOGIN = "user"
REDACTED_HOST = "host"

# Secrets in the common vendor formats, after herder's `DEFAULT_PATTERNS`, and HTTP credentials.
TOKEN_PATTERNS = (
    r"(?i)\bauthorization\s*:\s*(?:basic|bearer|token|digest)\s+[A-Za-z0-9._~+/=-]+",
    r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+",
    r"(?i)\bbasic\s+[A-Za-z0-9+/=._-]{8,}",
    r"\bsk-[A-Za-z0-9_-]{16,}",
    r"\bgh[pousr]_[A-Za-z0-9]{20,}",
    r"\bgithub_pat_[A-Za-z0-9_]{20,}",
    r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bAIza[0-9A-Za-z_-]{35}",
    r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HOME_PATH = re.compile(r"/(?:Users|home)/[^/\s\"'\\]+")
UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
                  re.IGNORECASE)
UUID_PLACEHOLDER = "00000000-0000-4000-8000-{:012d}"

# An object key that holds one of these, in any case, has its whole value replaced (a string, a
# number, an object or a list; a flag or `null` holds no secret), unless it is in `SAFE_KEYS`.
SECRET_KEY = re.compile(r"token|secret|key|passw|auth|cookie|session|credential", re.IGNORECASE)
# Keys of Codex's and ACP's protocols that match `SECRET_KEY` and hold counts, flags, names of
# things or whole capability objects, never a secret; and the fixture header's own `ignore_keys`.
SAFE_KEYS = frozenset({
    "authMethods", "cachedReadTokens", "cachedWriteTokens", "sessionCapabilities",
    "sessionUpdate", "thoughtTokens",
    "SessionEnd", "SessionStart", "appsNeedingAuth", "authMode", "authPolicy", "authStatus",
    "cacheWriteInputTokens", "cachedInputTokens", "inputTokens", "isSecret", "keywords",
    "lifetimeTokens", "maxSessionAgeDays", "maxSessions", "model_auto_compact_token_limit",
    "model_auto_compact_token_limit_scope", "netNewInputTokens", "outputTokens",
    "peakDailyTokens", "reasoningOutputTokens", "requiresOpenaiAuth", "sessionCount",
    "sessionStartSource", "sessions", "sortKey", "tokenBudget", "tokenUsage", "tokens",
    "tokensUsed", "totalTokens", "usesCodexManagedCredentials", "ignore_keys",
})
ACCOUNT_KEYS = frozenset({
    "accountId", "account_id", "chatgptAccountId", "chatgpt_account_id", "userId", "user_id",
    "workspaceId", "workspace_id", "organizationId", "organization_id", "orgId", "org_id",
})
THREAD_KEYS = frozenset({
    "threadId", "thread_id", "sessionId", "session_id", "conversationId", "conversation_id",
    "forkedFromId", "parentThreadId", "realtimeSessionId",
})
PLACEHOLDERS = {
    "email": re.compile(r"user-(\d+)@redacted"),
    "uuid": re.compile(r"00000000-0000-4000-8000-(\d{12})"),
    "account": re.compile(r"account-(\d+)"),
    "thread": re.compile(r"thread-(\d+)"),
}
FORMATS = {"email": "user-{}@redacted", "uuid": UUID_PLACEHOLDER, "account": "account-{}",
           "thread": "thread-{}"}


def _word(word: str) -> re.Pattern:
    return re.compile(rf"\b{re.escape(word)}\b", re.IGNORECASE)


def git_identity(repo: str | Path) -> list[str]:
    """The git author name and email configured for `repo`, those that are set."""
    found = []
    for key in ("user.name", "user.email"):
        try:
            done = subprocess.run(["git", "-C", str(repo), "config", "--get", key],
                                  capture_output=True, text=True, timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode == 0 and done.stdout.strip():
            found.append(done.stdout.strip())
    return found


def marker(word: str) -> str:
    """How a fixture's header names a word that must not appear in it, without holding it."""
    return hashlib.sha256(word.lower().encode()).hexdigest()


class Redactor:
    """Replaces emails, home paths, the login name, the Mac's host name, other `names` (such as
    the git author), tokens and keys, account ids and thread or session ids in recorded lines. One value always
    gets the same placeholder in one redactor, so a fixture's ids still pair up; a placeholder is
    never replaced again, and `reserve` keeps new ones apart from those a text already holds."""

    def __init__(self, *, home: str | None = None, login: str | None = None,
                 host: str | None = None, names: list[str] | tuple[str, ...] = (),
                 extra: list[str] | tuple[str, ...] = ()):
        home = home if home is not None else os.environ.get("HOME", "")
        self.home = home.rstrip("/") if home.rstrip("/") else None
        login = login if login is not None else os.path.basename(self.home or "")
        words: list[str] = []
        self.literals: list[re.Pattern] = []
        for name in (login, *names):
            if "@" in name:
                self.literals.append(re.compile(re.escape(name), re.IGNORECASE))
                continue
            if " " in name.strip():
                self.literals.append(_word(name.strip()))
            words += [w for w in re.split(r"\s+", name) if len(w) >= 3]
        self.words = sorted(set(words), key=lambda w: (-len(w), w.lower()))
        self.literals += [_word(w) for w in self.words]
        host = host if host is not None else socket.gethostname()
        host = host.strip().removesuffix(".local")
        self.host_names = [host] if len(host) >= 3 else []
        self.hosts = [_word(f"{host}.local"), _word(host)] if self.host_names else []
        try:
            self.patterns = [re.compile(p) for p in (*TOKEN_PATTERNS, *extra)]
        except re.error as err:
            raise ValueError(f"bad pattern: {err}") from None
        self.mapped: dict[tuple[str, str], str] = {}
        self.counts = dict.fromkeys(FORMATS, 0)

    def markers(self) -> list[str]:
        hosts = [f"{h}.local" for h in self.host_names]
        return sorted({marker(w) for w in (*self.words, *self.host_names, *hosts)})

    def reserve(self, text: str) -> None:
        """New placeholders are numbered past the highest one `text` holds."""
        for kind, pattern in PLACEHOLDERS.items():
            for match in pattern.finditer(text):
                self.counts[kind] = max(self.counts[kind], int(match.group(1)))

    def _placeholder(self, kind: str, value: str) -> str:
        if any(p.fullmatch(value) for p in PLACEHOLDERS.values()):
            return value
        key = (kind, value)
        if key not in self.mapped:
            self.counts[kind] += 1
            self.mapped[key] = FORMATS[kind].format(self.counts[kind])
        return self.mapped[key]

    def text(self, value: str) -> str:
        for pattern in self.patterns:
            value = pattern.sub(REDACTED, value)
        for literal in self.literals:
            if "@" in literal.pattern:
                value = literal.sub(lambda m: self._placeholder("email", m.group(0).lower()),
                                    value)
        value = EMAIL.sub(lambda m: self._placeholder("email", m.group(0).lower()), value)
        for pattern in self.hosts:
            value = pattern.sub(REDACTED_HOST, value)
        if self.home:
            value = value.replace(self.home, REDACTED_HOME)
        value = HOME_PATH.sub(REDACTED_HOME, value)
        for literal in self.literals:
            if "@" not in literal.pattern:
                value = literal.sub(REDACTED_LOGIN, value)
        return UUID.sub(lambda m: self._placeholder("uuid", m.group(0).lower()), value)

    def _value(self, key: str | None, value: Any) -> Any:
        if key in THREAD_KEYS and isinstance(value, str):
            return self.text(value) if UUID.fullmatch(value) else \
                self._placeholder("thread", value)
        if key in ACCOUNT_KEYS and isinstance(value, str):
            return self._placeholder("account", value)
        if key is not None and key not in SAFE_KEYS and SECRET_KEY.search(key) \
                and value is not None and not isinstance(value, bool):
            return REDACTED
        if isinstance(value, dict):
            return {self.text(k): self._value(k, v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._value(None, v) for v in value]
        if isinstance(value, str):
            return self.text(value)
        return value

    def redact(self, line: str) -> str:
        """A JSON line comes back compact, with its values redacted; any other line as text."""
        try:
            body = json.loads(line)
        except (ValueError, RecursionError):
            return self.text(line)
        return json.dumps(self._value(None, body), separators=(",", ":"), ensure_ascii=False)


class FixtureError(Exception):
    pass


RECORD_SHAPES = ('expected {"header": {..}}, {"dir": "in"|"out", "line": ..}, '
                 '{"dir": "in", "eof": true} or {"exit": ..}, with an optional numeric "t"')


def _kind(record: object) -> str | None:
    if not isinstance(record, dict):
        return None
    keys = set(record) - {"t"}
    if "t" in record and type(record["t"]) not in (int, float):
        return None
    if keys == {"header"} and isinstance(record["header"], dict):
        return "header"
    if keys == {"dir", "line"} and record["dir"] in ("in", "out") \
            and isinstance(record["line"], str):
        return "line"
    if keys == {"dir", "eof"} and record["dir"] == "in" and record["eof"] is True:
        return "eof"
    if keys == {"exit"} and (record["exit"] is None or type(record["exit"]) is int):
        return "exit"
    return None


def parse(source: str, text: str) -> tuple[dict | None, list[dict]]:
    header, records, exited = None, [], False
    for number, raw in enumerate(text.splitlines(), 1):
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        try:
            record = json.loads(raw)
        except ValueError as err:
            raise FixtureError(f"{source}: line {number}: {err}") from None
        kind = _kind(record)
        if kind is None:
            raise FixtureError(f"{source}: line {number}: {RECORD_SHAPES}")
        if exited:
            raise FixtureError(f"{source}: line {number}: a record after the exit record")
        if kind == "header":
            if header is not None or records:
                raise FixtureError(f"{source}: line {number}: the header must be the first record")
            header = record["header"]
            continue
        exited = kind == "exit"
        records.append(record)
    if not exited:
        raise FixtureError(f"{source}: no exit record")
    return header, records


def load(path: str | Path) -> tuple[dict | None, list[dict]]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as err:
        raise FixtureError(f"{path}: {err.strerror}") from None
    return parse(str(path), text)


def _line(record: dict) -> str:
    return json.dumps(record, separators=(",", ":"), ensure_ascii=False)


def redact_file(path: Path, redactor: Redactor) -> None:
    """Redacts a fixture again in place; its existing placeholders stay, and new ones are numbered
    past them."""
    header, records = load(path)
    redactor.reserve(path.read_text(encoding="utf-8"))
    lines = []
    if header is not None:
        lines.append(_line({"header": json.loads(redactor.redact(json.dumps(header)))}))
    for record in records:
        if "line" in record:
            record = {**record, "line": redactor.redact(record["line"])}
        lines.append(_line(record))
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


# After the script or the terminal ends: the child's stdin is closed, then SIGTERM, then SIGKILL.
EXIT_WAIT_SECONDS = 10.0
TERM_WAIT_SECONDS = 5.0
WAIT_TIMEOUT_SECONDS = 120.0
VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class _ScriptError(Exception):
    pass


def _path(value: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            raise KeyError(dotted)
    return value


def _substitute(value: Any, saved: dict[str, Any]) -> Any:
    """`"${name}"` alone is replaced by the saved value as it is; inside a longer string or as an
    object key, by its text."""
    if isinstance(value, dict):
        return {str(_substitute(k, saved)): _substitute(v, saved) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, saved) for v in value]
    if not isinstance(value, str):
        return value

    def lookup(name: str) -> Any:
        if name not in saved:
            raise _ScriptError(f"${{{name}}} was never saved")
        return saved[name]

    whole = VAR.fullmatch(value)
    if whole:
        return lookup(whole.group(1))
    return VAR.sub(lambda m: str(lookup(m.group(1))), value)


class _Session:
    def __init__(self, child: subprocess.Popen, fixture: IO[str], terminal_out: IO[str],
                 redactor: Redactor):
        self.child = child
        self.fixture = fixture
        self.terminal_out = terminal_out
        self.redactor = redactor
        self.started = time.monotonic()
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)
        self.outputs: list[Any] = []
        self.taken: set[int] = set()
        self.ended = False
        # Set with the exit record: nothing is written after it.
        self.closed = False

    def write(self, record: dict) -> None:
        """Under the lock. Each record is flushed, so a recording cut short keeps what came
        before."""
        if self.closed:
            return
        self.fixture.write(_line({"t": round(time.monotonic() - self.started, 3), **record}) + "\n")
        self.fixture.flush()

    def finish(self, code: int | None) -> None:
        with self.lock:
            self.write({"exit": code})
            self.closed = True

    def read_child(self) -> None:
        for raw in self.child.stdout:
            line = raw.rstrip("\n")
            with self.lock:
                if self.closed:
                    return
                self.write({"dir": "out", "line": self.redactor.redact(line)})
                try:
                    self.outputs.append(json.loads(line))
                except (ValueError, RecursionError):
                    self.outputs.append(None)
                self.changed.notify_all()
            self.terminal_out.write(line + "\n")
            self.terminal_out.flush()
        with self.lock:
            self.ended = True
            self.changed.notify_all()

    def send(self, line: str) -> bool:
        with self.lock:
            try:
                self.child.stdin.write(line + "\n")
                self.child.stdin.flush()
            except (BrokenPipeError, ValueError):
                # The child stopped reading; what it never got is not recorded.
                return False
            self.write({"dir": "in", "line": self.redactor.redact(line)})
        return True

    def close_stdin(self) -> None:
        with self.lock:
            try:
                self.child.stdin.close()
            except OSError:
                pass
            self.write({"dir": "in", "eof": True})

    def wait_for(self, match: dict[str, Any], timeout: float, autos: dict[str, Any]) -> Any:
        """The earliest output line not taken by an earlier wait whose every dotted path holds
        the given value. Meanwhile a request of the child's whose method is in `autos`, that this
        wait does not match and no wait took, is answered with that result."""
        deadline = time.monotonic() + timeout
        while True:
            answers = []
            with self.lock:
                for index, body in enumerate(self.outputs):
                    if index in self.taken:
                        continue
                    if _matches(body, match):
                        self.taken.add(index)
                        return body
                    if isinstance(body, dict) and "id" in body and body.get("method") in autos:
                        self.taken.add(index)
                        # an ACP agent's request carries `jsonrpc`, and its answer must too
                        version = {"jsonrpc": body["jsonrpc"]} if "jsonrpc" in body else {}
                        answers.append({**version, "id": body["id"],
                                        "result": autos[body["method"]]})
                left = deadline - time.monotonic()
                if not answers:
                    if self.ended or left <= 0:
                        raise _ScriptError(f"no output matched {json.dumps(match)}")
                    self.changed.wait(left)
            for answer in answers:
                self.send(json.dumps(answer, separators=(",", ":"), ensure_ascii=False))

    def stop(self) -> int | None:
        for wait, sig in ((EXIT_WAIT_SECONDS, signal.SIGTERM), (TERM_WAIT_SECONDS, signal.SIGKILL)):
            try:
                return self._code(self.child.wait(wait))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.child.pid, sig)
                except (ProcessLookupError, PermissionError):
                    pass
        return self._code(self.child.wait())

    @staticmethod
    def _code(code: int) -> int | None:
        return None if code < 0 else code


def _matches(body: Any, match: dict[str, Any]) -> bool:
    """A wait on `id` without `method` takes only an answer, never a request of the child's that
    has the same id."""
    if "id" in match and "method" not in match and isinstance(body, dict) and "method" in body:
        return False
    for dotted, want in match.items():
        try:
            if _path(body, dotted) != want:
                return False
        except KeyError:
            return False
    return True


def _run_script(session: _Session, script: list[dict], saved: dict[str, Any]) -> None:
    autos: dict[str, Any] = {}
    for step in script:
        if not isinstance(step, dict):
            raise _ScriptError(f"not an object: {json.dumps(step)}")
        if "$sleep" in step:
            time.sleep(float(step["$sleep"]))
        elif "$auto" in step:
            autos.update(_substitute(step["$auto"], saved))
        elif "$wait" in step:
            match = _substitute(step["$wait"], saved)
            body = session.wait_for(match, float(step.get("$timeout", WAIT_TIMEOUT_SECONDS)),
                                    autos)
            for name, dotted in step.get("$save", {}).items():
                try:
                    saved[name] = _path(body, dotted)
                except KeyError:
                    raise _ScriptError(f"{dotted} is not in the matched line") from None
        else:
            line = json.dumps(_substitute(step, saved), separators=(",", ":"), ensure_ascii=False)
            if not session.send(line):
                raise _ScriptError("the child stopped reading")


def record(argv: list[str], *, out: Path, script: list[dict] | None, terminal_in: IO[str],
           terminal_out: IO[str], header: dict, redactor: Redactor,
           variables: dict[str, str] | None = None) -> int:
    """Records `argv` into `out`. With `script` its steps drive the child, starting with
    `variables` saved; without, the lines read from `terminal_in`. Returns the child's exit code,
    or 1 when the script failed or a signal ended the child, or 130 after Ctrl-C. The header's
    `redacted_sha256` names the words the redactor replaced (the login and the git author), so
    the fixture tests can check that none is left without the fixture holding them."""
    out.parent.mkdir(parents=True, exist_ok=True)
    header = {**header, "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "argv": [redactor.text(arg) for arg in argv],
              "redacted_sha256": redactor.markers()}
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fixture:
        fixture.write(_line({"header": header}) + "\n")
        fixture.flush()
        child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 errors="replace", bufsize=1, start_new_session=True)
        session = _Session(child, fixture, terminal_out, redactor)
        reader = threading.Thread(target=session.read_child, daemon=True)
        reader.start()
        failed: int | None = None
        try:
            if script is not None:
                _run_script(session, script, dict(variables or {}))
            else:
                for line in terminal_in:
                    if not session.send(line.rstrip("\n")):
                        break
        except _ScriptError as err:
            print(f"mooring dev record: {err}", file=sys.stderr)
            failed = 1
        except KeyboardInterrupt:
            failed = 130
        session.close_stdin()
        code = session.stop()
        reader.join(TERM_WAIT_SECONDS)
        session.finish(code)
    if failed is not None:
        return failed
    return 1 if code is None else code


USAGE = ("mooring dev record --out <file> [--script <file> [--set <name>=<value>]...] "
         "[--agent <name>] [--cli-version <v>] [--ignore-key <key>]... [--redact <regex>]... "
         "-- <command...>\n"
         "       mooring dev redact <file> [--redact <regex>]...")


def _usage() -> int:
    print(f"usage: {USAGE}", file=sys.stderr)
    return 2


def _options(args: list[str], single: set[str], multi: set[str]) -> dict | None:
    """`--name value` pairs and positional words; `None` for anything else."""
    found: dict[str, Any] = {name: [] for name in multi}
    found["args"] = []
    i = 0
    while i < len(args):
        word = args[i]
        if word in single | multi:
            if i + 1 >= len(args):
                return None
            if word in multi:
                found[word].append(args[i + 1])
            else:
                found[word] = args[i + 1]
            i += 2
        elif word.startswith("--"):
            return None
        else:
            found["args"].append(word)
            i += 1
    return found


def _record_main(args: list[str]) -> int:
    if "--" not in args:
        return _usage()
    cut = args.index("--")
    command = args[cut + 1:]
    opts = _options(args[:cut], {"--out", "--script", "--agent", "--cli-version"},
                    {"--ignore-key", "--redact", "--set"})
    if opts is None or opts["args"] or "--out" not in opts or not command \
            or not all("=" in pair for pair in opts["--set"]):
        return _usage()
    variables = dict(pair.split("=", 1) for pair in opts["--set"])
    try:
        # The git author of the repository the session works in (`--set cwd=`), else of here.
        repo = variables.get("cwd", os.getcwd())
        redactor = Redactor(names=git_identity(repo), extra=opts["--redact"])
        script = None
        if "--script" in opts:
            text = Path(opts["--script"]).read_text(encoding="utf-8")
            script = [json.loads(line) for line in text.splitlines()
                      if line.strip() and not line.lstrip().startswith("#")]
    except (OSError, ValueError) as err:
        print(f"mooring dev record: {err}", file=sys.stderr)
        return 1
    header: dict[str, Any] = {"agent": opts.get("--agent", Path(command[0]).name)}
    if "--cli-version" in opts:
        header["cli_version"] = opts["--cli-version"]
    if opts["--ignore-key"]:
        header["ignore_keys"] = opts["--ignore-key"]
    return record(command, out=Path(opts["--out"]), script=script, terminal_in=sys.stdin,
                  terminal_out=sys.stdout, header=header, redactor=redactor, variables=variables)


def _redact_main(args: list[str]) -> int:
    opts = _options(args, set(), {"--redact"})
    if opts is None or len(opts["args"]) != 1:
        return _usage()
    try:
        redact_file(Path(opts["args"][0]),
                    Redactor(names=git_identity(os.getcwd()), extra=opts["--redact"]))
    except (FixtureError, ValueError, OSError) as err:
        print(f"mooring dev redact: {err}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        print(f"usage: {USAGE}")
        return 0
    if argv[:1] == ["record"]:
        return _record_main(argv[1:])
    if argv[:1] == ["redact"]:
        return _redact_main(argv[1:])
    return _usage()
