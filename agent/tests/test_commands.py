"""The six command handlers. Session tests run a real tmux on this run's socket
with a fake `claude` (in `$HOME/.local/bin`, which the launch spec's PATH names
first) and a fake `cswap` that append to ONE log, so their order is visible."""
import json
import os
import shutil
import signal
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from tests.fakes_claude import catalog
from tests.realtmux import read_log, use_real_tmux, wait_for
from tests.test_daemon import Clock as DaemonClock
from tests.test_daemon import FakeForwarder, make_daemon, spool_lines
from tests.test_external import FakeClient
from tests.test_gitinfo import commit_all, git, make_repo
from wm_agent import argv as argv_mod
from wm_agent import commands, handoff, paths, tmux, worktrees
from wm_agent.agents_probe import Catalog
from wm_agent.attribution import SESSIONS, Attributor
from wm_agent.bridge import SESSION_SCOPED, BridgeClient
from wm_agent.claude_paths import project_dir_for
from wm_agent.commands import CommandContext, make_handlers
from wm_agent.config import AgentConfig
from wm_agent.cswap import Cswap
from wm_agent.external import ExternalTracker
from wm_agent.install import launchd_path_env
from wm_agent.runtime import FirstWrite
from wm_agent.session_map import Entry, SessionMap
from wm_agent.tmux import PaneInfo, TmuxRefused

HEADLESS = list(argv_mod.HEADLESS)

# What the fake claude records of its environment.
_ENV_NAMES = ("WM_SESSION_ID", "WM_SPOOL", "PATH", "CLAUDE_CODE_ENABLE_TODO_TOOLS",
              "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", *SESSION_SCOPED)

_FAKE_CLAUDE = '''#!{python}
import json, os, sys, time
record = {{"name": "claude", "argv": [os.path.basename(sys.argv[0]), *sys.argv[1:]],
          "pid": os.getpid(), "ppid": os.getppid(), "cwd": os.getcwd(),
          "env": {{k: os.environ.get(k) for k in {names!r}}}}}
with open({log!r}, "a") as log:
    log.write(json.dumps(record) + "\\n")
sys.stdin.read()  # until the bridge closes its input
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
elif sys.argv[1:2] == ["run"]:
    rest = sys.argv[sys.argv.index("--") + 1:]
    if os.environ.get("WM_FAKE_CSWAP_FORK"):
        import subprocess
        sys.exit(subprocess.call(rest))  # a cswap that forks: claude is its child
    os.execvp(rest[0], rest)
elif sys.argv[1:2] == ["switch"]:
    code = int(os.environ.get("WM_FAKE_CSWAP_SWITCH_EXIT", "0"))
    if code:
        print("Switching...", file=sys.stderr)
        print("No account " + sys.argv[2], file=sys.stderr)
    sys.exit(code)
'''

NO_CATALOG = Catalog(Path("/nonexistent/agents.json"),
                     {"claude": (lambda _: None, lambda: None)})


def _executable(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class FakeRuntime:
    """What the handlers asked of the runtime; the bridge itself runs for real."""

    def __init__(self):
        self.attached: list[tuple[Entry, dict]] = []
        self.stopped: list[int] = []
        # what becomes of a fresh session's first lines: `written`, `gone` or None (no word)
        self.outcome = "written"

    def attach(self, entry, **kwargs):
        self.attached.append((entry, kwargs))
        written = FirstWrite()
        if self.outcome is not None:
            written.settle(self.outcome)
        return written

    def stop(self, session_id):
        """Closes the agent's input through the real bridge, as the runtime does."""
        self.stopped.append(session_id)
        try:
            client = BridgeClient.connect(session_id)
        except OSError:
            return
        client.sock.settimeout(5)
        client.receive()  # the hello: the bridge took this client
        client.close_child()
        client.close()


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

    def ctx_with(self, cswap_active=1, cswap_switch_exit=0, forbidden_modes=(),
                 claude_api_key=False, cswap_forks=False) -> CommandContext:
        if cswap_forks:
            self.monkeypatch.setenv("WM_FAKE_CSWAP_FORK", "1")
        self.monkeypatch.setenv("WM_FAKE_CSWAP_ACTIVE", str(cswap_active))
        self.monkeypatch.setenv("WM_FAKE_CSWAP_SWITCH_EXIT", str(cswap_switch_exit))
        config = AgentConfig(roots=(self.work,), forbidden_modes=forbidden_modes,
                             claude_api_key=claude_api_key)
        self.runtime = FakeRuntime()
        self.ctx = CommandContext(config=config, session_map=SessionMap(),
                                  cswap=Cswap(binary=str(self.cswap_bin)), spool_dir=self.spool,
                                  runtime=self.runtime, catalog=catalog(self.spool.parent))
        return self.ctx

    def start_args(self, session_id=9, generation=0, origin="platform", cwd=None, prompt="hi",
                   title=None, agent_session_id=None, **extra) -> dict:
        args = {"session_id": session_id, "generation": generation, "origin": origin,
                "agent": "claude", "cwd": str(cwd or self.work), "model": "opus", "effort": "high",
                "permission_mode": "auto", "prompt": prompt, "title": title,
                "agent_session_id": agent_session_id or str(uuid4())}
        args.update(extra)
        return args

    def claude_records(self, count=1) -> list[dict]:
        def ready():
            records = [r for r in read_log(self.log) if r["name"] == "claude"]
            return records if len(records) >= count else None
        return wait_for(ready)


@pytest.fixture
def lab(tmp_path, agent_env, short_state, monkeypatch) -> Lab:
    # An agent run from inside a Claude Code shell: none of that session's names reaches a
    # session's claude, and the owner's own claude config does.
    for name in SESSION_SCOPED:
        monkeypatch.setenv(name, "outer")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://llm.example.test")
    # in `claude -p` a key overrides the subscription and bills the API
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-outer")
    use_real_tmux(monkeypatch)
    return Lab(tmp_path, agent_env.home, monkeypatch)


def pane(session_id):
    return next((p for p in tmux.list_panes() or () if p.session_id == session_id), None)


def test_account_start_runs_cswap_run(lab):
    ctx = lab.ctx_with(cswap_active=2)
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    res = h["start"](lab.start_args(session_id=9, account=3, prompt="hi",
                                    agent_session_id=claude_id))
    lab.claude_records()
    log = read_log(lab.log)
    (run,) = [r for r in log if r["name"] == "cswap"]
    claude = next(i for i, r in enumerate(log) if r["argv"][0] == "claude")
    # the Mac's active account is never read nor switched: the session runs on its own
    assert run["argv"][:4] == ["run", "3", "--share-history", "--"]
    assert run["argv"][4:] == log[claude]["argv"]
    # `cswap run` execs claude: the bridge's child is claude itself
    assert run["pid"] == log[claude]["pid"]
    assert res.status == "done" and res.data["pane_pid"] == log[claude]["ppid"]
    assert res.data["account"] == 3
    assert log[claude]["argv"][:len(HEADLESS)] == HEADLESS and "hi" not in log[claude]["argv"]
    assert log[claude]["argv"][log[claude]["argv"].index("--session-id") + 1] == claude_id
    env = log[claude]["env"]
    assert env["WM_SESSION_ID"] == "9" and env["WM_SPOOL"] == str(lab.spool)
    assert env["PATH"] == launchd_path_env()
    assert env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "1"
    assert [name for name in SESSION_SCOPED if env[name] is not None] == []
    assert env["ANTHROPIC_BASE_URL"] == "https://llm.example.test"
    assert env["ANTHROPIC_API_KEY"] is None
    assert log[claude]["cwd"] == str(lab.work)
    entry = ctx.session_map.get(9)
    assert entry.pane_pid == log[claude]["ppid"] and entry.agent_session_id == claude_id
    assert entry.origin == "platform" and entry.prompted and not entry.identified
    assert entry.generation == 0 and entry.transcript_path is None


def test_start_and_resume_hand_the_session_to_the_runtime_with_their_text(lab):
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    assert h["start"](lab.start_args(prompt="first", agent_session_id=claude_id)).status == "done"
    entry, kwargs = lab.runtime.attached[0]
    assert entry == ctx.session_map.get(9)
    assert kwargs == {"mode": "auto", "model": "opus", "effort": "high", "prompt": "first",
                      "fresh": True, "opening": {"start": "new", "source": None,
                                                 "cwd": str(lab.work)}}
    lab.claude_records()
    h["stop"]({"session_id": 9})
    wait_for(lambda: pane(9).dead)
    _transcript(lab.work, claude_id)
    assert h["resume"](resume_args(claude_id, message="more", cwd=str(lab.work))).status == "done"
    entry, kwargs = lab.runtime.attached[1]
    assert entry.generation == 1 and kwargs["prompt"] == "more" and kwargs["fresh"] is True
    assert h["start"](lab.start_args(session_id=10, prompt="")).status == "done"
    assert lab.runtime.attached[2][1]["prompt"] is None and not lab.runtime.attached[2][0].prompted


def test_a_socket_path_over_the_limit_refuses_before_tmux(lab, monkeypatch):
    long_state = Path("/tmp") / ("s" * 90)
    monkeypatch.setenv("WM_STATE_DIR", str(long_state))
    h = make_handlers(lab.ctx_with())
    try:
        start = h["start"](lab.start_args())
        resume = h["resume"](resume_args(str(uuid4()), cwd=str(lab.work)))
    finally:
        shutil.rmtree(long_state, ignore_errors=True)
    assert (start.status, start.detail) == ("failed", "socket_path_too_long")
    assert (resume.status, resume.detail) == ("failed", "socket_path_too_long")
    assert not tmux.has_session("cs-9") and lab.runtime.attached == []


def test_a_mooring_call_from_claude_behind_a_forking_cswap_belongs_to_its_session(lab, tmp_path):
    ctx = lab.ctx_with(cswap_active=2, cswap_forks=True)
    assert make_handlers(ctx)["start"](lab.start_args(session_id=9, account=3)).status == "done"
    (claude,) = lab.claude_records()
    (run,) = [r for r in read_log(lab.log) if r["name"] == "cswap"]
    # cswap is the bridge's child and claude its child: the group leader is cswap
    assert claude["ppid"] == run["pid"] != claude["pid"]
    assert os.getpgid(claude["pid"]) == run["pid"]
    ctx.session_map.update(9, agent_pid=run["pid"])  # what the runtime's `_hello` records
    client = FakeClient(default={SESSIONS: {"session_id": 77, "generation": 0, "attached": False}})
    attributor = Attributor(client, ctx.session_map,
                            ExternalTracker(client, spool_dir=tmp_path / "ext"))
    # `claude_ancestor` of a `mooring ask` run by that claude is claude, not cswap
    item = attributor.attribute({
        "event_id": "e1", "type": "wm.ask", "at": "2026-11-20T12:00:00+00:00",
        "agent_pid": claude["pid"], "agent_pid_start": "2026-11-20T11:00:00+00:00",
        "wm_session_id": 9, "fields": {}})
    assert item["session_id"] == 9 and client.calls == []
    make_handlers(ctx)["stop"]({"session_id": 9})


def test_start_without_account_runs_plain_claude(lab):
    # it runs on the Mac's active account and follows a `cswap switch`: no account of its own
    res = make_handlers(lab.ctx_with(cswap_active=2))["start"](lab.start_args())
    (claude,) = lab.claude_records()
    assert res.status == "done" and res.data["account"] is None
    assert [r for r in read_log(lab.log) if r["name"] == "cswap"] == []
    assert claude["argv"][:len(HEADLESS)] == HEADLESS


def test_no_cswap_switch_before_start(lab):
    h = make_handlers(lab.ctx_with(cswap_active=1, cswap_switch_exit=1))
    claude_id = str(uuid4())
    assert h["start"](lab.start_args(account=2, agent_session_id=claude_id)).status == "done"
    lab.claude_records()
    h["stop"]({"session_id": 9})
    wait_for(lambda: pane(9).dead)
    _transcript(lab.work, claude_id)
    res = h["resume"]({**resume_args(claude_id, cwd=str(lab.work)), "account": 3})
    assert res.status == "done" and res.data["account"] == 3
    lab.claude_records(2)
    runs = [r["argv"][:2] for r in read_log(lab.log) if r["name"] == "cswap"]
    assert runs == [["run", "2"], ["run", "3"]]


def test_start_allows_full_unless_forbidden(lab):
    flag = "--allow-dangerously-skip-permissions"
    assert make_handlers(lab.ctx_with())["start"](lab.start_args()).status == "done"
    assert flag in lab.claude_records()[0]["argv"]
    h = make_handlers(lab.ctx_with(forbidden_modes=("full",)))
    assert h["start"](lab.start_args(session_id=10)).status == "done"
    assert flag not in lab.claude_records(2)[1]["argv"]


def test_api_key_kept_only_when_switched_on(lab):
    assert make_handlers(lab.ctx_with())["start"](lab.start_args()).status == "done"
    assert lab.claude_records()[0]["env"]["ANTHROPIC_API_KEY"] is None
    h = make_handlers(lab.ctx_with(claude_api_key=True))
    assert h["start"](lab.start_args(session_id=10)).status == "done"
    assert lab.claude_records(2)[1]["env"]["ANTHROPIC_API_KEY"] == "sk-outer"


def test_start_refuses_an_existing_session_and_invalid_args(lab):
    h = make_handlers(lab.ctx_with())
    assert h["start"](lab.start_args()).status == "done"
    again = h["start"](lab.start_args())
    assert again.status == "failed" and again.detail == "tmux session already exists"
    outside = h["start"](lab.start_args(session_id=10, cwd="/etc"))
    assert outside.status == "failed" and outside.detail == "cwd is outside the roots"
    bad_model = h["start"](lab.start_args(session_id=11, model="gpt"))
    assert bad_model.status == "failed" and "model" in bad_model.detail


def _transcript(cwd: Path, agent_session_id: str) -> Path:
    path = project_dir_for(str(cwd)) / f"{agent_session_id}.jsonl"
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
                     {"PATH": launchd_path_env()}, 0, agent="claude")
    lab.claude_records()
    res = h["start"](lab.start_args(resume_from=running))
    assert res.status == "failed" and res.detail == "conversation is running"

    # A conversation a live platform pane runs under a new id (after `/clear`) is in the
    # map only; an entry whose pane is gone does not count.
    cleared, ended = str(uuid4()), str(uuid4())
    _transcript(lab.work, cleared)
    _transcript(lab.work, ended)
    pid = pane(50).pane_pid
    ctx.session_map.put(Entry(50, 0, pid, "platform", None, True, True, cleared, None, "claude"))
    ctx.session_map.put(Entry(77, 0, 1, "platform", None, True, True, ended, None, "claude"))
    res = h["start"](lab.start_args(resume_from=cleared))
    assert res.status == "failed" and res.detail == "conversation is running"
    assert all(r["argv"][0] != "claude" or r["argv"][1] == "x" for r in read_log(lab.log))
    assert h["start"](lab.start_args(resume_from=ended)).status == "done"


def test_start_with_resume_from_runs_the_resume_argv(lab):
    ctx = lab.ctx_with()
    previous = str(uuid4())
    _transcript(lab.work, previous)
    res = make_handlers(ctx)["start"](lab.start_args(resume_from=previous, prompt="go on",
                                                     agent_session_id=previous))
    assert res.status == "done"
    argv = lab.claude_records()[0]["argv"]
    assert argv[-2:] == ["--resume", previous] and "go on" not in argv
    assert "--session-id" not in argv and "--fork-session" not in argv
    assert ctx.session_map.get(9).agent_session_id == previous


def resume_args(agent_session_id, session_id=9, generation=1, message="next", cwd=None):
    return {"session_id": session_id, "generation": generation, "agent": "claude", "cwd": cwd,
            "model": "opus", "effort": "high", "permission_mode": "auto", "message": message,
            "agent_session_id": agent_session_id}


def test_a_first_write_timeout_whose_kill_fails_leaves_the_session_running(lab, monkeypatch):
    monkeypatch.setattr(commands, "FIRST_WRITE_SECONDS", 0.05)
    monkeypatch.setattr(tmux, "kill_session", lambda name: False)
    ctx = lab.ctx_with()
    lab.runtime.outcome = None
    res = make_handlers(ctx)["start"](lab.start_args(prompt="first"))
    # not a failed start: the pane lives, and the startup check or the monitor takes it up
    assert res.status == "done" and res.data["pane_pid"] == pane(9).pane_pid
    assert not pane(9).dead and ctx.session_map.get(9) is not None


def test_a_half_respawn_whose_kill_fails_names_the_pane_it_leaves(lab, monkeypatch):
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    first = h["start"](lab.start_args(agent_session_id=claude_id)).data["pane_pid"]
    lab.claude_records()
    os.kill(first, signal.SIGTERM)
    wait_for(lambda: pane(9) and pane(9).dead)
    real = tmux.respawn

    def respawn_then_refuse(*args, **kwargs):
        real(*args, **kwargs)
        raise TmuxRefused("server exited unexpectedly")

    monkeypatch.setattr(tmux, "respawn", respawn_then_refuse)
    monkeypatch.setattr(tmux, "kill_session", lambda name: False)
    res = h["resume"](resume_args(claude_id, cwd=str(lab.work)))
    assert res.status == "failed"
    assert res.detail == ("server exited unexpectedly; cs-9 could not be killed and is left "
                          "to the pane monitor")
    assert not pane(9).dead


def test_resume_refuses_a_live_pane_and_reopens_a_gone_session(lab):
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    first = h["start"](lab.start_args(agent_session_id=claude_id)).data["pane_pid"]
    lab.claude_records()
    _transcript(lab.work, claude_id)                     # what the real claude writes

    live = h["resume"](resume_args(claude_id, cwd=str(lab.work)))
    assert live.status == "failed" and live.detail == "session is running"

    os.kill(first, signal.SIGTERM)
    wait_for(lambda: pane(9) and pane(9).dead)
    res = h["resume"](resume_args(claude_id, cwd=str(lab.work)))
    assert res.status == "done" and res.data["pane_pid"] != first
    second = lab.claude_records(2)[1]
    assert second["ppid"] == res.data["pane_pid"] and pane(9).generation == 1
    assert second["argv"][-2:] == ["--resume", claude_id] and "next" not in second["argv"]
    assert "--session-id" not in second["argv"]
    assert second["env"]["WM_SESSION_ID"] == "9" and second["cwd"] == str(lab.work)
    entry = ctx.session_map.get(9)
    assert entry.generation == 1 and entry.pane_pid == res.data["pane_pid"]
    assert entry.agent_session_id == claude_id and not entry.identified

    tmux.kill_session("cs-9")
    res = h["resume"](resume_args(claude_id, generation=2, cwd=str(lab.work)))
    assert res.status == "done" and tmux.has_session("cs-9")
    third = lab.claude_records(3)[2]
    assert third["ppid"] == res.data["pane_pid"] and pane(9).generation == 2
    assert third["argv"][-2:] == ["--resume", claude_id]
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
    assert argv[-2:] == ["--session-id", claude_id] and "--resume" not in argv
    assert "fix the build" not in argv and "build" not in argv
    entry = ctx.session_map.get(9)
    assert (entry.agent_session_id, entry.prompted, entry.generation) == (claude_id, True, 1)

    # a message wins over the first prompt; with neither, claude opens with no prompt
    tmux.kill_session("cs-9")
    res = h["resume"]({**resume_args(claude_id, generation=2, message="go on",
                                     cwd=str(lab.work)), "prompt": "fix the build"})
    assert res.status == "done"
    argv = lab.claude_records(2)[1]["argv"]
    assert argv[-2:] == ["--session-id", claude_id] and "go on" not in argv
    tmux.kill_session("cs-9")
    res = h["resume"](resume_args(claude_id, generation=3, message=None, cwd=str(lab.work)))
    assert res.status == "done"
    argv = lab.claude_records(3)[2]["argv"]
    assert argv[-2:] == ["--session-id", claude_id] and "--resume" not in argv
    assert ctx.session_map.get(9).prompted is False


def test_a_resume_prompt_is_the_first_input_also_when_the_transcript_exists(lab):
    # core sends the first prompt when the start never got a result; the conversation may
    # still have been written, and the prompt must not be dropped
    ctx = lab.ctx_with()
    claude_id = str(uuid4())
    _transcript(lab.work, claude_id)
    res = make_handlers(ctx)["resume"]({**resume_args(claude_id, message=None,
                                                      cwd=str(lab.work)), "prompt": "fix it"})
    assert res.status == "done"
    argv = lab.claude_records()[0]["argv"]
    assert argv[-2:] == ["--resume", claude_id] and "fix it" not in argv
    entry, kwargs = lab.runtime.attached[0]
    assert kwargs["prompt"] == "fix it" and entry.prompted


def test_start_accepts_only_the_platform_origin(lab):
    h = make_handlers(lab.ctx_with())
    for n, origin in enumerate((None, "external", "local", "")):
        args = lab.start_args(session_id=20 + n, origin=origin)
        if origin is None:
            del args["origin"]
        res = h["start"](args)
        assert (res.status, res.detail) == ("failed", f"origin {origin!r} is not platform")
    assert lab.runtime.attached == [] and not tmux.has_session("cs-20")


class AnyModel:
    """A catalog in which every agent offers `opus`, without effort levels."""

    def models(self, agent):
        return ("opus",)

    def efforts(self, agent, model):
        return ()


def test_launch_from_kind(lab, monkeypatch):
    import dataclasses

    from wm_agent.adapters import registry
    specs = []

    def launch(spec, config):
        specs.append(spec)
        return registry.Launch(argv=["claude", "--from-the-kind"],
                               env={"WM_SESSION_ID": "9", "PATH": launchd_path_env(),
                                    "CLAUDE_CODE_ENABLE_TODO_TOOLS": "kind"},
                               unset=("ANTHROPIC_BASE_URL",))

    claude = registry.AGENTS["claude"]
    kind = dataclasses.replace(claude, name="picks", launch=launch,
                               capabilities={**claude.capabilities, "chosen_session_id": False})
    monkeypatch.setitem(registry.AGENTS, "picks", kind)
    ctx = dataclasses.replace(lab.ctx_with(), catalog=AnyModel())
    args = lab.start_args(agent="picks")
    del args["agent_session_id"]
    res = make_handlers(ctx)["start"](args)
    assert res.status == "done", res.detail
    (record,) = lab.claude_records()
    assert record["argv"] == ["claude", "--from-the-kind"]
    assert record["env"]["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "kind"
    assert record["env"]["ANTHROPIC_BASE_URL"] is None  # the kind's unset list
    assert record["env"]["ANTHROPIC_API_KEY"] == "sk-outer"  # not on the kind's list
    assert record["env"]["WM_SPOOL"] is None
    (spec,) = specs
    assert spec["session_id"] == 9 and spec["agent_session_id"] is None
    assert spec["model"] == "opus" and spec["effort"] is None and spec["fork"] is False
    assert spec["add_dirs"] == (paths.attachments_dir(9),)
    entry = ctx.session_map.get(9)
    assert entry.agent == "picks" and entry.agent_session_id is None
    assert pane(9).agent == "picks"


def test_acp_launch_env_and_strip(lab, agent_env, monkeypatch):
    # An ACP agent's pane runs `<program> acp` with the bridge marker, its id, its spool and
    # PATH, and without the API keys and Codex's home of the agent's own environment.
    import dataclasses

    names = (*_ENV_NAMES, "WM_BRIDGED", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_HOME",
             "HERMES_HOME")
    _executable(agent_env.home / ".local" / "bin" / "hermes",
                _FAKE_CLAUDE.format(python=sys.executable, log=str(lab.log), names=names))
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_HOME"):
        monkeypatch.setenv(name, "outer-" + name)
    monkeypatch.setenv("HERMES_HOME", "/hermes-home")
    ctx = dataclasses.replace(lab.ctx_with(), catalog=AnyModel())
    args = lab.start_args(agent="hermes", permission_mode="ask")
    del args["agent_session_id"]
    res = make_handlers(ctx)["start"](args)
    assert res.status == "done", res.detail
    (record,) = lab.claude_records()
    assert record["argv"] == ["hermes", "acp"]
    env = record["env"]
    assert env["WM_BRIDGED"] == "1" and env["WM_SESSION_ID"] == "9"
    assert env["WM_SPOOL"] == str(lab.spool) and env["PATH"] == launchd_path_env()
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_HOME"):
        assert env[name] is None, name
    assert env["HERMES_HOME"] == "/hermes-home"  # the agent's own config stays its own
    assert ctx.session_map.get(9).agent == "hermes"
    # a Mooring mode the profile does not map is refused
    refused = make_handlers(ctx)["start"]({**args, "session_id": 10, "permission_mode": "plan"})
    assert (refused.status, refused.detail) == ("failed", "bad_permission_mode")


def test_start_fails_and_its_session_goes_when_the_bridge_never_takes_the_first_input(
        lab, monkeypatch):
    monkeypatch.setattr(commands, "FIRST_WRITE_SECONDS", 0.05)
    ctx = lab.ctx_with()
    lab.runtime.outcome = None
    res = make_handlers(ctx)["start"](lab.start_args(prompt="first"))
    assert (res.status, res.detail) == ("failed",
                                        "the session's bridge did not take its first input")
    assert not tmux.has_session("cs-9") and ctx.session_map.get(9) is None
    # the input is kept nowhere: not in the agent's state folder
    state = paths.state_dir()
    assert not state.exists() or all(
        "first" not in f.read_text(errors="replace") for f in state.rglob("*") if f.is_file())


def test_a_start_whose_claude_exited_first_is_done_and_keeps_its_pane(lab):
    ctx = lab.ctx_with()
    lab.runtime.outcome = "gone"
    res = make_handlers(ctx)["start"](lab.start_args(prompt="first"))
    assert res.status == "done" and tmux.has_session("cs-9")
    assert ctx.session_map.get(9) is not None


def test_a_timeout_with_tmux_unreadable_counts_the_pane_as_live_and_kills_it(lab, monkeypatch):
    monkeypatch.setattr(commands, "FIRST_WRITE_SECONDS", 0.05)
    ctx = lab.ctx_with()
    lab.runtime.outcome = None
    real = tmux.list_panes
    monkeypatch.setattr(tmux, "list_panes", lambda: None)
    res = make_handlers(ctx)["start"](lab.start_args(prompt="first"))
    monkeypatch.setattr(tmux, "list_panes", real)
    assert res.status == "failed" and not tmux.has_session("cs-9")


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
    assert argv[-2:] == ["--resume", claude_id] and "--session-id" not in argv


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
    monkeypatch.setattr(tmux, "has_session", lambda name: True)

    def list_panes():
        dead = dies_at is not None and dies_at(clock)
        return [PaneInfo(9, dead, 0 if dead else None, None, dead_pid if dead else 4242, 0)]

    monkeypatch.setattr(tmux, "list_panes", list_panes)


def _stop(clock, runtime=None):
    ctx = CommandContext(config=AgentConfig((Path("/"),), ()),
                         session_map=SessionMap(), cswap=Cswap(), spool_dir=Path("/s"),
                         runtime=runtime or FakeRuntime(), catalog=NO_CATALOG)
    return make_handlers(ctx, sleep=clock.sleep, monotonic=clock.monotonic,
                         kill=clock.kill)["stop"]({"session_id": 9})


def test_stop_closes_then_escalates_to_sigterm_then_sigkill(monkeypatch):
    clock = Clock()
    runtime = FakeRuntime()
    _fake_stop_tmux(monkeypatch, clock)
    res = _stop(clock, runtime)
    assert res.status == "failed" and res.detail == "still running"
    assert runtime.stopped == [9]
    assert [(pid, sig) for pid, sig, _ in clock.kills] == [(4242, signal.SIGTERM),
                                                          (4242, signal.SIGKILL)]
    assert 5 <= clock.kills[0][2] < 6 and 16 <= clock.kills[1][2] < 17
    assert 18 <= clock.now < 19

    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: c.now >= 1.0)
    res = _stop(clock)
    assert res.status == "done" and res.detail == "stopped after close"
    assert clock.kills == []

    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: len(c.kills) == 1)
    res = _stop(clock)
    assert res.detail == "stopped after SIGTERM" and len(clock.kills) == 1

    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: len(c.kills) == 2)
    assert _stop(clock).detail == "stopped after SIGKILL"


_STUBBORN = ("import signal, sys, time\n"
             "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
             "print('ready', flush=True)\n"
             "time.sleep(60)\n")


@pytest.mark.parametrize("same_start", [True, False])
def test_the_last_resort_kills_the_agent_process_before_the_bridge(monkeypatch, same_start):
    """A child that ignores SIGTERM and stdin EOF is killed, with its process group, by pid and
    start time before the bridge, so it never outlives a killed bridge; a pid that runs another process is left."""
    import subprocess
    from datetime import UTC, datetime

    import psutil
    # its own process group, as the bridge starts it: a `cswap run` before claude dies with it
    child = subprocess.Popen([sys.executable, "-c", _STUBBORN], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, start_new_session=True)
    try:
        child.stdout.readline()
        clock = Clock()
        _fake_stop_tmux(monkeypatch, clock)
        start = psutil.Process(child.pid).create_time() + (0 if same_start else -100)
        smap = SessionMap()
        smap.put(Entry(session_id=9, generation=0, pane_pid=4242, origin="platform",
                       started_at=datetime.now(UTC), prompted=True, identified=True,
                       agent_session_id=None, transcript_path=None, agent="claude", agent_pid=child.pid,
                       agent_start=start))

        def kill(pid, sig):
            clock.kill(pid, sig)
            if abs(pid) == child.pid:
                os.kill(pid, sig)

        ctx = CommandContext(config=AgentConfig((Path("/"),), ()),
                             session_map=smap, cswap=Cswap(), spool_dir=Path("/s"),
                             runtime=FakeRuntime(), catalog=NO_CATALOG)
        res = make_handlers(ctx, sleep=clock.sleep, monotonic=clock.monotonic,
                            kill=kill)["stop"]({"session_id": 9})
        assert res.status == "failed"
        kills = [(pid, sig) for pid, sig, _ in clock.kills]
        if same_start:
            assert kills == [(4242, signal.SIGTERM), (-child.pid, signal.SIGKILL),
                             (4242, signal.SIGKILL)]
            assert child.wait(5) == -signal.SIGKILL
        else:
            assert kills == [(4242, signal.SIGTERM), (4242, signal.SIGKILL)]
            assert child.poll() is None
    finally:
        child.kill()
        child.wait(5)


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
    assert _stop(clock).detail == "stopped after close"
    assert marks == [(9, 0, 1.0)]


def test_a_dead_pane_tmux_prints_with_no_pid_is_still_marked_stopped(monkeypatch):
    marks = []
    monkeypatch.setattr(tmux, "mark_stopped", lambda sid, gen: marks.append((sid, gen)) or True)
    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: c.now >= 1.0, dead_pid=None)
    assert _stop(clock).detail == "stopped after close"
    assert marks == [(9, 0)]


def test_stop_without_a_session_is_not_running_and_a_live_one_stops(lab):
    h = make_handlers(lab.ctx_with())
    res = h["stop"]({"session_id": 9})
    assert res.status == "done" and res.detail == "not running"
    h["start"](lab.start_args())
    lab.claude_records()
    res = h["stop"]({"session_id": 9})
    assert res.status == "done" and res.detail == "stopped after close"
    assert lab.runtime.stopped == [9]
    assert pane(9).dead  # the pane stays; the monitor reports the end
    assert pane(9).stopped  # and kills it once core has the end


# --- the hand-over between the panel and this Mac ----------------------------------------------

STOP_EXTERNAL = {"agent_pid": 4321, "agent_pid_start": "2026-12-01T09:00:00+00:00"}


def test_resume_with_stop_external_stops_then_resumes(lab, monkeypatch):
    ctx = lab.ctx_with()
    calls = []

    def stop_external(pid, start, **kwargs):
        # the hand-started claude is stopped before the bridge's pane opens
        calls.append(("stop", pid, start.isoformat(), tmux.has_session("cs-9"),
                      kwargs.get("spool_dir")))

    monkeypatch.setattr(handoff, "stop_external", stop_external)
    claude_id = str(uuid4())
    _transcript(lab.work, claude_id)
    args = {**resume_args(claude_id, cwd=str(lab.work)), "stop_external": STOP_EXTERNAL}
    res = make_handlers(ctx)["resume"](args)
    assert res.status == "done" and res.data["external_stopped"] is True
    assert calls == [("stop", 4321, "2026-12-01T09:00:00+00:00", False, ctx.spool_dir)]
    (claude,) = lab.claude_records()
    assert claude["argv"][-2:] == ["--resume", claude_id] and pane(9) is not None


@pytest.mark.parametrize(("reason", "detail"), [
    ("external_still_running", "the session in the terminal did not stop"),
    ("dialog_open", "a dialog is open in the terminal")])
def test_resume_with_stop_external_failure_fails(lab, monkeypatch, reason, detail):
    ctx = lab.ctx_with()

    def stop_external(pid, start, **kwargs):
        raise argv_mod.Refused(reason)

    monkeypatch.setattr(handoff, "stop_external", stop_external)
    args = {**resume_args(str(uuid4()), cwd=str(lab.work)), "stop_external": STOP_EXTERNAL}
    res = make_handlers(ctx)["resume"](args)
    assert (res.status, res.detail) == ("failed", detail)
    assert res.data == {"external_stopped": False}
    assert not tmux.has_session("cs-9") and lab.runtime.attached == []


def test_external_stopped_is_reported_on_every_outcome(lab, monkeypatch):
    ctx = lab.ctx_with()
    monkeypatch.setattr(handoff, "stop_external", lambda pid, start, **kw: None)
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    args = {**resume_args(claude_id, cwd=str(lab.work)), "stop_external": STOP_EXTERNAL}
    # refused before the stop: the process was not stopped
    res = h["resume"]({**args, "model": "nope"})
    assert (res.status, res.data) == ("failed", {"external_stopped": False})
    # stopped, then the headless start failed: it was stopped all the same
    monkeypatch.setattr(tmux, "new_session", lambda *a, **kw: (_ for _ in ()).throw(
        TmuxRefused("tmux refused")))
    res = h["resume"](args)
    assert (res.status, res.data) == ("failed", {"external_stopped": True})
    # a resume without stop_external reports nothing of it
    res = h["resume"](resume_args(claude_id, cwd=str(lab.work)))
    assert res.status == "failed" and "external_stopped" not in (res.data or {})


def _stop_with(clock, args):
    ctx = CommandContext(config=AgentConfig((Path("/"),), ()),
                         session_map=SessionMap(), cswap=Cswap(), spool_dir=Path("/s"),
                         runtime=FakeRuntime(), catalog=NO_CATALOG)
    return make_handlers(ctx, sleep=clock.sleep, monotonic=clock.monotonic,
                         kill=clock.kill)["stop"](args)


def test_stop_with_handoff_writes_record_after_pane_dies(monkeypatch, tmp_path):
    claude_id = str(uuid4())
    args = {"session_id": 9, "handoff": {"agent": "claude", "agent_session_id": claude_id,
                                         "cwd": str(tmp_path), "account": 2}}
    seen = []
    real_stage = handoff.stage

    def stage(*a, **kw):
        seen.append(clock.now)
        return real_stage(*a, **kw)

    monkeypatch.setattr(handoff, "stage", stage)
    # a stop that gives up leaves no record
    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock)
    assert _stop_with(clock, args).status == "failed"
    assert handoff.read(9) is None and seen == []

    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: c.now >= 1.0)
    marks = []
    monkeypatch.setattr(tmux, "mark_stopped", lambda sid, gen: marks.append(
        (sid, gen, (handoff.folder() / "9-0.staged").exists())) or True)
    assert _stop_with(clock, args).detail == "stopped after close"
    assert seen == [1.0]  # once the pane is seen dead
    # staged before the pane is marked stopped (which lets the monitor reap it at the ack);
    # the monitor publishes it once core has the pane's end
    assert marks == [(9, 0, True)] and handoff.read(9) is None
    assert handoff.publish(9, 0)
    record = handoff.read(9)
    assert (record.agent_session_id, record.cwd, record.account) == (claude_id, str(tmp_path), 2)

    # a plain stop writes none
    handoff.remove(9)
    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock, dies_at=lambda c: c.now >= 1.0)
    assert _stop_with(clock, {"session_id": 9}).status == "done" and handoff.read(9) is None


def test_stop_of_a_session_no_longer_running_still_writes_the_record(monkeypatch, tmp_path):
    # no pane: its end reached core before the monitor reaped it, so the record is final
    monkeypatch.setattr(tmux, "has_session", lambda name: False)
    args = {"session_id": 9, "handoff": {"agent": "claude", "agent_session_id": str(uuid4()),
                                         "cwd": str(tmp_path)}}
    res = _stop_with(Clock(), args)
    assert (res.status, res.detail) == ("done", "not running")
    assert handoff.read(9).account is None


def test_stop_with_a_malformed_handoff_fails_and_stops_nothing(monkeypatch):
    clock = Clock()
    _fake_stop_tmux(monkeypatch, clock)
    res = _stop_with(clock, {"session_id": 9, "handoff": {
        "agent": "claude", "agent_session_id": "x; rm -rf ~", "cwd": "/w"}})
    assert (res.status, res.detail) == ("failed", "handoff agent_session_id is not a UUID")
    assert clock.kills == [] and handoff.read(9) is None


def test_start_and_resume_remove_record(lab):
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    handoff.write(9, "claude", claude_id, str(lab.work), None, datetime.now(UTC))
    assert h["start"](lab.start_args(agent_session_id=claude_id)).status == "done"
    assert handoff.read(9) is None
    lab.claude_records()
    _transcript(lab.work, claude_id)
    h["stop"]({"session_id": 9})
    handoff.write(9, "claude", claude_id, str(lab.work), None, datetime.now(UTC))
    assert h["resume"](resume_args(claude_id, cwd=str(lab.work))).status == "done"
    assert handoff.read(9) is None


def test_a_start_or_resume_that_fails_before_its_pane_keeps_the_record(lab, monkeypatch):
    ctx = lab.ctx_with()
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    handoff.write(9, "claude", claude_id, str(lab.work), None, datetime.now(UTC))
    with monkeypatch.context() as m:  # a start of a session that exists
        m.setattr(tmux, "has_session", lambda name: True)
        assert h["start"](lab.start_args(agent_session_id=claude_id)).status == "failed"
    assert handoff.read(9) is not None
    with monkeypatch.context() as m:  # a tmux that cannot be read
        m.setattr(tmux, "list_panes", lambda: None)
        assert h["resume"](resume_args(claude_id, cwd=str(lab.work))).status == "failed"
    assert handoff.read(9) is not None

    def refuse(pid, start, **kwargs):
        raise argv_mod.Refused("dialog_open")

    with monkeypatch.context() as m:  # a terminal claude that does not stop
        m.setattr(handoff, "stop_external", refuse)
        args = {**resume_args(claude_id, cwd=str(lab.work)), "stop_external": STOP_EXTERNAL}
        assert h["resume"](args).status == "failed"
    assert handoff.read(9) is not None


def test_a_stop_whose_pane_is_reaped_before_the_record_is_staged_publishes_it(monkeypatch,
                                                                              tmp_path):
    clock = Clock()
    monkeypatch.setattr(tmux, "has_session", lambda name: True)
    monkeypatch.setattr(tmux, "mark_stopped", lambda sid, gen: True)
    answers = [[PaneInfo(9, False, None, None, 4242, 0)],     # the stop's first look
               [PaneInfo(9, True, 0, None, 4242, 0)],         # seen dead: staged
               []]                                            # reaped before the check after it
    monkeypatch.setattr(tmux, "list_panes", lambda: answers.pop(0))
    args = {"session_id": 9, "handoff": {"agent": "claude", "agent_session_id": str(uuid4()),
                                         "cwd": str(tmp_path)}}
    assert _stop_with(clock, args).status == "done"
    assert handoff.read(9) is not None
    assert list(handoff.folder().glob("*.staged")) == []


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
        assert h["start"](lab.start_args(session_id=sid, agent_session_id=claude_id)).status == "done"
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
    daemon._reap(9, 0)
    assert pane(9) is None and ctx.session_map.get(9) is None
    res = restart(9)
    assert res.status == "done" and res.data["pane_pid"] != old_pid
    assert pane(9).generation == 1 and not pane(9).dead
    assert ctx.session_map.get(9).generation == 1

    # resume first: the pane is respawned as generation 1, and the late reap of generation 0
    # leaves the live pane, the map entry and the attachments folder alone
    assert restart(10).status == "done"
    assert pane(10).generation == 1 and not pane(10).dead
    daemon._reap(10, 0)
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
    ctx = CommandContext(config=AgentConfig((Path("/"),), ()),
                         session_map=SessionMap(), cswap=Cswap(), spool_dir=Path("/s"),
                         runtime=FakeRuntime(), catalog=NO_CATALOG)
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

    def new_session(session_id, cwd, argv, env, generation, unset, **kwargs):
        folder = paths.attachments_dir(session_id)
        seen.append((folder.is_dir(), stat.S_IMODE(folder.stat().st_mode), argv))
        return real(session_id, cwd, argv, env, generation, unset, **kwargs)

    monkeypatch.setattr(tmux, "new_session", new_session)
    h = make_handlers(ctx)
    claude_id = str(uuid4())
    assert h["start"](lab.start_args(session_id=9, agent_session_id=claude_id)).status == "done"
    grant = _grant(paths.attachments_dir(9))
    assert seen[0][:2] == (True, 0o700) and _option(seen[0][2], "--settings") == grant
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
                     {"PATH": launchd_path_env()}, 0, agent="claude")
    lab.claude_records()
    res = make_handlers(ctx)["start"](lab.start_args(fork_from=source, agent_session_id=new,
                                                     prompt="try b", title="T (fork)"))
    assert res.status == "done" and res.data == {"pane_pid": res.data["pane_pid"],
                                                 "account": None}
    argv = lab.claude_records(2)[1]["argv"]
    assert argv == [*HEADLESS, "--settings", _grant(paths.attachments_dir(9)),
                    "--permission-mode", "auto", "--allow-dangerously-skip-permissions",
                    "--model", "opus", "--effort", "high",
                    "--resume", source, "--fork-session", "--session-id", new]
    assert ctx.session_map.get(9).agent_session_id == new


def _conversation(cwd: Path, agent_session_id: str) -> tuple[Path, list[str]]:
    """A two-prompt transcript; the uuids of its two prompts."""
    prompts = [str(uuid4()), str(uuid4())]
    lines = []
    for n, at in enumerate(prompts):
        lines += [{"type": "queue-operation", "operation": "enqueue"},
                  {"type": "queue-operation", "operation": "dequeue"},
                  {"type": "user", "uuid": at, "message": {"content": f"prompt {n}"}},
                  {"type": "assistant", "uuid": str(uuid4()), "message": {"content": []}}]
    path = project_dir_for(str(cwd)) / f"{agent_session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({**line, "sessionId": agent_session_id}) + "\n"
                            for line in lines))
    return path, prompts


def test_start_fork_at_resumes_a_cut_copy_under_the_new_id(lab):
    ctx = lab.ctx_with()
    source, new = str(uuid4()), str(uuid4())
    path, prompts = _conversation(lab.work, source)
    before = path.read_bytes()
    res = make_handlers(ctx)["start"](lab.start_args(fork_from=source, fork_at=prompts[0],
                                                     agent_session_id=new, prompt="try b",
                                                     title="T (fork)"))
    assert res.status == "done", res.detail
    argv = lab.claude_records()[0]["argv"]
    assert argv == [*HEADLESS, "--settings", _grant(paths.attachments_dir(9)),
                    "--permission-mode", "auto", "--allow-dangerously-skip-permissions",
                    "--model", "opus", "--effort", "high",
                    "--resume", new]
    copy = project_dir_for(str(lab.work)) / f"{new}.jsonl"
    kept = [json.loads(line) for line in copy.read_text().splitlines()]
    assert [line["type"] for line in kept] == ["queue-operation", "queue-operation", "user",
                                               "assistant"]
    assert {line["sessionId"] for line in kept} == {new}
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert path.read_bytes() == before
    assert ctx.session_map.get(9).agent_session_id == new


def test_start_fork_at_a_missing_message_starts_nothing(lab):
    ctx = lab.ctx_with()
    source, new = str(uuid4()), str(uuid4())
    _conversation(lab.work, source)
    h = make_handlers(ctx)
    res = h["start"](lab.start_args(fork_from=source, fork_at=str(uuid4()),
                                    agent_session_id=new))
    assert res.status == "failed" and res.detail == "message not found in this conversation"
    res = h["start"](lab.start_args(fork_at=str(uuid4()), agent_session_id=new))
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
                                                     agent_session_id=new))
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
                                                     agent_session_id=new, worktree=True))
    assert res.status == "done"
    tree = repo / ".claude" / "worktrees" / "cs-9"
    record = lab.claude_records()[0]
    assert record["cwd"] == str(tree) and res.data["cwd"] == str(tree)
    assert record["argv"][-5:] == ["--resume", source, "--fork-session", "--session-id", new]
    assert not (project_dir_for(str(tree)) / f"{source}.jsonl").exists()


def test_start_fork_at_in_a_new_worktree_puts_the_copy_in_the_worktree_folder(lab):
    ctx = lab.ctx_with()
    repo = _repo(lab)
    source, new = str(uuid4()), str(uuid4())
    _, prompts = _conversation(repo, source)
    res = make_handlers(ctx)["start"](lab.start_args(cwd=repo, fork_from=source,
                                                     fork_at=prompts[0], agent_session_id=new,
                                                     worktree=True))
    assert res.status == "done", res.detail
    tree = repo / ".claude" / "worktrees" / "cs-9"
    record = lab.claude_records()[0]
    assert record["cwd"] == str(tree) and record["argv"][-2:] == ["--resume", new]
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
    assert h["start"](lab.start_args(session_id=9, agent_session_id=claude_id)).status == "done"
    assert h["start"](lab.start_args(session_id=10, fork_from=source)).status == "done"
    lab.claude_records(2)
    os.kill(pane(9).pane_pid, signal.SIGTERM)
    wait_for(lambda: pane(9) and pane(9).dead)
    assert h["resume"](resume_args(claude_id, cwd=str(lab.work))).status == "done"
    records = lab.claude_records(3)
    assert [r["env"]["CLAUDE_CODE_ENABLE_TODO_TOOLS"] for r in records] == ["1"] * 3
    assert [r["env"]["ANTHROPIC_API_KEY"] for r in records] == [None] * 3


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


# --- Codex ---------------------------------------------------------------------------------

_CODEX_ENV = ("CODEX_HOME", "WM_BRIDGED", "WM_SESSION_ID", "WM_SPOOL", "OPENAI_API_KEY",
              "CODEX_API_KEY", "ANTHROPIC_API_KEY", *SESSION_SCOPED)


def codex_lab(lab, agent_env, homes):
    """The lab with a fake `codex` that records its argv and environment, both agents in the
    catalog and `homes` as the Codex accounts; an agent run with both API keys set."""
    _executable(agent_env.home / ".local" / "bin" / "codex",
                _FAKE_CLAUDE.format(python=sys.executable, log=str(lab.log), names=_CODEX_ENV)
                .replace('"name": "claude"', '"name": "codex"'))
    lab.monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    lab.monkeypatch.setenv("CODEX_API_KEY", "sk-codex")
    ctx = lab.ctx_with()
    path = lab.spool.parent / "agents.json"
    entries = json.loads(path.read_text()) + [
        {"agent": "codex", "version": "0.151.0", "signed_in": True,
         "models": [{"value": "gpt-5.5-codex", "label": "GPT-5.5 Codex", "efforts": ["high"]}],
         "default_model": "gpt-5.5-codex"}]
    path.write_text(json.dumps(entries))
    config = AgentConfig(roots=(lab.work,), forbidden_modes=(), codex_homes=tuple(homes))
    return CommandContext(config=config, session_map=ctx.session_map, cswap=ctx.cswap,
                          spool_dir=lab.spool, runtime=lab.runtime,
                          catalog=Catalog(path, {"claude": (lambda _: None, lambda: None),
                                                 "codex": (lambda _: None, lambda: None)}))


def codex_args(**extra):
    args = {"session_id": 9, "generation": 0, "origin": "platform", "agent": "codex",
            "model": "gpt-5.5-codex", "effort": "high", "permission_mode": "ask",
            "prompt": "hi"}
    args.update(extra)
    return args


def codex_records(lab, count=1):
    def ready():
        records = [r for r in read_log(lab.log) if r["name"] == "codex"]
        return records if len(records) >= count else None
    return wait_for(ready)


def test_start_on_account_sets_codex_home(lab, agent_env, tmp_path):
    homes = [tmp_path / "codex-1", tmp_path / "codex-2"]
    ctx = codex_lab(lab, agent_env, homes)
    res = make_handlers(ctx)["start"](codex_args(cwd=str(lab.work), account=2))
    assert res.status == "done", res.detail
    assert res.data["account"] == 2
    (record,) = codex_records(lab)
    assert record["argv"] == ["codex", "app-server"]
    assert record["env"]["CODEX_HOME"] == str(homes[1])
    assert record["env"]["WM_BRIDGED"] == "1" and record["env"]["WM_SESSION_ID"] == "9"
    assert pane(9).agent == "codex"
    ((entry, kwargs),) = lab.runtime.attached
    assert entry.agent == "codex" and entry.agent_session_id is None
    assert kwargs["opening"] == {"start": "new", "source": None, "cwd": str(lab.work)}
    # an account this Mac does not have is refused before any pane opens
    res = make_handlers(ctx)["start"](codex_args(session_id=10, cwd=str(lab.work), account=3))
    assert (res.status, res.detail) == ("failed", "unknown_account")
    assert pane(10) is None
    assert not paths.attachments_dir(10).exists()
    res = make_handlers(ctx)["resume"]({**codex_args(session_id=11, cwd=str(lab.work),
                                                     account=3, message="next"),
                                        "agent_session_id": "thread_01:ab"})
    assert (res.status, res.detail) == ("failed", "unknown_account")
    assert not paths.attachments_dir(11).exists()


def test_start_without_account_uses_first_home(lab, agent_env, tmp_path):
    homes = [tmp_path / "codex-1", tmp_path / "codex-2"]
    ctx = codex_lab(lab, agent_env, homes)
    res = make_handlers(ctx)["start"](codex_args(cwd=str(lab.work)))
    assert res.status == "done" and res.data["account"] is None
    assert codex_records(lab)[0]["env"]["CODEX_HOME"] == str(homes[0])


def test_api_keys_stripped_everywhere(lab, agent_env, tmp_path, monkeypatch):
    """Neither the pane, the probe nor the one-shot of the accounts sees an API key."""
    from wm_agent import codex_accounts
    from wm_agent.adapters import codex_launch
    ctx = codex_lab(lab, agent_env, [tmp_path / "codex-1"])
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-anthropic")
    assert make_handlers(ctx)["start"](codex_args(cwd=str(lab.work))).status == "done"
    env = codex_records(lab)[0]["env"]
    assert env["OPENAI_API_KEY"] is None and env["CODEX_API_KEY"] is None
    assert env["ANTHROPIC_API_KEY"] is None
    assert all(env[name] is None for name in SESSION_SCOPED)
    seen = []

    def run(argv, *, env, **kwargs):
        seen.append(env)
        return [{"data": [], "nextCursor": None}, {"account": None}]

    outer = dict(os.environ)
    codex_launch.probe(env=outer, cwd=tmp_path, config=ctx.config, run=run,
                       version_of=lambda env: None)
    codex_accounts.read(ctx.config.codex_homes, env=outer, cwd=tmp_path, run=run)
    assert len(seen) == 2
    for child in seen:
        assert not {"OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY"} & set(child)
        assert child["CODEX_HOME"] == str(tmp_path / "codex-1")


def test_codex_resume_and_fork_go_by_thread_id(lab, agent_env, tmp_path):
    """No conversation file is looked up for Codex: its threads are found by id."""
    ctx = codex_lab(lab, agent_env, [tmp_path / "codex-1"])
    h = make_handlers(ctx)
    res = h["start"](codex_args(cwd=str(lab.work), resume_from="thread_01:ab"))
    assert res.status == "done", res.detail
    ((entry, kwargs),) = lab.runtime.attached
    assert entry.agent_session_id == "thread_01:ab"
    assert kwargs["opening"] == {"start": "resume", "source": "thread_01:ab",
                                 "cwd": str(lab.work)}
    res = h["start"](codex_args(session_id=10, cwd=str(lab.work), fork_from="thread_01:ab"))
    assert res.status == "done", res.detail
    assert lab.runtime.attached[-1][1]["opening"]["start"] == "fork"
    tmux.kill_session("cs-9")
    res = h["resume"]({**codex_args(generation=1, cwd=str(lab.work), message="next"),
                       "agent_session_id": "thread_01:ab"})
    assert res.status == "done", res.detail
    entry, kwargs = lab.runtime.attached[-1]
    assert entry.agent_session_id == "thread_01:ab" and kwargs["prompt"] == "next"
    assert kwargs["opening"] == {"start": "resume", "source": "thread_01:ab",
                                 "cwd": str(lab.work)}


def test_a_start_that_carries_a_conversation_writes_it_and_points_the_first_prompt_at_it(lab):
    import dataclasses

    from wm_agent.chat_frames import History

    reads = []

    def read_history(agent, account, conversation, after, cwd):
        reads.append((agent, account, conversation, cwd))
        return History(items=[{"id": "1", "kind": "user", "text": "Fix the login"}])

    ctx = dataclasses.replace(lab.ctx_with(), read_history=read_history)
    res = make_handlers(ctx)["start"](lab.start_args(
        prompt="go on", carry_from={"agent": "hermes", "conversation": "abc", "account": None}))
    assert res.status == "done", res.detail
    assert reads == [("hermes", None, "abc", str(lab.work))]
    path = paths.attachments_dir(9) / "previous-conversation.md"
    assert "Fix the login" in path.read_text()
    _, kwargs = lab.runtime.attached[0]
    assert kwargs["prompt"] == (f"This continues an earlier Hermes conversation in this folder. "
                                f"It is in {path}; read it first.\n\ngo on")
