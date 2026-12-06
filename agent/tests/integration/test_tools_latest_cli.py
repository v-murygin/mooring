"""`tether tools latest` through the CLI and the agent's real HTTPS client, with the internet
replaced by a fake transport under urllib: what is asked, what the answer and the cache say, and
that `tether tools` then reads the cache without asking again."""
import email.message
import io
import json
import stat
import urllib.error
import urllib.request
import urllib.response

from tests import contract
from tests.test_tools import by_id
from tests.test_tools_latest import ALL_ANSWERS, a_brew_mac, brew_url
from wm_agent import cli, paths, tools

REAL_HTTP_GET = tools._http_get
REAL_BUILD_OPENER = urllib.request.build_opener


class FakeInternet:
    """Answers HTTPS requests by URL with `(status, body)`; a 3xx body is the Location. A plain
    HTTP request is recorded and refused, never sent."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.requests: list[dict] = []
        self.plain_http: list[str] = []

    def install(self, monkeypatch) -> None:
        internet = self

        class Transport(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
            def https_open(self, request):
                internet.requests.append({"url": request.full_url,
                                          "headers": dict(request.header_items())})
                status, body = internet.answers[request.full_url]
                headers = email.message.Message()
                if 300 <= status < 400:
                    headers["Location"], body = body, b""
                answer = urllib.response.addinfourl(
                    io.BytesIO(body.encode() if isinstance(body, str) else body), headers,
                    request.full_url, status)
                answer.msg = "fake"
                return answer

            def http_open(self, request):
                internet.plain_http.append(request.full_url)
                raise urllib.error.URLError("plain http is not faked")

        monkeypatch.setattr(tools, "_http_get", REAL_HTTP_GET)
        monkeypatch.setattr(urllib.request, "build_opener",
                            lambda *handlers: REAL_BUILD_OPENER(*handlers, Transport))


def ok(answers: dict) -> dict:
    return {url: (200, body) for url, body in answers.items()}


def tether_json(capsys, *argv: str) -> dict:
    assert cli.main([*argv, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_tools_latest_asks_each_source_once_and_tools_then_reads_the_cache(
        agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    internet = FakeInternet(ok(ALL_ANSWERS))
    internet.install(monkeypatch)

    answer = tether_json(capsys, "tools", "latest")
    fixture = contract.load("wm-tools-latest-v1.json")
    contract.assert_shape(answer, fixture)
    rows, expected = by_id(answer["tools"]), by_id(fixture["tools"])
    assert {i: r["update"] for i, r in rows.items()} == {
        i: r["update"] for i, r in expected.items()}
    assert {i: r["latest"] and r["latest"]["version"] for i, r in rows.items()} == {
        i: r["latest"] and r["latest"]["version"] for i, r in expected.items()}
    assert {i: r["actions"] for i, r in rows.items() if i != "git"} == {
        i: r["actions"] for i, r in expected.items() if i != "git"}

    assert sorted(r["url"] for r in internet.requests) == sorted(ALL_ANSWERS)
    assert internet.plain_http == []
    for request in internet.requests:
        assert request["headers"] == {"User-agent": f"tether/{cli.agent_version()}",
                                      "Host": request["url"].split("/")[2]}, request["url"]
    cache = paths.tools_latest_path()
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    assert json.loads(cache.read_text())["checked_at"] == answer["latest_checked_at"]

    internet.requests.clear()
    listed = tether_json(capsys, "tools")
    contract.assert_shape(listed, contract.load("wm-tools-v1.json"))
    assert internet.requests == []
    assert listed["tools"] == answer["tools"]
    assert listed["latest_checked_at"] == answer["latest_checked_at"]
    assert cli.main(["tools"]) == 0
    assert "  Update available: 2.102.0 -> 2.105.0" in capsys.readouterr().out.splitlines()
    assert internet.requests == []


def test_a_refusing_redirecting_or_odd_source_is_unknown_for_its_own_tool_only(
        agent_env, monkeypatch, capsys):
    a_brew_mac(agent_env, monkeypatch)
    answers = ok(ALL_ANSWERS)
    answers[brew_url("gh")] = (403, '{"message": "API rate limit exceeded"}')
    answers[brew_url("uv")] = (302, brew_url("uv").replace("https://", "http://"))
    answers[brew_url("tmux")] = (200, b"0" * (tools.LATEST_LIMIT_BYTES + 1))
    answers["https://pypi.org/pypi/claude-swap/json"] = (200, '{"info": {"version": "latest"}}')
    internet = FakeInternet(answers)
    internet.install(monkeypatch)

    rows = by_id(tether_json(capsys, "tools", "latest")["tools"])
    assert internet.plain_http == []
    assert {i: (r["update"], r["latest"] and r["latest"]["error"] and
                r["latest"]["error"]["message"]) for i, r in rows.items()} == {
        "claude": ("current", None),
        "cswap": ("unknown", "Could not check cswap (claude-swap): unexpected answer"),
        "tmux": ("unknown", "Could not check tmux: unexpected answer"),
        "uv": ("unknown", "Could not check uv: no answer"),
        "git": (None, None),
        "gh": ("unknown", "Could not check GitHub CLI: no answer"),
        "brew": (None, None), "codex": ("available", None), "hermes": (None, None),
        "agy": (None, None), "opencode": (None, None)}
    for tool_id in ("cswap", "tmux", "uv", "gh"):
        assert rows[tool_id]["latest"]["version"] is None
        assert rows[tool_id]["latest"]["error"]["code"] == "latest_failed"
