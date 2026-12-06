import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from tests import contract, fakes
from tests.test_tools import by_id, homebrew_bin, link, prints
from wm_agent import control_lock, paths, tools
from wm_agent.cli import agent_version

REAL_HTTP_GET = tools._http_get

CLAUDE = "https://downloads.claude.ai/claude-code-releases/latest"
PYPI = "https://pypi.org/pypi/claude-swap/json"
GITHUB = "https://api.github.com/repos/astral-sh/uv/releases/latest"
CODEX = "https://registry.npmjs.org/@openai/codex/latest"
HERMES = "https://api.github.com/repos/NousResearch/hermes-agent/releases/latest"
OPENCODE = "https://registry.npmjs.org/@opencode/cli/latest"
AGY = ("https://antigravity-cli-auto-updater-974169037036.us-central1.run.app"
       "/manifests/darwin_arm64.json")


def brew_json(version: str) -> str:
    return json.dumps({"versions": {"stable": version}, "revision": 0})


def brew_url(name: str) -> str:
    return f"https://formulae.brew.sh/api/formula/{name}.json"


def row(tool_id: str, managed_by: str | None, version: str | None = "1.0", found: bool = True):
    tool = tools._BY_ID[tool_id]
    return {"id": tool_id, "name": tool.name, "required": tool.required, "found": found,
            "path": f"/x/{tool_id}" if found else None, "version": version,
            "managed_by": managed_by, "latest": None, "update": None, "actions": []}


def check(rows, answers, monkeypatch):
    fetcher = fakes.LatestFetcher(answers)
    monkeypatch.setattr(tools, "_http_get", fetcher)
    return tools.check_latest(rows), fetcher


@pytest.mark.parametrize(("tool_id", "managed_by", "url", "body", "version"), [
    ("claude", "native", CLAUDE, "2.1.330", "2.1.330"),
    ("cswap", "uv", PYPI, json.dumps({"info": {"version": "1.2.0"}}), "1.2.0"),
    ("tmux", "brew", brew_url("tmux"), brew_json("3.8"), "3.8"),
    ("uv", "brew", brew_url("uv"), brew_json("0.13.9"), "0.13.9"),
    ("gh", "brew", brew_url("gh"), brew_json("2.105.0"), "2.105.0"),
    ("uv", "script", GITHUB, json.dumps({"tag_name": "0.13.9"}), "0.13.9"),
])
def test_each_source_url_and_field(monkeypatch, tool_id, managed_by, url, body, version):
    cache, fetcher = check([row(tool_id, managed_by)], {url: body}, monkeypatch)
    assert [call["url"] for call in fetcher.calls] == [url]
    assert cache["tools"] == {tool_id: {"version": version, "error": None}}


@pytest.mark.parametrize(("tool_id", "managed_by", "url", "body", "version"), [
    ("codex", "native", CODEX,
     json.dumps({"name": "@openai/codex", "version": "0.174.0", "bin": {"codex": "bin/codex.js"}}),
     "0.174.0"),
    ("codex", "brew", CODEX, json.dumps({"version": "0.174.0"}), "0.174.0"),
    ("hermes", "native", HERMES,
     json.dumps({"tag_name": "v0.23.6", "name": "Hermes Agent v0.23.6", "prerelease": False}),
     "0.23.6"),
    ("opencode", "native", OPENCODE,
     json.dumps({"name": "@opencode/cli", "version": "2.4.5", "bin": {"opencode": "x"}}), "2.4.5"),
    ("agy", "script", AGY,
     json.dumps({"version": "1.5.25", "url": "https://storage.googleapis.com/x.tar.gz",
                 "sha512": "ab"}), "1.5.25"),
])
def test_agent_latest_sources_parse(monkeypatch, tool_id, managed_by, url, body, version):
    cache, fetcher = check([row(tool_id, managed_by)], {url: body}, monkeypatch)
    assert [call["url"] for call in fetcher.calls] == [url]
    assert cache["tools"] == {tool_id: {"version": version, "error": None}}


@pytest.mark.parametrize(("tool_id", "url", "body"), [
    ("codex", CODEX, json.dumps({"version": "rust-v0.174.0"})),
    ("hermes", HERMES, json.dumps({"tag_name": "release-0.23.6"})),
    ("hermes", HERMES, json.dumps({"tag_name": "vv0.23.6"})),
    ("agy", AGY, json.dumps({"version": None})),
    ("opencode", OPENCODE, json.dumps({"version": "latest"})),
])
def test_an_agent_answer_that_is_not_a_version_fails(monkeypatch, tool_id, url, body):
    cache, _ = check([row(tool_id, "native")], {url: body}, monkeypatch)
    assert cache["tools"][tool_id]["error"]["code"] == "latest_failed"


@pytest.mark.parametrize(("tool_id", "managed_by", "found"), [
    ("git", "system", True), ("brew", "brew", True), ("gh", "unknown", True),
    ("tmux", "unknown", True), ("cswap", "brew", True), ("gh", None, False),
    ("claude", None, False)])
def test_a_tool_without_a_source_is_not_asked(monkeypatch, tool_id, managed_by, found):
    cache, fetcher = check([row(tool_id, managed_by, found=found)], {}, monkeypatch)
    assert (cache["tools"], fetcher.calls) == ({}, [])


@pytest.mark.parametrize(("older", "newer"), [
    ("3.5", "3.5a"), ("3.5a", "3.6"), ("2.1.330", "2.1.341"), ("2.9", "2.10"),
    ("0.29.0", "1.2.0"), ("3.5", "3.5.1")])
def test_version_key_order(older, newer):
    assert tools.version_key(older) < tools.version_key(newer)


@pytest.mark.parametrize(("same", "other"), [("3.5_1", "3.5"), ("3.5.0", "3.5"), ("3.5_2", "3.5_1")])
def test_version_key_equal(same, other):
    assert tools.version_key(same) == tools.version_key(other)


@pytest.mark.parametrize("garbage", [None, "", "abc", "v2.1", "3.5.x", "3.5ab", "2.1 beta", "-1"])
def test_version_key_garbage_is_none(garbage):
    assert tools.version_key(garbage) is None


def cache_of(**entries):
    return {"v": 1, "checked_at": "2026-11-22T10:00:00Z",
            "tools": {tool_id: {"version": version, "error": error}
                      for tool_id, (version, error) in entries.items()}}


def test_update_values():
    failure = {"code": "latest_failed", "message": "Could not check uv: no answer"}
    rows = [row("claude", "native", "2.1.350"), row("cswap", "uv", "0.29.0"),
            row("tmux", "brew", "3.8"), row("uv", "script", "0.12.23"),
            row("gh", "brew", "weird"), row("git", "system", "2.50.1"),
            row("brew", "brew", "7.0")]
    tools.apply_latest(rows, cache_of(claude=("2.1.341", None), cswap=("1.2.0", None),
                                      tmux=("3.8", None), uv=(None, failure),
                                      gh=("2.105.0", None), git=("2.54.0", None)))
    got = {r["id"]: (r["update"], r["latest"]) for r in rows}
    stamp = "2026-11-22T10:00:00Z"
    assert got["claude"] == ("current", {"version": "2.1.341", "checked_at": stamp, "error": None})
    assert got["cswap"][0] == "available"
    assert got["tmux"][0] == "current"
    assert got["uv"] == ("unknown", {"version": None, "checked_at": stamp, "error": failure})
    assert got["gh"][0] == "unknown"
    assert got["git"] == (None, None)
    assert got["brew"] == (None, None)
    tools.apply_latest(rows, None)
    assert {(r["update"], r["latest"]) for r in rows} == {(None, None)}


def test_an_entry_missing_from_the_cache_is_null():
    rows = [row("tmux", "brew", "3.6")]
    tools.apply_latest(rows, cache_of(claude=("2.1.341", None)))
    assert (rows[0]["update"], rows[0]["latest"]) == (None, None)


def test_one_failing_source_leaves_the_others(monkeypatch):
    rows = [row("tmux", "brew"), row("gh", "brew"), row("cswap", "uv")]
    cache, _ = check(rows, {brew_url("tmux"): brew_json("3.8"),
                            brew_url("gh"): urllib.error.URLError("offline"),
                            PYPI: json.dumps({"info": {"version": "1.2.0"}})}, monkeypatch)
    assert cache["tools"]["tmux"] == {"version": "3.8", "error": None}
    assert cache["tools"]["cswap"] == {"version": "1.2.0", "error": None}
    assert cache["tools"]["gh"] == {"version": None, "error": {
        "code": "latest_failed", "message": "Could not check GitHub CLI: no answer"}}


@pytest.mark.parametrize("body", [
    b"x" * (tools.LATEST_LIMIT_BYTES + 1),
    b"<html>not json</html>",
    json.dumps({"versions": {"stable": "latest"}}).encode(),
    json.dumps({"versions": {"stable": "3.8 (beta)"}}).encode(),
    json.dumps({"versions": {"stable": 3.8}}).encode(),
    json.dumps({"versions": {}}).encode(),
    json.dumps(["3.8"]).encode(),
    b"\xff\xfe",
], ids=["over-2mb", "not-json", "bad-version", "version-with-text", "number", "no-field",
        "list", "not-utf8"])
def test_answer_over_2mb_or_not_json_or_bad_version_is_latest_failed(monkeypatch, body):
    cache, _ = check([row("tmux", "brew")], {brew_url("tmux"): body}, monkeypatch)
    assert cache["tools"]["tmux"] == {"version": None, "error": {
        "code": "latest_failed", "message": "Could not check tmux: unexpected answer"}}


def test_a_json_answer_just_under_the_cap_is_read(monkeypatch):
    padding = "x" * (tools.LATEST_LIMIT_BYTES - 100)
    body = json.dumps({"pad": padding, "versions": {"stable": "3.8"}})
    cache, _ = check([row("tmux", "brew")], {brew_url("tmux"): body}, monkeypatch)
    assert cache["tools"]["tmux"]["version"] == "3.8"


@pytest.mark.parametrize(("body", "version"), [("2.1.341", "2.1.341"), ("  2.1.341\n", "2.1.341"),
                                               ("2.1.341\r\n", "2.1.341")])
def test_claude_channel_is_plain_text_stripped(monkeypatch, body, version):
    cache, _ = check([row("claude", "native")], {CLAUDE: body}, monkeypatch)
    assert cache["tools"]["claude"] == {"version": version, "error": None}


@pytest.mark.parametrize("body", ['{"version": "2.1.341"}', "2.1.341\nmore", "", "latest"])
def test_claude_channel_that_is_not_a_bare_version_fails(monkeypatch, body):
    cache, _ = check([row("claude", "native")], {CLAUDE: body}, monkeypatch)
    assert cache["tools"]["claude"]["error"]["code"] == "latest_failed"


def test_https_only_and_the_user_agent(monkeypatch):
    assert all(source.url.startswith("https://") for source in tools.LATEST_SOURCES.values())
    sent = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        pending = b"3.8"

        def read1(self, count):
            chunk, self.pending = self.pending[:count], self.pending[count:]
            return chunk

    def fake_open(self, request, data=None, timeout=None):
        sent.append((request, timeout))
        return Answer()

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)
    body = REAL_HTTP_GET("https://example.test/v", user_agent=f"tether/{agent_version()}",
                         timeout=5.0, limit=10)
    request, timeout = sent[0]
    assert (body, timeout) == (b"3.8", 5.0)
    assert request.get_header("User-agent") == f"tether/{agent_version()}"
    assert set(request.headers) == {"User-agent"}
    with pytest.raises(ValueError, match="not https"):
        REAL_HTTP_GET("http://example.test/v", user_agent="x", timeout=5.0, limit=10)
    with pytest.raises(ValueError, match="too large"):
        REAL_HTTP_GET("https://example.test/v", user_agent="x", timeout=5.0, limit=2)
    assert len(sent) == 2


def test_a_redirect_away_from_https_is_refused():
    handler = tools._HttpsOnly()
    request = urllib.request.Request("https://example.test/a")
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(request, None, 302, "Found", {}, "http://example.test/b")
    assert handler.redirect_request(request, None, 302, "Found", {},
                                    "https://example.test/b") is not None


def test_the_request_carries_the_agent_version(monkeypatch):
    _, fetcher = check([row("tmux", "brew")], {brew_url("tmux"): brew_json("3.8")}, monkeypatch)
    assert fetcher.calls[0]["user_agent"] == f"tether/{agent_version()}"
    assert re.fullmatch(r"tether/\S+", fetcher.calls[0]["user_agent"])


def test_fetches_run_in_parallel_with_5s_each(monkeypatch):
    rows = [row("claude", "native"), row("cswap", "uv"), row("tmux", "brew"), row("gh", "brew"),
            row("uv", "script")]
    gate = threading.Barrier(len(rows), timeout=3)

    def meet(url):
        gate.wait()
        return {CLAUDE: "2.1.341", PYPI: json.dumps({"info": {"version": "1.2.0"}}),
                brew_url("tmux"): brew_json("3.8"), brew_url("gh"): brew_json("2.105.0"),
                GITHUB: json.dumps({"tag_name": "0.13.9"})}[url]

    answers = dict.fromkeys([CLAUDE, PYPI, brew_url("tmux"), brew_url("gh"), GITHUB], meet)
    cache, fetcher = check(rows, answers, monkeypatch)
    assert all(entry["error"] is None for entry in cache["tools"].values())
    assert {call["timeout"] for call in fetcher.calls} == {5.0}
    assert {call["limit"] for call in fetcher.calls} == {2 * 1024 * 1024}


def a_brew_mac(agent_env, monkeypatch, *, gh="gh version 2.102.0 (2026-09-30)"):
    """The Mac of the contract's `tools latest` example: Homebrew tools in a scratch bin."""
    monkeypatch.setattr(tools, "BREW_PREFIXES", (os.path.realpath(homebrew_bin(agent_env)) + "/",))
    home, brew_bin = agent_env.home, homebrew_bin(agent_env)
    versions = home / ".local" / "share" / "claude" / "versions"
    link(home / ".local" / "bin" / "claude", prints(versions / "2.1.330", "never run"))
    cswap = prints(home / ".local" / "share" / "uv" / "tools" / "claude-swap" / "bin" / "cswap",
                   "cswap 0.29.0")
    link(home / ".local" / "bin" / "cswap", cswap)
    prints(brew_bin / "brew", "Homebrew 7.0.15")
    prints(brew_bin / "tmux", "tmux 3.8")
    prints(brew_bin / "uv", "uv 0.13.9 (Homebrew 2026-11-17 aarch64-apple-darwin)")
    prints(brew_bin / "gh", gh)
    release = prints(home / ".codex" / "packages" / "standalone" / "releases" / "0.173.0" / "codex",
                     "codex-cli 0.173.0")
    link(home / ".local" / "bin" / "codex", release)


ALL_ANSWERS = {CLAUDE: "2.1.330\n", PYPI: json.dumps({"info": {"version": "1.2.0"}}),
               CODEX: json.dumps({"name": "@openai/codex", "version": "0.174.0"}),
               brew_url("tmux"): brew_json("3.8"), brew_url("uv"): brew_json("0.13.9"),
               brew_url("gh"): brew_json("2.105.0")}


def test_latest_answer_matches_the_contract(agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    monkeypatch.setattr(tools, "_http_get", fakes.LatestFetcher(ALL_ANSWERS))
    fixture = contract.load("wm-tools-latest-v1.json")
    assert tools.main(["latest", "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    contract.assert_shape(answer, fixture)
    assert answer["busy"] is None
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", answer["latest_checked_at"])
    rows, expected = by_id(answer["tools"]), by_id(fixture["tools"])
    assert list(rows) == list(expected)
    for tool_id, want in expected.items():
        got = rows[tool_id]
        assert got["update"] == want["update"], tool_id
        assert got["actions"] == want["actions"], tool_id
        assert (got["latest"] and got["latest"]["version"]) == (
            want["latest"] and want["latest"]["version"]), tool_id
        if tool_id != "git":  # git is the scratch fake, not a system install
            assert (got["found"], got["version"], got["managed_by"]) == (
                want["found"], want["version"], want["managed_by"]), tool_id
    assert rows["gh"]["latest"]["checked_at"] == answer["latest_checked_at"]


def test_tools_answer_matches_the_contract(agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    monkeypatch.setattr(tools, "_http_get", fakes.LatestFetcher(ALL_ANSWERS))
    assert tools.main(["latest", "--json"]) == 0
    checked = json.loads(capsys.readouterr().out)
    assert tools.main(["--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    contract.assert_shape(answer, contract.load("wm-tools-v1.json"))
    assert answer["tools"] == checked["tools"]
    assert answer["latest_checked_at"] == checked["latest_checked_at"]
    assert {r["id"]: r["update"] for r in answer["tools"]} == {
        "claude": "current", "codex": "available", "hermes": None, "agy": None, "opencode": None,
        "cswap": "available", "tmux": "current", "uv": "current", "git": None,
        "gh": "available", "brew": None}


def test_a_failure_shows_in_the_row_as_the_contract_has_it(agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    answers = {**ALL_ANSWERS, brew_url("uv"): b"<html>"}
    monkeypatch.setattr(tools, "_http_get", fakes.LatestFetcher(answers))
    assert tools.main(["latest", "--json"]) == 0
    uv = by_id(json.loads(capsys.readouterr().out)["tools"])["uv"]
    want = by_id(contract.load("wm-tools-v1.json")["tools"])["uv"]["latest"]
    assert uv["update"] == "unknown"
    assert uv["latest"]["error"] == want["error"]
    assert uv["latest"]["version"] is None


def test_cache_written_atomic_0600_and_read_without_network(agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    monkeypatch.setattr(tools, "_http_get", fakes.LatestFetcher(ALL_ANSWERS))
    assert tools.main(["latest", "--json"]) == 0
    capsys.readouterr()
    path = paths.tools_latest_path()
    assert path == agent_env.state_dir / "tools-latest.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")] == []
    written = json.loads(path.read_text())
    assert written["v"] == 1
    assert written["tools"]["gh"] == {"version": "2.105.0", "error": None}
    assert set(written["tools"]) == {"claude", "codex", "cswap", "tmux", "uv", "gh"}
    refused = fakes.LatestFetcher()
    monkeypatch.setattr(tools, "_http_get", refused)
    assert tools.main(["--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["latest_checked_at"] == written["checked_at"]
    assert refused.calls == []


@pytest.mark.parametrize("content", ["not json", "[]", '{"v": 2, "checked_at": "x", "tools": {}}',
                                     '{"v": 1, "tools": {}}', '{"v": 1, "checked_at": "x"}'])
def test_unreadable_cache_is_absent(agent_env, monkeypatch, capsys, content):
    a_brew_mac(agent_env, monkeypatch)
    agent_env.state_dir.mkdir(parents=True, exist_ok=True)
    paths.tools_latest_path().write_text(content)
    assert tools.main(["--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["latest_checked_at"] is None
    assert {(r["latest"], r["update"]) for r in answer["tools"]} == {(None, None)}


def test_a_cache_that_is_a_directory_is_absent(agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    paths.tools_latest_path().mkdir(parents=True)
    assert tools.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["latest_checked_at"] is None


def test_gh_update_entry_runs_brew_upgrade_gh(agent_env, monkeypatch):
    a_brew_mac(agent_env, monkeypatch)
    rows = by_id(tools.discover())
    argv = tools.argv_for("gh", "update", rows)
    assert argv == [str(homebrew_bin(agent_env) / "brew"), "upgrade", "gh"]
    update = next(a for a in rows["gh"]["actions"] if a["id"] == "update")
    assert (update["runnable"], update["display"]) == (True, "brew upgrade gh")


def test_update_needs_a_runnable_action(agent_env, monkeypatch):
    npm_claude = prints(agent_env.home / ".claude" / "local" / "claude", "2.1.330 (Claude Code)")
    assert npm_claude.exists()
    cache = cache_of(claude=("2.1.341", None))
    claude = by_id(tools.discover(cache=cache))["claude"]
    assert (claude["managed_by"], claude["update"]) == ("unknown", "available")
    update = next(a for a in claude["actions"] if a["id"] == "update")
    assert (update["runnable"], update["unavailable"]) == (
        False, "it was not installed by the Claude Code installer")
    assert tools.argv_for("claude", "update", {"claude": claude}) is None
    without = by_id(tools.discover(cache=cache_of(claude=("2.1.330", None))))["claude"]
    assert [a["id"] for a in without["actions"]] == ["signin"]


def test_latest_takes_no_control_lock(agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    monkeypatch.setattr(tools, "_http_get", fakes.LatestFetcher(ALL_ANSWERS))
    with control_lock.hold("restart"):
        assert tools.main(["latest", "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["busy"]["action"] == "restart"
    assert by_id(answer["tools"])["gh"]["update"] == "available"


def test_latest_prints_plain_lines(agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    answers = {**ALL_ANSWERS, brew_url("uv"): b"<html>"}
    monkeypatch.setattr(tools, "_http_get", fakes.LatestFetcher(answers))
    assert tools.main(["latest"]) == 0
    out = capsys.readouterr().out
    assert "Update available: 0.29.0 -> 1.2.0" in out
    assert "Update available: 2.102.0 -> 2.105.0" in out
    assert "Newest version unknown: Could not check uv: unexpected answer" in out


def test_a_source_that_outlasts_the_limit_is_no_answer(monkeypatch):
    monkeypatch.setattr(tools, "LATEST_TIMEOUT_SECONDS", 0.3)
    release = threading.Event()
    answers = {brew_url("tmux"): lambda _: release.wait(5) and brew_json("3.8"),
               brew_url("gh"): brew_json("2.105.0")}
    started = time.monotonic()
    try:
        cache, _ = check([row("tmux", "brew"), row("gh", "brew")], answers, monkeypatch)
        took = time.monotonic() - started
    finally:
        release.set()
    assert took < 2
    assert cache["tools"]["tmux"]["error"]["message"] == "Could not check tmux: no answer"
    assert cache["tools"]["gh"] == {"version": "2.105.0", "error": None}


def test_an_unwritable_cache_still_answers(agent_env, monkeypatch, capsys, caplog):
    a_brew_mac(agent_env, monkeypatch)
    monkeypatch.setattr(tools, "_http_get", fakes.LatestFetcher(ALL_ANSWERS))
    agent_env.state_dir.mkdir(parents=True)
    agent_env.state_dir.chmod(0o500)
    try:
        with caplog.at_level("WARNING", logger="wm.tools"):
            assert tools.main(["latest", "--json"]) == 0
    finally:
        agent_env.state_dir.chmod(0o700)
    answer = json.loads(capsys.readouterr().out)
    assert by_id(answer["tools"])["gh"]["update"] == "available"
    assert not paths.tools_latest_path().exists()
    assert [r.getMessage() for r in caplog.records if r.name == "wm.tools"][-1] == (
        "tools latest: cannot write the cache (PermissionError)")
    assert str(agent_env.state_dir) not in caplog.text


def test_a_slow_drip_answer_stops_at_the_deadline(monkeypatch):
    class Drip:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read1(self, count):
            time.sleep(0.1)
            return b"1"

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", lambda *a, **k: Drip())
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        REAL_HTTP_GET("https://example.test/v", user_agent="x", timeout=0.3, limit=1000)
    assert time.monotonic() - started < 1.5


def test_the_process_exits_on_time_when_a_source_stalls(tmp_path):
    script = tmp_path / "stall.py"
    script.write_text(
        "import sys, time\n"
        "from wm_agent import tools\n"
        "tools.LATEST_TIMEOUT_SECONDS = 0.5\n"
        "tools._http_get = lambda *a, **k: time.sleep(60)\n"
        "row = {'id': 'tmux', 'name': 'tmux', 'found': True, 'managed_by': 'brew'}\n"
        "cache = tools.check_latest([row])\n"
        "print(cache['tools']['tmux']['error']['message'])\n")
    env = {**os.environ, "WM_STATE_DIR": str(tmp_path / "state")}
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-I", str(script)], env=env, capture_output=True,
                          text=True, timeout=6, cwd=tmp_path, check=False)
    assert time.monotonic() - started < 6
    assert done.stdout.strip() == "Could not check tmux: no answer", done.stderr


def test_a_late_tool_check_never_changes_the_printed_answer(monkeypatch):
    monkeypatch.setattr(tools, "LATEST_TIMEOUT_SECONDS", 0.2)
    answers = {brew_url("tmux"): lambda _: time.sleep(0.4) or brew_json("3.8")}
    cache, _ = check([row("tmux", "brew")], answers, monkeypatch)
    snapshot = json.dumps(cache)
    time.sleep(0.6)
    assert json.dumps(cache) == snapshot
    assert cache["tools"]["tmux"]["error"]["message"] == "Could not check tmux: no answer"
    assert json.loads(paths.tools_latest_path().read_text())["tools"]["tmux"]["version"] is None
