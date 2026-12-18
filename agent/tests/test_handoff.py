"""The hand-over between the panel and this Mac: stopping a hand-started claude for the panel,
the handoff record, and `mooring continue`. No real process is signalled and nothing is exec'd:
`procs`, `kill`, the clock, `execvpe` and core are fakes."""
import json
import os
import signal
import stat
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from wm_agent import argv, handoff, spool
from wm_agent.config import config_path
from wm_agent.http import CoreUnreachable

START = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now = 0.0
        self.kills: list[tuple[int, int, float]] = []

    def sleep(self, seconds):
        self.now += seconds

    def monotonic(self):
        return self.now

    def kill(self, pid, sig):
        self.kills.append((pid, sig, self.now))


class FakeProcs:
    """A pid that is `ours` (alive with the registered start time and a claude) while
    `alive(clock)` holds; `start` is the start time the pid now has."""

    def __init__(self, clock, alive=lambda c: True, start=START, claude=True):
        self.clock, self.alive, self.start, self.claude = clock, alive, start, claude
        self.asked: list[str] = []

    def is_alive(self, pid, start):
        self.asked.append("is_alive")
        return self.alive(self.clock) and start == self.start

    def runs_claude(self, pid):
        self.asked.append("runs_claude")
        return self.claude


def stop(clock, procs, tmp_path, pid=4321, start=START):
    return handoff.stop_external(pid, start, kill=clock.kill, sleep=clock.sleep,
                                 monotonic=clock.monotonic, procs_mod=procs,
                                 spool_dir=tmp_path / "spool")


# --- stopping the hand-started process ------------------------------------------------------

def test_stop_external_escalates(tmp_path):
    clock = Clock()
    with pytest.raises(argv.Refused) as refused:
        stop(clock, FakeProcs(clock), tmp_path)
    assert refused.value.reason == "external_still_running"
    assert [(pid, sig) for pid, sig, _ in clock.kills] == [
        (4321, signal.SIGINT), (4321, signal.SIGTERM), (4321, signal.SIGKILL)]
    assert clock.kills[0][2] == 0
    assert 5 <= clock.kills[1][2] < 6 and 15 <= clock.kills[2][2] < 16
    assert 17 <= clock.now < 18


def test_stop_external_stops_at_first_exit(tmp_path):
    clock = Clock()
    stop(clock, FakeProcs(clock, alive=lambda c: not c.kills), tmp_path)
    assert [sig for _, sig, _ in clock.kills] == [signal.SIGINT]
    assert clock.now < handoff.INT_TERM_AFTER


def test_stop_external_skips_reused_pid(tmp_path):
    # the hand-started claude ended and its pid now runs another process
    clock = Clock()
    stop(clock, FakeProcs(clock, start=START + timedelta(minutes=3)), tmp_path)
    assert clock.kills == []
    clock = Clock()
    stop(clock, FakeProcs(clock, claude=False), tmp_path)  # same start, not a claude
    assert clock.kills == []


def test_stop_external_rechecks_before_each_signal(tmp_path):
    clock = Clock()
    procs = FakeProcs(clock)

    def alive(c):
        if c.now >= 2.0:
            procs.start = START + timedelta(seconds=30)  # reused between SIGINT and SIGTERM
        return True

    procs.alive = alive
    stop(clock, procs, tmp_path)
    assert [sig for _, sig, _ in clock.kills] == [signal.SIGINT]


def test_a_pid_gone_while_signalled_counts_as_stopped(tmp_path):
    clock = Clock()

    def kill(pid, sig):
        raise ProcessLookupError

    handoff.stop_external(4321, START, kill=kill, sleep=clock.sleep, monotonic=clock.monotonic,
                          procs_mod=FakeProcs(clock, alive=lambda c: c.now < 1.0),
                          spool_dir=tmp_path / "spool")


def test_dialog_marker_refuses(tmp_path):
    clock = Clock()
    spool.set_marker(4321, "permission", "k1", spool=tmp_path / "spool")
    with pytest.raises(argv.Refused) as refused:
        stop(clock, FakeProcs(clock), tmp_path)
    assert refused.value.reason == "dialog_open" and clock.kills == []
    # another pid's marker is not this process's dialog
    clock = Clock()
    for path in (tmp_path / "spool").glob("4321.waiting.*"):
        path.unlink()
    spool.set_marker(999, "question", "k2", spool=tmp_path / "spool")
    stop(clock, FakeProcs(clock, alive=lambda c: not c.kills), tmp_path)
    assert [sig for _, sig, _ in clock.kills] == [signal.SIGINT]


# --- the record --------------------------------------------------------------------------------

def test_record_modes_and_sweep(agent_env, tmp_path):
    claude_id = str(uuid4())
    handoff.write(7, "claude", claude_id, str(tmp_path), 2, NOW)
    handoff.write(8, "claude", str(uuid4()), str(tmp_path), None, NOW - timedelta(days=8))
    folder = handoff.folder()
    assert folder == agent_env.state_dir / "handoffs"
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((folder / "7.json").stat().st_mode) == 0o600
    body = json.loads((folder / "7.json").read_text())
    assert body == {"session_id": 7, "agent": "claude", "agent_session_id": claude_id,
                    "cwd": str(tmp_path), "account": 2, "at": "2026-12-05T12:00:00Z"}
    record = handoff.read(7)
    assert (record.session_id, record.agent_session_id, record.cwd, record.account) == (
        7, claude_id, str(tmp_path), 2)
    # seven days after `at` a record goes
    assert handoff.pending(NOW) == [{"session_id": 7, "at": "2026-12-05T12:00:00Z"}]
    assert not (folder / "8.json").exists() and handoff.read(8) is None
    assert handoff.pending(NOW + timedelta(days=7, seconds=1)) == []
    assert handoff.read(7) is None


def test_remove_and_a_malformed_record(agent_env, tmp_path):
    handoff.write(7, "claude", str(uuid4()), str(tmp_path), None, NOW)
    handoff.remove(7)
    handoff.remove(7)  # a second remove is no error
    assert handoff.read(7) is None
    handoff.folder().mkdir(parents=True, exist_ok=True)
    (handoff.folder() / "9.json").write_text(json.dumps(
        {"session_id": 9, "agent": "claude", "agent_session_id": "x; rm -rf ~",
         "cwd": str(tmp_path), "account": None, "at": "2026-12-05T12:00:00Z"}))
    assert handoff.read(9) is None and handoff.pending(NOW) == []


def test_a_staged_record_is_invisible_until_published(agent_env, tmp_path):
    claude_id = str(uuid4())
    handoff.stage(7, 3, "claude", claude_id, str(tmp_path), None, NOW)
    assert stat.S_IMODE((handoff.folder() / "7-3.staged").stat().st_mode) == 0o600
    assert handoff.read(7) is None and handoff.pending(NOW) == []
    assert not handoff.publish(7, 2)       # another generation's end publishes nothing
    assert handoff.publish(7, 3)
    assert handoff.read(7).agent_session_id == claude_id
    assert not handoff.publish(7, 3)       # once
    # a start or resume of the session drops a staged one too
    handoff.stage(7, 4, "claude", claude_id, str(tmp_path), None, NOW)
    handoff.remove(7)
    assert not handoff.publish(7, 4) and handoff.read(7) is None
    # a staged record older than KEEP_DAYS goes with the sweep
    handoff.stage(8, 0, "claude", claude_id, str(tmp_path), None, NOW - timedelta(days=8))
    os.utime(handoff.folder() / "8-0.staged", (0, (NOW - timedelta(days=8)).timestamp()))
    handoff.pending(NOW)
    assert not (handoff.folder() / "8-0.staged").exists()


def test_resume_argv():
    claude_id = str(uuid4())
    plain = handoff.Handoff(7, "claude", claude_id, "/w", None, "2026-12-05T12:00:00Z")
    pinned = handoff.Handoff(7, "claude", claude_id, "/w", 2, "2026-12-05T12:00:00Z")
    assert handoff.resume_argv(plain) == ["claude", "--resume", claude_id]
    assert handoff.resume_argv(pinned) == ["cswap", "run", "2", "--share-history", "--",
                                           "claude", "--resume", claude_id]
    assert handoff.resume_argv(pinned, cswap="/opt/bin/cswap")[0] == "/opt/bin/cswap"


# --- mooring continue ---------------------------------------------------------------------------

class Exec(Exception):
    """What the fake `execvpe` raises: the real one never returns."""


class Recorder:
    def __init__(self):
        self.calls: list[tuple] = []

    def execvpe(self, file, args, env):
        self.calls.append(("exec", file, list(args), dict(env)))
        raise Exec

    def chdir(self, path):
        self.calls.append(("chdir", str(path)))


class FakeCore:
    """`answer` answers the POST; `progress` answers each GET in turn (the last one repeats)."""
    server = "https://agents.example.test"

    def __init__(self, answer, progress=None):
        self.answer = answer
        self.progress = list(progress or [(200, {"handoff_pending": True})])
        self.calls: list[tuple] = []

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        self.calls.append((method, path, body))
        answer = self.answer if method == "POST" else (
            self.progress.pop(0) if len(self.progress) > 1 else self.progress[0])
        if isinstance(answer, BaseException):
            raise answer
        return answer


def run_continue(argv_list, recorder, *, client=None, sleep=lambda s: None,
                 find_cswap=lambda: "/opt/bin/cswap"):
    try:
        return handoff.continue_main(argv_list, client=client, execvpe=recorder.execvpe,
                                     chdir=recorder.chdir, sleep=sleep, find_cswap=find_cswap)
    except Exec:
        return "exec"


def test_continue_execs_argv_without_shell(agent_env, tmp_path, monkeypatch):
    claude_id = str(uuid4())
    handoff.write(7, "claude", claude_id, str(tmp_path), None, NOW)
    monkeypatch.setenv("WM_SESSION_ID", "3")
    monkeypatch.setenv("WM_SPOOL", "/somewhere")
    monkeypatch.setenv("TERM", "xterm-256color")
    recorder, core = Recorder(), FakeCore((500, {}))
    assert run_continue(["7"], recorder, client=core) == "exec"
    assert core.calls == []  # with a record core is never asked
    (chdir, (kind, file, args, env)) = recorder.calls
    assert chdir == ("chdir", str(tmp_path)) and kind == "exec"
    assert file == "claude" and args == ["claude", "--resume", claude_id]
    assert [name for name in env if name.startswith("WM_")] == []
    assert env["TERM"] == "xterm-256color"


def test_continue_with_account(agent_env, tmp_path):
    claude_id = str(uuid4())
    handoff.write(7, "claude", claude_id, str(tmp_path), 2, NOW)
    recorder = Recorder()
    assert run_continue(["7"], recorder) == "exec"
    (_, file, args, _) = recorder.calls[-1]
    assert file == "/opt/bin/cswap"
    assert args == ["/opt/bin/cswap", "run", "2", "--share-history", "--",
                    "claude", "--resume", claude_id]


def test_continue_codex_execs_resume_with_home(agent_env, tmp_path, monkeypatch, capsys):
    homes = (tmp_path / "codex-1", tmp_path / "codex-2")
    monkeypatch.setenv("CODEX_HOME", "/somewhere/else")
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "sk-test")
    for account, home in ((None, homes[0]), (2, homes[1])):
        handoff.write(7, "codex", "thread_01:ab", str(tmp_path), account, NOW)
        recorder = Recorder()
        try:
            code = handoff.continue_main(["7"], execvpe=recorder.execvpe, chdir=recorder.chdir,
                                         find_cswap=lambda: None, codex_homes=lambda: homes)
        except Exec:
            code = "exec"
        assert code == "exec"
        (_, file, args, env) = recorder.calls[-1]
        assert file == "codex" and args == ["codex", "resume", "thread_01:ab"]
        assert env["CODEX_HOME"] == str(home)
        assert not {"OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY"} & set(env)
    handoff.write(7, "codex", "thread_01:ab", str(tmp_path), 3, NOW)
    recorder = Recorder()
    assert handoff.continue_main(["7"], execvpe=recorder.execvpe, chdir=recorder.chdir,
                                 codex_homes=lambda: homes) == 1
    assert recorder.calls == [] and "Codex account 3" in capsys.readouterr().err
    assert handoff.read(7) is not None


def test_continue_codex_with_a_bad_config_says_so_in_one_line(agent_env, tmp_path, capsys):
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text('codex_homes = ["relative"]\n')
    handoff.write(7, "codex", "thread_01:ab", str(tmp_path), None, NOW)
    recorder = Recorder()
    assert handoff.continue_main(["7"], execvpe=recorder.execvpe, chdir=recorder.chdir) == 1
    err = capsys.readouterr().err
    assert recorder.calls == [] and err.count("\n") == 1 and "codex_homes" in err


def test_continue_with_account_refuses_without_cswap(agent_env, tmp_path, capsys):
    handoff.write(7, "claude", str(uuid4()), str(tmp_path), 2, NOW)
    recorder = Recorder()
    assert run_continue(["7"], recorder, find_cswap=lambda: None) == 1
    assert recorder.calls == []
    assert "cswap" in capsys.readouterr().err


def test_continue_live_session_asks_core_then_waits(agent_env, tmp_path, capsys):
    claude_id = str(uuid4())
    core = FakeCore((200, {"pending": True}))
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:  # the agent writes the record once the turn ended
            handoff.write(7, "claude", claude_id, str(tmp_path), None, NOW)

    recorder = Recorder()
    assert run_continue(["7"], recorder, client=core, sleep=sleep) == "exec"
    assert core.calls == [("POST", "/api/machine/sessions/7/handoff", {})]
    assert sleeps == [handoff.WAIT_POLL_SECONDS] * 3
    assert "Waiting for session 7 to finish its turn" in capsys.readouterr().out
    assert recorder.calls[-1][2] == ["claude", "--resume", claude_id]


def test_continue_removes_the_record_as_it_execs(agent_env, tmp_path):
    handoff.write(7, "claude", str(uuid4()), str(tmp_path), None, NOW)
    seen = []

    def execvpe(file, args, env):
        seen.append(handoff.read(7))
        raise Exec

    with pytest.raises(Exec):
        handoff.continue_main(["7"], execvpe=execvpe, chdir=lambda path: None)
    assert seen == [None] and handoff.read(7) is None


def test_continue_exec_failure_keeps_the_record(agent_env, tmp_path):
    handoff.write(7, "claude", str(uuid4()), str(tmp_path), None, NOW)

    def execvpe(file, args, env):
        raise FileNotFoundError(2, "No such file or directory")

    assert handoff.continue_main(["7"], execvpe=execvpe, chdir=lambda path: None) == 1
    assert handoff.read(7) is not None


@pytest.mark.parametrize("progress, said", [
    ({"state": "idle", "end_reason": None, "handoff_pending": False, "stopping": False},
     "Session 7 was not stopped and still runs in the panel: run mooring continue 7 to ask again"),
    ({"state": "ended", "end_reason": "stopped", "handoff_pending": False, "stopping": False},
     "Session 7 ended (stopped) and does not continue on this Mac"),
], ids=["expired-or-gave-up", "cancelled-by-a-stop"])
def test_continue_wait_ends_when_the_handoff_no_longer_goes(agent_env, capsys, progress, said):
    core = FakeCore((200, {"pending": True}),
                    [(200, {"state": "running", "end_reason": None, "handoff_pending": True,
                            "stopping": False}), (200, progress)])
    sleeps = []
    recorder = Recorder()
    assert run_continue(["7"], recorder, client=core, sleep=sleeps.append) == 1
    assert len(sleeps) == 2 * handoff.CORE_POLL_EVERY
    assert [c[0] for c in core.calls] == ["POST", "GET", "GET"]
    assert core.calls[1][1] == "/api/machine/sessions/7/handoff"
    assert recorder.calls == []
    assert said in capsys.readouterr().err


def test_continue_wait_goes_on_while_core_cannot_be_read_or_the_end_is_handed_off(
        agent_env, tmp_path):
    claude_id = str(uuid4())
    core = FakeCore((200, {}), [CoreUnreachable("URLError"), (500, {}),
                                (200, {"state": "ended", "end_reason": "handed_off"})])
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 4 * handoff.CORE_POLL_EVERY:
            handoff.write(7, "claude", claude_id, str(tmp_path), None, NOW)

    recorder = Recorder()
    assert run_continue(["7"], recorder, client=core, sleep=sleep) == "exec"
    assert [c[0] for c in core.calls] == ["POST", "GET", "GET", "GET"]


def test_continue_wait_gives_up_on_a_handed_off_end_with_no_record(agent_env, capsys):
    core = FakeCore((200, {"pending": True}),
                    [(200, {"state": "ended", "end_reason": "handed_off"})])
    sleeps = []
    recorder = Recorder()
    assert run_continue(["7"], recorder, client=core, sleep=sleeps.append) == 1
    assert len(sleeps) == handoff.HANDED_OFF_READS * handoff.CORE_POLL_EVERY
    assert [c[0] for c in core.calls] == ["POST"] + ["GET"] * handoff.HANDED_OFF_READS
    assert recorder.calls == []
    assert ("Session 7 ended on this Mac; the command to continue it is shown in the panel"
            in capsys.readouterr().err)


def test_continue_core_refusal_prints_reason(agent_env, capsys):
    core = FakeCore((409, {"detail": "The session has already ended"}))
    recorder = Recorder()
    assert run_continue(["7"], recorder, client=core) == 1
    assert recorder.calls == [] and len(core.calls) == 1
    assert "The session has already ended" in capsys.readouterr().err


def test_continue_core_unreachable_does_nothing(agent_env, capsys):
    core = FakeCore(CoreUnreachable("URLError"))
    recorder, sleeps = Recorder(), []
    assert run_continue(["7"], recorder, client=core, sleep=sleeps.append) == 1
    assert recorder.calls == [] and sleeps == []
    assert "cannot be reached" in capsys.readouterr().err


def test_continue_unanswered_request_says_it_may_have_reached_the_platform(agent_env, capsys):
    core = FakeCore(CoreUnreachable("TimeoutError", maybe_sent=True))
    recorder = Recorder()
    assert run_continue(["7"], recorder, client=core) == 1
    err = capsys.readouterr().err
    assert "may have reached the platform" in err and "mooring continue 7" in err
    assert "nothing was asked" not in err


def test_continue_interrupted_request_exits_quietly(agent_env, capsys):
    core = FakeCore(KeyboardInterrupt())
    recorder = Recorder()
    assert run_continue(["7"], recorder, client=core) == 130
    assert recorder.calls == []
    assert "still continues on this Mac after its turn" in capsys.readouterr().err


@pytest.mark.parametrize("error", [FileNotFoundError(2, "No such file or directory"),
                                   PermissionError(13, "Permission denied")])
def test_continue_exec_failure_is_said_in_words(agent_env, tmp_path, capsys, error):
    handoff.write(7, "claude", str(uuid4()), str(tmp_path), None, NOW)

    def execvpe(file, args, env):
        raise error

    assert handoff.continue_main(["7"], execvpe=execvpe, chdir=lambda path: None) == 1
    assert f"could not run claude: {error.strerror}" in capsys.readouterr().err


def test_continue_interrupted_wait_leaves_handoff(agent_env, capsys):
    core = FakeCore((200, {"pending": True}))

    def sleep(seconds):
        raise KeyboardInterrupt

    recorder = Recorder()
    assert run_continue(["7"], recorder, client=core, sleep=sleep) == 130
    assert len(core.calls) == 1 and recorder.calls == []
    assert "still continues on this Mac after its turn" in capsys.readouterr().err


@pytest.mark.parametrize("bad", [[], ["x7"], ["7;ls"], ["-1"], ["7", "8"], [" 7"], ["٧"]])
def test_continue_refuses_bad_id(agent_env, bad, capsys):
    core, recorder = FakeCore((200, {"pending": True})), Recorder()
    assert run_continue(bad, recorder, client=core) == 2
    assert core.calls == [] and recorder.calls == []


def test_continue_refuses_missing_folder(agent_env, tmp_path, capsys):
    handoff.write(7, "claude", str(uuid4()), str(tmp_path / "gone"), None, NOW)
    recorder = Recorder()
    assert run_continue(["7"], recorder) == 1
    assert recorder.calls == []
    assert "folder" in capsys.readouterr().err


def test_continue_help_prints_usage(capsys):
    assert handoff.continue_main(["--help"]) == 0
    assert capsys.readouterr().out.startswith("usage: mooring continue <session>")


def test_continue_not_paired(agent_env, capsys):
    assert handoff.continue_main(["7"]) == 1
    assert "not paired" in capsys.readouterr().err


def test_record_holds_ids_folder_and_time_only(agent_env, tmp_path):
    handoff.write(7, "claude", str(uuid4()), str(tmp_path), None, NOW)
    assert set(json.loads((handoff.folder() / "7.json").read_text())) == {
        "session_id", "agent", "agent_session_id", "cwd", "account", "at"}
    assert os.listdir(handoff.folder()) == ["7.json"]


def _with_template(monkeypatch, agent, template):
    import dataclasses

    from wm_agent.adapters import acp_profiles
    monkeypatch.setitem(acp_profiles.PROFILES, agent, dataclasses.replace(
        acp_profiles.PROFILES[agent], resume_argv=template))


def test_acp_resume_argv_from_template(agent_env, tmp_path, monkeypatch):
    record = handoff.Handoff(7, "opencode", "ses_01:ab", "/w", None, NOW)
    assert handoff.resume_argv(record) == ["opencode", "--session", "ses_01:ab"]
    # `mooring continue` execs it in the folder, without the variables the launch strips
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CODEX_HOME"):
        monkeypatch.setenv(name, "sk-test")
    monkeypatch.setenv("WM_SESSION_ID", "3")
    handoff.write(7, "opencode", "ses_01:ab", str(tmp_path), None, NOW)
    recorder = Recorder()
    assert run_continue(["7"], recorder, find_cswap=lambda: pytest.fail("no cswap")) == "exec"
    (chdir, (_, file, args, env)) = recorder.calls
    assert chdir == ("chdir", str(tmp_path))
    assert file == "opencode" and args == ["opencode", "--session", "ses_01:ab"]
    assert not {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CODEX_HOME", "WM_SESSION_ID"} & set(env)


def test_acp_without_template_refused(agent_env, tmp_path, capsys, monkeypatch):
    _with_template(monkeypatch, "hermes", None)
    record = handoff.Handoff(7, "hermes", "s-1", "/w", None, NOW)
    with pytest.raises(argv.Refused):
        handoff.resume_argv(record)
    handoff.write(7, "hermes", "s-1", str(tmp_path), None, NOW)
    recorder = Recorder()
    assert run_continue(["7"], recorder) == 1
    assert recorder.calls == []
    assert "Hermes cannot continue a session in a terminal" in capsys.readouterr().err
    assert handoff.read(7) is not None
