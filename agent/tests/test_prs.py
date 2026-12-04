"""A session's pull request read with gh: the summary sent to core and the reader that finds
each live pane's branch. gh is a scripted fake; the repositories are scratch ones."""
import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from wm_agent import prs
from wm_agent.tmux import PaneInfo

URL = "https://github.com/o/r/pull/7"
PASSED = {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}


def raw(**over) -> dict:
    item = {"number": 7, "url": URL, "state": "OPEN", "isDraft": False,
            "mergeable": "MERGEABLE", "reviewDecision": "", "statusCheckRollup": [PASSED]}
    item.update(over)
    return item


def test_summarize_open_passing():
    assert prs.summarize(raw()) == {"number": 7, "url": URL, "state": "open",
                                    "checks": "passing", "conflict": False, "review": "none"}


@pytest.mark.parametrize("rollup, checks", [
    ([{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": c}], "failing")
    for c in ("FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE")
] + [
    ([{"__typename": "StatusContext", "state": s}], "failing") for s in ("ERROR", "FAILURE")
] + [
    ([{"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""}], "pending"),
    ([{"__typename": "StatusContext", "state": "PENDING"}], "pending"),
    ([{"__typename": "StatusContext", "state": "EXPECTED"}], "pending"),
    ([{"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""},
      {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}], "failing"),
    ([{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"},
      {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "NEUTRAL"},
      {"__typename": "StatusContext", "state": "SUCCESS"}], "passing"),
    ([], "none"),
    (None, "none"),
])
def test_summarize_checks(rollup, checks):
    assert prs.summarize(raw(statusCheckRollup=rollup))["checks"] == checks


def test_summarize_state_review_conflict():
    assert prs.summarize(raw(isDraft=True))["state"] == "draft"
    assert prs.summarize(raw(state="MERGED"))["state"] == "merged"
    assert prs.summarize(raw(state="CLOSED"))["state"] == "closed"
    assert prs.summarize(raw(reviewDecision="CHANGES_REQUESTED"))["review"] == "changes_requested"
    assert prs.summarize(raw(reviewDecision="REVIEW_REQUIRED"))["review"] == "required"
    assert prs.summarize(raw(reviewDecision="APPROVED"))["review"] == "approved"
    assert prs.summarize(raw(reviewDecision=None))["review"] == "none"
    assert prs.summarize(raw(mergeable="CONFLICTING"))["conflict"] is True
    assert prs.summarize(raw(mergeable="UNKNOWN"))["conflict"] is False


@pytest.mark.parametrize("over", [
    {"url": "https://github.com/" + "x" * 282}, {"url": "http://github.com/o/r/pull/7"},
    {"number": 0}, {"number": "7"}, {"number": True}, {"state": "WEIRD"},
])
def test_summarize_refuses_unsendable(over):
    assert len("https://github.com/" + "x" * 282) == 301
    assert prs.summarize(raw(**over)) is None


# --- the reader ----------------------------------------------------------------------------

_GH = '''#!{python}
import json, os, sys
with open({log!r}, "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
script = json.load(open({script!r}))
answer = script["auth"] if sys.argv[1:2] == ["auth"] else script["list"]
sys.stdout.write(answer.get("out", ""))
sys.exit(answer.get("exit", 0))
'''


class FakeGh:
    def __init__(self, tmp_path: Path):
        self.path = tmp_path / "gh-bin" / "gh"
        self.path.parent.mkdir()
        self.log = tmp_path / "gh.log"
        self.script = tmp_path / "gh.json"
        self.set(auth_exit=0, out=json.dumps([raw()]))
        self.path.write_text(_GH.format(python=sys.executable, log=str(self.log),
                                        script=str(self.script)))
        self.path.chmod(self.path.stat().st_mode | stat.S_IXUSR)

    def set(self, *, auth_exit: int = 0, out: str = "[]", exit: int = 0) -> None:
        self.script.write_text(json.dumps({"auth": {"exit": auth_exit},
                                           "list": {"out": out, "exit": exit}}))

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def lists(self) -> list[dict]:
        return [c for c in self.calls() if c["argv"][:1] == ["pr"]]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def repo(path: Path, branch: str = "feat/x") -> Path:
    path.mkdir(parents=True)
    for args in (["init", "-q", "-b", branch], ["commit", "-q", "--allow-empty", "-m", "first"]):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=path, check=True)
    return path


def pane(session_id: int, cwd: Path | None, dead: bool = False) -> PaneInfo:
    return PaneInfo(session_id, dead, None, None, 100 + session_id, 0,
                    cwd=None if cwd is None else str(cwd))


@pytest.fixture
def gh(tmp_path) -> FakeGh:
    return FakeGh(tmp_path)


def test_read_uses_the_branch_of_the_pane_folder(gh, tmp_path):
    top = repo(tmp_path / "r")
    (top / "sub").mkdir()
    got = prs.PrReader(gh=str(gh.path)).read([pane(5, top / "sub")])
    assert got == {5: prs.summarize(raw())}
    [call] = gh.lists()
    assert call["argv"] == ["pr", "list", "--head", "feat/x", "--state", "all", "--limit", "5",
                            "--json", ("number,url,state,isDraft,mergeable,reviewDecision,"
                                       "statusCheckRollup,isCrossRepository")]
    assert Path(call["cwd"]).resolve() == top.resolve()


def test_read_no_pr_is_none(gh, tmp_path):
    gh.set(out="[]")
    assert prs.PrReader(gh=str(gh.path)).read([pane(5, repo(tmp_path / "r"))]) == {5: None}


def test_read_an_unsendable_pr_is_none(gh, tmp_path):
    gh.set(out=json.dumps([raw(url="http://x")]))
    assert prs.PrReader(gh=str(gh.path)).read([pane(5, repo(tmp_path / "r"))]) == {5: None}


def test_read_skips_failures(gh, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    detached = repo(tmp_path / "d")
    subprocess.run(["git", "checkout", "-q", "--detach"], cwd=detached, check=True)
    broken = repo(tmp_path / "b", "other")
    reader = prs.PrReader(gh=str(gh.path))
    assert reader.read([pane(1, plain), pane(2, detached), pane(3, None),
                        pane(4, repo(tmp_path / "dead"), dead=True)]) == {}
    assert gh.lists() == []
    gh.set(out="not json")
    assert reader.read([pane(5, broken)]) == {}
    gh.set(out="[]", exit=1)
    assert reader.read([pane(5, broken)]) == {}


def test_read_shares_one_lookup(gh, tmp_path):
    top = repo(tmp_path / "r")
    (top / "a").mkdir()
    got = prs.PrReader(gh=str(gh.path)).read([pane(5, top), pane(6, top / "a")])
    assert got == {5: prs.summarize(raw()), 6: prs.summarize(raw())}
    assert len(gh.lists()) == 1


def test_read_without_gh(tmp_path, monkeypatch):
    top = repo(tmp_path / "r")
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert prs.PrReader().read([pane(5, top)]) == {}


def test_read_signed_out_rechecks_after_a_while(gh, tmp_path):
    clock = Clock()
    top = repo(tmp_path / "r")
    gh.set(auth_exit=1, out=json.dumps([raw()]))
    reader = prs.PrReader(gh=str(gh.path), monotonic=clock)
    assert reader.read([pane(5, top)]) == {}
    gh.set(auth_exit=0, out=json.dumps([raw()]))
    clock.t += prs.AUTH_RECHECK_SECONDS - 1
    assert reader.read([pane(5, top)]) == {}
    assert len([c for c in gh.calls() if c["argv"][:1] == ["auth"]]) == 1
    clock.t += 1
    assert reader.read([pane(5, top)]) == {5: prs.summarize(raw())}


def test_read_unknown_mergeable_keeps_the_last_known_conflict(gh, tmp_path):
    top = repo(tmp_path / "r")
    reader = prs.PrReader(gh=str(gh.path))
    gh.set(out=json.dumps([raw(mergeable="UNKNOWN")]))
    assert reader.read([pane(5, top)])[5]["conflict"] is False      # nothing known yet
    gh.set(out=json.dumps([raw(mergeable="CONFLICTING")]))
    assert reader.read([pane(5, top)])[5]["conflict"] is True
    gh.set(out=json.dumps([raw(mergeable="UNKNOWN")]))
    assert reader.read([pane(5, top)])[5]["conflict"] is True       # GitHub still computing
    gh.set(out=json.dumps([raw(mergeable="MERGEABLE")]))
    assert reader.read([pane(5, top)])[5]["conflict"] is False


def test_read_skips_pull_requests_from_forks(gh, tmp_path):
    top = repo(tmp_path / "r")
    fork = raw(number=9, url="https://github.com/o/r/pull/9", isCrossRepository=True)
    own = raw(isCrossRepository=False)
    gh.set(out=json.dumps([fork, own]))
    assert prs.PrReader(gh=str(gh.path)).read([pane(5, top)]) == {5: prs.summarize(own)}
    gh.set(out=json.dumps([fork]))
    assert prs.PrReader(gh=str(gh.path)).read([pane(5, top)]) == {5: None}


@pytest.mark.parametrize("branch", ["main", "master", "develop", "dev"])
def test_read_main_and_integration_branches_have_no_pr(gh, tmp_path, branch):
    assert prs.PrReader(gh=str(gh.path)).read([pane(5, repo(tmp_path / "r", branch))]) == {5: None}
    assert gh.lists() == []


def test_read_the_default_branch_has_no_pr(gh, tmp_path):
    top = repo(tmp_path / "r", "trunk")
    subprocess.run(["git", "update-ref", "refs/remotes/origin/trunk", "HEAD"], cwd=top, check=True)
    subprocess.run(["git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk"],
                   cwd=top, check=True)
    assert prs.PrReader(gh=str(gh.path)).read([pane(5, top)]) == {5: None}
    assert gh.lists() == []


def test_signed_in_is_checked_for_github_com_only(gh, tmp_path):
    prs.PrReader(gh=str(gh.path)).read([pane(5, repo(tmp_path / "r"))])
    [auth] = [c for c in gh.calls() if c["argv"][:1] == ["auth"]]
    assert auth["argv"] == ["auth", "status", "--hostname", "github.com"]
