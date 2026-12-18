"""`wm tools`: find the tools the agent runs, and install or update them from a fixed catalog.

Discovery installs nothing and makes no network call; only `latest` asks the internet, one
HTTPS GET per tool, and writes what it learned to a cache that discovery reads. A run holds
`control.lock`, runs one catalog command with no terminal and no way to ask for a password,
streams its output as JSON Lines, and keeps that output out of every log."""
import argparse
import concurrent.futures
import http.client
import json
import logging
import os
import platform
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from wm_agent import bundle, cliout, control_lock, paths, statefile, tmux, watchdog
from wm_agent.cli import agent_version
from wm_agent.cswap import Cswap, CswapError
from wm_agent.install import launchd_path_env

log = logging.getLogger("wm.tools")

XCODE_SELECT = "/usr/bin/xcode-select"
GIT = "/usr/bin/git"
HOMEBREW_BINS = ("/opt/homebrew/bin", "/usr/local/bin")
BREW_PREFIXES = ("/opt/homebrew/", "/usr/local/Cellar/", "/usr/local/Homebrew/",
                 "/usr/local/opt/")
SYSTEM_PREFIXES = ("/usr/bin/", "/bin/", "/usr/sbin/", "/sbin/", "/Library/Developer/",
                   "/Applications/Xcode")

# Every version command, cswap's too: seven probes in parallel stay well under the app's 30 s.
VERSION_TIMEOUT_SECONDS = 5.0
PREPARE_TIMEOUT_SECONDS = 120.0
RUN_TIMEOUT_SECONDS = 900.0
# After SIGTERM to the child's group, the wait before SIGKILL.
KILL_GRACE_SECONDS = 5.0
# After the child exits, how long a leftover process may keep the output pipe open.
DRAIN_SECONDS = 2.0
LINE_CHARS = 2000
# One version check: its own timeout and the most bytes read from an answer.
LATEST_TIMEOUT_SECONDS = 5.0
LATEST_LIMIT_BYTES = 2 * 1024 * 1024

_POLL_SECONDS = 0.1
_READ_LIMIT = 1 << 20
_VERSION = re.compile(r"\d+(?:\.\d+)+[a-z]?")
_LATEST_VALUE = re.compile(r"\d+(?:\.\d+)+[a-z]?")
_KEY = re.compile(r"(\d+(?:\.\d+)*)([a-z]?)(?:_\d+)?")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-_]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class Tool:
    id: str
    name: str
    required: bool
    vendor: str
    site: str
    # What the tool is for: `agent` (an agent Mooring runs), `accounts`, `helper` or `system`.
    group: str


TOOLS = (
    Tool("claude", "Claude Code", True, "Anthropic", "https://code.claude.com/docs/en/setup",
         "agent"),
    Tool("codex", "Codex", False, "OpenAI", "https://developers.openai.com/codex/cli", "agent"),
    Tool("hermes", "Hermes Agent", False, "Nous Research",
         "https://hermes-agent.nousresearch.com/docs/getting-started/installation", "agent"),
    Tool("agy", "Antigravity CLI", False, "Google", "https://antigravity.google/docs/getting-started",
         "agent"),
    Tool("opencode", "OpenCode", False, "Anomaly", "https://opencode.ai/docs/", "agent"),
    Tool("cswap", "cswap (claude-swap)", False, "claude-swap",
         "https://pypi.org/project/claude-swap/", "accounts"),
    Tool("tmux", "tmux", True, "tmux", "https://github.com/tmux/tmux", "system"),
    Tool("uv", "uv", True, "Astral", "https://docs.astral.sh/uv/", "helper"),
    Tool("git", "git", False, "Apple",
         "https://developer.apple.com/documentation/xcode/installing-the-command-line-tools/",
         "helper"),
    Tool("gh", "GitHub CLI", False, "GitHub", "https://cli.github.com", "helper"),
    Tool("brew", "Homebrew", False, "Homebrew", "https://brew.sh", "helper"),
)
_BY_ID = {tool.id: tool for tool in TOOLS}


@dataclass(frozen=True)
class Entry:
    """One catalog command. `<claude>`, `<uv>`, `<brew>` and the like in argv are those tools' found
    paths; `found` and `managed_by` say when the action is offered, `needs` names a tool that
    must be found for it to run."""
    tool: str
    action: str
    kind: str
    argv: tuple[str, ...]
    display: str
    downloads: str | None = None
    found: bool | None = None
    managed_by: str | None = None
    needs: str | None = None


_CLAUDE_INSTALL = "curl -fsSL https://claude.ai/install.sh | bash"
_UV_INSTALL = "curl -LsSf https://astral.sh/uv/install.sh | sh"
_BREW_SCRIPT = "https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh"
_CODEX_SCRIPT = "https://chatgpt.com/codex/install.sh"
_CODEX_INSTALL = f"curl -fsSL {_CODEX_SCRIPT} | sh"
_HERMES_SCRIPT = "https://hermes-agent.nousresearch.com/install.sh"
_HERMES_INSTALL = f"curl -fsSL {_HERMES_SCRIPT} | bash"
_AGY_SCRIPT = "https://antigravity.google/cli/install.sh"
_AGY_INSTALL = f"curl -fsSL {_AGY_SCRIPT} | bash"
_OPENCODE_SCRIPT = "https://opencode.ai/v2/install"
_OPENCODE_INSTALL = f"curl -fsSL {_OPENCODE_SCRIPT} | bash"

# The order of the entries is the order of a tool's actions; for one action the first entry
# whose conditions hold wins.
CATALOG = (
    Entry("claude", "install", "run", ("/bin/bash", "-c", _CLAUDE_INSTALL), _CLAUDE_INSTALL,
          "https://claude.ai/install.sh", found=False),
    Entry("claude", "update", "run", ("<claude>", "update"), "claude update", found=True,
          managed_by="native"),
    Entry("claude", "signin", "copy", (), "claude, then /login"),
    # Codex's page gives one command for a first install and for an update.
    Entry("codex", "install", "run", ("/bin/sh", "-c", _CODEX_INSTALL), _CODEX_INSTALL,
          _CODEX_SCRIPT, found=False),
    Entry("codex", "update", "run", ("/bin/sh", "-c", _CODEX_INSTALL), _CODEX_INSTALL,
          _CODEX_SCRIPT, found=True, managed_by="native"),
    Entry("codex", "signin", "copy", (), "codex login", found=True),
    Entry("hermes", "install", "run", ("/bin/bash", "-c", _HERMES_INSTALL), _HERMES_INSTALL,
          _HERMES_SCRIPT, found=False),
    Entry("hermes", "update", "run", ("<hermes>", "update"), "hermes update", found=True,
          managed_by="native"),
    Entry("hermes", "signin", "copy", (), "hermes model", found=True),
    Entry("agy", "install", "run", ("/bin/bash", "-c", _AGY_INSTALL), _AGY_INSTALL, _AGY_SCRIPT,
          found=False),
    Entry("agy", "update", "run", ("<agy>", "update"), "agy update", found=True,
          managed_by="script"),
    Entry("agy", "signin", "copy", (), "agy acp --login", found=True),
    # Running OpenCode's installer again installs the newest version.
    Entry("opencode", "install", "run", ("/bin/bash", "-c", _OPENCODE_INSTALL),
          _OPENCODE_INSTALL, _OPENCODE_SCRIPT, found=False),
    Entry("opencode", "update", "run", ("/bin/bash", "-c", _OPENCODE_INSTALL),
          _OPENCODE_INSTALL, _OPENCODE_SCRIPT, found=True, managed_by="native"),
    Entry("opencode", "signin", "copy", (), "opencode auth login", found=True),
    Entry("cswap", "install", "run", ("<uv>", "tool", "install", "claude-swap[menubar]"),
          "uv tool install 'claude-swap[menubar]'", found=False, needs="uv"),
    Entry("cswap", "update", "run", ("<uv>", "tool", "upgrade", "claude-swap"),
          "uv tool upgrade claude-swap", found=True, managed_by="uv", needs="uv"),
    Entry("cswap", "check", "check", (), "mooring tools prepare cswap", found=True),
    Entry("tmux", "install", "run", ("<brew>", "install", "tmux"), "brew install tmux",
          found=False, needs="brew"),
    Entry("tmux", "update", "run", ("<brew>", "upgrade", "tmux"), "brew upgrade tmux",
          found=True, managed_by="brew", needs="brew"),
    Entry("uv", "install", "run", ("<brew>", "install", "uv"), "brew install uv", found=False,
          needs="brew"),
    Entry("uv", "install", "run", ("/bin/sh", "-c", _UV_INSTALL), _UV_INSTALL,
          "https://astral.sh/uv/install.sh", found=False),
    Entry("uv", "update", "run", ("<brew>", "upgrade", "uv"), "brew upgrade uv", found=True,
          managed_by="brew", needs="brew"),
    Entry("uv", "update", "run", ("<uv>", "self", "update"), "uv self update", found=True,
          managed_by="script"),
    Entry("git", "install", "run", ("<xcode-select>", "--install"), "xcode-select --install",
          found=False),
    Entry("gh", "install", "run", ("<brew>", "install", "gh"), "brew install gh", found=False,
          needs="brew"),
    Entry("gh", "update", "run", ("<brew>", "upgrade", "gh"), "brew upgrade gh", found=True,
          managed_by="brew", needs="brew"),
    Entry("brew", "install", "copy", (), f'/bin/bash -c "$(curl -fsSL {_BREW_SCRIPT})"',
          _BREW_SCRIPT, found=False),
)

LABELS = {"install": "Install", "update": "Update", "signin": "Sign In",
          "check": "Check cswap Access"}
_INSTALLED_BY = {"uv": "uv", "brew": "Homebrew"}


def _installer(manager: str, name: str) -> str:
    """Who installed a tool, as a sentence part: `native` and `script` are the tool's own
    installer."""
    return _INSTALLED_BY.get(manager) or f"the {name} installer"


def _executable(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _on_path(name: str, path_env: str, skip: str | None = None) -> str | None:
    """The real path of the first executable `name` on `path_env` that is not `skip`."""
    for directory in path_env.split(os.pathsep):
        candidate = os.path.join(directory, name)
        if directory and _executable(candidate):
            real = os.path.realpath(candidate)
            if real != skip:
                return real
    return None


def _known(tool_id: str, home: Path) -> list[str]:
    local = home / ".local" / "bin"
    brew_bins = [os.path.join(directory, tool_id) for directory in HOMEBREW_BINS]
    return {"claude": [str(local / "claude"), str(home / ".claude" / "local" / "claude")],
            "codex": [str(local / "codex"), *brew_bins],
            # The installer's `~/.local/bin/hermes` is a script that execs this binary.
            "hermes": [str(home / ".hermes" / "hermes-agent" / ".hermes" / "bin" / "hermes"),
                       str(local / "hermes")],
            "agy": [str(local / "agy")],
            "opencode": [str(home / ".opencode" / "bin" / "opencode"),
                         str(local / "opencode"), *brew_bins],
            "cswap": [str(local / "cswap")],
            "tmux": brew_bins,
            "uv": [str(local / "uv"), *brew_bins],
            "gh": brew_bins,
            "brew": brew_bins}[tool_id]


def _locate(tool_id: str, home: Path, path_env: str, run) -> str | None:
    if tool_id == "git":
        # Without the Command Line Tools the /usr/bin/git shim opens Apple's install dialog.
        rc, _ = run([XCODE_SELECT, "-p"], timeout=VERSION_TIMEOUT_SECONDS)
        return GIT if rc == 0 and _executable(GIT) else None
    found = next((path for path in _known(tool_id, home) if _executable(path)), None)
    if found or tool_id == "brew":
        return found
    own = os.path.realpath(sys.argv[0]) if tool_id == "claude" and sys.argv[0] else None
    return _on_path(tool_id, path_env, skip=own)


def managed_by(path: str, home: Path) -> str:
    """Who installed the program at `path`, read from where its real path lives."""
    real, home_dir = os.path.realpath(path), os.path.realpath(home)
    if real.startswith(f"{home_dir}/.local/share/claude/versions/"):
        return "native"
    if real.startswith((f"{home_dir}/.codex/packages/standalone/", f"{home_dir}/.hermes/",
                      f"{home_dir}/.opencode/")):
        return "native"
    if real.startswith(f"{home_dir}/.local/share/uv/tools/"):
        return "uv"
    if real.startswith(BREW_PREFIXES):
        return "brew"
    if real.startswith((f"{home_dir}/.local/bin/", f"{home_dir}/.cargo/bin/")):
        return "script"
    if real.startswith(SYSTEM_PREFIXES):
        return "system"
    return "unknown"


def _version(tool_id: str, path: str, home: Path, run) -> str | None:
    if tool_id == "claude":
        real = Path(os.path.realpath(path))
        if real.parent == Path(os.path.realpath(home)) / ".local" / "share" / "claude" / "versions":
            return real.name
    if tool_id == "cswap":
        return Cswap(path, timeout=VERSION_TIMEOUT_SECONDS).version()
    rc, out = run([path, "-V" if tool_id == "tmux" else "--version"],
                  timeout=VERSION_TIMEOUT_SECONDS)
    match = _VERSION.search(out) if rc == 0 else None
    return match.group(0) if match else None


def _row(tool: Tool, home: Path, path_env: str, run) -> dict:
    path = _locate(tool.id, home, path_env, run)
    return {"id": tool.id, "name": tool.name, "required": tool.required, "group": tool.group,
            "found": path is not None, "path": path,
            "version": _version(tool.id, path, home, run) if path else None,
            "managed_by": managed_by(path, home) if path else None,
            "latest": None, "update": None, "actions": []}


def _state_holds(entry: Entry, row: dict) -> bool:
    if entry.found is not None and row["found"] is not entry.found:
        return False
    return entry.managed_by is None or row["managed_by"] == entry.managed_by


def _why_not_offered(entries: list[Entry], row: dict) -> str:
    first = entries[0]
    if first.found is False and row["found"]:
        return "it is already installed"
    if first.found is True and not row["found"]:
        return "it is not installed"
    methods = [_installer(e.managed_by, row["name"]) for e in entries if e.managed_by]
    return "it was not installed by " + " or ".join(methods)


def _choose(tool_id: str, action_id: str, rows: Mapping[str, dict]) -> tuple[Entry | None, str]:
    """The entry an action uses on this Mac, and why it cannot run ("" when it can). With no
    entry the action is not offered here at all."""
    entries = [e for e in CATALOG if e.tool == tool_id and e.action == action_id]
    if not entries:
        return None, "mooring has no such action for it"
    holding = [e for e in entries if _state_holds(e, rows[tool_id])]
    for entry in holding:
        if entry.needs is None or rows[entry.needs]["found"]:
            return entry, ""
    if holding:
        return holding[0], f"needs {_BY_ID[holding[0].needs].name}"
    return None, _why_not_offered(entries, rows[tool_id])


def _actions(tool: Tool, rows: Mapping[str, dict]) -> list[dict]:
    out = []
    for action_id, label in LABELS.items():
        entry, why = _choose(tool.id, action_id, rows)
        if entry is None and action_id == "update" and rows[tool.id].get("update") == "available":
            # A newer version exists but this Mac cannot update it: show the reason.
            entries = [e for e in CATALOG if e.tool == tool.id and e.action == "update"]
            entry = entries[0] if entries else None
            why = _why_not_offered(entries, rows[tool.id]) if entries else ""
        if entry is not None:
            out.append({"id": action_id, "label": label, "kind": entry.kind,
                        "runnable": not why, "display": entry.display,
                        "downloads": entry.downloads, "vendor": tool.vendor,
                        "site": tool.site, "unavailable": why or None})
    return out


def _base_rows(home: Path, path_env: str, run) -> list[dict]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(TOOLS)) as pool:
        return list(pool.map(lambda tool: _row(tool, home, path_env, run), TOOLS))


def _finish(rows: list[dict], cache: dict | None) -> list[dict]:
    by_id = {row["id"]: row for row in rows}
    apply_latest(rows, cache)
    for tool, row in zip(TOOLS, rows, strict=True):
        row["actions"] = _actions(tool, by_id)
    return rows


_DISK = object()


def discover(*, home: Path | None = None, path_env: str | None = None,
             run=watchdog.run, cache=_DISK) -> list[dict]:
    """Every tool's row: where it is, its version, who installed it, what is the newest version
    the last check found (read from disk, no network) and what can be done."""
    home = home or Path.home()
    path_env = launchd_path_env() if path_env is None else path_env
    rows = _base_rows(home, path_env, run)
    return _finish(rows, read_latest_cache() if cache is _DISK else cache)


def shown(rows: list[dict]) -> list[dict]:
    """The rows worth listing: uv only for an agent installed with uv (the one inside Mooring.app
    never uses it), Homebrew only while it is missing and a missing tmux or gh needs it. Both stay
    in `discover`, which the installers read their paths from."""
    found = {row["id"]: row["found"] for row in rows}
    needs_brew = not found.get("brew", True) and not (found.get("tmux", True) and found.get("gh", True))

    def keep(row: dict) -> bool:
        if row["id"] == "uv":
            return bundle.agent_dir() is None
        if row["id"] == "brew":
            return needs_brew
        return True

    return [row for row in rows if keep(row)]


# One GET per tool, by who installed it; "*" matches any installer.
@dataclass(frozen=True)
class Source:
    url: str
    field: tuple[str, ...] | None  # None: the answer is plain text, the version itself
    prefix: str = ""  # one leading part of the value that is not the version, such as `v`


_BREW_API = "https://formulae.brew.sh/api/formula/{}.json"
# Google builds agy per CPU: `arm64` or `amd64`.
_AGY_ARCH = "arm64" if platform.machine() == "arm64" else "amd64"

LATEST_SOURCES: dict[tuple[str, str], Source] = {
    ("claude", "*"): Source("https://downloads.claude.ai/claude-code-releases/latest", None),
    ("cswap", "uv"): Source("https://pypi.org/pypi/claude-swap/json", ("info", "version")),
    ("tmux", "brew"): Source(_BREW_API.format("tmux"), ("versions", "stable")),
    ("uv", "brew"): Source(_BREW_API.format("uv"), ("versions", "stable")),
    ("uv", "script"): Source("https://api.github.com/repos/astral-sh/uv/releases/latest",
                             ("tag_name",)),
    ("gh", "brew"): Source(_BREW_API.format("gh"), ("versions", "stable")),
    # Codex's own npm package; its GitHub tags (`rust-v0.174.0`) are not bare versions.
    ("codex", "*"): Source("https://registry.npmjs.org/@openai/codex/latest", ("version",)),
    # Hermes publishes stable releases on GitHub; its PyPI package is not kept current.
    ("hermes", "*"): Source("https://api.github.com/repos/NousResearch/hermes-agent/releases/latest",
                            ("tag_name",), "v"),
    # OpenCode's own npm package; its installer asks opencode.ai for the package name first,
    # which is this one.
    ("opencode", "*"): Source("https://registry.npmjs.org/@opencode/cli/latest", ("version",)),
    # The manifest Google's own installer reads for this Mac's build.
    ("agy", "*"): Source("https://antigravity-cli-auto-updater-974169037036.us-central1.run.app"
                         f"/manifests/darwin_{_AGY_ARCH}.json", ("version",)),
}


def source_for(row: Mapping) -> Source | None:
    """Where the newest version of an installed tool is published; None when it is not
    checked (not installed, or no source for how it was installed)."""
    if not row["found"]:
        return None
    return (LATEST_SOURCES.get((row["id"], row["managed_by"]))
            or LATEST_SOURCES.get((row["id"], "*")))


def version_key(text: str | None) -> tuple | None:
    """A sortable key for a version, None when it is not one. `3.5` < `3.5a` < `3.6`; a
    Homebrew revision (`3.5_1`) is dropped."""
    match = _KEY.fullmatch(text or "")
    if match is None:
        return None
    numbers = [int(part) for part in match.group(1).split(".")]
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers), match.group(2)


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise urllib.error.URLError("redirect away from https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_get(url: str, *, user_agent: str, timeout: float, limit: int) -> bytes:
    """The body of an HTTPS answer, at most `limit` bytes (more is an error)."""
    if not url.startswith("https://"):
        raise ValueError("not https")
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    deadline = time.monotonic() + timeout
    body = b""
    with urllib.request.build_opener(_HttpsOnly).open(request, timeout=timeout) as answer:
        while chunk := answer.read1(min(65536, limit + 1 - len(body))):
            body += chunk
            if len(body) > limit:
                raise ValueError("too large")
            if time.monotonic() >= deadline:
                raise TimeoutError("answer too slow")
    return body


def _version_from(source: Source, body: bytes) -> str:
    if len(body) > LATEST_LIMIT_BYTES:
        raise ValueError("too large")
    value = body.decode("utf-8")
    if source.field is not None:
        value = json.loads(value)
        for key in source.field:
            value = value[key]
    if isinstance(value, str):
        value = value.strip().removeprefix(source.prefix)
    if not isinstance(value, str) or not _LATEST_VALUE.fullmatch(value):
        raise ValueError("not a version")
    return value


def _failed_entry(row: dict, detail: str) -> dict:
    message = cliout.message("latest_failed", tool=row["name"], detail=detail)
    return {"version": None, "error": {"code": "latest_failed", "message": message}}


def _latest_entry(row: dict, source: Source, fetcher) -> dict:
    try:
        body = fetcher(source.url, user_agent=f"mooring/{agent_version()}",
                       timeout=LATEST_TIMEOUT_SECONDS, limit=LATEST_LIMIT_BYTES)
        return {"version": _version_from(source, body), "error": None}
    except (OSError, http.client.HTTPException, TimeoutError) as error:
        log.info("latest %s: %s", row["id"], error)
        return _failed_entry(row, "no answer")
    except (ValueError, KeyError, TypeError):
        return _failed_entry(row, "unexpected answer")


def check_latest(rows: list[dict], *, now: Callable[[], float] = time.time) -> dict:
    """Ask every checkable tool's source in parallel, each given LATEST_TIMEOUT_SECONDS in
    all, write the cache and return it. One source failing leaves the others' answers; a cache
    that cannot be written is logged and the answer still returned."""
    fetcher = _http_get
    jobs = {row["id"]: (row, source) for row in rows if (source := source_for(row))}
    slots: dict[str, list[dict]] = {tool_id: [] for tool_id in jobs}

    def fetch(tool_id: str, row: dict, source: Source) -> None:
        slots[tool_id].append(_latest_entry(row, source, fetcher))

    # Daemon threads: one stuck in a read must not keep the process alive after the deadline.
    workers = {tool_id: threading.Thread(target=fetch, args=(tool_id, row, source), daemon=True)
               for tool_id, (row, source) in jobs.items()}
    for worker in workers.values():
        worker.start()
    deadline = time.monotonic() + LATEST_TIMEOUT_SECONDS
    for worker in workers.values():
        worker.join(max(0.0, deadline - time.monotonic()))
    # Each worker fills only its own slot: one that finishes after this line changes nothing.
    answers = {tool_id: slot[0] if slot else _failed_entry(jobs[tool_id][0], "no answer")
               for tool_id, slot in slots.items()}
    cache = {"v": 1, "checked_at": statefile.utc(now()), "tools": answers}
    try:
        statefile.write_json(paths.tools_latest_path(), cache)
    except OSError as error:
        log.warning("tools latest: cannot write the cache (%s)", type(error).__name__)
    return cache


def read_latest_cache() -> dict | None:
    """The cache as written; None when it is missing, unreadable or not this format."""
    cache = statefile.read_json(paths.tools_latest_path())
    if (cache is None or cache.get("v") != 1 or not isinstance(cache.get("checked_at"), str)
            or not isinstance(cache.get("tools"), dict)):
        return None
    return cache


def _verdict(installed: str | None, entry: dict) -> str:
    latest = entry.get("version")
    if entry.get("error") is not None or version_key(latest) is None:
        return "unknown"
    have = version_key(installed)
    if have is None:
        return "unknown"
    return "available" if version_key(latest) > have else "current"


def apply_latest(rows: list[dict], cache: dict | None) -> None:
    """Set each row's `latest` and `update` from the cache: both null for a tool that is not
    checked or has no entry."""
    for row in rows:
        entry = cache["tools"].get(row["id"]) if cache and source_for(row) else None
        if not isinstance(entry, dict):
            row["latest"] = row["update"] = None
            continue
        row["latest"] = {"version": entry.get("version"), "checked_at": cache["checked_at"],
                         "error": entry.get("error")}
        row["update"] = _verdict(row["version"], entry)


def _argv(entry: Entry, rows: Mapping[str, dict]) -> list[str] | None:
    out = []
    for item in entry.argv:
        if item == "<xcode-select>":
            out.append(XCODE_SELECT)
        elif item.startswith("<"):
            path = rows[item[1:-1]]["path"]
            if not path:
                return None
            out.append(path)
        else:
            out.append(item)
    return out


def argv_for(tool_id: str, action_id: str, rows: dict[str, dict]) -> list[str] | None:
    """The catalog argv of a runnable `run` action on this Mac, or None."""
    if tool_id not in _BY_ID:
        return None
    entry, why = _choose(tool_id, action_id, rows)
    if entry is None or why or entry.kind != "run":
        return None
    return _argv(entry, rows)


def child_env(base: Mapping[str, str]) -> dict[str, str]:
    """An installer's whole environment: no terminal settings and no SUDO_ASKPASS, so a sudo
    inside it fails at once instead of waiting for a password."""
    env = {"PATH": launchd_path_env()}
    for key in ("HOME", "USER", "LANG", "SSH_AUTH_SOCK"):
        if base.get(key):
            env[key] = base[key]
    env["NONINTERACTIVE"] = "1"
    return env


def clean_line(raw: bytes) -> str:
    """One output line as a terminal would end up showing it, without escapes, cut short."""
    text = _ANSI.sub("", raw.decode("utf-8", "replace").rstrip("\r\n"))
    return _CONTROL.sub("", text.rsplit("\r", 1)[-1])[:LINE_CHARS]


def _done(ok: bool, exit_code: int | None, seconds: float, error: dict | None,
          row: dict | None) -> dict:
    return {"t": "done", "ok": ok, "exit": exit_code, "seconds": seconds, "error": error,
            "tool": row}


def _refuse(emit: Callable[[dict], None], code: str, exit_code: int = 1, **fields) -> int:
    emit(_done(False, None, 0.0, {"code": code, "message": cliout.message(code, **fields)}, None))
    return exit_code


@contextmanager
def _cancel_on_signals() -> Iterator[threading.Event]:
    """SIGTERM or SIGINT to wm during a run sets the event instead of ending wm at once."""
    cancel = threading.Event()
    if threading.current_thread() is not threading.main_thread():
        yield cancel
        return
    previous = {sig: signal.signal(sig, lambda *_: cancel.set())
                for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield cancel
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _pump(stream, lines: queue.Queue) -> None:
    try:
        for raw in iter(lambda: stream.readline(_READ_LIMIT), b""):
            lines.put(raw)
    finally:
        lines.put(None)


def _signal_group(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _group_alive(pid: int) -> bool:
    try:
        os.killpg(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _follow(proc, emit, cancel: threading.Event, deadline: float) -> tuple[int, str | None]:
    """Stream the child's lines until it exits; stop its process group on a cancel or at the
    deadline, and after a stop return only once no member of the group is left.
    (returncode, None | "cancelled" | "timeout")."""
    lines: queue.Queue = queue.Queue()
    threading.Thread(target=_pump, args=(proc.stdout, lines), daemon=True).start()
    stop = stopped_at = exited_at = None
    killed = eof = False
    while True:
        now = time.monotonic()
        if proc.poll() is not None:
            exited_at = now if exited_at is None else exited_at
            if eof or now - exited_at >= DRAIN_SECONDS:
                break
        if stop is None and (cancel.is_set() or now >= deadline):
            stop, stopped_at = ("cancelled" if cancel.is_set() else "timeout"), now
            _signal_group(proc.pid, signal.SIGTERM)
        elif stop is not None and not killed and now - stopped_at >= KILL_GRACE_SECONDS:
            _signal_group(proc.pid, signal.SIGKILL)
            killed = True
        if eof:
            time.sleep(_POLL_SECONDS)
            continue
        try:
            raw = lines.get(timeout=_POLL_SECONDS)
        except queue.Empty:
            continue
        if raw is None:
            eof = True
        else:
            emit({"t": "line", "text": clean_line(raw)})
    if stop is not None and not killed:
        # The leader is gone, but a member that ignores SIGTERM may still run.
        while _group_alive(proc.pid) and time.monotonic() - stopped_at < KILL_GRACE_SECONDS:
            time.sleep(_POLL_SECONDS)
        _signal_group(proc.pid, signal.SIGKILL)
    return proc.wait(), stop


def _rediscovered(tool_id: str) -> dict:
    return next(row for row in discover() if row["id"] == tool_id)


def _run_locked(tool_id: str, action_id: str, emit, live_sessions, timeout: float, popen,
                resolve) -> int:
    tool = _BY_ID[tool_id]
    rows = {row["id"]: row for row in discover()}
    entry, why = _choose(tool_id, action_id, rows)
    if entry is not None and not why and entry.kind == "copy":
        why = "copy the command and run it in Terminal"
    elif entry is not None and not why and entry.kind == "check":
        why = "it runs as mooring tools prepare cswap"
    if why:
        return _refuse(emit, "no_action", tool=tool.name,
                       action=LABELS.get(action_id, action_id).lower(), why=why)
    if (tool_id, action_id) == ("tmux", "update") and live_sessions() != 0:
        return _refuse(emit, "sessions_live")
    argv = resolve(tool_id, action_id, rows)
    if argv is None:
        return _refuse(emit, "no_action", tool=tool.name, action=LABELS[action_id].lower(),
                       why="its program was not found")
    emit({"t": "start", "tool": tool_id, "action": action_id, "display": entry.display,
          "at": statefile.utc(time.time())})
    started = time.monotonic()
    with _cancel_on_signals() as cancel:
        try:
            proc = popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, env=child_env(os.environ),
                         start_new_session=True)
        except OSError as error:
            emit({"t": "line", "text": f"Cannot start {argv[0]}: {error.strerror or error}"})
            proc = None
        exit_code, stop = _follow(proc, emit, cancel, started + timeout) if proc else (None, None)
        seconds = round(time.monotonic() - started, 1)
        log.info("tool run %s %s: exit %s in %s s", tool_id, action_id, exit_code, seconds)
        error = None
        if stop is not None:
            error = {"code": stop, "message": cliout.message(stop, command=entry.display,
                                                             seconds=f"{timeout:g}")}
        ok = stop is None and exit_code == 0
        emit(_done(ok, exit_code, seconds, error, _rediscovered(tool_id)))
    return 0 if ok else 1


def run_action(tool_id: str, action_id: str, *, emit: Callable[[dict], None],
               live_sessions: Callable[[], int | None], timeout: float = RUN_TIMEOUT_SECONDS,
               popen=subprocess.Popen, resolve=argv_for) -> int:
    """Run one catalog action, one at a time under `control.lock`; every outcome ends with one
    `done` event. 0 done, 1 refused or failed, 4 busy."""
    if tool_id not in _BY_ID:
        return _refuse(emit, "unknown_tool", tool=tool_id)
    try:
        with control_lock.hold(f"tools run {tool_id} {action_id}",
                               wait=control_lock.CLAIM_WAIT_SECONDS):
            return _run_locked(tool_id, action_id, emit, live_sessions, timeout, popen, resolve)
    except control_lock.Busy as busy:
        return _refuse(emit, "busy", exit_code=4, **cliout.busy_fields(busy.holder))


def _managername() -> str:
    rc, out = watchdog.run(["launchctl", "managername"], timeout=VERSION_TIMEOUT_SECONDS)
    return out.strip() if rc == 0 else ""


def _failure(code: str, **fields) -> dict:
    return {"v": 1, "ok": False, "error": {"code": code, "message": cliout.message(code, **fields)}}


def locate(tool_id: str) -> str | None:
    """Where discovery finds the tool on this Mac, or None."""
    return _locate(tool_id, Path.home(), launchd_path_env(), watchdog.run)


def find_cswap() -> str | None:
    return locate("cswap")


def prepare_cswap(*, managername: Callable[[], str] = _managername,
                  cswap: Cswap | None = None) -> dict:
    """List cswap's accounts from this login session, giving a Keychain prompt time to be
    answered. Only the console session (`Aqua`) can show such a prompt."""
    if managername() != "Aqua":
        return _failure("not_console")
    if cswap is None:
        path = find_cswap()
        if path is None:
            return _failure("cswap_failed", detail="cswap not installed")
        cswap = Cswap(path, timeout=PREPARE_TIMEOUT_SECONDS)
    try:
        accounts = cswap.list()
    except CswapError as error:
        return _failure("cswap_failed", detail=str(error))
    status = statefile.read_json(paths.status_path()) or {}
    agent_accounts = status.get("accounts")
    read_at = agent_accounts.get("read_at") if isinstance(agent_accounts, dict) else None
    return {"v": 1, "ok": True, "accounts": len(accounts.items), "active": accounts.active,
            "agent_read_at": read_at}


def _live_sessions() -> int | None:
    panes = tmux.list_panes()
    return None if panes is None else len(panes)


def _print_event(event: dict) -> None:
    if event["t"] == "start":
        print(f"$ {event['display']}", flush=True)
    elif event["t"] == "line":
        print(event["text"], flush=True)
    elif event["error"] is not None:
        print(event["error"]["message"], file=sys.stderr)
    elif event["ok"]:
        print(f"Done in {event['seconds']} s")
    elif event["exit"] is None:
        print("Could not start", file=sys.stderr)
    else:
        print(f"Failed (exit {event['exit']}) after {event['seconds']} s", file=sys.stderr)


def _print_rows(rows: list[dict]) -> None:
    for row in rows:
        if row["found"]:
            print(f"{row['name']}: {row['version'] or 'version unknown'} at {row['path']} "
                  f"({row['managed_by']})")
        else:
            print(f"{row['name']}: not found")
        if row["update"] == "available":
            print(f"  Update available: {row['version']} -> {row['latest']['version']}")
        elif row["update"] == "unknown":
            print(f"  Newest version unknown: {row['latest']['error']['message']}"
                  if row["latest"]["error"] else "  Newest version unknown")
        for action in row["actions"]:
            note = f" ({action['unavailable']})" if action["unavailable"] else ""
            print(f"  {action['label']}: {action['display']}{note}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="mooring tools")
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="command")
    run_parser = commands.add_parser("run")
    run_parser.add_argument("tool")
    run_parser.add_argument("action")
    run_parser.add_argument("--json", action="store_true")
    latest_parser = commands.add_parser("latest")
    latest_parser.add_argument("--json", action="store_true")
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("tool", choices=["cswap"])
    prepare_parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    as_json = cliout.json_mode(argv)
    if args.command == "run":
        with cliout.agent_log(log):
            return run_action(args.tool, args.action,
                              emit=cliout.emit_line if as_json else _print_event,
                              live_sessions=_live_sessions, resolve=argv_for)
    if args.command == "prepare":
        answer = prepare_cswap()
        if as_json:
            cliout.emit_line(answer)
        elif answer["ok"]:
            print(f"cswap answered: {answer['accounts']} accounts, active {answer['active']}")
        else:
            print(answer["error"]["message"], file=sys.stderr)
        return 0 if answer["ok"] else 1
    if args.command == "latest":
        with cliout.agent_log(log):
            base = _base_rows(Path.home(), launchd_path_env(), watchdog.run)
            cache = check_latest(base)
            rows = _finish(base, cache)
    else:
        cache = read_latest_cache()
        rows = discover(cache=cache)
    rows = shown(rows)
    if as_json:
        return cliout.emit_ok({"busy": control_lock.holder(),
                               "latest_checked_at": cache["checked_at"] if cache else None,
                               "tools": rows})
    _print_rows(rows)
    return 0
