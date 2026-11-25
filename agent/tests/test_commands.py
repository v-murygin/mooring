"""The six command handlers. Session tests run a real tmux on this run's socket
with a fake `claude` (in `$HOME/.local/bin`, which the launch spec's PATH names
first) and a fake `cswap` that append to ONE log, so their order is visible."""
import json
import os
import signal
import stat
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from tests.realtmux import read_log, use_real_tmux, wait_for
from tests.test_daemon import Clock as DaemonClock
from tests.test_daemon import FakeForwarder, make_daemon, spool_lines
from tests.test_gitinfo import commit_all, git, make_repo
from wm_agent import pane as pane_mod
from wm_agent import paths, tmux, worktrees
from wm_agent.claude_paths import project_dir_for
from wm_agent.commands import CommandContext, make_handlers
from wm_agent.config import DEFAULT_MODELS, AgentConfig
from wm_agent.cswap import Cswap
from wm_agent.install import launchd_path_env
from wm_agent.launch import SESSION_SCOPED
from wm_agent.session_map import Entry, SessionMap
from wm_agent.tmux import PaneInfo, TmuxRefused

# What the fake claude records of its environment.
_ENV_NAMES = ("WM_SESSION_ID", "WM_SPOOL", "PATH", "CLAUDE_CODE_ENABLE_TODO_TOOLS",
              "ANTHROPIC_BASE_URL", *SESSION_SCOPED)

_FAKE_CLAUDE = '''#!{python}
import json, os, sys, time
record = {{"name": "claude", "argv": [os.path.basename(sys.argv[0]), *sys.argv[1:]],
          "pid": os.getpid(), "cwd": os.getcwd(),
          "env": {{k: os.environ.get(k) for k in {names!r}}}}}
with open({log!r}, "a") as log:
    log.write(json.dumps(record) + "\\n")
time.sleep(60)
'''

_FAKE_CSWAP = '''#!{python}
import json, os, sys
with open({log!r}, "a") as log:
    log.write(json.dumps({{"name": "cswap", "argv": sys.argv[1:], "pid": os.getpid()}}) + "\\n")
if sys.argv[1:3] == ["list", "--json"]:
    active = int(os.environ["WM_FAKE_CSWAP_ACTIVE"])
    rows = [{{"number": n, "email": f"{{n}}@example.com", "active": n == active, "usage": None}}
            for n in (1, 2, 3)]
    print(json.dumps({{"schemaVersion": 1, "activeAccountNumber": active, "accounts": rows}}))
elif sys.argv[1:2] == ["switch"]:
    code = int(os.environ.get("WM_FAKE_CSWAP_SWITCH_EXIT", "0"))
    if code:
        print("Switching...", file=sys.stderr)
        print("No account " + sys.argv[2], file=sys.stderr)
    sys.exit(code)
'''


def _executable(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class Lab:
    def __init__(self, tmp_path: Path, home: Path, monkeypatch):
        self.monkeypatch = monkeypatch
        self.log = tmp_path / "shared.log"
        self.log.touch()
        self.work = Path(os.path.realpath(tmp_path)) / "work"
        self.work.mkdir()
        _executable(home / ".local" / "bin" / "claude",
                    _FAKE_CLAUDE.format(python=sys.executable, log=str(self.log),
                                        names=_ENV_NAMES))
        self.cswap_bin = _executable(tmp_path / "cswap-bin" / "cswap",
                                     _FAKE_CSWAP.format(python=sys.executable, log=str(self.log)))
        self.spool = tmp_path / "spool"
        self.ctx = None

    def ctx_with(self, cswap_active=1, cswap_switch_exit=0) -> CommandContext:
        self.monkeypatch.setenv("WM_FAKE_CSWAP_ACTIVE", str(cswap_active))
        self.monkeypatch.setenv("WM_FAKE_CSWAP_SWITCH_EXIT", str(cswap_switch_exit))
        config = AgentConfig(roots=(self.work,), models=DEFAULT_MODELS, forbidden_modes=())
        self.ctx = CommandContext(config=config, session_map=SessionMap(),
                                  cswap=Cswap(binary=str(self.cswap_bin)), spool_dir=self.spool)
        return self.ctx

    def start_args(self, session_id=9, generation=0, origin="platform", cwd=None, prompt="hi",
                   title=None, claude_session_id=None, **extra) -> dict:
        args = {"session_id": session_id, "generation": generation, "origin": origin,
                "cwd": str(cwd or self.work), "model": "opus", "effort": "high",
                "permission_mode": "auto", "prompt": prompt, "title": title,
                "claude_session_id": claude_session_id or str(uuid4())}
        args.update(extra)
        return args

    def claude_records(self, count=1) -> list[dict]:
        def ready():
            records = [r for r in read_log(self.log) if r["name"] == "claude"]
            return records if len(records) >= count else None
        return wait_for(ready)


@pytest.fixture
def lab(tmp_path, agent_env, monkeypatch) -> Lab:
    # An agent run from inside a Claude Code shell: none of that session's names reaches a
    # session's claude, and the owner's own claude config does.
    for name in SESSION_SCOPED:
        monkeypatch.setenv(name, "outer")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://llm.example.test")
    use_real_tmux(monkeypatch)
    return Lab(tmp_path, agent_env.home, monkeypatch)


def pane(session_id):
    return next((p for p in tmux.list_panes() or () if p.session_id == session_id), None)


def test_start_argv_runs_switch_first_and_reads_the_pane_pid(lab):
    ctx = lab.ctx_with(cswap_active=2)
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    res = h["start"](lab.start_args(session_id=9, switch_to=3, prompt="hi",
                                    claude_session_id=claude_id))
    lab.claude_records()
    log = read_log(lab.log)
    switch = next(i for i, r in enumerate(log) if r["name"] == "cswap" and r["argv"][:1] == ["switch"])
    claude = next(i for i, r in enumerate(log) if r["argv"][0] == "claude")
    assert switch < claude and log[switch]["argv"] == ["switch", "3"]
    assert res.status == "done" and res.data["pane_pid"] == log[claude]["pid"]
    assert log[claude]["argv"][:2] == ["claude", "hi"]
    assert log[claude]["argv"][log[claude]["argv"].index("--session-id") + 1] == claude_id
    env = log[claude]["env"]
    assert env["WM_SESSION_ID"] == "9" and env["WM_SPOOL"] == str(lab.spool)
    assert env["PATH"] == launchd_path_env()
    assert env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "1"
    assert [name for name in SESSION_SCOPED if env[name] is not None] == []
    assert env["ANTHROPIC_BASE_URL"] == "https://llm.example.test"
    assert log[claude]["cwd"] == str(lab.work)
    entry = ctx.session_map.get(9)
    assert entry.pane_pid == log[claude]["pid"] and entry.claude_session_id == claude_id
    assert entry.origin == "platform" and entry.prompted and not entry.saw_hook
    assert entry.generation == 0 and entry.transcript_path is None


def test_the_map_entry_is_in_place_before_the_capture_starts(lab, monkeypatch):
    ctx = lab.ctx_with()
    seen = []
    real = pane_mod.start_capture

    def capture(name, path):
        seen.append(ctx.session_map.get(9))
        return real(name, path)

    monkeypatch.setattr(pane_mod, "start_capture", capture)
    res = make_handlers(ctx)["start"](lab.start_args(session_id=9))
    assert res.status == "done"
    assert len(seen) == 1 and seen[0] is not None
    assert seen[0].pane_pid == res.data["pane_pid"]


def test_start_skips_the_switch_when_the_account_is_already_active(lab):
    res = make_handlers(lab.ctx_with(cswap_active=3))["start"](lab.start_args(switch_to=3))
    lab.claude_records()
    assert res.status == "done"
    assert [r["argv"] for r in read_log(lab.log) if r["name"] == "cswap"] == [["list", "--json"]]


def test_a_failed_switch_fails_the_start(lab):
    res = make_handlers(lab.ctx_with(cswap_switch_exit=1))["start"](lab.start_args(switch_to=3))
    assert res.status == "failed" and "account switch failed" in res.detail
    assert res.detail == "account switch failed: No account 3"
    assert not tmux.has_session("cs-9") and all(r["argv"][0] != "claude" for r in read_log(lab.log))
    assert lab.ctx.session_map.get(9) is None


def test_start_refuses_an_existing_session_and_invalid_args(lab):
    h = make_handlers(lab.ctx_with())
    assert h["start"](lab.start_args()).status == "done"
    again = h["start"](lab.start_args())
    assert again.status == "failed" and again.detail == "tmux session already exists"
    outside = h["start"](lab.start_args(session_id=10, cwd="/etc"))
    assert outside.status == "failed" and outside.detail == "cwd is outside the roots"
    bad_model = h["start"](lab.start_args(session_id=11, model="gpt"))
    assert bad_model.status == "failed" and "model" in bad_model.detail


def test_a_local_start_runs_the_owner_args(lab):
    ctx = lab.ctx_with()
    args = {"session_id": 12, "generation": 0, "origin": "local", "cwd": str(lab.work),
            "claude_session_id": str(uuid4()), "prompt": None, "extra_args": ["--continue"]}
    res = make_handlers(ctx)["start"](args)
    assert res.status == "done"
    assert lab.claude_records()[0]["argv"] == ["claude", "--continue", "--settings",
                                               _grant(paths.attachments_dir(12))]
    assert ctx.session_map.get(12).origin == "local" and not ctx.session_map.get(12).prompted


def _transcript(cwd: Path, claude_session_id: str) -> Path:
    path = project_dir_for(str(cwd)) / f"{claude_session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "user", "cwd": str(cwd)}) + "\n")
    return path


def test_resume_from_refuses_a_non_uuid_a_missing_file_and_a_running_conversation(lab):
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    res = h["start"](lab.start_args(resume_from="not-a-uuid"))
    assert res.status == "failed" and res.detail == "resume_from is not a UUID"

    missing = str(uuid4())
    res = h["start"](lab.start_args(resume_from=missing))
    assert res.status == "failed" and res.detail == "conversation not found in this folder"

    running = str(uuid4())
    _transcript(lab.work, running)
    tmux.new_session(50, lab.work, ["claude", "x", "--resume", running],
                     {"PATH": launchd_path_env()}, 0)
    lab.claude_records()
    res = h["start"](lab.start_args(resume_from=running))
    assert res.status == "failed" and res.detail == "conversation is running"

    # A conversation a live platform pane runs under a new id (after `/clear`) is in the
    # map only; an entry whose pane is gone does not count.
    cleared, ended = str(uuid4()), str(uuid4())
    _transcript(lab.work, cleared)
    _transcript(lab.work, ended)
    pid = pane(50).pane_pid
    ctx.session_map.put(Entry(50, 0, pid, "platform", None, True, True, cleared, None))
    ctx.session_map.put(Entry(77, 0, 1, "platform", None, True, True, ended, None))
    res = h["start"](lab.start_args(resume_from=cleared))
    assert res.status == "failed" and res.detail == "conversation is running"
    assert all(r["argv"][0] != "claude" or r["argv"][1] == "x" for r in read_log(lab.log))
    assert h["start"](lab.start_args(resume_from=ended)).status == "done"


def test_start_with_resume_from_runs_the_resume_argv(lab):
    ctx = lab.ctx_with()
    previous = str(uuid4())
    _transcript(lab.work, previous)
    res = make_handlers(ctx)["start"](lab.start_args(resume_from=previous, prompt="go on",
                                                     claude_session_id=previous))
    assert res.status == "done"
    argv = lab.claude_records()[0]["argv"]
    assert argv[:4] == ["claude", "go on", "--resume", previous]
    assert "--session-id" not in argv and "--fork-session" not in argv
    assert ctx.session_map.get(9).claude_session_id == previous


def resume_args(claude_session_id, session_id=9, generation=1, message="next", cwd=None):
    return {"session_id": session_id, "generation": generation, "cwd": cwd,
            "model": "opus", "effort": "high", "permission_mode": "auto", "message": message,
            "claude_session_id": claude_session_id}


def test_resume_refuses_a_live_pane_and_reopens_a_gone_session(lab):
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    first = h["start"](lab.start_args(claude_session_id=claude_id)).data["pane_pid"]
    lab.claude_records()
    _transcript(lab.work, claude_id)                     # what the real claude writes

    live = h["resume"](resume_args(claude_id, cwd=str(lab.work)))
    assert live.status == "failed" and live.detail == "session is running"

    os.kill(first, signal.SIGTERM)
    wait_for(lambda: pane(9) and pane(9).dead)
    res = h["resume"](resume_args(claude_id, cwd=str(lab.work)))
    assert res.status == "done" and res.data["pane_pid"] != first
    second = lab.claude_records(2)[1]
    assert second["pid"] == res.data["pane_pid"] and pane(9).generation == 1
    assert second["argv"][:4] == ["claude", "next", "--resume", claude_id]
    assert "--session-id" not in second["argv"]
    assert second["env"]["WM_SESSION_ID"] == "9" and second["cwd"] == str(lab.work)
    entry = ctx.session_map.get(9)
    assert entry.generation == 1 and entry.pane_pid == res.data["pane_pid"]
    assert entry.claude_session_id == claude_id and not entry.saw_hook

    tmux.kill_session("cs-9")
    res = h["resume"](resume_args(claude_id, generation=2, cwd=str(lab.work)))
    assert res.status == "done" and tmux.has_session("cs-9")
    third = lab.claude_records(3)[2]
    assert third["pid"] == res.data["pane_pid"] and pane(9).generation == 2
    assert third["argv"][:4] == ["claude", "next", "--resume", claude_id]
    assert "--session-id" not in third["argv"]


def test_resume_of_a_conversation_never_written_starts_it_fresh(lab):
    # a gen-0 start that failed before claude ran: `--resume` would exit 1
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    res = h["resume"]({**resume_args(claude_id, message=None, cwd=str(lab.work)),
                       "prompt": "fix the build", "title": "build"})
    assert res.status == "done"
    argv = lab.claude_records()[0]["argv"]
    assert argv[:2] == ["claude", "fix the build"] and "--resume" not in argv
    assert argv[argv.index("--session-id") + 1] == claude_id
    assert argv[argv.index("-n") + 1] == "build"
    entry = ctx.session_map.get(9)
    assert (entry.claude_session_id, entry.prompted, entry.generation) == (claude_id, True, 1)

    # a message wins over the first prompt; with neither, claude opens with no prompt
    tmux.kill_session("cs-9")
    res = h["resume"]({**resume_args(claude_id, generation=2, message="go on",
                                     cwd=str(lab.work)), "prompt": "fix the build"})
    assert res.status == "done"
    argv = lab.claude_records(2)[1]["argv"]
    assert argv[:2] == ["claude", "go on"] and "--session-id" in argv
    tmux.kill_session("cs-9")
    res = h["resume"](resume_args(claude_id, generation=3, message=None, cwd=str(lab.work)))
    assert res.status == "done"
    argv = lab.claude_records(3)[2]["argv"]
    assert argv[:2] == ["claude", "--session-id"] and "--resume" not in argv
    assert ctx.session_map.get(9).prompted is False


def test_resume_with_a_transcript_in_another_project_dir_still_resumes(lab):
    # `transcript_for` finds a conversation written under another folder of the same root
    claude_id = str(uuid4())
    other = lab.work / "sub"
    other.mkdir()
    _transcript(other, claude_id)
    res = make_handlers(lab.ctx_with())["resume"](
        {**resume_args(claude_id, message=None, cwd=str(lab.work)), "prompt": "fix"})
    assert res.status == "done"
    argv = lab.claude_records()[0]["argv"]
    assert argv[:3] == ["claude", "--resume", claude_id] and "--session-id" not in argv


def test_resume_switches_first_and_fails_on_a_failed_switch(lab):
    h = make_handlers(lab.ctx_with(cswap_switch_exit=1))
    res = h["resume"]({**resume_args(str(uuid4()), cwd=str(lab.work)), "switch_to": 2})
    assert res.status == "failed" and res.detail == "account switch failed: No account 2"
    assert not tmux.has_session("cs-9")


def test_a_refused_respawn_that_left_a_live_pane_kills_the_session(lab, monkeypatch):
    killed = []
    monkeypatch.setattr(tmux, "list_panes", lambda: [PaneInfo(9, True, 0, None, 10, 0)])

    def respawn(*args, **kwargs):
        monkeypatch.setattr(tmux, "list_panes", lambda: [PaneInfo(9, False, None, None, 11, 0)])
        raise TmuxRefused("no such session: =cs-9:")

    monkeypatch.setattr(tmux, "respawn", respawn)
    monkeypatch.setattr(tmux, "kill_session", lambda name: killed.append(name) or True)
    res = make_handlers(lab.ctx_with())["resume"](resume_args(str(uuid4()), cwd=str(lab.work)))
    assert res.status == "failed" and "no such session" in res.detail
    assert killed == ["cs-9"]


class Clock:
    def __init__(self):
        self.now = 0.0
        self.kills = []

    def sleep(self, seconds):
        self.now += seconds

    def monotonic(self):
        return self.now

    def kill(self, pid, sig):
        self.kills.append((pid, sig, self.now))


def _fake_stop_tmux(monkeypatch, clock, dies_at=None, dead_pid=4242):
    interrupts = []
    monkeypatch.setattr(tmux, "has_session", lambda name: True)
    monkeypatch.setattr(tmux, "interrupt", lambda sid: interrupts.append((sid, clock.now)) or True)

    def list_panes():
        dead = dies_at is not None and dies_at(clock)
        return [PaneInfo(9, dead, 0 if dead else None, None, dead_pid if dead else 4242, 0)]

    monkeypatch.setattr(tmux, "list_panes", list_panes)
    return interrupts


def _stop(clock):
    ctx = CommandContext(config=AgentConfig((Path("/"),), DEFAULT_MODELS, ()),
                         session_map=SessionMap(), cswap=Cswap(), spool_dir=Path("/s"))
    return make_handlers(ctx, sleep=clock.sleep, monotonic=clock.monotonic,
                         kill=clock.kill)["stop"]({"session_id": 9})


def test_stop_escalates_to_sigterm_then_sigkill(monkeypatch):
    clock = Clock()
    interrupts = _fake_stop_tmux(monkeypatch, clock)
    res = _stop(clock)
    assert res.status == "failed" and res.detail == "still running"
    assert [(sid, t) for sid, t in interrupts] == [(9, 0.0), (9, 0.5)]
    assert [(pid, sig) for pid, sig, _ in clock.kills] == [(4242, signal.SIGTERM),
                                                          (4242, signal.SIGKILL)]
    assert 5 <= clock.kills[0][2] < 6 and 15 <= clock.kills[1][2] < 16
    assert 17 <= clock.now < 18

    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: c.now >= 1.0)
    res = _stop(clock)
    assert res.status == "done" and res.detail == "stopped after interrupt" and clock.kills == []

    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: bool(c.kills))
    res = _stop(clock)
    assert res.detail == "stopped after SIGTERM" and len(clock.kills) == 1

    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: len(c.kills) == 2)
    assert _stop(clock).detail == "stopped after SIGKILL"


def test_the_stop_mark_is_set_only_once_the_pane_is_seen_dead(monkeypatch):
    # A stop that gives up must not mark: a later crash would lose its 10-minute linger.
    marks = []
    monkeypatch.setattr(tmux, "mark_stopped", lambda sid, gen: marks.append((sid, gen)) or True)
    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock)
    assert _stop(clock).status == "failed" and marks == []

    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: c.now >= 1.0)
    monkeypatch.setattr(tmux, "mark_stopped",
                        lambda sid, gen: marks.append((sid, gen, clock.now)) or True)
    assert _stop(clock).detail == "stopped after interrupt"
    assert marks == [(9, 0, 1.0)]


def test_a_dead_pane_tmux_prints_with_no_pid_is_still_marked_stopped(monkeypatch):
    marks = []
    monkeypatch.setattr(tmux, "mark_stopped", lambda sid, gen: marks.append((sid, gen)) or True)
    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: c.now >= 1.0, dead_pid=None)
    assert _stop(clock).detail == "stopped after interrupt"
    assert marks == [(9, 0)]


def test_stop_without_a_session_is_not_running_and_a_live_one_stops(lab):
    h = make_handlers(lab.ctx_with())
    res = h["stop"]({"session_id": 9})
    assert res.status == "done" and res.detail == "not running"
    h["start"](lab.start_args())
    lab.claude_records()
    res = h["stop"]({"session_id": 9})
    assert res.status == "done" and res.detail == "stopped after interrupt"
    assert pane(9).dead  # the pane stays; the monitor reports the end
    assert pane(9).stopped  # and kills it once core has the end


def test_a_model_restart_resume_and_the_zero_linger_reap_meet_in_either_order(lab):
    # A stopped pane has no linger, so the reap lands on the pass after core's ack,
    # the moment the panel's "restart with <model>" resumes. The session lock orders the two.
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    fwd = FakeForwarder()
    daemon = make_daemon(forwarder=fwd, session_map=ctx.session_map, panes=tmux.list_panes,
                         monotonic=DaemonClock())
    sessions = {}
    for sid in (9, 10):
        claude_id = str(uuid4())
        assert h["start"](lab.start_args(session_id=sid, claude_session_id=claude_id)).status == "done"
        lab.claude_records(len(sessions) + 1)
        _transcript(lab.work, claude_id)
        assert h["stop"]({"session_id": sid}).status == "done"
        assert pane(sid).dead and pane(sid).stopped
        sessions[sid] = claude_id
    daemon.monitor_panes_once()                              # both ends are spooled here
    fwd.acked_ids.update(line["event_id"] for line in spool_lines() if line["type"] == "wm.ended")

    def restart(sid):
        return h["resume"](resume_args(sessions[sid], session_id=sid, cwd=str(lab.work)))

    # reap first: the session and its map entry are gone, so the resume opens a new session
    old_pid = pane(9).pane_pid
    end = daemon._ends[(9, 0)]
    daemon._reap(9, 0, end)
    assert pane(9) is None and ctx.session_map.get(9) is None
    res = restart(9)
    assert res.status == "done" and res.data["pane_pid"] != old_pid
    assert pane(9).generation == 1 and not pane(9).dead
    assert ctx.session_map.get(9).generation == 1

    # resume first: the pane is respawned as generation 1, and the late reap of generation 0
    # leaves the live pane, the map entry and the attachments folder alone
    assert restart(10).status == "done"
    assert pane(10).generation == 1 and not pane(10).dead
    daemon._reap(10, 0, daemon._ends[(10, 0)])
    assert pane(10) is not None and pane(10).generation == 1 and not pane(10).dead
    assert ctx.session_map.get(10).generation == 1
    assert paths.attachments_dir(10).is_dir()


def test_switch_account_and_list_dir_results(lab, monkeypatch):
    h = make_handlers(lab.ctx_with())
    assert h["switch_account"]({"account": 2}).status == "done"
    assert [r["argv"] for r in read_log(lab.log) if r["name"] == "cswap"] == [["switch", "2"]]
    monkeypatch.setenv("WM_FAKE_CSWAP_SWITCH_EXIT", "1")
    res = h["switch_account"]({"account": 7})
    assert res.status == "failed" and res.detail == "No account 7"
    assert h["switch_account"]({"account": "7; rm"}).status == "failed"

    (lab.work / "repo" / ".git").mkdir(parents=True)
    (lab.work / "plain").mkdir()
    res = h["list_dir"]({"path": str(lab.work)})
    assert res.status == "done"
    assert res.data == {"entries": [{"name": "plain", "git": False},
                                    {"name": "repo", "git": True}]}
    res = h["list_dir"]({"path": "/etc"})
    assert res.status == "failed" and res.detail == "outside roots"


def test_handler_keys():
    ctx = CommandContext(config=AgentConfig((Path("/"),), DEFAULT_MODELS, ()),
                         session_map=SessionMap(), cswap=Cswap(), spool_dir=Path("/s"))
    assert set(make_handlers(ctx)) == {"start", "stop", "resume", "switch_account", "list_dir",
                                       "worktree_remove"}


def _option(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def _grant(folder: Path) -> str:
    """The `--settings` value that lets claude read `folder` unasked."""
    return json.dumps({"permissions": {"additionalDirectories": [str(folder)]}},
                      separators=(",", ":"))


def test_attachments_dir_created_0700_before_start(lab, monkeypatch):
    ctx = lab.ctx_with()
    seen = []
    real = tmux.new_session

    def new_session(session_id, cwd, argv, env, generation):
        folder = paths.attachments_dir(session_id)
        seen.append((folder.is_dir(), stat.S_IMODE(folder.stat().st_mode), argv))
        return real(session_id, cwd, argv, env, generation)

    monkeypatch.setattr(tmux, "new_session", new_session)
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    assert h["start"](lab.start_args(session_id=9, claude_session_id=claude_id)).status == "done"
    grant = _grant(paths.attachments_dir(9))
    assert seen[0][:2] == (True, 0o700) and seen[0][2][-2:] == ["--settings", grant]
    assert stat.S_IMODE(paths.attachments_dir(9).parent.stat().st_mode) == 0o700
    assert _option(lab.claude_records()[0]["argv"], "--settings") == grant
    assert "--add-dir" not in lab.claude_records()[0]["argv"]

    os.kill(pane(9).pane_pid, signal.SIGTERM)
    wait_for(lambda: pane(9) and pane(9).dead)
    _transcript(lab.work, claude_id)
    assert h["resume"](resume_args(claude_id, cwd=str(lab.work))).status == "done"
    assert _option(lab.claude_records(2)[1]["argv"], "--settings") == grant
    assert "--add-dir" not in lab.claude_records(2)[1]["argv"]


def test_attachments_folder_through_a_link_refuses_the_start(lab):
    ctx = lab.ctx_with()
    target = lab.work / "elsewhere"
    target.mkdir()
    paths.attachments_dir(9).parent.mkdir(parents=True)
    paths.attachments_dir(9).symlink_to(target)
    res = make_handlers(ctx)["start"](lab.start_args(session_id=9))
    assert res.status == "failed" and res.detail.startswith("attachments folder: ")
    assert not tmux.has_session("cs-9")


def test_start_fork_requires_transcript(lab):
    h = make_handlers(lab.ctx_with())
    res = h["start"](lab.start_args(fork_from=str(uuid4())))
    assert res.status == "failed" and res.detail == "conversation not found in this folder"
    res = h["start"](lab.start_args(fork_from="nope"))
    assert res.status == "failed" and res.detail == "fork_from is not a UUID"
    assert all(r["name"] != "claude" for r in read_log(lab.log))


def test_start_fork_of_running_conversation_starts(lab):
    ctx = lab.ctx_with()
    source, new = str(uuid4()), str(uuid4())
    _transcript(lab.work, source)
    tmux.new_session(50, lab.work, ["claude", "x", "--resume", source],
                     {"PATH": launchd_path_env()}, 0)
    lab.claude_records()
    res = make_handlers(ctx)["start"](lab.start_args(fork_from=source, claude_session_id=new,
                                                     prompt="try b", title="T (fork)"))
    assert res.status == "done" and res.data == {"pane_pid": res.data["pane_pid"]}
    argv = lab.claude_records(2)[1]["argv"]
    assert argv == ["claude", "try b", "--resume", source, "--fork-session", "--session-id",
                    new, "-n", "T (fork)", "--model", "opus", "--effort", "high",
                    "--permission-mode", "auto", "--settings", _grant(paths.attachments_dir(9))]
    assert ctx.session_map.get(9).claude_session_id == new


def _conversation(cwd: Path, claude_session_id: str) -> tuple[Path, list[str]]:
    """A two-prompt transcript; the uuids of its two prompts."""
    prompts = [str(uuid4()), str(uuid4())]
    lines = []
    for n, at in enumerate(prompts):
        lines += [{"type": "queue-operation", "operation": "enqueue"},
                  {"type": "queue-operation", "operation": "dequeue"},
                  {"type": "user", "uuid": at, "message": {"content": f"prompt {n}"}},
                  {"type": "assistant", "uuid": str(uuid4()), "message": {"content": []}}]
    path = project_dir_for(str(cwd)) / f"{claude_session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({**line, "sessionId": claude_session_id}) + "\n"
                            for line in lines))
    return path, prompts


def test_start_fork_at_resumes_a_cut_copy_under_the_new_id(lab):
    ctx = lab.ctx_with()
    source, new = str(uuid4()), str(uuid4())
    path, prompts = _conversation(lab.work, source)
    before = path.read_bytes()
    res = make_handlers(ctx)["start"](lab.start_args(fork_from=source, fork_at=prompts[0],
                                                     claude_session_id=new, prompt="try b",
                                                     title="T (fork)"))
    assert res.status == "done", res.detail
    argv = lab.claude_records()[0]["argv"]
    assert argv == ["claude", "try b", "--resume", new, "-n", "T (fork)", "--model", "opus",
                    "--effort", "high", "--permission-mode", "auto", "--settings",
                    _grant(paths.attachments_dir(9))]
    copy = project_dir_for(str(lab.work)) / f"{new}.jsonl"
    kept = [json.loads(line) for line in copy.read_text().splitlines()]
    assert [line["type"] for line in kept] == ["queue-operation", "queue-operation", "user",
                                               "assistant"]
    assert {line["sessionId"] for line in kept} == {new}
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert path.read_bytes() == before
    assert ctx.session_map.get(9).claude_session_id == new


def test_start_fork_at_a_missing_message_starts_nothing(lab):
    ctx = lab.ctx_with()
    source, new = str(uuid4()), str(uuid4())
    _conversation(lab.work, source)
    h = make_handlers(ctx)
    res = h["start"](lab.start_args(fork_from=source, fork_at=str(uuid4()),
                                    claude_session_id=new))
    assert res.status == "failed" and res.detail == "message not found in this conversation"
    res = h["start"](lab.start_args(fork_at=str(uuid4()), claude_session_id=new))
    assert res.status == "failed" and res.detail == "fork_at needs fork_from"
    assert all(r["name"] != "claude" for r in read_log(lab.log))
    assert not tmux.has_session("cs-9")
    assert not (project_dir_for(str(lab.work)) / f"{new}.jsonl").exists()


def test_start_fork_at_that_tmux_refuses_removes_the_copy(lab, monkeypatch):
    ctx = lab.ctx_with()
    source, new = str(uuid4()), str(uuid4())
    _, prompts = _conversation(lab.work, source)

    def refuse(*args, **kwargs):
        raise TmuxRefused("server exited unexpectedly")

    monkeypatch.setattr(tmux, "new_session", refuse)
    res = make_handlers(ctx)["start"](lab.start_args(fork_from=source, fork_at=prompts[1],
                                                     claude_session_id=new))
    assert res.status == "failed" and res.detail == "server exited unexpectedly"
    assert sorted(p.name for p in project_dir_for(str(lab.work)).iterdir()) == \
        [f"{source}.jsonl"]


def _repo(lab) -> Path:
    repo = make_repo(lab.work / "repo")
    (repo / "sub").mkdir()
    (repo / "sub" / "a.txt").write_text("a\n")
    commit_all(repo)
    return repo


def test_start_worktree_reports_cwd_and_worktree(lab):
    ctx = lab.ctx_with()
    repo = _repo(lab)
    head = git(repo, "rev-parse", "HEAD").strip()
    res = make_handlers(ctx)["start"](lab.start_args(cwd=repo / "sub", worktree=True))
    assert res.status == "done"
    tree = repo / ".claude" / "worktrees" / "cs-9"
    assert res.data["cwd"] == str(tree / "sub")
    assert res.data["worktree"] == {"path": str(tree), "branch": "wm/cs-9", "repo": str(repo),
                                    "base": head}
    assert lab.claude_records()[0]["cwd"] == str(tree / "sub")
    assert git(repo, "status", "--porcelain") == ""


def test_start_fork_in_a_new_worktree_looks_up_the_source_folder(lab):
    # The source transcript is under the source folder's project dir; claude starts in the
    # new worktree and `--resume` finds it through the repository's worktree list (read from
    # the CLI 2.1.330: own project dir, then each `git worktree list` entry, then a scan).
    ctx = lab.ctx_with()
    repo = _repo(lab)
    source, new = str(uuid4()), str(uuid4())
    _transcript(repo, source)
    res = make_handlers(ctx)["start"](lab.start_args(cwd=repo, fork_from=source,
                                                     claude_session_id=new, worktree=True))
    assert res.status == "done"
    tree = repo / ".claude" / "worktrees" / "cs-9"
    record = lab.claude_records()[0]
    assert record["cwd"] == str(tree) and res.data["cwd"] == str(tree)
    assert record["argv"][1:6] == ["hi", "--resume", source, "--fork-session", "--session-id"]
    assert _option(record["argv"], "--session-id") == new
    assert not (project_dir_for(str(tree)) / f"{source}.jsonl").exists()


def test_start_fork_at_in_a_new_worktree_puts_the_copy_in_the_worktree_folder(lab):
    ctx = lab.ctx_with()
    repo = _repo(lab)
    source, new = str(uuid4()), str(uuid4())
    _, prompts = _conversation(repo, source)
    res = make_handlers(ctx)["start"](lab.start_args(cwd=repo, fork_from=source,
                                                     fork_at=prompts[0], claude_session_id=new,
                                                     worktree=True))
    assert res.status == "done", res.detail
    tree = repo / ".claude" / "worktrees" / "cs-9"
    record = lab.claude_records()[0]
    assert record["cwd"] == str(tree) and record["argv"][1:4] == ["hi", "--resume", new]
    assert (project_dir_for(str(tree)) / f"{new}.jsonl").exists()
    assert not (project_dir_for(str(repo)) / f"{new}.jsonl").exists()


def test_start_fork_at_a_missing_message_discards_the_new_worktree(lab):
    ctx = lab.ctx_with()
    repo = _repo(lab)
    source = str(uuid4())
    _conversation(repo, source)
    res = make_handlers(ctx)["start"](lab.start_args(cwd=repo, fork_from=source,
                                                     fork_at=str(uuid4()), worktree=True))
    assert res.status == "failed" and res.detail == "message not found in this conversation"
    assert not (repo / ".claude" / "worktrees" / "cs-9").exists()
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_start_worktree_failure_discards(lab, monkeypatch):
    ctx = lab.ctx_with()
    repo = _repo(lab)

    def refuse(*args, **kwargs):
        raise TmuxRefused("server exited unexpectedly")

    monkeypatch.setattr(tmux, "new_session", refuse)
    res = make_handlers(ctx)["start"](lab.start_args(cwd=repo, worktree=True))
    assert res.status == "failed" and res.detail == "server exited unexpectedly"
    assert not (repo / ".claude" / "worktrees" / "cs-9").exists()
    assert "wm/cs-9" not in git(repo, "branch", "--format=%(refname:short)").split()
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_start_worktree_outside_a_repo_is_refused(lab):
    res = make_handlers(lab.ctx_with())["start"](lab.start_args(worktree=True))
    assert res.status == "failed" and res.detail == "not a git repository"
    assert not tmux.has_session("cs-9")


def _removal(repo: Path, session_id: int = 9, **extra) -> dict:
    return {"session_id": session_id, "repo": str(repo),
            "path": str(repo / ".claude" / "worktrees" / f"cs-{session_id}"), **extra}


def test_worktree_remove_refuses_live_pane(lab):
    ctx = lab.ctx_with()
    repo = _repo(lab)
    h = make_handlers(ctx)
    assert h["start"](lab.start_args(cwd=repo, worktree=True)).status == "done"
    lab.claude_records()
    res = h["worktree_remove"](_removal(repo))
    assert res.status == "failed" and res.detail == "session is running"
    assert (repo / ".claude" / "worktrees" / "cs-9").is_dir()


def test_worktree_remove_done(lab):
    ctx = lab.ctx_with()
    repo = _repo(lab)
    info = worktrees.create(repo, 9)
    h = make_handlers(ctx)
    for bad, detail in (({"path": str(info.path / "sub")}, "path is not this session's worktree"),
                        ({"repo": "/etc"}, "repo cwd is outside the roots"),
                        ({"session_id": "9"}, "session_id is not a valid int")):
        res = h["worktree_remove"]({**_removal(repo), **bad})
        assert res.status == "failed" and res.detail == detail
    (info.path / "notes.txt").write_text("n\n")
    res = h["worktree_remove"](_removal(repo))
    assert res.status == "failed" and "contains modified or untracked files" in res.detail
    assert res.data is None
    (info.path / "notes.txt").unlink()
    res = h["worktree_remove"](_removal(repo))
    assert res.status == "done" and res.detail == "removed" and not info.path.exists()
    assert "wm/cs-9" in git(repo, "branch", "--format=%(refname:short)").split()
    assert h["worktree_remove"](_removal(repo)).status == "done"      # already gone


def test_worktree_remove_auto_keeps_changes(lab):
    # an automatic removal refuses uncommitted work or new commits
    ctx = lab.ctx_with()
    repo = _repo(lab)
    info = worktrees.create(repo, 9)
    auto = _removal(repo, auto=True, branch="wm/cs-9", base=info.base)
    h = make_handlers(ctx)
    (info.path / "notes.txt").write_text("n\n")
    res = h["worktree_remove"](auto)
    assert res.status == "failed" and res.data == {"has_changes": True}
    commit_all(info.path)
    res = h["worktree_remove"](auto)
    assert res.status == "failed" and res.data == {"has_changes": True}
    assert res.detail == "its branch has 1 commit beyond its base"
    res = h["worktree_remove"]({**auto, "branch": "main"})
    assert res.status == "failed" and res.detail == "branch is not this session's"
    assert info.path.is_dir()

    clean = worktrees.create(repo, 10)
    res = h["worktree_remove"](_removal(repo, 10, auto=True, branch="wm/cs-10",
                                        base=clean.base))
    assert res.status == "done" and not clean.path.exists()


def test_every_start_resume_and_fork_enables_the_todo_tools(lab):
    # 5.x models load TaskCreate / TaskUpdate only with this variable
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    source, claude_id = str(uuid4()), str(uuid4())
    _transcript(lab.work, source)
    assert h["start"](lab.start_args(session_id=9, claude_session_id=claude_id)).status == "done"
    assert h["start"](lab.start_args(session_id=10, fork_from=source)).status == "done"
    local = {"session_id": 11, "generation": 0, "origin": "local", "cwd": str(lab.work),
             "claude_session_id": str(uuid4()), "extra_args": []}
    assert h["start"](local).status == "done"
    lab.claude_records(3)
    os.kill(pane(9).pane_pid, signal.SIGTERM)
    wait_for(lambda: pane(9) and pane(9).dead)
    assert h["resume"](resume_args(claude_id, cwd=str(lab.work))).status == "done"
    records = lab.claude_records(4)
    assert [r["env"]["CLAUDE_CODE_ENABLE_TODO_TOOLS"] for r in records] == ["1"] * 4


def _ignored_repo(lab) -> Path:
    repo = _repo(lab)
    (repo / ".gitignore").write_text(".env\nnode_modules/\n")
    commit_all(repo)
    return repo


def test_worktree_remove_auto_keeps_ignored_work(lab):
    repo = _ignored_repo(lab)
    info = worktrees.create(repo, 9)
    (info.path / ".env").write_text("KEY=1\n")
    res = make_handlers(lab.ctx_with())["worktree_remove"](
        _removal(repo, auto=True, branch="wm/cs-9", base=info.base))
    assert res.status == "failed" and res.data == {"has_changes": True}
    assert res.detail == "the worktree holds ignored files: .env"
    assert (info.path / ".env").exists()


def test_worktree_remove_by_the_owner_names_the_ignored_files_it_deletes(lab):
    repo = _ignored_repo(lab)
    info = worktrees.create(repo, 9)
    h = make_handlers(lab.ctx_with())
    (info.path / ".env").write_text("KEY=1\n")
    (info.path / "node_modules").mkdir()
    (info.path / "node_modules" / "i.js").write_text("x")
    (info.path / "draft.txt").write_text("d\n")
    res = h["worktree_remove"](_removal(repo))
    assert res.status == "failed" and "contains modified or untracked files" in res.detail
    assert res.detail.endswith("; it would also delete ignored files: .env")
    (info.path / "draft.txt").unlink()
    res = h["worktree_remove"](_removal(repo))
    assert res.status == "done" and res.detail == "removed; deleted ignored files: .env"
    assert not info.path.exists()
